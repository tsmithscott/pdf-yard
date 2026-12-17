"""Draw on top of (or under) existing pages. Drawing happens in the page's
*visual* orientation: the layer is the size the reader sees, and pikepdf's
add_overlay counter-rotates it on pages with a /Rotate entry, so a number
placed "bottom centre" stays at the bottom of what the reader sees."""

import io
from collections.abc import Callable

import pikepdf
from reportlab.pdfgen.canvas import Canvas

from .common import page_rotation, visible_box

# draw(canvas, visual_width, visual_height, position_in_selection)
Draw = Callable[[Canvas, float, float, int], None]


def stamp(pdf: pikepdf.Pdf, indexes: list[int], draw: Draw, under: bool = False) -> None:
    buf = io.BytesIO()
    c = Canvas(buf)
    boxes = []
    for k, i in enumerate(indexes):
        page = pdf.pages[i]
        x0, y0, x1, y1 = visible_box(page)
        w, h = x1 - x0, y1 - y0
        rot = page_rotation(page)
        vw, vh = (h, w) if rot in (90, 270) else (w, h)
        c.setPageSize((vw, vh))
        c.saveState()
        draw(c, vw, vh, k)
        c.restoreState()
        c.showPage()
        boxes.append(pikepdf.Rectangle(x0, y0, x1, y1))
    c.save()
    with pikepdf.open(io.BytesIO(buf.getvalue())) as layer:
        for i, layer_page, box in zip(indexes, layer.pages, boxes, strict=True):
            target = pdf.pages[i]
            if under:
                target.add_underlay(layer_page, box)
            else:
                target.add_overlay(layer_page, box)


def anchor(position: str, vw: float, vh: float, margin: float) -> tuple[float, float, str]:
    """Point and text alignment for a position like 'bottom-center'."""
    vert, _, horiz = position.partition("-")
    y = {"top": vh - margin, "middle": vh / 2, "bottom": margin}[vert]
    x = {"left": margin, "center": vw / 2, "right": vw - margin}[horiz]
    return x, y, horiz


POSITIONS = {f"{v}-{h}" for v in ("top", "middle", "bottom") for h in ("left", "center", "right")}


def hex_color(value: str) -> tuple[float, float, float]:
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    if len(v) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in v):
        raise ValueError(f"'{value}' is not a colour like #cc0000")
    return tuple(int(v[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
