from pathlib import Path

from fastapi import HTTPException
from reportlab.pdfgen.canvas import Canvas

from .common import open_pdf, select_pages
from .stamp import POSITIONS, anchor, hex_color, stamp

FONT = "Helvetica"


def page_numbers(
    src: Path,
    label: str,
    out: Path,
    position: str = "bottom-center",
    margin: float = 28,
    first_number: int = 1,
    pages: str = "",
    text: str = "{n}",
    font_size: float = 11,
    color: str = "#000000",
) -> None:
    """Stamp numbers on the selected pages. `text` may use {n} (this page's
    number) and {total} (the last number used)."""
    if position not in POSITIONS:
        raise HTTPException(400, f"Unknown position '{position}'")
    if not 4 <= font_size <= 96:
        raise HTTPException(400, "Font size must be between 4 and 96")
    if not 0 <= margin <= 300:
        raise HTTPException(400, "Margin must be between 0 and 300 points")
    if "{n}" not in text:
        raise HTTPException(400, "The text must contain {n} where the number goes")
    try:
        rgb = hex_color(color)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    with open_pdf(src, label) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        total = first_number + len(indexes) - 1

        def draw(c: Canvas, vw: float, vh: float, k: int) -> None:
            label_text = text.replace("{total}", str(total)).replace("{n}", str(first_number + k))
            x, y, align = anchor(position, vw, vh, margin)
            # anchor() gives the edge of the margin; shift so the text box sits inside it.
            if position.startswith("top"):
                y -= font_size * 0.75
            elif position.startswith("middle"):
                y -= font_size * 0.35
            c.setFont(FONT, font_size)
            c.setFillColorRGB(*rgb)
            {
                "left": c.drawString,
                "center": c.drawCentredString,
                "right": c.drawRightString,
            }[align](x, y, label_text)

        stamp(pdf, indexes, draw)
        pdf.save(out)
