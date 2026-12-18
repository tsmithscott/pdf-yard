"""Word, Excel, PowerPoint (and OpenDocument) to PDF with LibreOffice."""

import os
from pathlib import Path

from fastapi import HTTPException

from .common import COMMAND_TIMEOUT, run

WORD = {".doc", ".docx", ".odt", ".rtf", ".txt", ".wpd"}
EXCEL = {".xls", ".xlsx", ".xlsm", ".ods", ".csv"}
POWERPOINT = {".ppt", ".pptx", ".pps", ".ppsx", ".odp"}
EXTENSIONS = WORD | EXCEL | POWERPOINT


def soffice(workdir: Path, *args: str | Path) -> list[str | Path]:
    """A headless LibreOffice command with a profile private to this job, so
    conversions running at the same time don't fight over one profile."""
    profile = (workdir / "lo-profile").resolve().as_uri()
    return [
        "soffice",
        f"-env:UserInstallation={profile}",
        "--headless",
        "--norestore",
        "--nolockcheck",
        "--nodefault",
        *args,
    ]


# calc_to_pdf.py needs the uno module, which only the system Python carries.
SYSTEM_PYTHON = os.environ.get("PDFYARD_UNO_PYTHON", "/usr/bin/python3")
CALC_SCRIPT = Path(__file__).with_name("calc_to_pdf.py")


def office_to_pdf(
    inputs: list[tuple[Path, str]], workdir: Path, one_page_per_sheet: bool = False
) -> list[Path]:
    """Convert every input, starting LibreOffice once per kind of file (it
    starts slowly, so this saves seconds per file). Spreadsheets go through
    calc_to_pdf.py, which fits them to the page width. Returns the PDFs in
    input order."""
    outdir = workdir / "converted"
    outdir.mkdir(exist_ok=True)
    # LibreOffice writes its profile under HOME as well as the one we give it.
    env = {**os.environ, "HOME": str(workdir)}
    timeout = COMMAND_TIMEOUT * max(1, len(inputs) // 5)
    sheets = [p for p, _ in inputs if p.suffix.lower() in EXCEL]
    others = [p for p, _ in inputs if p.suffix.lower() not in EXCEL]
    label = inputs[0][1] if len(inputs) == 1 else f"{len(inputs)} files"
    if sheets:
        profile = (workdir / "lo-profile").resolve().as_uri()
        run(
            [SYSTEM_PYTHON, "-I", CALC_SCRIPT, profile, outdir, int(one_page_per_sheet), *sheets],
            label,
            "Conversion",
            timeout=timeout,
            env=env,
        )
    if others:
        run(
            soffice(workdir, "--convert-to", "pdf", "--outdir", outdir, *others),
            label,
            "Conversion",
            timeout=timeout,
            env=env,
        )
    outputs = []
    for src, name in inputs:
        out = outdir / (src.stem + ".pdf")
        if not out.is_file() or out.stat().st_size == 0:
            raise HTTPException(
                400, f"{name} could not be converted. It may be damaged or password protected."
            )
        outputs.append(out)
    return outputs
