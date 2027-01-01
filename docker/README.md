# PDFYard

Free, self-hostable PDF tools in one image. No accounts, no tracking, no outside services. Uploads are processed in a per-request scratch folder that is deleted as soon as the result has been sent.

## Quick start

```sh
docker run -d --name pdfyard -p 8080:8080 --restart unless-stopped \
  --tmpfs /tmp/pdfyard \
  tsmithscott/pdfyard:latest
```

Then open http://localhost:8080. API docs are at `/api/docs`, and `/api/health` backs the image's `HEALTHCHECK`.

Docker Compose:

```yaml
services:
  pdfyard:
    image: tsmithscott/pdfyard:latest
    ports:
      - "8080:8080"
    tmpfs:
      - /tmp/pdfyard
    restart: unless-stopped
```

## Tags

| Tag | Meaning |
| --- | --- |
| `latest` | Newest build from `main`, or the newest release |
| `1.0.0`, `1.0`, `1` | Releases; pin as tightly as you like |
| `sha-xxxxxxx` | A specific commit |

Images are built for `linux/amd64` and `linux/arm64`. The same tags are also published to `ghcr.io/tsmithscott/pdf-yard`.

## Tools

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
| Word / Excel / PowerPoint to PDF | DOCX, DOC, ODT, RTF, XLSX, XLS, ODS, CSV, PPTX, PPT, ODP via LibreOffice; batch to a zip; optional one page per sheet |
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

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PDFYARD_MAX_UPLOAD_MB` | `200` | Largest single upload |
| `PDFYARD_MAX_FILES` | `50` | Most files in one request |
| `PDFYARD_WORK_DIR` | `/tmp/pdfyard` | Scratch space (mount a tmpfs here to keep files off disk) |
| `PDFYARD_ALLOW_PRIVATE_URLS` | `false` | Let HTML to PDF fetch pages and assets on private networks (LAN, localhost). Off so the server can't be used to probe them |
| `PDFYARD_OCR_JOBS` | up to 4 | CPU cores one OCR or PDF/A job may use |

OCR language packs included: English, German, French, Spanish, Italian, Portuguese, Dutch and Polish.

## Security

PDFYard has no login. Anyone who can reach it can use it, so keep it on a private network or put it behind a reverse proxy with authentication. It makes no outgoing connections except HTML to PDF fetching the page a user asks for, and that fetch refuses private and local addresses unless `PDFYARD_ALLOW_PRIVATE_URLS` is set.

## Licence

MIT. The image also bundles separate programs under their own licences, including Ghostscript (AGPL), Poppler (GPL) and LibreOffice (MPL).
