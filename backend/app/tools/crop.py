import re
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import finite, ghostscript, open_pdf, page_rotation, run, select_pages, visible_box

MM = 72 / 25.4
BBOX = re.compile(r"%%HiResBoundingBox:\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)")


def _unrotated(rotation: int, top: float, right: float, bottom: float, left: float):
    """Map margins as the reader sees them to the page's own (unrotated) sides.
    Returns (left, bottom, right, top) for the unrotated page."""
    if rotation == 90:  # visual top is the page's left edge
        return top, left, bottom, right
    if rotation == 180:
        return right, top, left, bottom
    if rotation == 270:  # visual top is the page's right edge
        return bottom, right, top, left
    return left, bottom, right, top


def _unrotate_box(rotation: int, w: float, h: float, box: tuple[float, float, float, float]):
    """Ghostscript measures pages as displayed. Map a box from that view back
    to the unrotated w x h page (both relative to the crop box origin)."""
    vx0, vy0, vx1, vy1 = box
    if rotation == 90:
        return w - vy1, vx0, w - vy0, vx1
    if rotation == 180:
        return w - vx1, h - vy1, w - vx0, h - vy0
    if rotation == 270:
        return vy0, h - vx1, vy1, h - vx0
    return box


def _content_boxes(src: Path, label: str) -> list[tuple[float, float, float, float] | None]:
    """Bounding box of the marks on each page as displayed, relative to the
    crop box origin. None for a blank page."""
    result = run(ghostscript("-sDEVICE=bbox", "-dUseCropBox", src), label, "Finding margins")
    boxes = []
    for m in BBOX.finditer(result.stderr):
        x0, y0, x1, y1 = (float(v) for v in m.groups())
        boxes.append(None if x1 - x0 < 1 or y1 - y0 < 1 else (x0, y0, x1, y1))
    return boxes


def _set_box(page: pikepdf.Page, box: tuple[float, float, float, float]) -> None:
    rect = pikepdf.Array([round(v, 3) for v in box])
    page.obj.MediaBox = rect
    page.obj.CropBox = rect
    for name in ("/TrimBox", "/BleedBox", "/ArtBox"):
        if name in page.obj:
            del page.obj[name]


def crop(
    src: Path,
    label: str,
    out: Path,
    mode: str = "margins",
    top: float = 0,
    right: float = 0,
    bottom: float = 0,
    left: float = 0,
    padding: float = 5,
    pages: str = "",
) -> None:
    """Crop pages.

    mode 'margins': trim the given margins (millimetres, as the page is seen).
    mode 'auto':    trim white space around the content, leaving `padding` mm.
    """
    if mode not in ("margins", "auto"):
        raise HTTPException(400, f"Unknown crop mode '{mode}'")
    top, right, bottom, left, padding = (
        finite("Margins", v) for v in (top, right, bottom, left, padding)
    )
    if min(top, right, bottom, left, padding) < 0:
        raise HTTPException(400, "Margins cannot be negative")

    with open_pdf(src, label) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        boxes = _content_boxes(src, label) if mode == "auto" else []
        if mode == "auto" and len(boxes) != len(pdf.pages):
            raise HTTPException(400, f"Could not measure the pages of {label}")
        changed = 0
        for i in indexes:
            page = pdf.pages[i]
            x0, y0, x1, y1 = visible_box(page)
            if mode == "auto":
                content = boxes[i]
                if content is None:
                    continue
                pad = padding * MM
                cx0, cy0, cx1, cy1 = _unrotate_box(page_rotation(page), x1 - x0, y1 - y0, content)
                new = (
                    max(x0, x0 + cx0 - pad),
                    max(y0, y0 + cy0 - pad),
                    min(x1, x0 + cx1 + pad),
                    min(y1, y0 + cy1 + pad),
                )
            else:
                ml, mb, mr, mt = (
                    v * MM for v in _unrotated(page_rotation(page), top, right, bottom, left)
                )
                new = (x0 + ml, y0 + mb, x1 - mr, y1 - mt)
                if new[2] - new[0] < 10 or new[3] - new[1] < 10:
                    raise HTTPException(400, f"The margins are larger than page {i + 1}")
            _set_box(page, new)
            changed += 1
        if mode == "auto" and not changed:
            raise HTTPException(400, "The selected pages are blank, so there is nothing to crop")
        pdf.save(out)
