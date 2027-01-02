"""Changing text that is already in the document."""

import io
import json

import pdfplumber
import pikepdf
import pytest
from PIL import ImageChops
from reportlab.lib import colors
from reportlab.pdfgen.canvas import Canvas

from .conftest import make_pdf
from .test_stage4 import needs_poppler, render, text_pdf


def find_lines(client, data: bytes, pages: str = "") -> list[dict]:
    """Every editable line, with its page number added."""
    r = client.post(
        "/api/edit/text",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"pages": pages},
    )
    assert r.status_code == 200, r.text
    return [{**line, "page": p["page"]} for p in r.json()["pages"] for line in p["lines"]]


def change(client, data: bytes, edits: dict[str, str], page: int | None = None, **extra):
    """Edit lines given as {old text: new text}."""
    lines = find_lines(client, data)
    objects = []
    for old, new in edits.items():
        line = next(x for x in lines if x["text"] == old and page in (None, x["page"]))
        objects.append(
            {
                "kind": "retext",
                "page": line["page"],
                "line": line["line"],
                "was": old,
                "text": new,
                **extra,
            }
        )
    return client.post(
        "/api/edit",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"objects": json.dumps(objects)},
    )


def texts(data: bytes) -> list[str]:
    with pdfplumber.open(io.BytesIO(data)) as doc:
        return [p.extract_text() for p in doc.pages]


def canvas_pdf(draw, size=(400, 300)) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=size)
    draw(c)
    c.save()
    return buf.getvalue()


def contents(data: bytes, page: int = 0) -> bytes:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        p = pdf.pages[page]
        p.contents_coalesce()
        return p.Contents.read_bytes()


def test_change_a_line(client):
    data = text_pdf("Total due 100\nSecond line")
    r = change(client, data, {"Total due 100": "Total due 250 now"})
    assert r.status_code == 200, r.text
    assert texts(r.content) == ["Total due 250 now\nSecond line"]
    # The old text is gone from the page, not covered up.
    assert b"100" not in contents(r.content)
    # Still in the document's own font.
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        assert {c["fontname"] for c in doc.pages[0].chars} == {"Helvetica"}


def test_delete_a_line(client):
    r = change(client, text_pdf("Secret\nPublic"), {"Secret": ""})
    assert texts(r.content) == ["Public"]


@needs_poppler
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_boxes_cover_the_text_on_rotated_pages(client, rotate):
    data = text_pdf("Hxxxxxxxxxxxx", rotate=rotate)
    (line,) = find_lines(client, data)
    assert line["angle"] == rotate
    img = render(data)
    left, top, right, bottom = ImageChops.invert(img).getbbox()
    w, h = line["w"] * img.width, line["h"] * img.width
    x, y = line["x"] * img.width, line["y"] * img.height
    box = {
        0: (x, y, x + w, y + h),
        90: (x - h, y, x, y + w),
        180: (x - w, y - h, x, y),
        270: (x, y - w, x + h, y),
    }[rotate]
    assert box[0] - 1 <= left and box[1] - 1 <= top and right <= box[2] + 1 and bottom <= box[3] + 1
    r = change(client, data, {"Hxxxxxxxxxxxx": "Hxxxxxxxxxxxy"})
    assert r.status_code == 200, r.text
    assert find_lines(client, r.content)[0]["text"] == "Hxxxxxxxxxxxy"


@needs_poppler
def test_styles_and_everything_else_stay(client):
    def draw(c):
        t = c.beginText(40, 200)
        t.setFont("Helvetica", 14)
        t.textOut("Pay ")
        t.setFont("Helvetica-Bold", 14)
        t.setFillColor(colors.red)
        t.textOut("today")
        t.setFont("Helvetica", 14)
        t.setFillColor(colors.black)
        t.textOut(" please")
        c.drawText(t)
        c.drawString(300, 200, "Next column")
        c.rect(40, 50, 100, 40, fill=1)

    data = canvas_pdf(draw)
    r = change(client, data, {"Pay today please": "Pay us today, please"})
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        chars = doc.pages[0].chars
        bold = "".join(c["text"] for c in chars if c["fontname"] == "Helvetica-Bold")
        assert bold == "today,"
        assert all(
            tuple(c["non_stroking_color"]) == (1, 0, 0)
            for c in chars
            if c["fontname"] == "Helvetica-Bold"
        )
        assert min(c["x0"] for c in chars if c["text"] == "N") == pytest.approx(300)
    before, after = render(data), render(r.content)
    assert before.crop((290, 0, 400, 300)).tobytes() == after.crop((290, 0, 400, 300)).tobytes()
    assert before.crop((0, 120, 400, 300)).tobytes() == after.crop((0, 120, 400, 300)).tobytes()


@pytest.mark.parametrize(("align", "edge"), [("left", "x0"), ("right", "x1")])
def test_alignment_keeps_one_end_in_place(client, align, edge):
    data = text_pdf("1,200.00")
    r = change(client, data, {"1,200.00": "11,234,200.00"}, align=align)
    with pdfplumber.open(io.BytesIO(data)) as a, pdfplumber.open(io.BytesIO(r.content)) as b:
        old, new = a.pages[0].extract_words()[0], b.pages[0].extract_words()[0]
    assert new["text"] == "11,234,200.00"
    assert new[edge] == pytest.approx(old[edge], abs=0.1)


