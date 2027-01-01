"""Edit, annotate and sign: draw text, images, shapes and freehand ink on
pages, and add highlight and sticky-note annotations.

Objects come from the browser editor in the page's *visual* coordinates as
fractions of the page (0..1, origin top-left, as the reader sees the page).
Drawn objects are flattened into the page through stamp(), which handles
rotated and cropped pages. Highlights and notes become real PDF annotations
so other viewers can still edit or reply to them.

A "retext" object changes a line of text that is already in the document; see
text_edit.py."""

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import pikepdf
from fastapi import HTTPException
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .common import open_pdf, page_rotation, visible_box, visual_size
from .stamp import hex_color, stamp
from .text_edit import Change, parse_change
from .text_edit import apply as apply_changes

KINDS = {
    "text",
    "image",
    "rect",
    "ellipse",
    "line",
    "arrow",
    "pen",
    "whiteout",
    "highlight",
    "note",
    "retext",
}
MAX_OBJECTS = 2000
MAX_POINTS = 5000

# (regular, bold, italic, bold italic) standard PDF fonts.
FONTS = {
    "helvetica": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"),
    "times": ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"),
    "courier": ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique"),
}
# Where the first baseline sits below the top of a text box, as a fraction of
# the font size. Matches the editor's CSS (line-height 1.2 with the metric-
# compatible Liberation fonts) so text lands where it was typed.
BASELINE = {"helvetica": 0.947, "times": 0.937, "courier": 0.867}
LINE_HEIGHT = 1.2

# Used instead of the standard fonts for text they can't encode (Greek,
# Cyrillic, symbols...). Shipped in the Docker image by fonts-dejavu-core.
UNICODE_FONTS = {
    False: Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    True: Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
}


@dataclass
class Obj:
    page: int  # 0-based
    kind: str
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    color: str = "#000000"
    fill: str | None = None
    width: float = 2  # stroke width, points
    opacity: float = 1
    text: str = ""
    size: float = 14  # font size, points
    font: str = "helvetica"
    bold: bool = False
    italic: bool = False
    image: int | None = None
    points: list[tuple[float, float]] = field(default_factory=list)
    rgb: tuple[float, float, float] = (0, 0, 0)
    fill_rgb: tuple[float, float, float] | None = None
    change: Change | None = None


