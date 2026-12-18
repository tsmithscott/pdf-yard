import json
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import open_pdf, page_rotation, visible_box


def parse_layout(raw: str) -> list[dict]:
    """`raw` is a JSON list like [{"page": 3, "rotate": 90}, {"page": null}].
    "page" is 1-based; null inserts a blank page. "rotate" is clockwise degrees."""
    try:
        items = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as e:
        raise HTTPException(400, "Page layout is not valid JSON") from e
    if not isinstance(items, list) or not items:
        raise HTTPException(400, "The result needs at least one page")
    layout = []
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, "Each page entry must be an object")
        page, rotate = item.get("page"), item.get("rotate", 0)
        if page is not None and (not isinstance(page, int) or isinstance(page, bool)):
            raise HTTPException(400, "Page numbers must be whole numbers")
        if not isinstance(rotate, int) or rotate % 90:
            raise HTTPException(400, "Rotation must be a multiple of 90 degrees")
        layout.append({"page": page, "rotate": rotate % 360})
    return layout


def organize(src_path: Path, label: str, out: Path, layout: list[dict]) -> None:
    """Build a new PDF from `layout`: pages may be reordered, dropped,
    repeated, rotated, or blank pages inserted."""
    with open_pdf(src_path, label) as src, pikepdf.new() as dst:
        count = len(src.pages)
        size = (612.0, 792.0)
        for item in layout:
            n = item["page"]
            if n is None:
                dst.add_blank_page(page_size=size)
            else:
                if not 1 <= n <= count:
                    raise HTTPException(400, f"Page {n} does not exist ({label} has {count})")
                page = src.pages[n - 1]
                x0, y0, x1, y1 = visible_box(page)
                size = (x1 - x0, y1 - y0)
                if page_rotation(page) in (90, 270):
                    size = size[::-1]
                dst.pages.append(page)  # repeats become separate page objects
            if item["rotate"]:
                added = dst.pages[-1]
                added.obj.Rotate = (page_rotation(added) + item["rotate"]) % 360
        dst.save(out)
