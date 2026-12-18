import shutil
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import ghostscript, push_inherited, run, visible_box


def repair(src: Path, label: str, out: Path) -> str:
    """Rebuild a damaged PDF. qpdf (via pikepdf) reconstructs broken cross-
    reference tables and streams; if it can't open the file at all,
    Ghostscript re-renders whatever it can read. Returns the method used."""
    try:
        with pikepdf.open(src) as pdf:
            if len(pdf.pages) == 0:
                raise pikepdf.PdfError("no pages recovered")
            push_inherited(pdf)
            for page in pdf.pages:
                _fix_size(page)
            pdf.save(out, fix_metadata_version=True)
        return "qpdf"
    except pikepdf.PasswordError as e:
        raise HTTPException(400, f"{label} is password protected. Unlock it first.") from e
    except pikepdf.PdfError:
        pass

    rebuilt = out.with_name("gs-" + out.name)
    try:
        result = run(
            ghostscript("-sDEVICE=pdfwrite", f"-sOutputFile={rebuilt}", src), label, "Repair"
        )
        # Ghostscript exits 0 even when it could read nothing at all.
        if "No pages will be processed" in result.stdout + result.stderr:
            raise pikepdf.PdfError("nothing readable")
        with pikepdf.open(rebuilt) as pdf:
            if len(pdf.pages) == 0:
                raise pikepdf.PdfError("no pages")
        shutil.move(rebuilt, out)
        return "ghostscript"
    except (HTTPException, pikepdf.PdfError) as e:
        raise HTTPException(400, f"{label} is too badly damaged to repair") from e


def _fix_size(page: pikepdf.Page) -> None:
    """Give a page with a missing, broken or zero-sized box a Letter page
    (what most viewers show for such pages) so other tools can work on it."""
    try:
        x0, y0, x1, y1 = visible_box(page)
        if x1 - x0 >= 1 and y1 - y0 >= 1:
            return
    except (pikepdf.PdfError, TypeError, ValueError, KeyError, AttributeError):
        pass
    page.obj.MediaBox = pikepdf.Array([0, 0, 612, 792])
    for name in ("/CropBox", "/TrimBox", "/BleedBox", "/ArtBox"):
        if name in page.obj:
            del page.obj[name]
