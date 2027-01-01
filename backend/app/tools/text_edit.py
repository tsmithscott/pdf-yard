"""Edit text that is already in a PDF.

A PDF has no lines or words, only glyphs placed by operators in a content
stream. lines() walks a page's operators, works out where every glyph lands
and groups the glyphs into the lines a reader sees. apply() takes new text for
some of those lines and rewrites only the operators that drew them:

* Characters that didn't change keep their glyph, font and colour and just
  move along the line, so a bold word in an edited line stays bold.
* New characters use the font of the text around them if the font in the file
  has them (embedded fonts usually hold only the characters already used).
  Otherwise the word is set in the closest font installed on the server.
* Old characters are taken out of the page, not covered up.

Lines are numbered in the order lines() finds them, which is the same every
time for the same file, so a browser can refer to one by page and number."""

import logging
import math
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path

import pikepdf
from fastapi import HTTPException
from fontTools import agl, subset
from fontTools.cffLib import CFFFontSet
from fontTools.ttLib import TTFont
from pdfminer.pdffont import PDFCIDFont, PDFFont, PDFType3Font
from pdfminer.pdfinterp import PDFResourceManager
from pdfminer.pdftypes import PDFStream
from pdfminer.psparser import LIT

from .common import open_pdf, page_rotation, select_pages, visible_box, visual_size

# It reports oddities of the fonts inside people's PDFs, which aren't ours to fix.
logging.getLogger("fontTools").setLevel(logging.ERROR)

MAX_FORM_DEPTH = 8
MAX_LINE = 5000
UNKNOWN = "\ufffd"
# Top of a line's box to its baseline, and its height, as fractions of the font
# size. Same as the editor's CSS, see BASELINE in edit.py.
BASELINE = {"helvetica": 0.947, "times": 0.937, "courier": 0.867}
LINE_HEIGHT = 1.2

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)


def _mul(m: Matrix, n: Matrix) -> Matrix:
    """m applied first, then n."""
    a, b, c, d, e, f = m
    g, h, i, j, k, o = n
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + o,
    )


# ---- fonts ----


def _to_miner(obj, depth: int = 0):
    """A pikepdf object as the plain values pdfminer's font classes take."""
    if depth > 12:
        return None
    if isinstance(obj, pikepdf.Stream):
        attrs = _dict_to_miner(obj, depth)
        for key in ("Filter", "DecodeParms", "Length"):
            attrs.pop(key, None)
        return PDFStream(attrs, obj.read_bytes())
    if isinstance(obj, pikepdf.Dictionary):
        return _dict_to_miner(obj, depth)
    if isinstance(obj, pikepdf.Array):
        return [_to_miner(v, depth + 1) for v in obj]
    if isinstance(obj, pikepdf.Name):
        return LIT(str(obj)[1:])
    if isinstance(obj, pikepdf.String):
        return bytes(obj)
    if isinstance(obj, bool) or obj is None:
        return obj
    number = float(obj)
    return int(number) if number.is_integer() else number


def _dict_to_miner(obj, depth: int) -> dict:
    # A Type 3 font's glyph drawings aren't needed and may refer back to it.
    skip = ("/CharProcs", "/Resources", "/Parent")
    return {str(k)[1:]: _to_miner(v, depth + 1) for k, v in obj.items() if k not in skip}


