"""Redaction that really removes content.

Hiding text under a black box isn't enough: the text is still in the file
and can be copied out. Here every page that has a redaction is rendered to
an image, the boxes are painted onto the pixels, and the page is replaced by
that image. Nothing from the original page survives: text, vector art,
images, annotations and links on it are all gone. OCR can then put back a
searchable text layer for what is still visible."""

import io
import json
import math
import re
import shutil
from pathlib import Path

import img2pdf
import pdfplumber
import pikepdf
from fastapi import HTTPException
from PIL import Image, ImageDraw

from .common import open_pdf, page_rotation, run, visible_box, visual_size
from .ocr import ocr as ocr_pdf
from .stamp import hex_color

MAX_BOXES = 5000
MAX_TERMS = 50
# Rendered redacted pages stay under this many pixels (the same cap the other
# rendering tools use); huge pages get a lower resolution instead of
# exhausting memory or tripping Pillow's decompression-bomb guard.
MAX_RENDER_PIXELS = 50_000_000


Box = tuple[float, float, float, float, tuple[int, int, int]]


def parse_boxes(raw: str, page_count: int, default_color: str) -> dict[int, list[Box]]:
    """{0-based page: [(x, y, w, h, rgb)]}, x..h as fractions of the visual
    page from its top-left corner. A box may set its own "color"."""
    try:
        data = json.loads(raw or "[]")
    except (json.JSONDecodeError, RecursionError) as e:
        raise HTTPException(400, "Boxes must be a JSON list") from e
    if not isinstance(data, list) or len(data) > MAX_BOXES:
        raise HTTPException(400, f"Boxes must be a JSON list of at most {MAX_BOXES}")
    boxes: dict[int, list[Box]] = {}
    for d in data:
        try:
            page = d["page"]
            x, y, w, h = (float(d[k]) for k in ("x", "y", "w", "h"))
        except (TypeError, KeyError, ValueError) as e:
            raise HTTPException(400, "Each box needs page, x, y, w and h") from e
        if not isinstance(page, int) or not 1 <= page <= page_count:
            raise HTTPException(400, f"Page {page} does not exist (the PDF has {page_count})")
        if w <= 0 or h <= 0:
            continue
        try:
            rgb = tuple(round(c * 255) for c in hex_color(str(d.get("color") or default_color)))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        boxes.setdefault(page - 1, []).append((x, y, w, h, rgb))  # type: ignore[arg-type]
    return boxes


def find(
    src: Path, label: str, terms: list[str], case_sensitive: bool = False, whole_words: bool = False
) -> list[dict]:
    """Where the search terms appear, as boxes the editor can show."""
    terms = [t.strip() for t in terms if t.strip()][:MAX_TERMS]
    if not terms:
        raise HTTPException(400, "Enter some text to search for")
    with open_pdf(src, label) as pdf:  # readable and not encrypted
        frames = [_frame(page) for page in pdf.pages]
        upright = _upright_copy(pdf)
    found: list[dict] = []
    flags = 0 if case_sensitive else re.IGNORECASE
    patterns = [
        re.compile((r"\b" + re.escape(t) + r"\b") if whole_words else re.escape(t), flags)
        for t in terms
    ]
    with pdfplumber.open(upright) as doc:
        for n, page in enumerate(doc.pages):
            for pattern in patterns:
                for m in page.search(pattern, return_chars=False):
                    pad = 1.0
                    box = _to_visual(
                        frames[n],
                        (m["x0"] - pad, page.height - m["bottom"] - pad),
                        (m["x1"] + pad, page.height - m["top"] + pad),
                    )
                    if box:
                        x, y, w, h = box
                        found.append(
                            {"page": n + 1, "x": x, "y": y, "w": w, "h": h, "text": m["text"]}
                        )
    return found


Frame = tuple[tuple[float, float, float, float], int, tuple[float, float]]


def _frame(page: pikepdf.Page) -> Frame:
    """What the reader sees of a page: its crop box, its rotation and the
    media box origin (which _upright_copy moves to 0, 0)."""
    mb = [float(v) for v in page.mediabox]
    return visible_box(page), page_rotation(page), (min(mb[0], mb[2]), min(mb[1], mb[3]))


