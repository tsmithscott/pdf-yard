from pathlib import Path

import img2pdf
from fastapi import HTTPException
from PIL import Image, ImageOps

PAGE_SIZES = {"a4": (595.28, 841.89), "letter": (612.0, 792.0)}
MARGINS = {"none": 0.0, "small": 20.0, "big": 50.0}
# Formats img2pdf embeds directly (JPEGs are copied byte for byte, no quality loss).
NATIVE = {"JPEG", "PNG", "TIFF", "JPEG2000"}


def _prepare(path: Path) -> Path:
    """Return a file img2pdf can embed: flatten transparency onto white and
    convert other formats (WebP, GIF, BMP...) to PNG."""
    with Image.open(path) as img:
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in img.info
        )
        if img.format in NATIVE and not has_alpha:
            return path
        img.seek(0)
        frame = ImageOps.exif_transpose(img)
        if has_alpha:
            frame = frame.convert("RGBA")
            flat = Image.new("RGB", frame.size, "white")
            flat.paste(frame, mask=frame.getchannel("A"))
            frame = flat
        elif frame.mode not in ("RGB", "L", "1"):
            frame = frame.convert("RGB")
        dest = path.with_suffix(".png")
        frame.save(dest, "PNG")
        return dest


def images_to_pdf(
    images: list[Path],
    out: Path,
    page_size: str = "fit",
    orientation: str = "auto",
    margin: str = "none",
) -> None:
    """One page per image, in order.

    page_size:   'fit' (page is the image size plus margin), 'a4' or 'letter'
    orientation: 'auto' (follow each image), 'portrait' or 'landscape'
    margin:      'none', 'small' or 'big'
    """
    if page_size not in ("fit", *PAGE_SIZES):
        raise HTTPException(400, f"Unknown page size '{page_size}'")
    if orientation not in ("auto", "portrait", "landscape"):
        raise HTTPException(400, f"Unknown orientation '{orientation}'")
    if margin not in MARGINS:
        raise HTTPException(400, f"Unknown margin '{margin}'")

    border = (MARGINS[margin], MARGINS[margin]) if MARGINS[margin] else None
    if page_size == "fit":
        layout = img2pdf.get_layout_fun(None, None, border)
    else:
        w, h = PAGE_SIZES[page_size]
        if orientation == "landscape":
            w, h = h, w
        layout = img2pdf.get_layout_fun(
            (w, h), None, border, fit=img2pdf.FitMode.into, auto_orient=orientation == "auto"
        )
    sources = [str(_prepare(p)) for p in images]
    try:
        data = img2pdf.convert(sources, layout_fun=layout, rotation=img2pdf.Rotation.ifvalid)
    except Exception as e:
        raise HTTPException(400, f"Could not convert the images: {e}") from e
    out.write_bytes(data)