class Face:
    """A font in the PDF: how to read its codes and how to write new text with it."""

    def __init__(self, obj: pikepdf.Dictionary):
        self.obj = obj
        self.miner: PDFFont = PDFResourceManager(caching=False).get_font(None, _to_miner(obj))
        self.cid = isinstance(self.miner, PDFCIDFont)
        self.type3 = isinstance(self.miner, PDFType3Font)
        # Type 3 fonts have their own units; em turns a font size into a normal one.
        self.em = abs(self.miner.vscale) * 1000 if self.type3 else 1.0
        base = str(obj.get("/BaseFont", "") or "").lstrip("/")
        self.subset = bool(re.match(r"[A-Z]{6}\+", base))
        self.name = base.split("+", 1)[-1]
        info = self._descriptor()
        flags = int(info.get("/Flags", 0) or 0)
        low = self.name.lower()
        self.bold = bool(re.search(r"bold|black|heavy|semibold|demi|cmbx", low)) or (
            float(info.get("/FontWeight", 400) or 400) >= 600
        )
        self.italic = bool(re.search(r"ital|obli|cmti|cmsl", low)) or bool(flags & 64)
        if flags & 1 or re.search(r"cour|mono|consol|cmtt|typewriter", low):
            self.family = "courier"
        elif "sans" not in low and (
            flags & 2
            or re.search(
                r"times|serif|roman|georgia|garamond|cambria|palat|book|^cm[rbt]|^lmr", low
            )
        ):
            self.family = "times"
        else:
            self.family = "helvetica"
        self.codes: dict[str, bytes] = {}  # text -> code, for codes the page really uses
        self._extra: dict[str, bytes] | None = None

    def _descriptor(self) -> pikepdf.Dictionary:
        obj = self.obj
        if "/DescendantFonts" in obj:
            obj = obj.DescendantFonts[0]
        info = obj.get("/FontDescriptor")
        return info if isinstance(info, pikepdf.Dictionary) else pikepdf.Dictionary()

    def decode(self, data: bytes) -> list[tuple[int, bytes]] | None:
        """(character id, code bytes) per glyph, or None if they can't be told apart."""
        cids = list(self.miner.decode(data))
        if not cids:
            return []
        size = 1
        if self.cid:
            if len(data) % len(cids):
                return None
            size = len(data) // len(cids)
        return [(c, data[n * size : (n + 1) * size]) for n, c in enumerate(cids)]

    def text(self, cid: int) -> str:
        try:
            text = self.miner.to_unichr(cid)
        except Exception:  # no mapping to Unicode in the file
            return UNKNOWN
        # Ligatures come apart so they can be edited letter by letter.
        if len(text) == 1 and "\ufb00" <= text <= "\ufb06":
            text = unicodedata.normalize("NFKC", text)
        if not text or any(unicodedata.category(c) in ("Cc", "Co", "Cn") for c in text):
            return " " if text in ("\t", "\n", "\r") else UNKNOWN
        return text.replace("\xa0", " ")

    def width(self, cid: int) -> float:
        return float(self.miner.char_width(cid))

    def code_for(self, ch: str) -> tuple[bytes, float] | None:
        """Code and width for a character, if this font can really draw it."""
        code = self.codes.get(ch)
        if code is None:
            if self._extra is None:
                try:
                    self._extra = self._unused_codes()
                except Exception:  # damaged or unusual font program
                    self._extra = {}
            code = self._extra.get(ch)
        if code is None:
            return None
        return code, self.width(self.miner_cid(code))

    def miner_cid(self, code: bytes) -> int:
        return list(self.miner.decode(code))[0]

    def _unused_codes(self) -> dict[str, bytes]:
        """Characters the page doesn't use yet but the font has a glyph for."""
        if self.type3:
            return {}
        info = self._descriptor()
        program = next((k for k in ("/FontFile", "/FontFile2", "/FontFile3") if k in info), None)
        found: dict[str, bytes] = {}
        if self.cid:
            encoding = self.obj.get("/Encoding")
            umap = getattr(self.miner.unicode_map, "cid2unichr", None)
            if encoding != pikepdf.Name("/Identity-H") or not umap or not program:
                return {}
            has = self._cid_checker(info[program], program)
            for cid in umap:
                text = self.text(cid)
                if len(text) == 1 and text != UNKNOWN and has(cid, text):
                    found.setdefault(text, cid.to_bytes(2, "big"))
            return found
        has = self._simple_checker(info, program)
        for code in range(256):
            text = self.text(code)
            if len(text) != 1 or text == UNKNOWN or self.width(code) <= 0:
                continue
            if has(code, text):
                found.setdefault(text, bytes([code]))
        return found

    def _cid_checker(self, stream: pikepdf.Stream, program: str):
        data = stream.read_bytes()
        widths = self.miner.widths
        default = self.miner.default_width
        if program == "/FontFile2" or data[:4] in (b"\0\1\0\0", b"true"):
            ttf = TTFont(BytesIO(data), lazy=True)
            loca = ttf["loca"]
            count = ttf["maxp"].numGlyphs
            upem = ttf["head"].unitsPerEm
            hmtx = ttf.reader["hmtx"]
            last = ttf["hhea"].numberOfHMetrics - 1
            gids = self.obj.DescendantFonts[0].get("/CIDToGIDMap")
            table = gids.read_bytes() if isinstance(gids, pikepdf.Stream) else None

            def has(cid: int, text: str) -> bool:
                gid = int.from_bytes(table[cid * 2 : cid * 2 + 2], "big") if table else cid
                if not 0 < gid < count:
                    return False
                if cid not in widths:
                    # No width in the PDF: only trust its default if the font agrees.
                    k = min(gid, last) * 4
                    if abs(int.from_bytes(hmtx[k : k + 2], "big") / upem * 1000 - default) > 2:
                        return False
                return text == " " or loca[gid + 1] > loca[gid]

            return has
        if data[:4] == b"OTTO":
            cff = TTFont(BytesIO(data), lazy=True)["CFF "].cff
        else:
            cff = CFFFontSet()
            cff.decompile(BytesIO(data), None)
        names = cff[0].charset
        if hasattr(cff[0], "ROS"):
            ids = {int(n[3:]) for n in names if n.startswith("cid")}
        else:
            ids = set(range(len(names)))
        return lambda cid, text: cid in ids and cid in widths

    def _simple_checker(self, info: pikepdf.Dictionary, program: str | None):
        if program is None:
            return lambda code, text: True  # not embedded: the reader has the whole font
        if program == "/FontFile2":
            ttf = TTFont(BytesIO(info[program].read_bytes()), lazy=True)
            loca = ttf["loca"]
            tables = {(t.platformID, t.platEncID): t.cmap for t in ttf["cmap"].tables}

            def has(code: int, text: str) -> bool:
                for key, char in (
                    ((3, 1), ord(text)),
                    ((1, 0), code),
                    ((3, 0), 0xF000 + code),
                    ((3, 0), code),
                ):
                    name = tables.get(key, {}).get(char)
                    if name:
                        gid = ttf.getGlyphID(name)
                        return gid > 0 and (text == " " or loca[gid + 1] > loca[gid])
                return False

            return has
        if program == "/FontFile3":
            data = info[program].read_bytes()
            if data[:4] == b"OTTO":
                cff = TTFont(BytesIO(data), lazy=True)["CFF "].cff
            else:
                cff = CFFFontSet()
                cff.decompile(BytesIO(data), None)
            names = set(cff[0].charset)
        else:  # Type 1, as LaTeX embeds them: the glyphs are listed next to the font
            names = set(re.findall(r"/([^/\s]+)", str(info.get("/CharSet", ""))))
        return lambda code, text: agl.UV2AGL.get(ord(text)) in names


# Where distributions put the fonts the Docker image installs: metric-compatible
# stand-ins for Arial, Times, Courier, Calibri and Cambria, then DejaVu for
# everything else. {} is the style.
FONT_ROOT = Path("/usr/share/fonts/truetype")
STYLES = ("Regular", "Bold", "Italic", "BoldItalic")
LIBERATION = {
    "helvetica": "LiberationSans",
    "times": "LiberationSerif",
    "courier": "LiberationMono",
}
STANDARD = {
    "helvetica": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"),
    "times": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"),
    "courier": ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique"),
}