def _upright_copy(pdf: pikepdf.Pdf) -> io.BytesIO:
    """A copy for pdfplumber with every page unrotated and its media box
    starting at 0, 0. pdfplumber ignores the crop box, reads text on rotated
    pages backwards, and mixes up coordinates when the media box doesn't start
    at the origin; with this copy its numbers are plain PDF coordinates."""
    copy = pikepdf.new()
    for page in pdf.pages:
        copy.pages.append(page)
    for page in copy.pages:
        mb = [float(v) for v in page.mediabox]
        x0, y0 = min(mb[0], mb[2]), min(mb[1], mb[3])
        w, h = abs(mb[2] - mb[0]), abs(mb[3] - mb[1])
        for key in ("/Rotate", "/CropBox", "/Annots"):
            if key in page.obj:
                del page.obj[key]
        page.mediabox = [0, 0, w, h]
        if x0 or y0:
            page.contents_add(
                pikepdf.Stream(copy, f"q 1 0 0 1 {-x0} {-y0} cm\n".encode()), prepend=True
            )
            page.contents_add(pikepdf.Stream(copy, b"\nQ"))
    buf = io.BytesIO()
    copy.save(buf)
    buf.seek(0)
    return buf


def _to_visual(
    frame: Frame, lo: tuple[float, float], hi: tuple[float, float]
) -> tuple[float, float, float, float] | None:
    """A rectangle in (shifted) PDF coordinates as x, y, w, h fractions of the
    page the reader sees, from its top-left; None if it is off the page."""
    (cx0, cy0, cx1, cy1), rotation, (ox, oy) = frame
    cw, ch = cx1 - cx0, cy1 - cy0
    corners = []
    for px, py in ((lo[0], lo[1]), (hi[0], hi[1])):
        fx = (px + ox - cx0) / cw
        fy = (cy1 - (py + oy)) / ch
        if rotation == 90:
            fx, fy = 1 - fy, fx
        elif rotation == 180:
            fx, fy = 1 - fx, 1 - fy
        elif rotation == 270:
            fx, fy = fy, 1 - fx
        corners.append((fx, fy))
    x0 = max(0.0, min(c[0] for c in corners))
    y0 = max(0.0, min(c[1] for c in corners))
    x1 = min(1.0, max(c[0] for c in corners))
    y1 = min(1.0, max(c[1] for c in corners))
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1 - x0, y1 - y0


def redact(
    src: Path,
    label: str,
    out: Path,
    workdir: Path,
    boxes: str,
    color: str = "#000000",
    dpi: int = 200,
    ocr: bool = False,
    languages: list[str] | None = None,
    scrub: bool = True,
) -> None:
    if dpi not in (150, 200, 300):
        raise HTTPException(400, "Resolution must be 150, 200 or 300 dpi")
    with open_pdf(src, label) as pdf:
        by_page = parse_boxes(boxes, len(pdf.pages), color)
        if not by_page:
            raise HTTPException(400, "Mark at least one area to redact")
        # Annotations (form fields, comments, links) on the pages being
        # rebuilt; anything else in the file that still points at them is
        # cleaned up afterwards.
        old_annots = {
            a.objgen
            for i in by_page
            for a in pdf.pages[i].obj.get("/Annots", [])
            if isinstance(a, pikepdf.Dictionary) and a.is_indirect
        }
        for i, page_boxes in sorted(by_page.items()):
            prefix = workdir / f"redact-{i + 1}"
            run(
                ["pdftoppm", "-f", i + 1, "-l", i + 1, "-singlefile", "-png"]
                + ["-r", _capped_dpi(pdf.pages[i], dpi)]
                + ["-cropbox", src, prefix],
                label,
                "Rendering pages",
            )
            png = prefix.with_suffix(".png")
            with Image.open(png) as img:
                img = img.convert("RGB")
                draw = ImageDraw.Draw(img)
                iw, ih = img.size
                for x, y, w, h, fill in page_boxes:
                    draw.rectangle(
                        [x * iw - 1, y * ih - 1, (x + w) * iw + 1, (y + h) * ih + 1], fill=fill
                    )
                img.save(png)
            # The new page keeps the size the reader saw.
            page_pdf = prefix.with_suffix(".pdf")
            layout = img2pdf.get_layout_fun(visual_size(pdf.pages[i]), fit=img2pdf.FitMode.exact)
            page_pdf.write_bytes(img2pdf.convert(str(png), layout_fun=layout))
            png.unlink()
            with pikepdf.open(page_pdf) as single:
                _replace_in_place(pdf, pdf.pages[i], single.pages[0])
        _forget_redacted_pages(pdf, old_annots)
        if scrub:
            _scrub(pdf)
        target = workdir / "redacted.pdf" if ocr else out
        # Rewrite every object so nothing from the old pages is left in the
        # file (qpdf only writes objects that are still referenced).
        pdf.remove_unreferenced_resources()
        pdf.save(target, fix_metadata_version=False)
    if ocr:
        pages = ",".join(str(i + 1) for i in sorted(by_page))
        ocr_pdf(target, label, out, languages or ["eng"], "skip", False, False, pages)
        if not out.exists():
            shutil.copy(target, out)


