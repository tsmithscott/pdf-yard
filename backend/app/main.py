import asyncio
import contextlib
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .config import settings
from .jobs import STALE_AFTER, Job, stem, sweep_stale_jobs
from .tools import compare as compare_tool
from .tools import compress as compress_tool
from .tools import crop as crop_tool
from .tools import edit as edit_tool
from .tools import html as html_tool
from .tools import images_to_pdf as images_tool
from .tools import ocr as ocr_tool
from .tools import office as office_tool
from .tools import organize as organize_tool
from .tools import page_numbers as numbers_tool
from .tools import pdf_to_images as to_images_tool
from .tools import pdf_to_office as to_office
from .tools import redact as redact_tool
from .tools import repair as repair_tool
from .tools import security
from .tools import text_edit as text_tool
from .tools import watermark as watermark_tool
from .tools.merge import merge as merge_pdfs
from .tools.rotate import rotate as rotate_pdf
from .tools.split import split as split_pdf

log = logging.getLogger("pdfyard")


async def _sweep_forever() -> None:
    while True:
        await asyncio.sleep(900)
        try:
            await run_in_threadpool(sweep_stale_jobs, STALE_AFTER)
        except Exception:
            log.exception("Could not clean up old scratch folders")


@asynccontextmanager
async def lifespan(_: FastAPI):
    sweep_stale_jobs()
    sweeper = asyncio.create_task(_sweep_forever())
    yield
    sweeper.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await sweeper