class InstalledFont:
    """A font file from the server, embedded as a subset once all edits are known."""

    def __init__(self, path: Path):
        self.path = path
        self.ttf = TTFont(path, lazy=True)
        self.cmap = self.ttf.getBestCmap()
        self.upem = self.ttf["head"].unitsPerEm
        self.used: dict[int, str] = {}
        self.obj: pikepdf.Object | None = None

    def code_for(self, ch: str) -> tuple[bytes, float] | None:
        name = self.cmap.get(ord(ch))
        if name is None:
            return None
        gid = self.ttf.getGlyphID(name)
        self.used[gid] = ch
        return gid.to_bytes(2, "big"), self.ttf["hmtx"][name][0] / self.upem

    def reference(self, pdf: pikepdf.Pdf) -> pikepdf.Object:
        if self.obj is None:
            self.obj = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font))
        return self.obj

    def finish(self, pdf: pikepdf.Pdf) -> None:
        if self.obj is None:
            return
        options = subset.Options(
            retain_gids=True, notdef_outline=True, layout_features=[], hinting=False
        )
        options.drop_tables += [
            "GSUB",
            "GPOS",
            "GDEF",
            "kern",
            "name",
            "post",
            "OS/2",
            "cmap",
            "FFTM",
        ]
        font = TTFont(self.path)
        sub = subset.Subsetter(options)
        sub.populate(gids=list(self.used))
        sub.subset(font)
        buf = BytesIO()
        font.save(buf)
        head, hhea = self.ttf["head"], self.ttf["hhea"]
        scale = 1000 / self.upem
        name = pikepdf.Name("/PDFYRD+" + re.sub(r"[^A-Za-z0-9-]", "", self.path.stem))
        info = pikepdf.Dictionary(
            Type=pikepdf.Name.FontDescriptor,
            FontName=name,
            Flags=4,
            FontBBox=[round(v * scale) for v in (head.xMin, head.yMin, head.xMax, head.yMax)],
            ItalicAngle=-12 if re.search("Italic|Oblique", self.path.stem) else 0,
            Ascent=round(hhea.ascent * scale),
            Descent=round(hhea.descent * scale),
            CapHeight=round(hhea.ascent * scale),
            StemV=120 if "Bold" in self.path.stem else 80,
            FontFile2=pdf.make_stream(buf.getvalue(), Length1=len(buf.getvalue())),
        )
        order = self.ttf.getGlyphOrder()
        widths = pikepdf.Array()
        for gid in sorted(self.used):
            widths.append(gid)
            widths.append(pikepdf.Array([round(self.ttf["hmtx"][order[gid]][0] * scale, 3)]))
        pairs = [
            f"<{gid:04X}> <{ch.encode('utf-16-be').hex().upper()}>"
            for gid, ch in sorted(self.used.items())
        ]
        blocks = "".join(
            f"{len(pairs[i : i + 100])} beginbfchar\n"
            + "\n".join(pairs[i : i + 100])
            + "\nendbfchar\n"
            for i in range(0, len(pairs), 100)
        )
        to_unicode = (
            "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
            f"{blocks}endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
        )
        self.obj.Subtype = pikepdf.Name.Type0
        self.obj.BaseFont = name
        self.obj.Encoding = pikepdf.Name("/Identity-H")
        self.obj.ToUnicode = pdf.make_stream(to_unicode.encode())
        self.obj.DescendantFonts = [
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.CIDFontType2,
                BaseFont=name,
                CIDSystemInfo=pikepdf.Dictionary(
                    Registry=pikepdf.String("Adobe"),
                    Ordering=pikepdf.String("Identity"),
                    Supplement=0,
                ),
                CIDToGIDMap=pikepdf.Name.Identity,
                FontDescriptor=pdf.make_indirect(info),
                DW=1000,
                W=widths,
            )
        ]


class StandardFont:
    """One of the fonts every PDF reader has, when none is installed here."""

    def __init__(self, name: str):
        self.dict = {
            "Type": pikepdf.Name.Font,
            "Subtype": pikepdf.Name.Type1,
            "BaseFont": pikepdf.Name("/" + name),
            "Encoding": pikepdf.Name.WinAnsiEncoding,
        }
        self.face = Face(pikepdf.Dictionary(**self.dict))
        self.obj: pikepdf.Object | None = None

    def code_for(self, ch: str) -> tuple[bytes, float] | None:
        return self.face.code_for(ch)

    def reference(self, pdf: pikepdf.Pdf) -> pikepdf.Object:
        if self.obj is None:
            self.obj = pdf.make_indirect(pikepdf.Dictionary(**self.dict))
        return self.obj

    def finish(self, pdf: pikepdf.Pdf) -> None:
        pass


Substitute = InstalledFont | StandardFont


class Substitutes:
    """Picks and remembers stand-in fonts for one document."""

    def __init__(self) -> None:
        self.fonts: dict[str, Substitute | None] = {}

    def _installed(self, path: Path) -> Substitute | None:
        key = str(path)
        if key not in self.fonts:
            self.fonts[key] = InstalledFont(path) if path.exists() else None
        return self.fonts[key]

    def _candidates(self, face: Face) -> Iterator[Substitute | None]:
        style = (1 if face.bold else 0) + (2 if face.italic else 0)
        low = face.name.lower()
        for pattern, name in (("calibri|carlito", "Carlito"), ("cambria|caladea", "Caladea")):
            if re.search(pattern, low):
                yield self._installed(FONT_ROOT / f"crosextra/{name}-{STYLES[style]}.ttf")
        for folder in ("liberation", "liberation2"):
            yield self._installed(
                FONT_ROOT / folder / f"{LIBERATION[face.family]}-{STYLES[style]}.ttf"
            )
        standard = STANDARD[face.family][style]
        if standard not in self.fonts:
            self.fonts[standard] = StandardFont(standard)
        yield self.fonts[standard]
        dejavu = {"helvetica": "DejaVuSans", "times": "DejaVuSerif", "courier": "DejaVuSansMono"}
        for base in (dejavu[face.family], "DejaVuSans"):
            for suffix in ("-Bold" if face.bold else "", ""):
                yield self._installed(FONT_ROOT / "dejavu" / f"{base}{suffix}.ttf")

    def pick(self, face: Face, word: str) -> Substitute:
        for font in self._candidates(face):
            if font and all(font.code_for(ch) for ch in word):
                return font
        for ch in word:
            if not any(font and font.code_for(ch) for font in self._candidates(face)):
                raise HTTPException(400, f"No font on this server can write '{ch}'")
        raise HTTPException(400, f"No single font on this server can write '{word}'")

    def finish(self, pdf: pikepdf.Pdf) -> None:
        for font in self.fonts.values():
            if font:
                font.finish(pdf)


