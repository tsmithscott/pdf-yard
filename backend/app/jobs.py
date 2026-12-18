"""Per-request scratch space. Every upload lives in its own folder that is
removed as soon as the response has been sent (or the request fails)."""

import mimetypes
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from fastapi import HTTPException, UploadFile
from PIL import Image
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from .config import settings

CHUNK = 1024 * 1024


class Job:
    def __init__(self) -> None:
        settings.work_dir.mkdir(parents=True, exist_ok=True)
        self.dir = Path(tempfile.mkdtemp(prefix="job-", dir=settings.work_dir))
        self._n = 0

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def path(self, name: str) -> Path:
        return self.dir / name

    async def _save(self, upload: UploadFile, suffix: str) -> Path:
        """Stream an upload to disk, enforcing the size limit."""
        self._n += 1
        dest = self.dir / f"in-{self._n:03d}{suffix}"
        size = 0
        with dest.open("wb") as out:
            while chunk := await upload.read(CHUNK):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise HTTPException(
                        413, f"{upload.filename} is larger than {settings.max_upload_mb} MB"
                    )
                out.write(chunk)
        return dest

    async def save_pdf(self, upload: UploadFile) -> Path:
        """Save an upload and check it starts like a PDF."""
        dest = await self._save(upload, ".pdf")
        with dest.open("rb") as f:
            if b"%PDF-" not in f.read(1024):
                raise HTTPException(400, f"{upload.filename or 'File'} is not a PDF")
        return dest

    async def save_image(self, upload: UploadFile) -> Path:
        """Save an upload and check that Pillow can read it as an image."""
        dest = await self._save(upload, ".img")
        try:
            with Image.open(dest) as img:
                img.verify()
        except Image.DecompressionBombError as e:
            raise HTTPException(400, f"{upload.filename or 'Image'} has too many pixels") from e
        except Exception as e:
            raise HTTPException(
                400, f"{upload.filename or 'File'} is not an image this server can read"
            ) from e
        return dest

    async def save_document(self, upload: UploadFile, extensions: set[str]) -> Path:
        """Save an upload whose type is told by its extension (Office, HTML),
        keeping that extension so converters recognise the format."""
        suffix = Path(upload.filename or "").suffix.lower()
        if suffix not in extensions:
            allowed = ", ".join(sorted(e.lstrip(".").upper() for e in extensions))
            raise HTTPException(
                400, f"{upload.filename or 'File'} is not a supported file type ({allowed})"
            )
        return await self._save(upload, suffix)

    def respond(self, path: Path, download_name: str, media_type: str) -> FileResponse:
        return FileResponse(
            path,
            media_type=media_type,
            filename=download_name,
            background=BackgroundTask(self.cleanup),
        )

    def respond_one_or_zip(self, files: list[tuple[Path, str]], zip_name: str) -> FileResponse:
        """One output file is sent as-is; several are zipped."""
        if len(files) == 1:
            path, name = files[0]
            media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
            return self.respond(path, name, media_type)
        archive = self.path("output.zip")
        used: set[str] = set()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path, name in files:
                zf.write(path, _unique(name, used))
        return self.respond(archive, zip_name, "application/zip")


def stem(filename: str | None, fallback: str = "document") -> str:
    """File name without folders or extension."""
    name = Path(filename or fallback).name
    base, dot, _ = name.rpartition(".")
    if dot and base:
        name = base
    return name or fallback


def _unique(name: str, used: set[str]) -> str:
    base, dot, ext = name.rpartition(".")
    candidate, n = name, 1
    while candidate in used:
        n += 1
        candidate = f"{base} ({n}).{ext}" if dot else f"{name} ({n})"
    used.add(candidate)
    return candidate


# A job folder older than this is left over (e.g. the browser disconnected
# before the download finished, so the clean-up after sending never ran). The
# slowest jobs (OCR, big Office batches) are stopped well before this.
STALE_AFTER = 6 * 3600


def sweep_stale_jobs(older_than: float = 0) -> None:
    """Remove scratch folders left behind by a crash, restart or dropped
    download. With `older_than` (seconds), only folders at least that old."""
    if not settings.work_dir.is_dir():
        return
    cutoff = time.time() - older_than
    for child in settings.work_dir.glob("job-*"):
        try:
            if older_than and child.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(child, ignore_errors=True)
