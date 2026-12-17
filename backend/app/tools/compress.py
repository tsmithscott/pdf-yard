import shutil
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import ghostscript, open_pdf, run

# Ghostscript presets: image resolution 72, 150 and 300 dpi respectively.
LEVELS = {"extreme": "/screen", "recommended": "/ebook", "low": "/printer"}


def _lossless(src: Path, out: Path) -> None:
    with pikepdf.open(src) as pdf:
        pdf.remove_unreferenced_resources()
        pdf.save(
            out,
            compress_streams=True,
            recompress_flate=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )


def compress(src: Path, label: str, out: Path, level: str) -> tuple[int, int]:
    """Shrink a PDF. Tries Ghostscript at the chosen level plus a lossless
    rewrite, and keeps whichever is smallest (never larger than the input).
    Returns (original size, new size)."""
    if level not in LEVELS:
        raise HTTPException(400, f"Unknown compression level '{level}'")
    with open_pdf(src, label):
        pass  # fail early with a clear message for encrypted or broken files

    candidates = [src]
    lossless = out.with_name(out.stem + "-lossless.pdf")
    _lossless(src, lossless)
    candidates.append(lossless)

    gs_out = out.with_name(out.stem + "-gs.pdf")
    run(
        ghostscript(
            "-sDEVICE=pdfwrite",
            "-dCompatibilityLevel=1.7",
            f"-dPDFSETTINGS={LEVELS[level]}",
            "-dDetectDuplicateImages=true",
            "-dCompressFonts=true",
            "-dSubsetFonts=true",
            f"-sOutputFile={gs_out}",
            src,
        ),
        label,
        "Compression",
    )
    gs_small = out.with_name(out.stem + "-gs-lossless.pdf")
    _lossless(gs_out, gs_small)
    candidates += [gs_out, gs_small]

    best = min(candidates, key=lambda p: p.stat().st_size)
    shutil.copyfile(best, out)
    for p in candidates[1:]:
        p.unlink(missing_ok=True)
    return src.stat().st_size, out.stat().st_size
