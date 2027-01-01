# PDFYard

Free, self-hostable PDF tools. One Docker image, no accounts, no tracking. Uploaded files are processed in a per-request scratch folder that is deleted as soon as the result has been sent.

Everything below runs on your server. PDFYard has no accounts, keeps no files and talks to no outside service (HTML to PDF fetches the page you ask for, nothing else).

| Tool | What it does |
| --- | --- |
| Merge | Combine PDFs in the order you choose |
| Split | By ranges, every N pages, or extract pages |
| Compress | Three levels (72/150/300 dpi images); never returns a bigger file |
| Organize | Reorder, rotate, delete, duplicate pages, insert blank pages, with live thumbnails |
| Rotate | All or selected pages, one or many files |
| Page numbers | Six positions, custom text like `Page {n} of {total}`, page selection, start number |
| Watermark | Text or image, opacity, rotation, nine positions or tiled, over or under content |
| Crop | Set margins with a live preview, or trim white space automatically |
| Protect / Unlock | AES-256 password, optional print/copy/edit restrictions; remove a known password |
| Repair | Rebuild broken cross-reference tables; falls back to re-rendering with Ghostscript |
| PDF to images | Render pages to JPG/PNG at 72/150/300 dpi, or extract embedded images losslessly |
| Images to PDF | JPG, PNG, WebP, GIF, BMP, TIFF; fit to image, A4 or Letter; JPGs embedded without re-encoding |
| Word / Excel / PowerPoint to PDF | DOCX, DOC, ODT, RTF, XLSX, XLS, ODS, CSV, PPTX, PPT, ODP via LibreOffice; batch to a zip; sheets fit the page width; optional one page per sheet |
| HTML to PDF | An HTML file or a web address, rendered by WeasyPrint (no JavaScript); page size, orientation, margins |
| PDF to Word | Reflowed, editable paragraphs keeping fonts, sizes, bold/italic and colour; ruled tables become Word tables; pictures kept |
| PDF to Excel | One sheet per page with the tables found on it; numbers and percentages become real numbers |
| PDF to PowerPoint | One slide per page: the page artwork as background, every line of text as an editable text box |
| PDF to PDF/A | PDF/A-1b, 2b or 3b via OCRmyPDF (pikepdf, falling back to Ghostscript) |
| OCR | Searchable text layer with Tesseract via OCRmyPDF; several languages at once, skip/redo/force, deskew, auto-rotate |
| Edit | Click text in the document to change or delete it, keeping its font, size and colour; add text (any language), pictures, boxes, circles, lines, arrows, freehand drawing and whiteout in the browser; highlights and sticky notes are saved as real PDF comments |
| Sign | Draw, type (three handwriting fonts) or upload your signature and initials, place and resize them on any page, add your name and the date |
| Redact | Mark areas by hand or find text (names, numbers, emails) to mark every match; redacted pages are rebuilt as images so the content underneath is gone for good; optional OCR to keep the rest searchable; strips metadata, attachments and scripts |
| Compare | Report with every text change listed, then each page side by side: removed text in red, added text in green, other visual changes outlined |

Sign places a picture of your signature, like signing a printout. It is not a certificate-based digital signature.

## Run it

```sh
docker run -d -p 8080:8080 --name pdfyard tsmithscott/pdfyard:latest
```

Then open http://localhost:8080. The image is on Docker Hub as `tsmithscott/pdfyard` and on GitHub as `ghcr.io/tsmithscott/pdf-yard`; both get the same tags. Use `latest`, or pin a version such as `1.0.0` or `1`. A [docker-compose.yml](docker-compose.yml) is included too.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PDFYARD_MAX_UPLOAD_MB` | `200` | Largest single upload |
| `PDFYARD_MAX_FILES` | `50` | Most files in one request |
| `PDFYARD_WORK_DIR` | `/tmp/pdfyard` | Scratch space (mount a tmpfs here to keep files off disk) |
| `PDFYARD_ALLOW_PRIVATE_URLS` | `false` | Let HTML to PDF fetch pages and assets on private networks (LAN, localhost). Off so the server can't be used to probe them |
| `PDFYARD_OCR_JOBS` | up to 4 | CPU cores one OCR or PDF/A job may use |

The image ships Tesseract language packs for English, German, French, Spanish, Italian, Portuguese, Dutch and Polish. For others, build your own image with `docker build --build-arg OCR_LANGUAGES="eng jpn chi_sim" .`

API docs are served at `/api/docs`.

PDFYard has no login. Anyone who can reach it can use it, so keep it on a private network or put it behind a reverse proxy with authentication. [docs/self-hosting.md](docs/self-hosting.md) covers reverse proxies, upload sizes, keeping files in memory, resources, upgrades and custom builds.

## Develop

Backend (Python 3.12+, FastAPI, pikepdf/qpdf). Ghostscript and Poppler (`poppler-utils`) must be on the PATH for compress, auto-crop, repair and PDF to images; LibreOffice (`soffice`) for Office to PDF; Tesseract for OCR; Pango for HTML to PDF. Tests that need a missing program are skipped.

```sh
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn app.main:app --reload --port 8000
```

To run the API tests against a running server instead, such as the built image: `PDFYARD_TEST_URL=http://localhost:8080 pytest`.

Frontend (TypeScript + Vite, no framework; pdf.js renders page thumbnails and is loaded only on the pages that use it):

```sh
cd frontend
npm install
npm run dev   # proxies /api to localhost:8000
```

`npm run build` writes `frontend/dist`. To serve it from the backend, set `PDFYARD_STATIC_DIR=../frontend/dist`.

## Layout

```
backend/app/main.py      API routes and static file serving
backend/app/jobs.py      per-request scratch folders and cleanup
backend/app/pages.py     page range parsing ("1-3, 5, 8-")
backend/app/tools/       one module per PDF tool
frontend/src/            tool grid, upload UI, per-tool options, pdf.js page views
frontend/src/editor.ts   the page editor behind Edit, Sign and Redact
frontend/src/textlayer.ts  clicking and changing text already in the document
docker/README.md         Docker Hub overview (synced by CI)
docs/                    self-hosting guide
Dockerfile               builds the frontend, then the Ubuntu runtime (Python, Ghostscript, Poppler, LibreOffice, Tesseract)
.github/workflows/ci.yml lint, test, build; publishes to GHCR from main and v* tags
```

## Releases

Every push to `main` publishes `latest` (amd64 and arm64) to Docker Hub (`tsmithscott/pdfyard`) and GHCR (`ghcr.io/tsmithscott/pdf-yard`). Tagging `v1.2.3` publishes `1.2.3`, `1.2`, `1` and `latest` to both. Docker Hub publishing uses the `DOCKERHUB_USERNAME` repository variable (or secret) and the `DOCKERHUB_TOKEN` secret; without a username the run warns and pushes to GHCR only. The Docker Hub overview comes from [docker/README.md](docker/README.md) and is updated on every push to `main` using `DOCKERHUB_DESCRIPTION_TOKEN`, or `DOCKERHUB_TOKEN` if that is unset; the token needs Read, Write, Delete access. Pull requests build and smoke-test the image without publishing. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

To cut a release, bump the version in `backend/pyproject.toml`, `backend/app/__init__.py` and `frontend/package.json`, add a section to the changelog, then tag and push:

```sh
git tag -a v1.0.0 -m "PDFYard 1.0.0"
git push origin v1.0.0
```

Then create a GitHub release from the tag, using the changelog section as its notes.

## Licence

PDFYard is released under the [MIT License](LICENSE). The Docker image bundles Ghostscript, Poppler, LibreOffice, Tesseract and other programs under their own licences; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