# ---- reading a page ----


@dataclass(eq=False)
class Node:
    """A content stream: the page's own, or a form (a reusable block) drawn on it."""

    instructions: list
    resources: pikepdf.Dictionary
    form: pikepdf.Stream | None = None
    children: dict[int, "Node"] = field(default_factory=dict)
    shows: dict[int, "Show"] = field(default_factory=dict)
    # Operators that tag content with a plain-text copy of it.
    actual_text: set[int] = field(default_factory=set)


@dataclass(eq=False)
class Show:
    """One text-showing operator and the state it runs in."""

    node: Node
    index: int
    font_name: pikepdf.Name
    face: Face
    size: float
    char_space: float
    word_space: float
    stretch: float  # horizontal scaling, 1 = 100%
    scale: float  # text space to page space, along the line
    sign: int  # -1 if the pen moves against the text matrix's x axis
    tags: tuple[int, ...]  # enclosing operators in node.actual_text
    glyphs: list["Glyph"] = field(default_factory=list)
    end: float = 0  # pen position after the operator, text space

    def advance(self, width: float, code: bytes, size: float | None = None) -> float:
        """How far a reader moves the pen for one glyph, in text space."""
        extra = self.word_space if code == b" " else 0
        return (width * (self.size if size is None else size) + self.char_space + extra) * (
            self.stretch
        )


@dataclass(eq=False)
class Glyph:
    show: Show
    code: bytes
    text: str
    t: float  # offset from the operator's start, text space
    advance: float  # text space
    start: float  # position along the line, page space
    end: float
    across: float  # position of the baseline across the line
    direction: tuple[float, float]
    size: float  # as seen on the page


@dataclass(eq=False)
class Item:
    """A piece of a line: a glyph, or a gap that reads as a space."""

    text: str
    start: float
    end: float
    glyph: Glyph | None


@dataclass(eq=False)
class Line:
    items: list[Item]
    edge: list[Glyph]  # spaces before and after the text, not shown to the reader
    twins: list["Line"] = field(default_factory=list)  # same text drawn again (fake bold, shadow)

    @property
    def text(self) -> str:
        return "".join(i.text for i in self.items)

    @property
    def main(self) -> Glyph:
        """The glyph that stands for the line: the first of the largest ones."""
        return max((i.glyph for i in self.items if i.glyph), key=lambda g: round(g.size, 1))


@dataclass
class _State:
    ctm: Matrix = IDENTITY
    font_name: pikepdf.Name | None = None
    face: Face | None = None
    size: float = 0
    char_space: float = 0
    word_space: float = 0
    stretch: float = 1
    leading: float = 0
    mode: int = 0

    def copy(self) -> "_State":
        return _State(**self.__dict__)


