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

    # Let HTML to PDF fetch pages and assets from private networks (LAN, localhost,
    # cloud metadata). Off by default so the server can't be used to reach them.
    allow_private_urls: bool = os.getenv("PDFYARD_ALLOW_PRIVATE_URLS", "").lower() in (
        "1",
        "true",
        "yes",
    )
    # CPU cores one OCR or PDF/A job may use.
    ocr_jobs: int = int(os.getenv("PDFYARD_OCR_JOBS", "0")) or min(4, os.cpu_count() or 1)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


settings = Settings()
