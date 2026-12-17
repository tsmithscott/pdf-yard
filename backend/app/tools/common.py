from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pikepdf
from fastapi import HTTPException

from ..pages import PageSpecError


@contextmanager
def open_pdf(path: Path, label: str) -> Iterator[pikepdf.Pdf]:
    try:
        with pikepdf.open(path) as pdf:
            yield pdf
    except pikepdf.PasswordError as e:
        raise HTTPException(400, f"{label} is password protected") from e
    except pikepdf.PdfError as e:
        raise HTTPException(400, f"{label} could not be read as a PDF") from e
    except PageSpecError as e:
        raise HTTPException(400, str(e)) from e
