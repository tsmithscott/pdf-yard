from pathlib import Path

import pikepdf
from fastapi import HTTPException
from pikepdf import PdfImage

from .common import open_pdf, render_dpi, run, select_pages


def pdf_to_images(
    src: Path,
    label: str,
    name: str,
    workdir: Path,
    mode: str = "pages",
    fmt: str = "jpg",
    dpi: int = 150,
    pages: str = "",
) -> list[tuple[Path, str]]:
    """mode 'pages' renders each selected page to an image with Poppler.
    mode 'extract' pulls out the images embedded in those pages unchanged
    (where possible), skipping duplicates."""
    if mode not in ("pages", "extract"):
        raise HTTPException(400, f"Unknown mode '{mode}'")
    if fmt not in ("jpg", "png"):
        raise HTTPException(400, "Format must be jpg or png")
    if not 36 <= dpi <= 600:
        raise HTTPException(400, "Resolution must be between 36 and 600 dpi")

    with open_pdf(src, label) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        width = len(str(len(pdf.pages)))
        if mode == "extract":
            return _extract(pdf, indexes, name, workdir, width)
        # Very large pages get a lower resolution rather than running out of memory.
        resolutions = {i: render_dpi(pdf.pages[i], dpi) for i in indexes}

    outputs = []
    for i in indexes:
        prefix = workdir / f"page-{i + 1:05d}"
        args = ["pdftoppm", "-f", i + 1, "-l", i + 1, "-singlefile", "-r", resolutions[i]]
        args += ["-jpeg", "-jpegopt", "quality=90"] if fmt == "jpg" else ["-png"]
        run([*args, src, prefix], label, "Rendering pages")
        rendered = prefix.with_suffix(".jpg" if fmt == "jpg" else ".png")
        if not rendered.is_file() or rendered.stat().st_size == 0:
            raise HTTPException(400, f"Page {i + 1} of {label} could not be rendered")
        outputs.append((rendered, f"{name}-page-{i + 1:0{width}d}.{fmt}"))
    return outputs


def _extract(
    pdf: pikepdf.Pdf, indexes: list[int], name: str, workdir: Path, width: int
) -> list[tuple[Path, str]]:
    outputs: list[tuple[Path, str]] = []
    seen: set[tuple[int, int]] = set()
    for i in indexes:
        per_page = 0
        for raw in pdf.pages[i].get_images().values():
            if raw.objgen in seen:
                continue
            seen.add(raw.objgen)
            n = len(outputs) + 1
            try:
                written = Path(PdfImage(raw).extract_to(fileprefix=str(workdir / f"img-{n:05d}")))
            except Exception:
                continue  # unusual colour spaces or filters; skip rather than fail
            per_page += 1
            outputs.append(
                (written, f"{name}-page-{i + 1:0{width}d}-image-{per_page}{written.suffix}")
            )
    if not outputs:
        raise HTTPException(400, "No images were found on the selected pages")
    return outputs
