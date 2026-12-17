"""Runtime settings, read from environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    # Largest single upload accepted, in megabytes.
    max_upload_mb: int = int(os.getenv("PDFYARD_MAX_UPLOAD_MB", "200"))
    # Most files accepted in one request (e.g. merge).
    max_files: int = int(os.getenv("PDFYARD_MAX_FILES", "50"))
    # Where per-request scratch folders are created.
    work_dir: Path = Path(os.getenv("PDFYARD_WORK_DIR", "/tmp/pdfyard"))
    # Built frontend to serve; skipped if it does not exist.
    static_dir: Path = Path(
        os.getenv("PDFYARD_STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static"))
    )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


settings = Settings()
