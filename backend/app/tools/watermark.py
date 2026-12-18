import math
from pathlib import Path

from fastapi import HTTPException
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .common import finite, open_pdf, select_pages
from .stamp import POSITIONS, anchor, hex_color, stamp

FONTS = {
    "helvetica": "Helvetica-Bold",
    "times": "Times-Bold",
    "courier": "Courier-Bold",
}


def watermark(
    src: Path,
    label: str,
    out: Path,
    *,
    text: str = "",
    image: Path | None = None,
    font: str = "helvetica",
    font_size: float = 48,
    color: str = "#cc0000",
    opacity: float = 0.3,
    rotation: float = 45,
    position: str = "middle-center",
    tile: bool = False,
    scale: float = 0.5,
    layer: str = "over",
    pages: str = "",
) -> None:
    """Draw text or an image on the selected pages.

    position: one of the nine grid spots, used unless `tile` is set
    tile:     repeat the mark across the whole page
    scale:    image width as a fraction of the page width
    layer:    'over' draws on top of the content, 'under' behind it
    """
    rotation = finite("Rotation", rotation) % 360
    if not text.strip() and image is None:
        raise HTTPException(400, "Enter watermark text or choose an image")
    if position not in POSITIONS:
        raise HTTPException(400, f"Unknown position '{position}'")
    if layer not in ("over", "under"):
        raise HTTPException(400, "Layer must be 'over' or 'under'")
    if font not in FONTS:
        raise HTTPException(400, f"Unknown font '{font}'")
    if not 0 < opacity <= 1:
        raise HTTPException(400, "Opacity must be between 0 and 1")
    if not 4 <= font_size <= 400:
        raise HTTPException(400, "Font size must be between 4 and 400")
    if not 0.02 <= scale <= 1:
        raise HTTPException(400, "Image size must be between 2% and 100% of the page width")
    try:
        rgb = hex_color(color)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    reader = None
    if image is not None:
        with Image.open(image) as img:
            img.load()
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGBA")
            reader = ImageReader(img.copy())
        iw, ih = reader.getSize()

    face = FONTS[font]

    def mark_size(vw: float) -> tuple[float, float]:
        if reader is not None:
            w = vw * scale
            return w, w * ih / iw
        return stringWidth(text, face, font_size), font_size

    def draw_one(c: Canvas, cx: float, cy: float, w: float, h: float) -> None:
        c.saveState()
        c.translate(cx, cy)
        c.rotate(rotation)
        if reader is not None:
            c.drawImage(reader, -w / 2, -h / 2, w, h, mask="auto")
        else:
            c.drawCentredString(0, -font_size * 0.35, text)
        c.restoreState()

    def draw(c: Canvas, vw: float, vh: float, _k: int) -> None:
        c.setFillAlpha(opacity)
        c.setFillColorRGB(*rgb)
        c.setFont(face, font_size)
        w, h = mark_size(vw)
        if tile:
            step_x, step_y = w + max(40, font_size), h + max(80, 2 * font_size)
            reach = math.hypot(vw, vh)
            for row in range(-int(reach // step_y) - 1, int(reach // step_y) + 2):
                offset = (row % 2) * step_x / 2
                for col in range(-int(reach // step_x) - 1, int(reach // step_x) + 2):
                    draw_one(c, vw / 2 + col * step_x + offset, vh / 2 + row * step_y, w, h)
            return
        # Keep the whole (rotated) mark inside the page margin at edge positions.
        rad = math.radians(rotation)
        half_w = (abs(w * math.cos(rad)) + abs(h * math.sin(rad))) / 2
        half_h = (abs(w * math.sin(rad)) + abs(h * math.cos(rad))) / 2
        x, y, _ = anchor(position, vw, vh, 0)
        vert, _, horiz = position.partition("-")
        x += {"left": half_w + 24, "center": 0, "right": -half_w - 24}[horiz]
        y += {"bottom": half_h + 24, "middle": 0, "top": -half_h - 24}[vert]
        draw_one(c, x, y, w, h)

    with open_pdf(src, label) as pdf:
        stamp(pdf, select_pages(pages, len(pdf.pages)), draw, under=layer == "under")
        pdf.save(out)
