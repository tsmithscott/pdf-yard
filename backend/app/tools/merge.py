from pathlib import Path

import pikepdf

from .common import open_pdf


def merge(inputs: list[tuple[Path, str]], out: Path) -> None:
    """Concatenate PDFs in the given order."""
    with pikepdf.new() as result:
        for path, label in inputs:
            with open_pdf(path, label) as src:
                result.pages.extend(src.pages)
        result.save(out, linearize=True)