class Reader:
    """Walks content streams, sharing loaded fonts between pages."""

    def __init__(self) -> None:
        self.faces: dict[tuple[int, int], Face | None] = {}

    def page(self, page: pikepdf.Page) -> tuple[Node, list[Line]]:
        resources = page.obj.get("/Resources")
        node = Node([], resources if isinstance(resources, pikepdf.Dictionary) else _empty())
        glyphs: list[Glyph] = []
        try:
            node.instructions = list(pikepdf.parse_content_stream(page))
            self._walk(node, _State(), glyphs, 0)
        except (pikepdf.PdfError, TypeError, RecursionError):
            return node, []
        return node, _group(glyphs)

    def _face(self, resources: pikepdf.Dictionary, name) -> Face | None:
        fonts = resources.get("/Font")
        obj = fonts.get(name) if isinstance(fonts, pikepdf.Dictionary) else None
        if not isinstance(obj, pikepdf.Dictionary):
            return None
        key = obj.objgen if obj.is_indirect else None
        if key in self.faces:
            return self.faces[key]
        try:
            face = Face(obj)
            if face.miner.is_vertical():
                face = None
        except Exception:  # broken font: its text is left alone
            face = None
        if key:
            self.faces[key] = face
        return face

    def _walk(self, node: Node, state: _State, out: list[Glyph], depth: int) -> None:
        stack: list[_State] = []
        tm = tlm = IDENTITY
        tags: list[int] = []
        for index, ins in enumerate(node.instructions):
            op = str(ins.operator)
            args = ins.operands
            try:
                if op == "q":
                    stack.append(state.copy())
                elif op == "Q":
                    if stack:
                        state = stack.pop()
                elif op == "cm":
                    state.ctm = _mul(_matrix(args), state.ctm)
                elif op == "BT":
                    tm = tlm = IDENTITY
                elif op == "Tf":
                    state.font_name = args[0]
                    state.face = self._face(node.resources, args[0])
                    state.size = float(args[1])
                elif op == "gs":
                    gs = node.resources.get("/ExtGState", _empty()).get(args[0])
                    if isinstance(gs, pikepdf.Dictionary) and "/Font" in gs:
                        state.face = None  # no name to switch back to: leave such text alone
                elif op == "Tc":
                    state.char_space = float(args[0])
                elif op == "Tw":
                    state.word_space = float(args[0])
                elif op == "Tz":
                    state.stretch = float(args[0]) / 100
                elif op == "TL":
                    state.leading = float(args[0])
                elif op == "Tr":
                    state.mode = int(args[0])
                elif op in ("Td", "TD"):
                    if op == "TD":
                        state.leading = -float(args[1])
                    tm = tlm = _mul((1, 0, 0, 1, float(args[0]), float(args[1])), tlm)
                elif op == "Tm":
                    tm = tlm = _matrix(args)
                elif op == "T*":
                    tm = tlm = _mul((1, 0, 0, 1, 0, -state.leading), tlm)
                elif op in ("Tj", "TJ", "'", '"'):
                    if op == '"':
                        state.word_space, state.char_space = float(args[0]), float(args[1])
                    if op in ("'", '"'):
                        tm = tlm = _mul((1, 0, 0, 1, 0, -state.leading), tlm)
                    parts = args[0] if op == "TJ" else [args[-1]]
                    moved = self._show(node, index, parts, state, tm, tuple(tags), out)
                    tm = _mul((1, 0, 0, 1, moved, 0), tm)
                elif op in ("BDC", "BMC"):
                    if op == "BDC" and self._has_actual_text(node, args[1]):
                        node.actual_text.add(index)
                    tags.append(index)
                elif op == "EMC":
                    if tags:
                        tags.pop()
                elif op == "Do" and depth < MAX_FORM_DEPTH:
                    form = node.resources.get("/XObject", _empty()).get(args[0])
                    if isinstance(form, pikepdf.Stream) and form.get("/Subtype") == "/Form":
                        self._form(node, index, form, state, out, depth)
            except (TypeError, ValueError, IndexError, AttributeError, ArithmeticError):
                continue  # malformed operator: readers skip these too

    def _form(self, node, index, form, state: _State, out: list[Glyph], depth: int) -> None:
        resources = form.get("/Resources")
        child = Node(
            [], resources if isinstance(resources, pikepdf.Dictionary) else node.resources, form
        )
        try:
            child.instructions = list(pikepdf.parse_content_stream(form))
        except pikepdf.PdfError:
            return
        inner = state.copy()
        if "/Matrix" in form:
            inner.ctm = _mul(_matrix(form.Matrix), inner.ctm)
        node.children[index] = child
        self._walk(child, inner, out, depth + 1)

    @staticmethod
    def _has_actual_text(node: Node, props) -> bool:
        return "/ActualText" in _properties(node, props)

    def _show(self, node, index, parts, state: _State, tm, tags, out: list[Glyph]) -> float:
        """Record an operator's glyphs; returns how far the pen moved."""
        face = state.face
        if face is None or not state.size or not state.stretch:
            return 0
        a, b, c, d, e, f = _mul(tm, state.ctm)
        scale = math.hypot(a, b)
        if not scale:
            return 0
        sign = 1 if state.size * state.stretch > 0 else -1
        ux, uy = sign * a / scale, sign * b / scale
        height = (a * d - b * c) / scale * state.size * face.em * sign
        show = Show(
            node=node,
            index=index,
            font_name=state.font_name,
            face=face,
            size=state.size,
            char_space=state.char_space,
            word_space=state.word_space,
            stretch=state.stretch,
            scale=scale,
            sign=sign,
            tags=tags,
        )
        along, across = e * ux + f * uy, f * ux - e * uy
        pen = 0.0
        readable = True
        for part in parts:
            if not isinstance(part, pikepdf.String):
                pen -= float(part) / 1000 * state.size * state.stretch
                continue
            decoded = face.decode(bytes(part))
            if decoded is None:
                # Codes of mixed length: can't be split, so can't be edited.
                readable = False
                pen += sum(show.advance(face.width(c), b"") for c in face.miner.decode(bytes(part)))
                continue
            for cid, code in decoded:
                advance = show.advance(face.width(cid), code)
                text = face.text(cid)
                glyph = Glyph(
                    show=show,
                    code=code,
                    text=text,
                    t=pen,
                    advance=advance,
                    start=along + pen * sign * scale,
                    end=along + (pen + advance) * sign * scale,
                    across=across,
                    direction=(ux, uy),
                    size=height,
                )
                show.glyphs.append(glyph)
                if text != UNKNOWN:
                    face.codes.setdefault(text, code)
                pen += advance
        show.end = pen
        # Invisible text (the layer OCR puts over a scan), text used as a
        # clipping shape and mirrored text aren't offered for editing.
        if readable and state.mode not in (3, 7) and height > 0.5:
            node.shows[index] = show
            out.extend(show.glyphs)
        return pen


def _empty() -> pikepdf.Dictionary:
    return pikepdf.Dictionary()


def _matrix(values) -> Matrix:
    m = tuple(float(v) for v in values)
    if len(m) != 6 or not all(math.isfinite(v) for v in m):
        raise ValueError("not a matrix")
    return m  # type: ignore[return-value]


def _properties(node: Node, props) -> pikepdf.Dictionary:
    if isinstance(props, pikepdf.Name):
        props = node.resources.get("/Properties", _empty()).get(props)
    return props if isinstance(props, pikepdf.Dictionary) else _empty()


def _joins(a: Glyph, b: Glyph, tight: bool = False) -> bool:
    """Whether b carries on the line a is on."""
    size = max(a.size, b.size)
    if a.direction[0] * b.direction[0] + a.direction[1] * b.direction[1] < 0.9998:
        return False
    # Superscripts and subscripts sit a little off the baseline.
    if abs(a.across - b.across) > (0.05 if tight else 0.4) * size:
        return False
    gap = b.start - a.end
    limit = 1.0 if a.show is b.show else 0.6
    if a.text.isspace() and a.show is not b.show:
        limit = 0.3  # a table cell often ends with a space
    return -0.3 * size < gap < limit * size