def test_characters_the_font_lacks_use_another_font(client):
    r = change(client, text_pdf("Name: Smith here"), {"Name: Smith here": "Name: Δημήτρης here"})
    if r.status_code == 400:  # no fonts installed on this machine
        assert "No font" in r.json()["detail"]
        pytest.skip("needs fonts-dejavu-core or fonts-liberation")
    assert texts(r.content) == ["Name: Δημήτρης here"]
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        rest = {c["fontname"] for c in doc.pages[0].chars if c["text"] in "Nameher:"}
        assert rest == {"Helvetica"}


def test_unwritable_character_is_explained(client):
    r = change(client, text_pdf("Hello"), {"Hello": "Hello 𓀀"})
    assert r.status_code == 400
    assert "𓀀" in r.json()["detail"]


def test_shared_header_changes_on_one_page_only(client):
    def draw(c):
        c.beginForm("header")
        c.setFont("Helvetica", 12)
        c.drawString(40, 270, "Draft header")
        c.endForm()
        for n in (1, 2):
            c.doForm("header")
            c.drawString(40, 100, f"Body {n}")
            c.showPage()

    r = change(client, canvas_pdf(draw), {"Draft header": "Final header"}, page=2)
    assert r.status_code == 200, r.text
    assert texts(r.content) == ["Draft header\nBody 1", "Final header\nBody 2"]


def test_plain_text_copy_of_old_text_is_dropped(client):
    data = text_pdf("Old words")
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page = pdf.pages[0]
        tag = b"/Span <</MCID 3 /ActualText (Old words)>> BDC\n"
        page.contents_add(pikepdf.Stream(pdf, tag), prepend=True)
        page.contents_add(pikepdf.Stream(pdf, b"\nEMC"))
        buf = io.BytesIO()
        pdf.save(buf)
    out = contents(change(client, buf.getvalue(), {"Old words": "New words"}).content)
    assert b"ActualText" not in out and b"/MCID 3" in out


@needs_poppler
@pytest.mark.parametrize("operator", [b"(One) ' (Two) '", b'1 2 (One) " 1 2 (Two) "'])
def test_next_line_operators(client, operator):
    data = text_pdf("x")
    with pikepdf.open(io.BytesIO(data)) as pdf:
        font = next(iter(pdf.pages[0].Resources.Font.keys())).encode()
        pdf.pages[0].Contents = pikepdf.Stream(
            pdf, b"BT " + font + b" 12 Tf 20 TL 40 200 Td " + operator + b" ET"
        )
        buf = io.BytesIO()
        pdf.save(buf)
    r = change(client, buf.getvalue(), {"One": "Uno"})
    assert [x["text"] for x in find_lines(client, r.content)] == ["Uno", "Two"]
    # "Two", 40 points below where the text starts, hasn't moved.
    below = (0, 125, 400, 300)
    before, after = render(buf.getvalue()).crop(below), render(r.content).crop(below)
    assert ImageChops.invert(before).getbbox()
    assert before.tobytes() == after.tobytes()


def test_invisible_ocr_text_is_not_offered(client):
    def draw(c):
        t = c.beginText(40, 200)
        t.setTextRenderMode(3)
        t.textOut("Recognised text")
        c.drawText(t)

    assert find_lines(client, canvas_pdf(draw)) == []


def test_text_changes_and_added_objects_together(client):
    data = text_pdf("Hello", "Other")
    line = find_lines(client, data, "2")[0]
    assert (line["page"], line["text"]) == (2, "Other")
    objects = [
        {"kind": "text", "page": 2, "x": 0.1, "y": 0.5, "text": "Added"},
        {"kind": "retext", "page": 2, "line": line["line"], "was": "Other", "text": "Changed"},
    ]
    r = client.post(
        "/api/edit",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"objects": json.dumps(objects)},
    )
    assert texts(r.content) == ["Hello", "Changed\nAdded"]


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"was": "Something else"}, "doesn't match"),
        ({"line": 99}, "doesn't match"),
        ({"line": -1}, "line number"),
        ({"line": "0"}, "line number"),
        ({"text": 5}, "'was' and 'text'"),
        ({"align": []}, "alignment"),
        ({"text": "a\x00b"}, "can't be written"),
        ({"page": 7}, "does not exist"),
    ],
)
def test_bad_changes_are_rejected(client, patch, message):
    obj = {"kind": "retext", "page": 1, "line": 0, "was": "Hello", "text": "Bye", **patch}
    r = client.post(
        "/api/edit",
        files={"file": ("doc.pdf", text_pdf("Hello"), "application/pdf")},
        data={"objects": json.dumps([obj])},
    )
    assert r.status_code == 400
    assert message in r.json()["detail"]


def test_longer_text_is_not_mixed_with_a_trailing_space(client):
    r = change(client, text_pdf("Some words "), {"Some words": "Some more words"})
    assert [x["text"] for x in find_lines(client, r.content)] == ["Some more words"]


def test_word_mixing_two_fonts_that_both_lack_a_letter(client):
    def draw(c):
        t = c.beginText(40, 200)
        t.setFont("Helvetica", 14)
        t.textOut("ab")
        t.setFont("Times-Roman", 14)
        t.textOut("cd")
        c.drawText(t)

    r = change(client, canvas_pdf(draw), {"abcd": "aŵbcŵd"})
    assert r.status_code in (200, 400)  # 400 when no fonts are installed
    if r.status_code == 200:
        assert texts(r.content) == ["aŵbcŵd"]


def test_blank_page_has_no_lines(client):
    assert find_lines(client, make_pdf(2)) == []