app = FastAPI(
    title="PDFYard",
    version=__version__,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

Files = Annotated[list[UploadFile], File(description="PDF files")]
OneFile = Annotated[UploadFile, File(description="PDF file")]
Pages = Annotated[str, Form(description='Pages to change, like "1-3, 5". Empty = all')]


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
    return {
        "max_upload_mb": settings.max_upload_mb,
        "max_files": settings.max_files,
        "ocr_languages": ocr_tool.languages(),
    }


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
        return job.respond_one_or_zip(outputs, f"{name}_split.zip")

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
        return job.respond_one_or_zip(outputs, "rotated.zip")

    return await _run(job, work())


async def _each_file(files: list[UploadFile], suffix: str, zip_name: str, process) -> FileResponse:
    """Run `process(src, label, out)` on every uploaded PDF; return one PDF or a zip."""
    _check_count(files)
    job = Job()

    async def work():
        outputs = []
        for n, f in enumerate(files, 1):
            src = await job.save_pdf(f)
            out = job.path(f"out-{n:03d}.pdf")
            await run_in_threadpool(process, src, f.filename or "File", out)
            outputs.append((out, f"{stem(f.filename)}_{suffix}.pdf"))
        return job.respond_one_or_zip(outputs, zip_name)

    return await _run(job, work())


@app.post("/api/compress", response_class=FileResponse)
async def compress(
    files: Files,
    level: Annotated[Literal["extreme", "recommended", "low"], Form()] = "recommended",
) -> FileResponse:
    """Reduce file size. extreme = 72 dpi images, recommended = 150 dpi, low = 300 dpi.
    The result is never larger than the original."""
    return await _each_file(
        files,
        "compressed",
        "compressed.zip",
        lambda src, label, out: compress_tool.compress(src, label, out, level),
    )


@app.post("/api/organize", response_class=FileResponse)
async def organize(
    file: OneFile,
    layout: Annotated[
        str,
        Form(
            description='JSON list of pages, e.g. [{"page": 2, "rotate": 90}, {"page": null}]. '
            '"page" is 1-based; null inserts a blank page.'
        ),
    ],
) -> FileResponse:
    """Reorder, delete, duplicate, rotate pages and insert blank pages."""
    parsed = organize_tool.parse_layout(layout)
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        out = job.path("organized.pdf")
        await run_in_threadpool(organize_tool.organize, src, file.filename or "File", out, parsed)
        return job.respond(out, f"{stem(file.filename)}_organized.pdf", "application/pdf")

    return await _run(job, work())


@app.post("/api/page-numbers", response_class=FileResponse)
async def page_numbers(
    file: OneFile,
    position: Annotated[str, Form(description="e.g. bottom-center, top-right")] = "bottom-center",
    margin: Annotated[float, Form(description="Distance from the edge in points")] = 28,
    first_number: Annotated[int, Form()] = 1,
    pages: Pages = "",
    text: Annotated[str, Form(description="{n} = page number, {total} = last number")] = "{n}",
    font_size: Annotated[float, Form()] = 11,
    color: Annotated[str, Form()] = "#000000",
) -> FileResponse:
    """Stamp page numbers."""
    return await _each_file(
        [file],
        "numbered",
        "numbered.zip",
        lambda src, label, out: numbers_tool.page_numbers(
            src, label, out, position, margin, first_number, pages, text, font_size, color
        ),
    )


@app.post("/api/watermark", response_class=FileResponse)
async def watermark(
    file: OneFile,
    text: Annotated[str, Form()] = "",
    image: Annotated[UploadFile | None, File(description="Image instead of text")] = None,
    font: Annotated[Literal["helvetica", "times", "courier"], Form()] = "helvetica",
    font_size: Annotated[float, Form()] = 48,
    color: Annotated[str, Form()] = "#cc0000",
    opacity: Annotated[float, Form(description="0 to 1")] = 0.3,
    rotation: Annotated[float, Form(description="Degrees counter-clockwise")] = 45,
    position: Annotated[str, Form()] = "middle-center",
    tile: Annotated[bool, Form(description="Repeat across the page")] = False,
    scale: Annotated[float, Form(description="Image width as a fraction of the page")] = 0.5,
    layer: Annotated[Literal["over", "under"], Form()] = "over",
    pages: Pages = "",
) -> FileResponse:
    """Add a text or image watermark."""
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        img = await job.save_image(image) if image is not None and image.filename else None
        out = job.path("watermarked.pdf")
        await run_in_threadpool(
            lambda: watermark_tool.watermark(
                src,
                file.filename or "File",
                out,
                text=text,
                image=img,
                font=font,
                font_size=font_size,
                color=color,
                opacity=opacity,
                rotation=rotation,
                position=position,
                tile=tile,
                scale=scale,
                layer=layer,
                pages=pages,
            )
        )
        return job.respond(out, f"{stem(file.filename)}_watermarked.pdf", "application/pdf")

    return await _run(job, work())


@app.post("/api/protect", response_class=FileResponse)
async def protect(
    file: OneFile,
    password: Annotated[str, Form(description="Needed to open the file")],
    owner_password: Annotated[
        str, Form(description="Needed to lift restrictions. Defaults to the password")
    ] = "",
    allow_print: Annotated[bool, Form()] = True,
    allow_copy: Annotated[bool, Form()] = True,
    allow_modify: Annotated[bool, Form()] = True,
) -> FileResponse:
    """Encrypt a PDF with AES-256 and a password."""
    return await _each_file(
        [file],
        "protected",
        "protected.zip",
        lambda src, label, out: security.protect(
            src, label, out, password, owner_password, allow_print, allow_copy, allow_modify
        ),
    )


@app.post("/api/unlock", response_class=FileResponse)
async def unlock(
    file: OneFile,
    password: Annotated[str, Form()] = "",
) -> FileResponse:
    """Remove the password and restrictions from a PDF you have the password for."""
    return await _each_file(
        [file],
        "unlocked",
        "unlocked.zip",
        lambda src, label, out: security.unlock(src, label, out, password),
    )


@app.post("/api/crop", response_class=FileResponse)
async def crop(
    file: OneFile,
    mode: Annotated[Literal["margins", "auto"], Form()] = "margins",
    top: Annotated[float, Form(description="mm")] = 0,
    right: Annotated[float, Form(description="mm")] = 0,
    bottom: Annotated[float, Form(description="mm")] = 0,
    left: Annotated[float, Form(description="mm")] = 0,
    padding: Annotated[float, Form(description="mm kept around content in auto mode")] = 5,
    pages: Pages = "",
) -> FileResponse:
    """Trim page margins, or cut away white space around the content automatically."""
    return await _each_file(
        [file],
        "cropped",
        "cropped.zip",
        lambda src, label, out: crop_tool.crop(
            src, label, out, mode, top, right, bottom, left, padding, pages
        ),
    )


@app.post("/api/repair", response_class=FileResponse)
async def repair(files: Files) -> FileResponse:
    """Rebuild damaged PDFs (broken cross-reference tables, truncated files)."""
    return await _each_file(files, "repaired", "repaired.zip", repair_tool.repair)


@app.post("/api/pdf-to-images", response_class=FileResponse)
async def pdf_to_images(
    file: OneFile,
    mode: Annotated[Literal["pages", "extract"], Form()] = "pages",
    format: Annotated[Literal["jpg", "png"], Form()] = "jpg",
    dpi: Annotated[int, Form()] = 150,
    pages: Pages = "",
) -> FileResponse:
    """Render pages to JPG/PNG, or extract the images embedded in the PDF."""
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        name = stem(file.filename)
        outputs = await run_in_threadpool(
            to_images_tool.pdf_to_images,
            src,
            file.filename or "File",
            name,
            job.dir,
            mode,
            format,
            dpi,
            pages,
        )
        return job.respond_one_or_zip(outputs, f"{name}_images.zip")

    return await _run(job, work())


@app.post("/api/images-to-pdf", response_class=FileResponse)
async def images_to_pdf(
    files: Annotated[list[UploadFile], File(description="JPG, PNG, WebP, GIF, BMP or TIFF")],
    page_size: Annotated[Literal["fit", "a4", "letter"], Form()] = "fit",
    orientation: Annotated[Literal["auto", "portrait", "landscape"], Form()] = "auto",
    margin: Annotated[Literal["none", "small", "big"], Form()] = "none",
    merge: Annotated[bool, Form(description="One PDF for all images")] = True,
) -> FileResponse:
    """Turn images into a PDF, one page per image."""
    _check_count(files)
    job = Job()

    async def work():
        images = [(await job.save_image(f), f.filename) for f in files]
        groups = [images] if merge else [[i] for i in images]
        outputs = []
        for n, group in enumerate(groups, 1):
            out = job.path(f"out-{n:03d}.pdf")
            await run_in_threadpool(
                images_tool.images_to_pdf,
                [p for p, _ in group],
                out,
                page_size,
                orientation,
                margin,
            )
            name = "images.pdf" if len(group) > 1 else f"{stem(group[0][1], 'image')}.pdf"
            outputs.append((out, name))
        return job.respond_one_or_zip(outputs, "images.zip")

    return await _run(job, work())


@app.post("/api/office-to-pdf", response_class=FileResponse)
async def office_to_pdf(
    files: Annotated[
        list[UploadFile], File(description="Word, Excel, PowerPoint or OpenDocument files")
    ],
    one_page_per_sheet: Annotated[
        bool, Form(description="Spreadsheets: put each sheet on a single page")
    ] = False,
) -> FileResponse:
    """Convert Word, Excel and PowerPoint files (and their OpenDocument
    equivalents) to PDF with LibreOffice."""
    _check_count(files)
    job = Job()

    async def work():
        inputs = [
            (await job.save_document(f, office_tool.EXTENSIONS), f.filename or "File")
            for f in files
        ]
        pdfs = await run_in_threadpool(
            office_tool.office_to_pdf, inputs, job.dir, one_page_per_sheet
        )
        outputs = [(pdf, f"{stem(name)}.pdf") for pdf, (_, name) in zip(pdfs, inputs, strict=True)]
        return job.respond_one_or_zip(outputs, "converted.zip")

    return await _run(job, work())


@app.post("/api/html-to-pdf", response_class=FileResponse)
async def html_to_pdf(
    file: Annotated[UploadFile | None, File(description="An HTML file")] = None,
    url: Annotated[str, Form(description="A web page address, used when no file is sent")] = "",
    page_size: Annotated[Literal["a4", "letter", "a3", "legal"], Form()] = "a4",
    orientation: Annotated[Literal["portrait", "landscape"], Form()] = "portrait",
    margin: Annotated[Literal["none", "small", "big"], Form()] = "small",
    screen: Annotated[
        bool, Form(description="Use the page's screen styles rather than its print styles")
    ] = True,
) -> FileResponse:
    """Turn an HTML file or a web page into a PDF. Pages are rendered without
    JavaScript. Private network addresses are refused unless
    PDFYARD_ALLOW_PRIVATE_URLS is set."""
    has_file = file is not None and bool(file.filename)
    address = html_tool.normalise_url(url)
    if not has_file and not address:
        raise HTTPException(400, "Upload an HTML file or enter a web address")
    job = Job()

    async def work():
        if has_file:
            source: Path | str = await job.save_document(file, html_tool.EXTENSIONS)
            label, name = file.filename or "File", stem(file.filename, "page")
        else:
            source, label = address, address
            name = re.sub(r"[^\w.-]+", "-", urlsplit(address).netloc or "page").strip("-")
        out = job.path("page.pdf")
        await run_in_threadpool(
            html_tool.html_to_pdf, source, label, out, page_size, orientation, margin, screen
        )
        return job.respond(out, f"{name or 'page'}.pdf", "application/pdf")

    return await _run(job, work())


async def _to_office(file: UploadFile, pages: str, suffix: str, media_type: str, convert):
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        out = job.path("converted" + suffix)
        await run_in_threadpool(convert, src, file.filename or "File", out, job.dir, pages)
        return job.respond(out, f"{stem(file.filename)}{suffix}", media_type)

    return await _run(job, work())


@app.post("/api/pdf-to-word", response_class=FileResponse)
async def pdf_to_word(file: OneFile, pages: Pages = "") -> FileResponse:
    """Convert a PDF to an editable Word document (.docx)."""
    return await _to_office(
        file,
        pages,
        ".docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        lambda src, label, out, _, pages: to_office.pdf_to_word(src, label, out, pages),
    )


@app.post("/api/pdf-to-excel", response_class=FileResponse)
async def pdf_to_excel(file: OneFile, pages: Pages = "") -> FileResponse:
    """Pull the tables out of a PDF into an Excel workbook, one sheet per page."""
    return await _to_office(
        file,
        pages,
        ".xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        lambda src, label, out, _, pages: to_office.pdf_to_excel(src, label, out, pages),
    )


@app.post("/api/pdf-to-powerpoint", response_class=FileResponse)
async def pdf_to_powerpoint(file: OneFile, pages: Pages = "") -> FileResponse:
    """Turn each page into a PowerPoint slide with editable text."""
    return await _to_office(
        file,
        pages,
        ".pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        to_office.pdf_to_powerpoint,
    )


@app.post("/api/pdfa", response_class=FileResponse)
async def pdfa(
    files: Files,
    level: Annotated[Literal["1b", "2b", "3b"], Form(description="PDF/A conformance level")] = "2b",
) -> FileResponse:
    """Convert to PDF/A, the ISO standard for long term archiving."""
    return await _each_file(
        files,
        f"pdfa-{level}",
        "pdfa.zip",
        lambda src, label, out: ocr_tool.pdfa(src, label, out, level),
    )


@app.post("/api/ocr", response_class=FileResponse)
async def ocr(
    file: OneFile,
    languages: Annotated[
        str, Form(description='Tesseract language codes joined by "+", e.g. "eng+deu"')
    ] = "eng",
    mode: Annotated[
        Literal["skip", "redo", "force"],
        Form(
            description="skip: leave pages that already have text; redo: replace an earlier "
            "OCR layer; force: turn every page into an image and OCR it"
        ),
    ] = "skip",
    deskew: Annotated[bool, Form(description="Straighten crooked scans")] = False,
    rotate: Annotated[bool, Form(description="Turn sideways or upside-down pages")] = True,
    pages: Pages = "",
) -> FileResponse:
    """Make a scanned PDF searchable and selectable with an invisible text layer."""
    langs = [code.strip() for code in re.split(r"[+,\s]+", languages) if code.strip()]
    return await _each_file(
        [file],
        "ocr",
        "ocr.zip",
        lambda src, label, out: ocr_tool.ocr(src, label, out, langs, mode, deskew, rotate, pages),
    )


Images = Annotated[
    list[UploadFile] | None,
    File(description="Pictures used by image objects, referred to by position (0, 1, ...)"),
]
Objects = Annotated[
    str,
    Form(
        description="JSON list of objects. Each has page (1-based), kind (text, image, rect, "
        "ellipse, line, arrow, pen, whiteout, highlight, note) and x, y, w, h as fractions of "
        "the page as the reader sees it, from the top-left. Optional: color, fill, width "
        "(stroke, pt), opacity, text, size (font pt), font (helvetica, times, courier), bold, "
        "italic, image (index into images), points ([[x, y], ...] for line, arrow and pen). "
        "Kind retext changes text already on the page; see /api/edit/text."
    ),
]


async def _edit(file: UploadFile, objects: str, images: list[UploadFile] | None, suffix: str):
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        pictures = [await job.save_image(i) for i in images or [] if i.filename]
        out = job.path("edited.pdf")
        await run_in_threadpool(
            edit_tool.edit, src, file.filename or "File", out, objects, pictures
        )
        return job.respond(out, f"{stem(file.filename)}_{suffix}.pdf", "application/pdf")

    return await _run(job, work())


@app.post("/api/edit", response_class=FileResponse)
async def edit(file: OneFile, objects: Objects, images: Images = None) -> FileResponse:
    """Change text in the document (see /api/edit/text) and add text, images,
    shapes, freehand drawing, highlights and notes."""
    return await _edit(file, objects, images, "edited")


@app.post("/api/edit/text")
async def edit_text(file: OneFile, pages: Pages = "") -> dict:
    """The lines of text that can be edited. Positions and sizes are fractions:
    x of the page width, y of its height, w, h and size of its width; (x, y) is
    the line's top-left corner, turned clockwise by angle degrees. To change a
    line, send /api/edit an object like {"kind": "retext", "page": 1, "line": 0,
    "was": "Old text", "text": "New text", "align": "left"}."""
    job = Job()
    try:
        src = await job.save_pdf(file)
        found = await run_in_threadpool(text_tool.lines, src, file.filename or "File", pages)
        return {"pages": found}
    finally:
        job.cleanup()


@app.post("/api/sign", response_class=FileResponse)
async def sign(file: OneFile, objects: Objects, images: Images = None) -> FileResponse:
    """Place signatures (as images), initials, names and dates. Same objects as /api/edit."""
    return await _edit(file, objects, images, "signed")


@app.post("/api/redact/find")
async def redact_find(
    file: OneFile,
    terms: Annotated[str, Form(description="One search term per line")],
    case_sensitive: Annotated[bool, Form()] = False,
    whole_words: Annotated[bool, Form()] = False,
) -> dict:
    """Find text to redact. Returns boxes in the same form /api/redact takes."""
    job = Job()
    try:
        src = await job.save_pdf(file)
        matches = await run_in_threadpool(
            redact_tool.find,
            src,
            file.filename or "File",
            terms.splitlines(),
            case_sensitive,
            whole_words,
        )
        return {"matches": matches}
    finally:
        job.cleanup()


@app.post("/api/redact", response_class=FileResponse)
async def redact(
    file: OneFile,
    boxes: Annotated[
        str,
        Form(
            description='JSON list like [{"page": 1, "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.05}], '
            "fractions of the page as the reader sees it, from the top-left. A box may "
            'set its own "color"'
        ),
    ],
    color: Annotated[str, Form()] = "#000000",
    dpi: Annotated[int, Form(description="150, 200 or 300")] = 200,
    ocr: Annotated[bool, Form(description="Make the redacted pages searchable again")] = False,
    languages: Annotated[str, Form(description='For OCR, e.g. "eng+deu"')] = "eng",
    scrub: Annotated[
        bool, Form(description="Also remove metadata, attachments and scripts")
    ] = True,
) -> FileResponse:
    """Permanently remove the content under the boxes. Pages with redactions are
    rebuilt as images, so nothing underneath can be recovered."""
    langs = [code.strip() for code in re.split(r"[+,\s]+", languages) if code.strip()]
    job = Job()

    async def work():
        src = await job.save_pdf(file)
        out = job.path("redacted.pdf")
        await run_in_threadpool(
            lambda: redact_tool.redact(
                src,
                file.filename or "File",
                out,
                job.dir,
                boxes,
                color=color,
                dpi=dpi,
                ocr=ocr,
                languages=langs,
                scrub=scrub,
            )
        )
        return job.respond(out, f"{stem(file.filename)}_redacted.pdf", "application/pdf")

    return await _run(job, work())


@app.post("/api/compare", response_class=FileResponse)
async def compare(
    files: Annotated[list[UploadFile], File(description="The original, then the changed PDF")],
) -> FileResponse:
    """Compare two PDFs. Returns a report: a summary of text changes, then each
    page side by side with removed text in red, added text in green and other
    visual differences outlined in orange."""
    if len(files) != 2:
        raise HTTPException(400, "Upload exactly two PDF files to compare")
    job = Job()

    async def work():
        a = await job.save_pdf(files[0])
        b = await job.save_pdf(files[1])
        out = job.path("comparison.pdf")
        await run_in_threadpool(
            compare_tool.compare,
            a,
            files[0].filename or "Original",
            b,
            files[1].filename or "Changed",
            out,
            job.dir,
        )
        return job.respond(out, "comparison.pdf", "application/pdf")

    return await _run(job, work())


if settings.static_dir.is_dir():
    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="static")
else:
    log.warning("Frontend not found at %s; serving API only", settings.static_dir)