def _group(glyphs: list[Glyph]) -> list[Line]:
    runs: list[list[Glyph]] = []
    for g in glyphs:
        if runs and _joins(runs[-1][-1], g):
            runs[-1].append(g)
        else:
            runs.append([g])

    # Pieces of one line that were drawn at different times.
    def order(run: list[Glyph]):
        g = run[0]
        return (round(math.atan2(g.direction[1], g.direction[0]), 2), round(g.across), g.start)

    first = {id(run): n for n, run in enumerate(runs)}
    merged: list[list[Glyph]] = []
    for run in sorted(runs, key=order):
        if merged and _joins(merged[-1][-1], run[0], tight=True):
            first[id(merged[-1])] = min(first[id(merged[-1])], first[id(run)])
            merged[-1].extend(run)
        else:
            merged.append(run)
    merged.sort(key=lambda run: first[id(run)])

    lines = [line for run in merged if (line := _line(run))]
    return _pair_twins(lines)


def _line(run: list[Glyph]) -> Line | None:
    edge: list[Glyph] = []
    while run and run[0].text.isspace():
        edge.append(run[0])
        run = run[1:]
    while run and run[-1].text.isspace():
        edge.append(run[-1])
        run = run[:-1]
    if not run:
        return None
    items: list[Item] = []
    for g in run:
        if items:
            prev = items[-1]
            gap = g.start - prev.end
            if gap > 0.17 * g.size and not prev.text.isspace() and not g.text.isspace():
                items.append(Item(" ", prev.end, g.start, None))
        items.append(Item(g.text, g.start, g.end, g))
    text = "".join(i.text for i in items)
    if len(text) > MAX_LINE or text.count(UNKNOWN) > 0.3 * len(text):
        return None  # the file doesn't say what the characters are
    if any(unicodedata.bidirectional(c) in ("R", "AL") for c in text):
        return None  # right-to-left text is stored in visual order
    return Line(items, edge)


def _pair_twins(lines: list[Line]) -> list[Line]:
    kept: list[Line] = []
    by_text: dict[str, list[Line]] = {}
    for line in lines:
        g = line.items[0].glyph
        for other in by_text.get(line.text, []):
            o = other.items[0].glyph
            if (
                o.direction == g.direction
                and abs(o.start - g.start) < 0.2 * g.size
                and abs(o.across - g.across) < 0.2 * g.size
            ):
                other.twins.append(line)
                break
        else:
            kept.append(line)
            by_text.setdefault(line.text, []).append(line)
    return kept


# ---- telling the editor about lines ----


def _describe(page: pikepdf.Page, number: int, line: Line) -> dict | None:
    g = line.main
    ux, uy = g.direction
    start, end = line.items[0].start, line.items[-1].end
    face = g.show.face
    top = g.across + BASELINE[face.family] * g.size
    # The corner where the line starts, above its first letter, in page space.
    px, py = start * ux - top * uy, start * uy + top * ux
    x0, y0, x1, y1 = visible_box(page)
    rotation = page_rotation(page)
    vw, vh = visual_size(page)
    vx, vy = {
        0: (px - x0, y1 - py),
        90: (py - y0, px - x0),
        180: (x1 - px, py - y0),
        270: (y1 - py, x1 - px),
    }[rotation]
    angle = (rotation - math.degrees(math.atan2(uy, ux))) % 360
    w, h = end - start, LINE_HEIGHT * g.size
    rad = math.radians(angle)
    corners = [
        (vx + p * math.cos(rad) - q * math.sin(rad), vy + p * math.sin(rad) + q * math.cos(rad))
        for p, q in ((0, 0), (w, 0), (w, h), (0, h))
    ]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    if w <= 0 or max(xs) <= 0 or min(xs) >= vw or max(ys) <= 0 or min(ys) >= vh:
        return None  # not on the visible page
    name = re.split(r"[-,]", face.name)[0]
    return {
        "line": number,
        "text": line.text,
        "x": vx / vw,
        "y": vy / vh,
        "w": w / vw,
        "h": h / vw,
        "size": g.size / vw,
        "angle": round(angle, 2) % 360,
        "font": face.family,
        "font_name": re.sub(r"[^A-Za-z0-9 ]", "", re.sub(r"(PS)?(MT)?$", "", name)),
        "bold": face.bold,
        "italic": face.italic,
    }


def lines(src: Path, label: str, pages: str) -> list[dict]:
    """The editable lines on the chosen pages."""
    with open_pdf(src, label) as pdf:
        reader = Reader()
        result = []
        for i in select_pages(pages, len(pdf.pages)):
            page = pdf.pages[i]
            _, found = reader.page(page)
            described = [_describe(page, n, line) for n, line in enumerate(found)]
            result.append({"page": i + 1, "lines": [d for d in described if d]})
        return result


# ---- changing lines ----


@dataclass
class Change:
    page: int  # 0-based
    line: int
    was: str
    text: str
    align: str = "left"  # which end stays put when the length changes


ALIGN = {"left": 0.0, "center": 0.5, "right": 1.0}


def parse_change(d: dict, page: int) -> Change:
    line, was, text = d.get("line"), d.get("was"), d.get("text", "")
    align = d.get("align", "left")
    if not isinstance(line, int) or isinstance(line, bool) or line < 0:
        raise HTTPException(400, "'line' must be a line number")
    if not isinstance(was, str) or not isinstance(text, str):
        raise HTTPException(400, "A text change needs 'was' and 'text'")
    if not isinstance(align, str) or align not in ALIGN:
        raise HTTPException(400, f"Unknown alignment '{align}'")
    text = unicodedata.normalize("NFC", re.sub(r"\s", " ", text[:MAX_LINE])).strip()
    if any(unicodedata.category(c) in ("Cc", "Cs", "Co", "Cn") for c in text):
        raise HTTPException(400, "The new text has characters that can't be written")
    return Change(page, line, was, text, align)


