# syntax=docker/dockerfile:1

# ---- Frontend build ----
FROM node:22-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Runtime ----
# Ubuntu rather than python:*-slim: Ubuntu's archive carries current builds of
# LibreOffice, Tesseract, Ghostscript and Poppler.
FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH \
    PDFYARD_STATIC_DIR=/app/static \
    PDFYARD_WORK_DIR=/tmp/pdfyard

# Tesseract language packs for OCR, as Tesseract codes (see
# https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html).
# Build your own image with more: docker build --build-arg OCR_LANGUAGES="eng jpn" .
ARG OCR_LANGUAGES="eng deu fra spa ita por nld pol"

# ghostscript: compress, auto-crop, repair, PDF/A. poppler-utils: PDF to images.
# LibreOffice (no GUI): Office to PDF; python3-uno lets the system Python
# drive it to fit spreadsheets to the page. Tesseract: OCR. Pango: HTML to PDF.
# The fonts are metric-compatible stand-ins for Arial, Times, Calibri and
# Cambria, so converted Office files keep their layout.
# qpdf ships inside the pikepdf wheel.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv ghostscript poppler-utils \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui python3-uno \
      tesseract-ocr $(for l in $OCR_LANGUAGES; do printf 'tesseract-ocr-%s ' "$l"; done) \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
      fonts-dejavu-core fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv \
 && useradd --create-home --uid 10001 pdfyard

WORKDIR /app
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install .
COPY --from=frontend /src/dist ./static

USER pdfyard
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health').status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