def _num(v, name: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        raise HTTPException(400, f"'{name}' must be a number")
    if not lo <= v <= hi:
        raise HTTPException(400, f"'{name}' must be between {lo} and {hi}")
    return float(v)


def parse_objects(raw: str, page_count: int, image_count: int) -> list[Obj]:
    """Validate the editor's JSON list of objects."""
    try:
        data = json.loads(raw or "[]")
    except (json.JSONDecodeError, RecursionError) as e:
        raise HTTPException(400, "Objects must be a JSON list") from e
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise HTTPException(400, "Objects must be a JSON list of objects")
    if len(data) > MAX_OBJECTS:
        raise HTTPException(400, f"At most {MAX_OBJECTS} objects can be added at once")
    objs: list[Obj] = []
    for d in data:
        kind = d.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise HTTPException(400, f"Unknown object kind '{kind}'")
        page = d.get("page")
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= page_count:
            raise HTTPException(400, f"Page {page} does not exist (the PDF has {page_count})")
        o = Obj(page=page - 1, kind=kind)
        if kind == "retext":
            o.change = parse_change(d, page - 1)
            objs.append(o)
            continue
        # Positions may stick out past the page edge a little while dragging.
        for name in ("x", "y", "w", "h"):
            setattr(o, name, _num(d.get(name, 0), name, -1, 2))
        if o.w < 0 or o.h < 0:
            raise HTTPException(400, "Width and height can't be negative")
        o.width = _num(d.get("width", 2), "width", 0.1, 50)
        o.opacity = _num(d.get("opacity", 1), "opacity", 0.05, 1)
        o.size = _num(d.get("size", 14), "size", 4, 400)
        o.text = str(d.get("text", ""))[:20000]
        o.font = d.get("font", "helvetica")
        if not isinstance(o.font, str) or o.font not in FONTS:
            raise HTTPException(400, f"Unknown font '{o.font}'")
        o.bold, o.italic = bool(d.get("bold")), bool(d.get("italic"))
        try:
            o.rgb = hex_color(str(d.get("color", "#000000")))
            fill = d.get("fill")
            o.fill_rgb = hex_color(str(fill)) if fill else None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if kind == "image":
            img = d.get("image")
            if not isinstance(img, int) or isinstance(img, bool) or not 0 <= img < image_count:
                raise HTTPException(400, "An image object refers to an image that wasn't uploaded")
            o.image = img
        if kind in ("line", "arrow", "pen"):
            pts = d.get("points")
            if not isinstance(pts, list) or not 2 <= len(pts) <= MAX_POINTS:
                raise HTTPException(400, f"A {kind} needs between 2 and {MAX_POINTS} points")
            try:
                o.points = [(_num(p[0], "x", -1, 2), _num(p[1], "y", -1, 2)) for p in pts]
            except (TypeError, IndexError, KeyError) as e:
                raise HTTPException(400, "Points must be [x, y] pairs") from e
        objs.append(o)
    return objs


def _unicode_font(bold: bool) -> str | None:
    path = UNICODE_FONTS[bold]
    name = "DejaVuSans-Bold" if bold else "DejaVuSans"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    if not path.exists():
        return None
    pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


def _face(o: Obj) -> str:
    regular, bold, italic, both = FONTS[o.font]
    face = both if o.bold and o.italic else bold if o.bold else italic if o.italic else regular
    try:
        o.text.encode("cp1252")
    except UnicodeEncodeError:
        return _unicode_font(o.bold) or face
    return face


def _load_images(paths: list[Path]) -> list[ImageReader]:
    readers = []
    for p in paths:
        with Image.open(p) as img:
            img.load()
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGBA")
            readers.append(ImageReader(img.copy()))
    return readers


def _draw(c: Canvas, o: Obj, vw: float, vh: float, images: list[ImageReader]) -> None:
    """Draw one object. Fractions -> points, flipping y to PDF's bottom-left origin."""

    def pt(fx: float, fy: float) -> tuple[float, float]:
        return fx * vw, (1 - fy) * vh

    x, top = pt(o.x, o.y)
    w, h = o.w * vw, o.h * vh
    y = top - h
    c.saveState()
    c.setStrokeColorRGB(*o.rgb)
    c.setFillColorRGB(*o.rgb)
    c.setStrokeAlpha(o.opacity)
    c.setFillAlpha(o.opacity)
    c.setLineWidth(o.width)
    c.setLineCap(1)
    c.setLineJoin(1)
    if o.kind == "text":
        face = _face(o)
        c.setFont(face, o.size)
        baseline = top - o.size * BASELINE[o.font]
        for n, line in enumerate(o.text.split("\n")):
            c.drawString(x, baseline - n * o.size * LINE_HEIGHT, line)
    elif o.kind == "image":
        c.drawImage(images[o.image], x, y, w, h, mask="auto")  # type: ignore[index]
    elif o.kind in ("rect", "ellipse", "whiteout"):
        if o.kind == "whiteout":
            c.setFillColorRGB(1, 1, 1)
            c.setFillAlpha(1)
            fill, stroke = True, False
        else:
            if o.fill_rgb:
                c.setFillColorRGB(*o.fill_rgb)
            fill, stroke = o.fill_rgb is not None, True
        # Keep the stroke inside the box, as the editor's CSS border does.
        inset = o.width / 2 if stroke else 0
        bx, by, bw, bh = x + inset, y + inset, max(0, w - 2 * inset), max(0, h - 2 * inset)
        if o.kind == "ellipse":
            c.ellipse(bx, by, bx + bw, by + bh, stroke=int(stroke), fill=int(fill))
        else:
            c.rect(bx, by, bw, bh, stroke=int(stroke), fill=int(fill))
    elif o.kind in ("line", "pen", "arrow"):
        pts = [pt(px, py) for px, py in o.points]
        path = c.beginPath()
        path.moveTo(*pts[0])
        for p in pts[1:]:
            path.lineTo(*p)
        c.drawPath(path, stroke=1, fill=0)
        if o.kind == "arrow":
            (x0, y0), (x1, y1) = pts[-2], pts[-1]
            angle = math.atan2(y1 - y0, x1 - x0)
            size = max(8.0, o.width * 4)
            head = c.beginPath()
            head.moveTo(x1, y1)
            for side in (-1, 1):
                a = angle + math.pi - side * math.radians(25)
                head.lineTo(x1 + size * math.cos(a), y1 + size * math.sin(a))
            head.close()
            c.drawPath(head, stroke=0, fill=1)
    c.restoreState()


def to_user(page: pikepdf.Page, vx: float, vy: float) -> tuple[float, float]:
    """Map a point in visual page points (origin bottom-left of what the reader
    sees) to the page's own user space, undoing /Rotate and the crop box."""
    x0, y0, x1, y1 = visible_box(page)
    rot = page_rotation(page)
    if rot == 90:
        return x1 - vy, y0 + vx
    if rot == 180:
        return x1 - vx, y1 - vy
    if rot == 270:
        return x0 + vy, y1 - vx
    return x0 + vx, y0 + vy


def _user_rect(page: pikepdf.Page, o: Obj) -> tuple[float, float, float, float]:
    vw, vh = visual_size(page)
    corners = [
        to_user(page, fx * vw, (1 - fy) * vh) for fx, fy in ((o.x, o.y), (o.x + o.w, o.y + o.h))
    ]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _add_annotation(pdf: pikepdf.Pdf, o: Obj) -> None:
    page = pdf.pages[o.page]
    r, g, b = o.rgb
    if o.kind == "highlight":
        x0, y0, x1, y1 = _user_rect(page, o)
        # An appearance stream so every viewer shows it the same way: a
        # multiply-blended fill, which tints the text without hiding it.
        appearance = pdf.make_stream(
            f"q /GS0 gs {r:.3f} {g:.3f} {b:.3f} rg {x0:.2f} {y0:.2f} "
            f"{x1 - x0:.2f} {y1 - y0:.2f} re f Q".encode(),
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Form,
            BBox=[x0, y0, x1, y1],
            Resources=pikepdf.Dictionary(
                ExtGState=pikepdf.Dictionary(
                    GS0=pikepdf.Dictionary(
                        Type=pikepdf.Name.ExtGState, BM=pikepdf.Name.Multiply, ca=o.opacity
                    )
                )
            ),
        )
        annot = pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name.Highlight,
            Rect=[x0, y0, x1, y1],
            QuadPoints=[x0, y1, x1, y1, x0, y0, x1, y0],
            C=[r, g, b],
            CA=o.opacity,
            F=4,  # print
            Contents=pikepdf.String(o.text),
            AP=pikepdf.Dictionary(N=appearance),
        )
    else:  # note
        vw, vh = visual_size(page)
        ux, uy = to_user(page, o.x * vw, (1 - o.y) * vh)
        annot = pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name.Text,
            Rect=[ux, uy - 24, ux + 24, uy],
            Name=pikepdf.Name.Comment,
            C=[r, g, b],
            F=4 | 8 | 16,  # print, no zoom, no rotate: the icon stays upright
            Contents=pikepdf.String(o.text),
            T=pikepdf.String("PDFYard"),
            Open=False,
        )
    annots = page.obj.get("/Annots")
    if annots is None:
        page.obj.Annots = pdf.make_indirect(pikepdf.Array())
        annots = page.obj.Annots
    annots.append(pdf.make_indirect(annot))


def edit(src: Path, label: str, out: Path, objects: str, images: list[Path]) -> None:
    """Flatten drawn objects into the pages and add annotations."""
    with open_pdf(src, label) as pdf:
        objs = parse_objects(objects, len(pdf.pages), len(images))
        if not objs:
            raise HTTPException(400, "Add something or change some text first")
        # First, while the pages are still as the editor saw them.
        apply_changes(pdf, [o.change for o in objs if o.change])
        readers = _load_images(images)
        drawn = [o for o in objs if o.kind not in ("highlight", "note", "retext")]
        indexes = sorted({o.page for o in drawn})
        if indexes:

            def draw(c: Canvas, vw: float, vh: float, k: int) -> None:
                for o in drawn:
                    if o.page == indexes[k]:
                        _draw(c, o, vw, vh, readers)

            stamp(pdf, indexes, draw)
        for o in objs:
            if o.kind in ("highlight", "note"):
                _add_annotation(pdf, o)
        pdf.save(out)
