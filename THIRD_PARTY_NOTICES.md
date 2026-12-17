# Third-party notices

PDFYard's own source code is released under the [MIT License](LICENSE).

The Docker image also bundles other software, which keeps its own licence. PDFYard runs the command-line tools below as separate programs and does not link to them, so their licences apply to those programs, not to PDFYard's code.

| Software | Licence | Used for |
| --- | --- | --- |
| [Ghostscript](https://www.ghostscript.com/) | AGPL-3.0 | compression, PDF/A, rendering |
| [Poppler utilities](https://poppler.freedesktop.org/) | GPL-2.0 / GPL-3.0 | page images and text extraction |
| [LibreOffice](https://www.libreoffice.org/) | MPL-2.0 | Office to PDF conversion |
| [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) | Apache-2.0 | OCR |
| [qpdf](https://qpdf.sourceforge.io/) (inside pikepdf) | Apache-2.0 | PDF structure editing |
| Signature fonts: [Dancing Script](https://github.com/googlefonts/DancingScript), [Great Vibes](https://github.com/googlefonts/great-vibes), [Caveat](https://github.com/googlefonts/caveat) (via Fontsource) | SIL OFL-1.1 | typed signatures in Sign PDF |
| Ubuntu base image and fonts (DejaVu, Liberation, Carlito, Caladea) | various free licences | runtime and font substitution |

Python packages (such as FastAPI, pikepdf, OCRmyPDF, WeasyPrint, pdfplumber and reportlab) and the frontend's npm packages (such as pdf.js) are installed from PyPI and npm under their own licences. Licence texts for the Ubuntu packages are in `/usr/share/doc/<package>/copyright` inside the image.

The source code for the bundled GPL and AGPL programs is available from their upstream projects linked above and from the Ubuntu archive.