@dataclass
class _Placed:
    """A glyph in the rewritten operator."""

    t: float  # text space, from the operator's start
    code: bytes
    advance: float
    font: Substitute | None = None


@dataclass
class _Rewrite:
    gone: set[Glyph] = field(default_factory=set)
    placed: list[_Placed] = field(default_factory=list)


@dataclass
class _Token:
    """A character (or kept item) of the new text."""

    text: str
    style: Glyph
    kept: int | None = None  # index into the line's items
    font: Substitute | None = None


def _tokens(line: Line, new: str) -> list[_Token]:
    """Match the new text to the old: what stays, and whose style the rest takes."""
    old = line.text
    owner = [n for n, item in enumerate(line.items) for _ in item.text]
    first = {}
    for pos, n in enumerate(owner):
        first.setdefault(n, pos)
    source: list[int] = [0] * len(new)  # position in the old text to take the style from
    same: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        for j in range(j1, j2):
            if tag == "equal":
                source[j] = i1 + j - j1
                same[source[j]] = j
            else:
                source[j] = i1 if i2 > i1 else max(0, i1 - 1)
    tokens = []
    j = 0
    while j < len(new):
        n = owner[source[j]]
        item = line.items[n]
        start = first[n]
        if same.get(start) == j and all(
            same.get(start + k) == j + k for k in range(len(item.text))
        ):
            tokens.append(_Token(item.text, _style(line, n), n))
            j += len(item.text)
        else:
            tokens.append(_Token(new[j], _style(line, n)))
            j += 1
    return tokens


def _style(line: Line, n: int) -> Glyph:
    """The glyph nearest to item n that is ordinary text, not a gap, a space or
    a superscript."""
    main = line.main
    best = None
    for k, item in enumerate(line.items):
        g = item.glyph
        if g is None or item.text.isspace():
            continue
        if abs(g.across - main.across) > 0.05 * main.size and k != n:
            continue
        if best is None or abs(k - n) < best[0]:
            best = (abs(k - n), g)
    return best[1] if best else main


def _stand_in(word: list[_Token], face: Face, substitutes: Substitutes) -> None:
    missing = [t for t in word if t.kept is None and not face.code_for(t.text)]
    if not missing:
        return
    swap = [t for t in word if UNKNOWN not in t.text]
    try:
        font = substitutes.pick(face, "".join(t.text for t in swap))
    except HTTPException:
        # Such as Latin letters added to a Japanese word, when nothing here
        # covers both: only the new letters change font.
        for t in missing:
            t.font = substitutes.pick(face, t.text)
    else:
        for t in swap:
            t.font = font
            t.kept = None


def _choose_fonts(tokens: list[_Token], substitutes: Substitutes) -> None:
    """Give a whole word a stand-in font when its own font lacks a letter of it,
    rather than mixing two fonts inside the word."""
    i = 0
    while i < len(tokens):
        if tokens[i].text.isspace():
            i += 1
            continue
        j = i
        while j < len(tokens) and not tokens[j].text.isspace():
            j += 1
        word = tokens[i:j]
        for face in dict.fromkeys(t.style.show.face for t in word):
            _stand_in([t for t in word if t.style.show.face is face], face, substitutes)
        i = j


