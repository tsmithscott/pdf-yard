# PDFYard

Free, self-hostable PDF tools. One Docker image, no accounts, no tracking. Uploaded files are processed in a per-request scratch folder that is deleted as soon as the result has been sent.

**Available now:** merge, split (by ranges, every N pages, or extract pages), rotate (all or selected pages, one or many files).
**Coming next:** compress, organize, page numbers, watermark, protect/unlock, crop, repair, PDF ↔ images, Office conversion, PDF/A, OCR, edit, sign and more.

## Run it

```sh
docker run -d -p 8080:8080 --name pdfyard ghcr.io/tsmithscott/pdf-yard:latest
```

Then open http://localhost:8080. A [docker-compose.yml](docker-compose.yml) is included too.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PDFYARD_MAX_UPLOAD_MB` | `200` | Largest single upload |
| `PDFYARD_MAX_FILES` | `50` | Most files in one request |
| `PDFYARD_WORK_DIR` | `/tmp/pdfyard` | Scratch space (mount a tmpfs here to keep files off disk) |

API docs are served at `/api/docs`.

## Develop

Backend (Python 3.12+, FastAPI, pikepdf/qpdf):

```sh
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn app.main:app --reload --port 8000
```

Frontend (TypeScript + Vite, no framework):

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
frontend/src/            tool grid, upload UI and per-tool options
Dockerfile               builds the frontend, then the Python runtime image
.github/workflows/ci.yml lint, test, build; publishes to GHCR from main and v* tags
```

## Releases

Every push to `main` publishes `ghcr.io/tsmithscott/pdf-yard:latest` (amd64 and arm64). Tagging `v1.2.3` also publishes `1.2.3` and `1.2`. Pull requests build and smoke-test the image without publishing.
