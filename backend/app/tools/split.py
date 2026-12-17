from pathlib import Path

import pikepdf
from fastapi import HTTPException

from ..pages import parse_pages, parse_ranges
from .common import open_pdf


def _write(src: pikepdf.Pdf, indexes: list[int], out: Path) -> None:
    with pikepdf.new() as dst:
        for i in indexes:
            dst.pages.append(src.pages[i])
        dst.save(out)


def _label(indexes: list[int]) -> str:
    a, b = indexes[0] + 1, indexes[-1] + 1
    return f"{a}" if a == b else f"{a}-{b}"


def split(
    src_path: Path,
    label: str,
    name: str,
    workdir: Path,
    mode: str,
    ranges: str = "",
    every: int = 1,
    merge_ranges: bool = False,
) -> list[tuple[Path, str]]:
    """Split one PDF. Returns (path, download name) for each output file.

    mode:
      ranges  - one file per range in `ranges` ("1-3, 4-6"), or one combined file
                if `merge_ranges` is set
      every   - a new file every `every` pages (1 = every page on its own)
      extract - the pages in `ranges` copied into a single file
    """
    outputs: list[tuple[Path, str]] = []
    with open_pdf(src_path, label) as src:
        count = len(src.pages)
        if mode == "ranges":
            groups = parse_ranges(ranges, count)
            if merge_ranges:
                groups = [[i for g in groups for i in g]]
        elif mode == "every":
            if every < 1:
                raise HTTPException(400, "Pages per file must be at least 1")
            groups = [list(range(i, min(i + every, count))) for i in range(0, count, every)]
        elif mode == "extract":
            groups = [parse_pages(ranges, count)]
        else:
            raise HTTPException(400, f"Unknown split mode '{mode}'")

        for n, group in enumerate(groups, 1):
            out = workdir / f"out-{n:04d}.pdf"
            _write(src, group, out)
            suffix = "extracted" if mode == "extract" or merge_ranges else _label(group)
            outputs.append((out, f"{name}_{suffix}.pdf"))
    return outputs
