from pathlib import Path

import img2pdf
from fastapi import HTTPException
from PIL import Image, ImageOps

PAGE_SIZES = {"a4": (595.28, 841.89), "letter": (612.0, 792.0)}
MARGINS = {"none": 0.0, "small": 20.0, "big": 50.0}
# Formats img2pdf embeds directly (JPEGs are copied byte for byte, no quality loss).
NATIVE = {"JPEG", "PNG", "TIFF", "JPEG2000"}
# Pixel modes that can go into a PDF as they are; others (16-bit, float) are converted.
NATIVE_MODES = {"1", "L", "RGB", "CMYK", "P", "I;16", "I;16B"}
# PDF page sides must be between 3 and 14400 points.
MIN_SIDE, MAX_SIDE = 3.0, 14400.0


def _prepare(path: Path) -> Path:
    """Return a file img2pdf can embed: flatten transparency onto white and
    convert other formats (WebP, GIF, BMP...) to PNG."""
    with Image.open(path) as img:
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in img.info
        )
        if img.format in NATIVE and img.mode in NATIVE_MODES and not has_alpha:
            return path
        img.seek(0)
        frame = ImageOps.exif_transpose(img)
        if has_alpha:
            frame = frame.convert("RGBA")
            flat = Image.new("RGB", frame.size, "white")
            flat.paste(frame, mask=frame.getchannel("A"))
            frame = flat
        elif frame.mode in ("I", "F", "I;16", "I;16B", "I;16L"):
            # High bit depth greyscale: scale to 8 bits rather than clipping.
            lo, hi = frame.getextrema()
            scale = 255 / (hi - lo) if hi > lo else 1
            frame = frame.convert("F").point(lambda v: (v - lo) * scale).convert("L")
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
        layout = _fit_layout(img2pdf.get_layout_fun(None, None, border), MARGINS[margin])
    else:
        w, h = PAGE_SIZES[page_size]
        if orientation == "landscape":
            w, h = h, w
        layout = img2pdf.get_layout_fun(
            (w, h), None, border, fit=img2pdf.FitMode.into, auto_orient=orientation == "auto"
        )
    try:
        sources = [str(_prepare(p)) for p in images]
        data = img2pdf.convert(sources, layout_fun=layout, rotation=img2pdf.Rotation.ifvalid)
    except Image.DecompressionBombError as e:
        raise HTTPException(400, "An image has too many pixels") from e
    except Exception as e:
        raise HTTPException(400, f"Could not convert the images: {e}") from e
    out.write_bytes(data)


def _fit_layout(layout, margin: float):
    """Page-sized-to-image layout, scaled so tiny or huge images still make a
    page PDF readers accept (3 to 14400 points a side)."""

    def fit(width_px, height_px, dpi):
        page_w, page_h, img_w, img_h = layout(width_px, height_px, dpi)
        scale = 1.0
        if max(page_w, page_h) > MAX_SIDE:
            scale = (MAX_SIDE - 2 * margin) / max(img_w, img_h)
        elif min(page_w, page_h) < MIN_SIDE + 2 * margin:
            scale = min(
                MIN_SIDE * 10 / min(img_w, img_h), (MAX_SIDE - 2 * margin) / max(img_w, img_h)
            )
        if scale == 1.0:
            return page_w, page_h, img_w, img_h
        img_w, img_h = img_w * scale, img_h * scale
        # A very thin image is centred on a page at least MIN_SIDE across.
        page_w = max(img_w + 2 * margin, MIN_SIDE)
        page_h = max(img_h + 2 * margin, MIN_SIDE)
        return page_w, page_h, img_w, img_h

    return fit