def _capped_dpi(page: pikepdf.Page, dpi: int) -> int:
    """`dpi`, lowered if needed so the rendered page stays under MAX_RENDER_PIXELS."""
    x0, y0, x1, y1 = visible_box(page)
    try:
        unit = float(page.obj.get("/UserUnit", 1)) or 1
    except (TypeError, ValueError):
        unit = 1
    area = max((x1 - x0) * (y1 - y0), 1) * unit * unit / (72 * 72)  # square inches
    return max(1, min(dpi, int(math.sqrt(MAX_RENDER_PIXELS / area))))


def _replace_in_place(pdf: pikepdf.Pdf, page: pikepdf.Page, new: pikepdf.Page) -> None:
    """Turn the old page object into the new one.

    Swapping in a new page object would leave the old one in the file
    whenever something else points at it (a bookmark, a link, a named
    destination, the structure tree), and with it the original content
    stream. Rewriting the object keeps those pointers working while nothing
    of the old page remains."""
    obj = page.obj
    fresh = pdf.copy_foreign(new.obj)
    for key in list(obj.keys()):
        if key != "/Parent":
            del obj[key]
    for key in fresh.keys():
        if key not in ("/Parent", "/Type"):
            obj[key] = fresh[key]
    obj.Type = pikepdf.Name.Page


def _forget_redacted_pages(pdf: pikepdf.Pdf, old_annots: set[tuple[int, int]]) -> None:
    """Remove what still describes the rebuilt pages from elsewhere in the file."""
    root = pdf.Root
    # Form fields whose widgets were on a rebuilt page keep their values in
    # the form's field tree.
    form = root.get("/AcroForm")
    if isinstance(form, pikepdf.Dictionary) and isinstance(form.get("/Fields"), pikepdf.Array):
        kept = _prune_fields(form.Fields, old_annots)
        if kept:
            form.Fields = pikepdf.Array(kept)
        else:
            del root["/AcroForm"]
    # The tagged-PDF structure tree can hold the page's text again (alt text,
    # ActualText, titles) and maps into the old content. Drop it whole: the
    # rebuilt pages have no tags any more and a half-pruned tree is worse
    # than none for screen readers.
    if "/StructTreeRoot" in root:
        del root["/StructTreeRoot"]
        if "/MarkInfo" in root:
            del root["/MarkInfo"]
        for page in pdf.pages:
            if "/StructParents" in page.obj:
                del page.obj["/StructParents"]
            for annot in page.obj.get("/Annots", []):
                if isinstance(annot, pikepdf.Dictionary) and "/StructParent" in annot:
                    del annot["/StructParent"]
    # An old annotation can still be reachable another way, such as a reply
    # (/IRT) or popup on another page. Empty it so its text goes with it.
    for objgen in old_annots:
        annot = pdf.get_object(objgen)
        if isinstance(annot, pikepdf.Dictionary):
            for key in list(annot.keys()):
                del annot[key]
            annot.Type = pikepdf.Name.Annot
            annot.Subtype = pikepdf.Name.Link
            annot.Rect = pikepdf.Array([0, 0, 0, 0])
            annot.F = 2  # hidden


def _prune_fields(fields: pikepdf.Array, old_annots: set[tuple[int, int]]) -> list:
    """The fields that still have a widget on a page that was not rebuilt."""
    kept = []
    for field in fields:
        if not isinstance(field, pikepdf.Dictionary):
            continue
        if field.is_indirect and field.objgen in old_annots:
            continue  # a field merged with its only widget
        kids = field.get("/Kids")
        if isinstance(kids, pikepdf.Array):
            remaining = _prune_fields(kids, old_annots)
            if not remaining:
                continue
            field.Kids = pikepdf.Array(remaining)
        kept.append(field)
    return kept


def _scrub(pdf: pikepdf.Pdf) -> None:
    """Drop hidden places text can hide: document info, XMP metadata,
    attachments and scripts."""
    if "/Info" in pdf.trailer:
        del pdf.trailer.Info
    root = pdf.Root
    for key in ("/Metadata", "/OpenAction", "/AA", "/PieceInfo"):
        if key in root:
            del root[key]
    names = root.get("/Names")
    if isinstance(names, pikepdf.Dictionary):
        for key in ("/EmbeddedFiles", "/JavaScript"):
            if key in names:
                del names[key]
