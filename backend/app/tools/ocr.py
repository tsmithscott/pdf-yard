"""OCR and PDF/A with OCRmyPDF (Tesseract for recognition, Ghostscript and
pikepdf for PDF/A)."""

import functools
import re
import subprocess
import sys
from pathlib import Path

from fastapi import HTTPException

from ..config import settings
from .common import open_pdf, run, select_pages

OCR_TIMEOUT = 3600
PDFA_LEVELS = {"1b": "pdfa-1", "2b": "pdfa-2", "3b": "pdfa-3"}
LANG_CODE = re.compile(r"^[a-z]{3}(_[a-z]+)?$")

# OCRmyPDF exit codes worth explaining (others become a generic failure).
EXIT_MESSAGES = {
    2: "OCR settings were not accepted",
    3: "a program OCR needs is missing on this server",
    4: "the output did not pass the PDF/A check",
    6: "it already has text",
    8: "it is password protected. Unlock it first with Unlock PDF",
    9: "it is not a valid PDF. Try Repair PDF first",
    10: "it has no pages",
}


@functools.cache
def languages() -> list[str]:
    """Installed Tesseract language packs, e.g. ['deu', 'eng', 'fra']."""
    try:
        result = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True, timeout=30
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    found = [ln.strip() for ln in result.stdout.splitlines()[1:]]
    return sorted(code for code in found if LANG_CODE.match(code) and code != "osd")


def _ocrmypdf(args: list[str | Path], label: str, what: str) -> None:
    result = run(
        [sys.executable, "-m", "ocrmypdf", "--jobs", settings.ocr_jobs, "--quiet", *args],
        label,
        what,
        timeout=OCR_TIMEOUT,
        check=False,
    )
    if result.returncode != 0:
        reason = EXIT_MESSAGES.get(result.returncode)
        detail = f"{what} failed on {label}"
        raise HTTPException(400, f"{detail}: {reason}" if reason else detail)


def ocr(
    src: Path,
    label: str,
    out: Path,
    langs: list[str],
    mode: str = "skip",
    deskew: bool = False,
    rotate: bool = True,
    pages: str = "",
) -> None:
    """Add an invisible, searchable text layer to scanned pages.
    mode 'skip' leaves pages that already have text alone; 'redo' replaces an
    earlier OCR layer; 'force' turns every page into an image and OCRs it."""
    installed = languages()
    langs = [code for code in langs if code] or ["eng"]
    unknown = [code for code in langs if code not in installed]
    if unknown:
        raise HTTPException(400, f"OCR language not installed: {', '.join(unknown)}")
    if mode not in ("skip", "redo", "force"):
        raise HTTPException(400, f"Unknown OCR mode '{mode}'")
    if deskew and mode == "redo":
        raise HTTPException(400, "Straightening pages can't be combined with 'Redo OCR'")
    with open_pdf(src, label) as pdf:
        count = len(pdf.pages)
        indexes = select_pages(pages, count)
    args: list[str | Path] = ["--language", "+".join(langs), "--mode", mode, "--output-type", "pdf"]
    if deskew:
        args.append("--deskew")
    if rotate:
        args.append("--rotate-pages")
    if len(indexes) < count:
        args += ["--pages", ",".join(str(i + 1) for i in indexes)]
    _ocrmypdf([*args, src, out], label, "OCR")


def pdfa(src: Path, label: str, out: Path, level: str = "2b") -> None:
    """Convert to PDF/A-1b, 2b or 3b for long term archiving, without OCR."""
    if level not in PDFA_LEVELS:
        raise HTTPException(400, f"Unknown PDF/A level '{level}'")
    with open_pdf(src, label):
        pass
    _ocrmypdf(
        ["--ocr-engine", "none", "--mode", "skip", "--output-type", PDFA_LEVELS[level], src, out],
        label,
        "PDF/A conversion",
    )
