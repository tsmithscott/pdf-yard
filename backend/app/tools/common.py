import math
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from ..pages import PageSpecError, parse_pages

# Generous ceiling for one external command (Ghostscript, pdftoppm) on one file.
COMMAND_TIMEOUT = 600


# Pages are rendered at no more than this many pixels (about A4 at 600 dpi plus
# headroom); very large pages get a lower resolution instead of exhausting memory.
MAX_RENDER_PIXELS = 50_000_000


@contextmanager
def open_pdf(path: Path, label: str, password: str = "") -> Iterator[pikepdf.Pdf]:
    """Open a PDF for a tool, turning the usual problems (password, damage,
    no pages, pages with no size) into clear 400 errors."""
    try:
        with pikepdf.open(path, password=password) as pdf:
            push_inherited(pdf)
            check_pages(pdf, label)
            yield pdf
    except pikepdf.PasswordError as e:
        if password:
            raise HTTPException(400, f"The password for {label} is not correct") from e
        raise HTTPException(
            400, f"{label} is password protected. Unlock it first with Unlock PDF."
        ) from e
    except pikepdf.PdfError as e:
        raise HTTPException(
            400, f"{label} could not be read as a PDF. Try Repair PDF first."
        ) from e
    except PageSpecError as e:
        raise HTTPException(400, str(e)) from e
    except RecursionError as e:  # absurdly deep object nesting
        raise HTTPException(400, f"{label} is too deeply nested to read") from e


INHERITABLE = ("/Resources", "/MediaBox", "/CropBox", "/Rotate")


def push_inherited(pdf: pikepdf.Pdf) -> None:
    """Copy attributes a page inherits from the page tree onto the page itself.
    Otherwise a page copied into another PDF (merge, split, organize) loses
    its size, rotation or fonts when they were set on a parent node."""
    for page in pdf.pages:
        obj = page.obj
        missing = [key for key in INHERITABLE if key not in obj]
        node, depth = obj.get("/Parent"), 0
        while missing and isinstance(node, pikepdf.Dictionary) and depth < 64:
            for key in list(missing):
                if key in node:
                    obj[key] = node[key]
                    missing.remove(key)
            node, depth = node.get("/Parent"), depth + 1


def check_pages(pdf: pikepdf.Pdf, label: str) -> None:
    if len(pdf.pages) == 0:
        raise HTTPException(400, f"{label} has no pages")
    for n, page in enumerate(pdf.pages, 1):
        try:
            x0, y0, x1, y1 = visible_box(page)
        except (pikepdf.PdfError, TypeError, ValueError, KeyError, AttributeError) as e:
            raise HTTPException(
                400, f"Page {n} of {label} has a broken size. Try Repair PDF first."
            ) from e
        if x1 - x0 < 1 or y1 - y0 < 1:
            raise HTTPException(400, f"Page {n} of {label} has no size. Try Repair PDF first.")


def finite(name: str, value: float) -> float:
    """Reject NaN and infinity, which form fields accept as numbers."""
    if not math.isfinite(value):
        raise HTTPException(400, f"{name} must be a number")
    return value


def select_pages(spec: str, count: int) -> list[int]:
    """0-based indexes for a page selection; empty means every page."""
    return parse_pages(spec, count) if spec.strip() else list(range(count))


def run(
    args: list[str | Path],
    label: str,
    what: str,
    timeout: int = COMMAND_TIMEOUT,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    """Run an external tool, turning failures into a readable 400/500.
    With check=False a non-zero exit is returned for the caller to explain."""
    try:
        result = subprocess.run(
            [str(a) for a in args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except FileNotFoundError as e:
        raise HTTPException(500, f"{args[0]} is not installed on this server") from e
    except subprocess.TimeoutExpired as e:
        raise HTTPException(504, f"{what} took too long on {label}") from e
    if check and result.returncode != 0:
        raise HTTPException(400, f"{what} failed on {label}")
    return result


def ghostscript(*args: str | Path) -> list[str | Path]:
    return ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", *args]


def page_rotation(page: pikepdf.Page) -> int:
    """The page's /Rotate as 0, 90, 180 or 270. Like PDF.js, values that are
    not a multiple of 90 (or not a number at all) count as 0."""
    try:
        rotate = int(page.obj.get("/Rotate", 0))
    except (TypeError, ValueError):
        return 0
    return rotate % 360 if rotate % 90 == 0 else 0


def _box(value) -> tuple[float, float, float, float]:
    box = [float(v) for v in value]
    if len(box) != 4 or not all(math.isfinite(v) for v in box):
        raise ValueError("not a rectangle")
    return min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])


def visible_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    """The area a viewer shows, as normalised x0, y0, x1, y1: the crop box
    clipped to the media box (as the PDF spec and PDF.js do)."""
    media = _box(page.mediabox)
    crop = _box(page.cropbox)
    clipped = (
        max(media[0], crop[0]),
        max(media[1], crop[1]),
        min(media[2], crop[2]),
        min(media[3], crop[3]),
    )
    if clipped[2] - clipped[0] < 1 or clipped[3] - clipped[1] < 1:
        return media  # a crop box outside the page is ignored
    return clipped


def visual_size(page: pikepdf.Page) -> tuple[float, float]:
    """Width and height in points as the reader sees the page (rotation applied)."""
    x0, y0, x1, y1 = visible_box(page)
    w, h = x1 - x0, y1 - y0
    return (h, w) if page_rotation(page) in (90, 270) else (w, h)


def render_dpi(page: pikepdf.Page, dpi: float) -> int:
    """`dpi`, lowered if needed so the rendered page stays under MAX_RENDER_PIXELS."""
    x0, y0, x1, y1 = visible_box(page)
    try:
        unit = float(page.obj.get("/UserUnit", 1)) or 1
    except (TypeError, ValueError):
        unit = 1
    area = (x1 - x0) * (y1 - y0) * unit * unit / (72 * 72)  # square inches
    return max(1, min(int(dpi), int(math.sqrt(MAX_RENDER_PIXELS / area))))
