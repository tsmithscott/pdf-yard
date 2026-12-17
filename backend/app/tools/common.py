import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from ..pages import PageSpecError, parse_pages

# Generous ceiling for one external command (Ghostscript, pdftoppm) on one file.
COMMAND_TIMEOUT = 600


@contextmanager
def open_pdf(path: Path, label: str, password: str = "") -> Iterator[pikepdf.Pdf]:
    try:
        with pikepdf.open(path, password=password) as pdf:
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
    return int(page.obj.get("/Rotate", 0)) % 360


def visible_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    """The page's crop box (or media box) as normalised x0, y0, x1, y1."""
    box = [float(v) for v in page.cropbox]
    return min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])


def visual_size(page: pikepdf.Page) -> tuple[float, float]:
    """Width and height in points as the reader sees the page (rotation applied)."""
    x0, y0, x1, y1 = visible_box(page)
    w, h = x1 - x0, y1 - y0
    return (h, w) if page_rotation(page) in (90, 270) else (w, h)
