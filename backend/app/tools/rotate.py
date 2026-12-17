from pathlib import Path

from fastapi import HTTPException

from ..pages import parse_pages
from .common import open_pdf

VALID_ANGLES = {90, 180, 270}


def rotate(src_path: Path, label: str, out: Path, angle: int, pages: str = "") -> None:
    """Rotate pages clockwise by `angle` degrees. Empty `pages` means all pages."""
    angle %= 360
    if angle not in VALID_ANGLES:
        raise HTTPException(400, "Angle must be 90, 180 or 270 degrees")
    with open_pdf(src_path, label) as pdf:
        selected = parse_pages(pages, len(pdf.pages)) if pages.strip() else range(len(pdf.pages))
        for i in selected:
            pdf.pages[i].rotate(angle, relative=True)
        pdf.save(out)
