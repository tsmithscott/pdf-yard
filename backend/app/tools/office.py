"""Word, Excel, PowerPoint (and OpenDocument) to PDF with LibreOffice."""

import json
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


def office_to_pdf(
    inputs: list[tuple[Path, str]], workdir: Path, one_page_per_sheet: bool = False
) -> list[Path]:
    """Convert every input in one LibreOffice run (it starts slowly, so this
    saves seconds per file). Returns the PDFs in input order."""
    outdir = workdir / "converted"
    outdir.mkdir(exist_ok=True)
    pdf_filter = "pdf"
    if one_page_per_sheet:
        options = {"SinglePageSheets": {"type": "boolean", "value": "true"}}
        pdf_filter = f"pdf:calc_pdf_Export:{json.dumps(options)}"
    # LibreOffice writes its profile under HOME as well as the one we give it.
    env = {**os.environ, "HOME": str(workdir)}
    label = inputs[0][1] if len(inputs) == 1 else f"{len(inputs)} files"
    run(
        soffice(workdir, "--convert-to", pdf_filter, "--outdir", outdir, *[p for p, _ in inputs]),
        label,
        "Conversion",
        timeout=COMMAND_TIMEOUT * max(1, len(inputs) // 5),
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
