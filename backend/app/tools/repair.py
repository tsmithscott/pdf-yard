import shutil
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import ghostscript, run


def repair(src: Path, label: str, out: Path) -> str:
    """Rebuild a damaged PDF. qpdf (via pikepdf) reconstructs broken cross-
    reference tables and streams; if it can't open the file at all,
    Ghostscript re-renders whatever it can read. Returns the method used."""
    try:
        with pikepdf.open(src) as pdf:
            if len(pdf.pages) == 0:
                raise pikepdf.PdfError("no pages recovered")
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
