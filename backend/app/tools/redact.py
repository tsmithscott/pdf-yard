"""Redaction that really removes content.

Hiding text under a black box isn't enough: the text is still in the file
and can be copied out. Here every page that has a redaction is rendered to
an image, the boxes are painted onto the pixels, and the page is replaced by
that image. Nothing from the original page survives: text, vector art,
images, annotations and links on it are all gone. OCR can then put back a
searchable text layer for what is still visible."""

import json
import re
import shutil
from pathlib import Path

import img2pdf
import pdfplumber
import pikepdf
from fastapi import HTTPException
from PIL import Image, ImageDraw

from .common import open_pdf, run, visual_size
from .ocr import ocr as ocr_pdf
from .stamp import hex_color

MAX_BOXES = 5000
MAX_TERMS = 50


Box = tuple[float, float, float, float, tuple[int, int, int]]


def parse_boxes(raw: str, page_count: int, default_color: str) -> dict[int, list[Box]]:
    """{0-based page: [(x, y, w, h, rgb)]}, x..h as fractions of the visual
    page from its top-left corner. A box may set its own "color"."""
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError as e:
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
    with open_pdf(src, label):  # readable and not encrypted
        pass
    found: list[dict] = []
    flags = 0 if case_sensitive else re.IGNORECASE
    patterns = [
        re.compile((r"\b" + re.escape(t) + r"\b") if whole_words else re.escape(t), flags)
        for t in terms
    ]
    with pdfplumber.open(src) as doc:
        for n, page in enumerate(doc.pages):
            # pdfplumber measures from the top-left of the page as the reader
            # sees it, which is what the editor uses too.
            width, height = float(page.width), float(page.height)
            for pattern in patterns:
                for m in page.search(pattern, return_chars=False):
                    pad = 1.0
                    found.append(
                        {
                            "page": n + 1,
                            "x": max(0.0, (m["x0"] - pad) / width),
                            "y": max(0.0, (m["top"] - pad) / height),
                            "w": (m["x1"] - m["x0"] + 2 * pad) / width,
                            "h": (m["bottom"] - m["top"] + 2 * pad) / height,
                            "text": m["text"],
                        }
                    )
    return found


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
        for i, page_boxes in sorted(by_page.items()):
            prefix = workdir / f"redact-{i + 1}"
            run(
                ["pdftoppm", "-f", i + 1, "-l", i + 1, "-singlefile", "-r", dpi, "-png"]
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
                pdf.pages[i] = single.pages[0]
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
