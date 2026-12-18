"""Stage 3 tools: Office and HTML to PDF, PDF to Word/Excel/PowerPoint, PDF/A, OCR."""

import io
import shutil
import subprocess
import zipfile

import pikepdf
import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from app.tools import html as html_tool
from app.tools import ocr as ocr_tool

needs_office = pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
needs_gs = pytest.mark.skipif(not shutil.which("gs"), reason="Ghostscript not installed")
needs_ocr = pytest.mark.skipif(
    not (shutil.which("tesseract") and shutil.which("gs") and "eng" in ocr_tool.languages()),
    reason="Tesseract (eng) or Ghostscript not installed",
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def form(**values):
    return {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in values.items()}


def pdf_text(data: bytes) -> str:
    return subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, check=True
    ).stdout.decode()


def report_pdf() -> bytes:
    """A heading, two paragraphs, a ruled 3x3 table and a picture."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(595, 842))
    c.setFont("Helvetica-Bold", 22)
    c.drawString(72, 770, "Annual Report")
    c.setFont("Helvetica", 11)
    c.drawString(72, 740, "The first paragraph starts here and it")
    c.drawString(72, 726, "carries on over a second line.")
    c.setFillColorRGB(0.8, 0, 0)
    c.drawString(72, 700, "A red paragraph.")
    c.setFillColorRGB(0, 0, 0)
    rows = [["Item", "Count", "Price"], ["Apples", "1,200", "3.50"], ["Pears", "80", "12%"]]
    for r, row in enumerate(rows):
        for col, text in enumerate(row):
            x, y = 72 + col * 120, 640 - r * 24
            c.rect(x, y, 120, 24)
            c.drawString(x + 6, y + 8, text)
    img = Image.new("RGB", (200, 100), (30, 90, 200))
    c.drawImage(ImageReader(img), 72, 420, 200, 100)
    c.showPage()
    c.save()
    return buf.getvalue()


def scanned_pdf(text: str = "PDFYARD SCANNED PAGE") -> bytes:
    """A page that is only a picture of text, like a scan."""
    img = Image.new("L", (1700, 2200), 255)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 72)
    except OSError:
        font = ImageFont.load_default(size=72)
    draw.text((150, 300), text, fill=0, font=font)
    draw.text((150, 500), "Searchable after OCR", fill=0, font=font)
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=200)
    return buf.getvalue()


# ---- Office to PDF ----


def docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_heading(text, 1)
    doc.add_paragraph("Body text")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def xlsx_bytes() -> bytes:
    wb = Workbook()
    wb.active.append(["Region", "Sales"])
    wb.active.append(["North", 1200])
    wb.create_sheet("Second").append(["Other sheet"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pptx_bytes() -> bytes:
    prs = Presentation()
    for title in ("Slide one", "Slide two"):
        prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = title
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


@needs_office
def test_word_to_pdf(client):
    r = client.post(
        "/api/office-to-pdf", files=[("files", ("Letter.docx", docx_bytes("Hello PDFYard"), DOCX))]
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('Letter.pdf"')
    assert "Hello PDFYard" in pdf_text(r.content)


@needs_office
def test_office_batch_zips_in_order(client):
    files = [
        ("files", ("a.docx", docx_bytes("First"), DOCX)),
        ("files", ("b.xlsx", xlsx_bytes(), "application/octet-stream")),
        ("files", ("c.pptx", pptx_bytes(), "application/octet-stream")),
    ]
    r = client.post("/api/office-to-pdf", files=files)
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.namelist() == ["a.pdf", "b.pdf", "c.pdf"]
        sheets = zf.read("b.pdf")
        slides = zf.read("c.pdf")
    assert "North" in pdf_text(sheets)
    assert len(pikepdf.open(io.BytesIO(slides)).pages) == 2


@needs_office
def test_spreadsheet_one_page_per_sheet(client):
    r = client.post(
        "/api/office-to-pdf",
        files=[("files", ("s.xlsx", xlsx_bytes(), "application/octet-stream"))],
        data=form(one_page_per_sheet=True),
    )
    assert r.status_code == 200, r.text
    assert len(pikepdf.open(io.BytesIO(r.content)).pages) == 2


def wide_xlsx(fit_to_width: int = 0) -> bytes:
    """Fourteen columns with long headings, more than a portrait page holds."""
    wb = Workbook()
    ws = wb.active
    ws.append([f"Quarterly forecast heading {i}" for i in range(14)])
    for r in range(20):
        ws.append([f"Row {r} value {i}" for i in range(14)])
    if fit_to_width:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = fit_to_width, 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@needs_office
def test_spreadsheet_fits_page_width(client):
    r = client.post(
        "/api/office-to-pdf",
        files=[("files", ("wide.xlsx", wide_xlsx(), "application/octet-stream"))],
    )
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert len(pdf.pages) == 1  # not split across pages by column
        box = pdf.pages[0].mediabox
        assert box[2] > box[3]  # turned to landscape
    # Each heading ends before the next column starts: widened, not cut off.
    import pdfplumber

    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        words = pdf.pages[0].extract_words()
    top = min(w["top"] for w in words)
    heading = sorted((w for w in words if abs(w["top"] - top) < 1), key=lambda w: w["x0"])
    starts = [w["x0"] for w in heading if w["text"] == "Quarterly"]
    ends = [w["x1"] for w in heading if w["text"].isdigit()]
    assert len(starts) == len(ends) == 14
    assert all(end <= start for end, start in zip(ends, starts[1:], strict=False))


@needs_office
def test_spreadsheet_keeps_author_scaling(client):
    r = client.post(
        "/api/office-to-pdf",
        files=[("files", ("wide.xlsx", wide_xlsx(fit_to_width=2), "application/octet-stream"))],
    )
    assert r.status_code == 200, r.text
    assert len(pikepdf.open(io.BytesIO(r.content)).pages) == 2


def test_office_rejects_other_types(client):
    r = client.post("/api/office-to-pdf", files=[("files", ("x.exe", b"MZ", "x"))])
    assert r.status_code == 400
    assert "not a supported file type" in r.json()["detail"]


@needs_office
def test_office_damaged_file(client):
    r = client.post(
        "/api/office-to-pdf", files=[("files", ("bad.docx", b"PK\x03\x04garbage", DOCX))]
    )
    assert r.status_code == 400


# ---- HTML to PDF ----


def test_html_file_to_pdf(client):
    page = b"<html><body><h1>Hello from HTML</h1><img src='file:///etc/passwd'></body></html>"
    r = client.post(
        "/api/html-to-pdf",
        files={"file": ("page.html", page, "text/html")},
        data=form(page_size="letter", orientation="landscape"),
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('page.pdf"')
    assert "Hello from HTML" in pdf_text(r.content)
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        box = [round(float(v)) for v in pdf.pages[0].mediabox]
    assert box[2:] == [792, 612]


def test_html_needs_input(client):
    assert client.post("/api/html-to-pdf", data={}).status_code == 400


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8080/", "http://169.254.169.254/latest", "file:///etc/passwd", "ftp://x"],
)
def test_html_blocks_private_and_odd_urls(client, url):
    r = client.post("/api/html-to-pdf", data=form(url=url))
    assert r.status_code == 400
    assert "private network" in r.json()["detail"] or "Only http" in r.json()["detail"]


def test_url_check_allows_private_when_configured():
    html_tool.check_url("http://127.0.0.1/", allow_private=True)
    with pytest.raises(html_tool.BlockedURL):
        html_tool.check_url("http://localhost/", allow_private=False)


# ---- PDF to Word / Excel / PowerPoint ----


def test_pdf_to_word(client):
    r = client.post(
        "/api/pdf-to-word", files={"file": ("report.pdf", report_pdf(), "application/pdf")}
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('report.docx"')
    doc = Document(io.BytesIO(r.content))
    texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert texts[0] == "Annual Report"
    assert doc.paragraphs[0].runs[0].bold
    # The two lines of the first paragraph are joined into one paragraph.
    assert "The first paragraph starts here and it carries on over a second line." in texts
    red = next(p for p in doc.paragraphs if p.text == "A red paragraph.")
    assert str(red.runs[0].font.color.rgb) == "CC0000"
    assert [[c.text for c in row.cells] for row in doc.tables[0].rows] == [
        ["Item", "Count", "Price"],
        ["Apples", "1,200", "3.50"],
        ["Pears", "80", "12%"],
    ]
    assert len(doc.inline_shapes) == 1
    # Table text is not repeated as paragraphs.
    assert "Apples" not in " ".join(texts)


def test_pdf_to_excel(client):
    r = client.post(
        "/api/pdf-to-excel", files={"file": ("report.pdf", report_pdf(), "application/pdf")}
    )
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.title == "Page 1"
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    assert rows == [["Item", "Count", "Price"], ["Apples", 1200, 3.5], ["Pears", 80, 0.12]]
    assert ws["B2"].number_format == "#,##0"


@needs_gs
def test_pdf_to_powerpoint(client):
    r = client.post(
        "/api/pdf-to-powerpoint", files={"file": ("report.pdf", report_pdf(), "application/pdf")}
    )
    assert r.status_code == 200, r.text
    prs = Presentation(io.BytesIO(r.content))
    assert (prs.slide_width, prs.slide_height) == (595 * 12700, 842 * 12700)
    (slide,) = prs.slides
    shapes = list(slide.shapes)
    assert shapes[0].shape_type == 13  # the page drawn without its text
    texts = [s.text_frame.text for s in shapes[1:]]
    assert "Annual Report" in texts
    # Table cells far apart on one row get their own text boxes.
    assert {"Apples", "1,200", "3.50"} <= set(texts)


def test_pdf_to_word_scanned_needs_ocr(client):
    r = client.post(
        "/api/pdf-to-word", files={"file": ("scan.pdf", scanned_pdf(), "application/pdf")}
    )
    assert r.status_code == 400
    assert "OCR" in r.json()["detail"]


def test_pdf_to_word_selected_pages(client):
    buf = io.BytesIO()
    c = Canvas(buf)
    for n in range(3):
        c.drawString(72, 700, f"Page number {n + 1}")
        c.showPage()
    c.save()
    r = client.post(
        "/api/pdf-to-word",
        files={"file": ("p.pdf", buf.getvalue(), "application/pdf")},
        data=form(pages="2"),
    )
    assert r.status_code == 200, r.text
    text = " ".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert "Page number 2" in text and "Page number 1" not in text


# ---- PDF/A and OCR ----


@needs_gs
@pytest.mark.parametrize("level", ["1b", "2b", "3b"])
def test_pdfa(client, level):
    r = client.post(
        "/api/pdfa",
        files=[("files", ("report.pdf", report_pdf(), "application/pdf"))],
        data=form(level=level),
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith(f'report_pdfa-{level}.pdf"')
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert pdf.open_metadata().pdfa_status == level.upper()


@needs_ocr
def test_ocr_makes_scan_searchable(client):
    scan = scanned_pdf()
    assert "PDFYARD" not in pdf_text(scan)
    r = client.post(
        "/api/ocr",
        files={"file": ("scan.pdf", scan, "application/pdf")},
        data=form(languages="eng", deskew=True),
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('scan_ocr.pdf"')
    assert "PDFYARD SCANNED PAGE" in pdf_text(r.content)


@needs_ocr
def test_ocr_unknown_language(client):
    r = client.post(
        "/api/ocr",
        files={"file": ("scan.pdf", scanned_pdf(), "application/pdf")},
        data=form(languages="xyz"),
    )
    assert r.status_code == 400
    assert "not installed" in r.json()["detail"]


def test_config_lists_ocr_languages(client):
    assert isinstance(client.get("/api/config").json()["ocr_languages"], list)
