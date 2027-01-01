# Changelog

## Unreleased

**New:** Edit PDF can change text that is already in the document. Click a line, type, and press Enter. Unchanged words keep their exact look, new characters use the document's own font when it has them (otherwise the closest one installed), and the old text is taken out of the file instead of being covered up. Lines don't wrap, and text in scans and right-to-left text can't be edited.

**Fixed:** Excel to PDF no longer splits wide sheets across extra pages or cuts off long headings and text. Columns whose content would be clipped are widened, sheets wider than a portrait page turn landscape, and anything still too wide is scaled to one page wide. Sheets with their own print scaling are left as their author set them.

## 1.0.0 (unreleased)

The first release. One Docker image (`tsmithscott/pdfyard` on Docker Hub, `ghcr.io/tsmithscott/pdf-yard` on GitHub) for amd64 and arm64 with every tool below; no accounts, nothing stored, no outside services.

**Organize:** merge, split (ranges, every N pages, extract), organize pages (reorder, rotate, delete, duplicate, blank pages, with thumbnails), rotate.

**Optimize:** compress (three levels, never larger than the original), repair, OCR (several languages, deskew, auto-rotate), PDF to PDF/A (1b, 2b, 3b).

**Convert to PDF:** Word, Excel and PowerPoint (and OpenDocument, RTF, CSV) via LibreOffice, HTML files and web pages via WeasyPrint, images (JPG, PNG, WebP, GIF, BMP, TIFF).

**Convert from PDF:** Word (editable paragraphs and tables), Excel (tables, real numbers), PowerPoint (slides with editable text), JPG/PNG pages or the original embedded images.

**Edit:** page numbers, watermark (text or image), crop (margins or automatic), and the new in-browser editor: text, pictures, boxes, circles, lines, arrows, freehand drawing, whiteout, highlights and sticky notes (saved as real PDF comments).

**Compare:** a report listing every text change, then each page side by side with removed text in red, added text in green and other visual changes outlined.

**Security:** protect with AES-256 and permissions, unlock, sign (draw, type or upload a signature and initials; add your name and date), redact (mark areas or find text; redacted pages are rebuilt as images so nothing underneath survives; metadata, attachments and scripts removed).

**Self-hosting:** see [docs/self-hosting.md](docs/self-hosting.md).