def _relayout(
    line: Line, change: Change, substitutes: Substitutes, plan: dict[Show, _Rewrite]
) -> None:
    items = line.items
    for glyph in [i.glyph for i in items if i.glyph] + line.edge:
        plan.setdefault(glyph.show, _Rewrite()).gone.add(glyph)
    tokens = _tokens(line, change.text)
    _choose_fonts(tokens, substitutes)
    gaps = sorted(i.end - i.start for i in items if i.text == " ")
    usual_gap = gaps[len(gaps) // 2] if gaps else None

    # Letter spacing done by placing every glyph, rather than with Tc.
    steps = sorted(
        b.start - a.end
        for a, b in zip(items, items[1:], strict=False)
        if a.glyph and b.glyph and not (a.text + b.text).isspace()
    )
    tracking = steps[len(steps) // 2] if steps else 0
    if abs(tracking) < 0.03 * line.main.size:
        tracking = 0

    # Lay the text out again along the line, in page space.
    pen = items[0].start
    placed: list[tuple[Show, float, bytes, float, Substitute | None]] = []
    for token in tokens:
        if token.kept is not None:
            n = token.kept
            item = items[n]
            if n:
                pen += item.start - items[n - 1].end  # kerning
            if item.glyph:
                g = item.glyph
                placed.append((g.show, pen, g.code, g.advance, None))
            pen += item.end - item.start
            continue
        show = token.style.show
        unit = show.sign * show.scale
        for ch in token.text:
            if pen != items[0].start:
                pen += tracking
            if ch == " ":
                found = show.face.code_for(" ")
                if found:
                    code, width = found
                    advance = show.advance(width, code)
                    placed.append((show, pen, code, advance, None))
                    pen += advance * unit if usual_gap is None else usual_gap
                else:
                    pen += 0.25 * token.style.size if usual_gap is None else usual_gap
                continue
            if token.font:
                code, width = token.font.code_for(ch)
                advance = show.advance(width, b"", show.size * show.face.em)
                if isinstance(token.font, StandardFont):
                    advance = show.advance(width, code, show.size * show.face.em)
            else:
                code, width = show.face.code_for(ch)
                advance = show.advance(width, code)
            placed.append((show, pen, code, advance, token.font))
            pen += advance * unit
    shift = (items[-1].end - pen) * ALIGN[change.align] if tokens else 0
    for show, pos, code, advance, font in placed:
        origin = show.glyphs[0].start
        t = (pos + shift - origin) * show.sign / show.scale + show.glyphs[0].t
        plan.setdefault(show, _Rewrite()).placed.append(_Placed(t, code, advance, font))


def _instruction(operator: str, *operands) -> pikepdf.ContentStreamInstruction:
    return pikepdf.ContentStreamInstruction(list(operands), pikepdf.Operator(operator))


def _rewrite_show(show: Show, rewrite: _Rewrite, font_name) -> list:
    """Instructions that draw the operator's remaining and new glyphs, leaving
    the pen where the original left it."""
    original = show.node.instructions[show.index]
    out = []
    operator = str(original.operator)
    if operator == '"':
        out += [
            _instruction("Tw", original.operands[0]),
            _instruction("Tc", original.operands[1]),
        ]
    if operator in ("'", '"'):
        out.append(_instruction("T*"))
    placed = [
        _Placed(g.t, g.code, g.advance) for g in show.glyphs if g not in rewrite.gone
    ] + rewrite.placed
    placed.sort(key=lambda p: p.t * show.sign)

    pen = 0.0
    font: Substitute | None = None
    size = show.size
    parts: list = []
    pending = bytearray()

    def flush_text() -> None:
        if pending:
            parts.append(pikepdf.String(bytes(pending)))
            pending.clear()

    def flush() -> None:
        flush_text()
        if parts:
            out.append(_instruction("TJ", pikepdf.Array(parts)))
            parts.clear()

    def move(to: float) -> None:
        nonlocal pen
        step = round(-(to - pen) / (size * show.stretch) * 1000, 2)
        if abs(step) >= 0.05:
            flush_text()
            parts.append(step)
            pen -= step / 1000 * size * show.stretch

    for p in placed:
        if p.font is not font:
            flush()
            font = p.font
            size = show.size * show.face.em if font else show.size
            out.append(_instruction("Tf", font_name(font) if font else show.font_name, size))
        move(p.t)
        pending += p.code
        pen += p.advance
    if font:
        flush()
        size = show.size
        out.append(_instruction("Tf", show.font_name, size))
    move(show.end)
    flush()
    return out


def _own_dict(parent: pikepdf.Dictionary, key: str) -> pikepdf.Dictionary:
    """Replace parent[key] by a copy, as other pages may share the original."""
    value = parent.get(key)
    copy = pikepdf.Dictionary()
    if isinstance(value, pikepdf.Dictionary):
        for k, v in value.items():
            copy[k] = v
    parent[key] = copy
    return parent[key]


def _free_name(taken: pikepdf.Dictionary, prefix: str) -> str:
    n = 0
    while f"/{prefix}{n}" in taken:
        n += 1
    return f"/{prefix}{n}"


def _rebuild(
    pdf: pikepdf.Pdf, node: Node, holder: pikepdf.Dictionary, plan: dict[Show, _Rewrite]
) -> bytes | None:
    """New data for a content stream, or None if nothing in it changed. New
    fonts and forms are added to a copy of `holder`'s resources."""
    replaced: dict[int, list] = {}
    own: dict[str, pikepdf.Dictionary] = {}
    names: dict[int, pikepdf.Name] = {}

    def resources(kind: str) -> pikepdf.Dictionary:
        if "" not in own:
            if "/Resources" not in holder:
                holder["/Resources"] = node.resources
            own[""] = _own_dict(holder, "/Resources")
        if kind not in own:
            own[kind] = _own_dict(own[""], kind)
        return own[kind]

    def font_name(font: Substitute) -> pikepdf.Name:
        if id(font) not in names:
            fonts = resources("/Font")
            name = _free_name(fonts, "PDFYard")
            fonts[name] = font.reference(pdf)
            names[id(font)] = pikepdf.Name(name)
        return names[id(font)]

    for index, show in node.shows.items():
        if show in plan:
            replaced[index] = _rewrite_show(show, plan[show], font_name)
            for tag in show.tags:
                if tag in node.actual_text:
                    replaced[tag] = [_without_actual_text(node, tag)]
    for index, child in node.children.items():
        # A form can be drawn in many places; only this use of it changes.
        clone = pikepdf.Dictionary()
        for key, value in child.form.items():
            if key not in ("/Length", "/Filter", "/DecodeParms"):
                clone[key] = value
        data = _rebuild(pdf, child, clone, plan)
        if data is None:
            continue
        stream = pdf.make_stream(data)
        for key, value in clone.items():
            stream[key] = value
        forms = resources("/XObject")
        name = _free_name(forms, "PDFYardForm")
        forms[name] = stream
        replaced[index] = [_instruction("Do", pikepdf.Name(name))]
    if not replaced:
        return None
    result = []
    for index, ins in enumerate(node.instructions):
        result.extend(replaced.get(index, [ins]))
    return pikepdf.unparse_content_stream(result)


def _without_actual_text(node: Node, index: int) -> pikepdf.ContentStreamInstruction:
    tag, props = node.instructions[index].operands
    kept = pikepdf.Dictionary()
    for key, value in _properties(node, props).items():
        if key != "/ActualText":
            kept[key] = value
    return _instruction("BDC", tag, kept)


def apply(pdf: pikepdf.Pdf, changes: list[Change]) -> None:
    """Rewrite the changed lines in the open PDF."""
    reader = Reader()
    substitutes = Substitutes()
    by_page: dict[int, dict[int, Change]] = {}
    for c in changes:
        by_page.setdefault(c.page, {})[c.line] = c
    for i, page_changes in sorted(by_page.items()):
        page = pdf.pages[i]
        node, found = reader.page(page)
        plan: dict[Show, _Rewrite] = {}
        for number, change in page_changes.items():
            if number >= len(found) or found[number].text != change.was:
                raise HTTPException(
                    400, f"The text on page {i + 1} doesn't match this file. Open the file again."
                )
            line = found[number]
            if change.text == line.text:
                continue
            for copy in (line, *line.twins):
                _relayout(copy, change, substitutes, plan)
        data = _rebuild(pdf, node, page.obj, plan)
        if data is not None:
            page.obj.Contents = pdf.make_stream(data)
    substitutes.finish(pdf)
