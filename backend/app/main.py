import logging
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .config import settings
from .jobs import Job, stem, sweep_stale_jobs
from .tools.merge import merge as merge_pdfs
from .tools.rotate import rotate as rotate_pdf
from .tools.split import split as split_pdf

log = logging.getLogger("pdfyard")


@asynccontextmanager
async def lifespan(_: FastAPI):
    sweep_stale_jobs()
    yield


app = FastAPI(
    title="PDFYard",
    version=__version__,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

Files = Annotated[list[UploadFile], File(description="PDF files")]


def _check_count(files: list[UploadFile], minimum: int = 1) -> None:
    if len(files) < minimum:
        raise HTTPException(400, f"Upload at least {minimum} PDF file{'s' if minimum > 1 else ''}")
    if len(files) > settings.max_files:
        raise HTTPException(400, f"Upload at most {settings.max_files} files at once")


async def _run(job: Job, coro):
    """Clean the job folder if anything fails before a response is handed back."""
    try:
        return await coro
    except Exception:
        job.cleanup()
        raise


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.get("/api/config")
def config() -> dict:
    return {"max_upload_mb": settings.max_upload_mb, "max_files": settings.max_files}


@app.post("/api/merge", response_class=FileResponse)
async def merge(files: Files) -> FileResponse:
    """Combine PDFs into one, in the order they were uploaded."""
    _check_count(files, 2)
    job = Job()

    async def work():
        inputs = [(await job.save_pdf(f), f.filename or "File") for f in files]
        out = job.path("merged.pdf")
        await run_in_threadpool(merge_pdfs, inputs, out)
        return job.respond(out, "merged.pdf", "application/pdf")

    return await _run(job, work())


@app.post("/api/split", response_class=FileResponse)
async def split(
    file: Annotated[UploadFile, File()],
    mode: Annotated[Literal["ranges", "every", "extract"], Form()] = "ranges",
    ranges: Annotated[str, Form()] = "",
    every: Annotated[int, Form()] = 1,
    merge_ranges: Annotated[bool, Form()] = False,
) -> FileResponse:
    """Split by custom ranges, every N pages, or extract selected pages."""
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        name = stem(file.filename)
        outputs = await run_in_threadpool(
            split_pdf,
            src,
            file.filename or "File",
            name,
            job.dir,
            mode,
            ranges,
            every,
            merge_ranges,
        )
        return job.respond_pdf_or_zip(outputs, f"{name}_split.zip")

    return await _run(job, work())


@app.post("/api/rotate", response_class=FileResponse)
async def rotate(
    files: Files,
    angle: Annotated[int, Form()] = 90,
    pages: Annotated[str, Form()] = "",
) -> FileResponse:
    """Rotate all pages (or selected pages) of one or more PDFs clockwise."""
    _check_count(files)
    job = Job()

    async def work():
        outputs = []
        for n, f in enumerate(files, 1):
            src = await job.save_pdf(f)
            out = job.path(f"rotated-{n:03d}.pdf")
            await run_in_threadpool(rotate_pdf, src, f.filename or "File", out, angle, pages)
            outputs.append((out, f"{stem(f.filename)}_rotated.pdf"))
        return job.respond_pdf_or_zip(outputs, "rotated.zip")

    return await _run(job, work())


if settings.static_dir.is_dir():
    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="static")
else:
    log.warning("Frontend not found at %s; serving API only", settings.static_dir)
