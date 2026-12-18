"""Edit, sign, redact and compare."""

import io
import json
import shutil
import subprocess

import pdfplumber
import pikepdf
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

needs_poppler = pytest.mark.skipif(not shutil.which("pdftoppm"), reason="needs pdftoppm")


def text_pdf(*pages: str, rotate: int = 0, title: str = "") -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(400, 300))
    if title:
        c.setTitle(title)
    for text in pages:
        c.setFont("Helvetica", 14)
        for n, line in enumerate(text.split("\n")):
            c.drawString(40, 250 - n * 24, line)
        c.showPage()
    c.save()
    if not rotate:
        return buf.getvalue()
    pdf = pikepdf.open(io.BytesIO(buf.getvalue()))
    for p in pdf.pages:
        p.rotate(rotate, relative=False)
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def post_edit(client, data: bytes, objects: list, images=(), endpoint="/api/edit"):
    files = [("file", ("doc.pdf", data, "application/pdf"))]
    files += [("images", (f"i{n}.png", img, "image/png")) for n, img in enumerate(images)]
    return client.post(endpoint, files=files, data={"objects": json.dumps(objects)})


def render(data: bytes, page: int = 1) -> Image.Image:
    out = subprocess.run(
        ["pdftoppm", "-f", str(page), "-l", str(page), "-r", "72", "-png", "-"],
        input=data,
        capture_output=True,
        check=True,
    ).stdout
    return Image.open(io.BytesIO(out)).convert("RGB")


@pytest.mark.parametrize("rotate", [0, 90, 270])
def test_edit_text_lands_where_placed(client, rotate):
    obj = {"page": 1, "kind": "text", "x": 0.5, "y": 0.6, "text": "Hello there", "size": 12}
    r = post_edit(client, text_pdf("Original", rotate=rotate), [obj])
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('doc_edited.pdf"')
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        page = doc.pages[0]
        words = [w for w in page.extract_words() if w["text"] == "Hello"]
        assert words, page.extract_text()
        assert abs(words[0]["x0"] / page.width - 0.5) < 0.02
        assert abs(words[0]["top"] / page.height - 0.6) < 0.03


@needs_poppler
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_shapes_and_annotations_line_up_on_rotated_pages(client, rotate):
    objects = [
        # A real highlight annotation (top-left) and a drawn shape (bottom-right).
        {
            "page": 1,
            "kind": "highlight",
            "x": 0.05,
            "y": 0.05,
            "w": 0.3,
            "h": 0.2,
            "color": "#ff0000",
        },
        {
            "page": 1,
            "kind": "rect",
            "x": 0.6,
            "y": 0.7,
            "w": 0.3,
            "h": 0.2,
            "color": "#0000ff",
            "fill": "#0000ff",
        },
        {"page": 1, "kind": "note", "x": 0.5, "y": 0.05, "text": "Check this"},
    ]
    r = post_edit(client, text_pdf("", rotate=rotate), objects)
    assert r.status_code == 200, r.text
    img = render(r.content)
    w, h = img.size
    assert img.getpixel((int(w * 0.2), int(h * 0.15))) == (255, 0, 0)
    assert img.getpixel((int(w * 0.75), int(h * 0.8))) == (0, 0, 255)
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        kinds = sorted(str(a.Subtype) for a in pdf.pages[0].Annots)
        assert kinds == ["/Highlight", "/Text"]
        note = next(a for a in pdf.pages[0].Annots if a.Subtype == "/Text")
        assert str(note.Contents) == "Check this"


def test_edit_images_lines_and_pen(client):
    png = io.BytesIO()
    Image.new("RGBA", (40, 20), (200, 0, 0, 128)).save(png, "PNG")
    objects = [
        {"page": 2, "kind": "image", "image": 0, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.15},
        {"page": 2, "kind": "arrow", "points": [[0.1, 0.9], [0.5, 0.5]], "width": 3},
        {"page": 1, "kind": "pen", "points": [[0.1, 0.1], [0.2, 0.15], [0.3, 0.1]]},
        {"page": 1, "kind": "whiteout", "x": 0, "y": 0, "w": 1, "h": 0.5},
        {"page": 1, "kind": "ellipse", "x": 0.5, "y": 0.5, "w": 0.2, "h": 0.2, "opacity": 0.5},
        {"page": 1, "kind": "text", "x": 0.1, "y": 0.8, "text": "Ελληνικά ✓", "bold": True},
    ]
    r = post_edit(client, text_pdf("one", "two"), objects, [png.getvalue()], "/api/sign")
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('doc_signed.pdf"')
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert len(pdf.pages) == 2
        assert b"/Image" in r.content
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        assert "Ελληνικά" in doc.pages[0].extract_text()


@pytest.mark.parametrize(
    ("objects", "message"),
    [
        ([{"page": 1, "kind": "bogus"}], "Unknown object kind"),
        ([{"page": 9, "kind": "rect"}], "does not exist"),
        ([{"page": 1, "kind": "image", "image": 0}], "wasn't uploaded"),
        ([{"page": 1, "kind": "line", "points": [[0, 0]]}], "points"),
        ([{"page": 1, "kind": "rect", "color": "red"}], "colour"),
        ([], "Add something"),
    ],
)
def test_edit_rejects_bad_objects(client, objects, message):
    r = post_edit(client, text_pdf("x"), objects)
    assert r.status_code == 400
    assert message in r.json()["detail"]


def test_redact_find(client):
    data = text_pdf("Name: Jane Doe\nAccount 12345678", "Nothing here", "jane doe again")
    r = client.post(
        "/api/redact/find",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"terms": "jane doe\n12345678"},
    )
    assert r.status_code == 200, r.text
    matches = r.json()["matches"]
    assert sorted((m["page"], m["text"].lower()) for m in matches) == [
        (1, "12345678"),
        (1, "jane doe"),
        (3, "jane doe"),
    ]
    first = next(m for m in matches if m["text"] == "Jane Doe")
    assert 0.1 < first["x"] < 0.4 and 0.1 < first["y"] < 0.25


@needs_poppler
def test_redact_removes_text_for_good(client):
    data = text_pdf("Name: Jane Doe\nAccount 12345678", "Public page", title="Secret title")
    found = client.post(
        "/api/redact/find",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"terms": "12345678"},
    ).json()["matches"]
    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"boxes": json.dumps(found), "dpi": "150"},
    )
    assert r.status_code == 200, r.text
    assert b"12345678" not in r.content
    assert b"Secret title" not in r.content
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        assert doc.pages[0].extract_text() == ""  # the whole page is now pixels
        assert "Public page" in doc.pages[1].extract_text()  # untouched pages keep text
        assert (doc.pages[0].width, doc.pages[0].height) == (400, 300)
    img = render(r.content)
    w, h = img.size
    m = found[0]
    assert img.getpixel((int((m["x"] + m["w"] / 2) * w), int((m["y"] + m["h"] / 2) * h))) == (
        0,
        0,
        0,
    )


def _all_text(data: bytes) -> bytes:
    """Every object of a PDF with streams decoded, to search for leftovers."""
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.save(
            out,
            compress_streams=False,
            stream_decode_level=pikepdf.StreamDecodeLevel.all,
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
        )
    return out.getvalue()


@needs_poppler
def test_redact_leaves_nothing_reachable_from_elsewhere(client):
    """Bookmarks, links, named destinations, the structure tree and form
    fields all point at the page; none of them may keep its old content."""
    from pikepdf import Array, Dictionary, Name, String

    pdf = pikepdf.open(io.BytesIO(text_pdf("Account SECRET_CONTENT", "Public page")))
    p1, p2, root = pdf.pages[0].obj, pdf.pages[1].obj, pdf.Root
    outlines = pdf.make_indirect(Dictionary(Type=Name.Outlines, Count=1))
    item = pdf.make_indirect(
        Dictionary(Title=String("Chapter"), Parent=outlines, Dest=Array([p1, Name.Fit]))
    )
    outlines.First = outlines.Last = item
    root.Outlines = outlines
    root.Names = Dictionary(Dests=Dictionary(Names=Array([String("start"), Array([p1, Name.Fit])])))
    elem = pdf.make_indirect(
        Dictionary(Type=Name.StructElem, S=Name.P, Pg=p1, Alt=String("SECRET_ALT"), K=0)
    )
    root.StructTreeRoot = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=Array([elem])))
    root.MarkInfo = Dictionary(Marked=True)
    widget = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Tx,
            T=String("acct"),
            V=String("SECRET_FIELD"),
            Rect=Array([10, 10, 100, 30]),
            P=p1,
        )
    )
    comment = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Text,
            Contents=String("SECRET_NOTE"),
            Rect=Array([0, 0, 9, 9]),
        )
    )
    reply = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Text,
            IRT=comment,
            Contents=String("ok"),
            Rect=Array([0, 0, 9, 9]),
        )
    )
    keep = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Tx,
            T=String("name"),
            V=String("Visible value"),
            Rect=Array([10, 10, 100, 30]),
            P=p2,
        )
    )
    p1.Annots = Array([widget, comment])
    link = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=Array([0, 0, 50, 50]),
            Dest=Array([p1, Name.Fit]),
        )
    )
    p2.Annots = Array([link, reply, keep])
    root.AcroForm = Dictionary(Fields=Array([widget, keep]))
    buf = io.BytesIO()
    pdf.save(buf)

    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", buf.getvalue(), "application/pdf")},
        data={
            "boxes": json.dumps([{"page": 1, "x": 0.05, "y": 0.1, "w": 0.8, "h": 0.1}]),
            "dpi": "150",
        },
    )
    assert r.status_code == 200, r.text
    everything = _all_text(r.content)
    for secret in (b"SECRET_CONTENT", b"SECRET_ALT", b"SECRET_FIELD", b"SECRET_NOTE"):
        assert secret not in everything
    with pikepdf.open(io.BytesIO(r.content)) as out:
        page1 = out.pages[0].obj
        # The bookmark and the link still lead to the (rebuilt) first page.
        assert out.Root.Outlines.First.Dest[0].objgen == page1.objgen
        assert out.pages[1].obj.Annots[0].Dest[0].objgen == page1.objgen
        # The field on the untouched page survives.
        assert [str(f.T) for f in out.Root.AcroForm.Fields] == ["name"]


@needs_poppler
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_redact_find_on_cropped_rotated_pages(client, rotate):
    """Search boxes must land on the text whatever the page's crop box,
    media box origin and rotation, or the text is left showing."""
    pdf = pikepdf.open(io.BytesIO(text_pdf("SECRETWORD")))
    page = pdf.pages[0]
    page.mediabox = [20, 10, 400, 300]
    page.cropbox = [30, 100, 380, 290]
    page.rotate(rotate, relative=False)
    buf = io.BytesIO()
    pdf.save(buf)
    data = buf.getvalue()
    found = client.post(
        "/api/redact/find",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"terms": "secretword"},
    ).json()["matches"]
    assert len(found) == 1
    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={"boxes": json.dumps(found), "dpi": "150"},
    )
    assert r.status_code == 200, r.text
    img = render(r.content).convert("L")
    w, h = img.size
    m = found[0]
    box = (m["x"] * w - 2, m["y"] * h - 2, (m["x"] + m["w"]) * w + 2, (m["y"] + m["h"]) * h + 2)
    stray = [
        (x, y)
        for y in range(h)
        for x in range(w)
        if img.getpixel((x, y)) < 200 and not (box[0] <= x <= box[2] and box[1] <= y <= box[3])
    ]
    assert not stray  # the only dark pixels are the redaction box


@needs_poppler
def test_redact_huge_page_is_capped(client):
    """A 200-inch page at 300 dpi would be 3.6 gigapixels; it must still come
    back redacted at the page's size, just at a lower resolution."""
    pdf = pikepdf.open(io.BytesIO(text_pdf("SECRET_BIG")))
    pdf.pages[0].mediabox = [0, 0, 14400, 14400]
    buf = io.BytesIO()
    pdf.save(buf)
    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", buf.getvalue(), "application/pdf")},
        data={"boxes": json.dumps([{"page": 1, "x": 0, "y": 0, "w": 0.1, "h": 0.1}]), "dpi": "300"},
    )
    assert r.status_code == 200, r.text
    assert b"SECRET_BIG" not in _all_text(r.content)
    with pikepdf.open(io.BytesIO(r.content)) as out:
        assert [float(v) for v in out.pages[0].mediabox] == [0, 0, 14400, 14400]
        # Uncapped, pdftoppm gave up and the page came back as a 1x1 image.
        (image,) = out.pages[0].get_images().values()
        assert 5000 < image.Width <= 7071


def test_redact_rejects_deeply_nested_boxes(client):
    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", text_pdf("x"), "application/pdf")},
        data={"boxes": "[" * 100_000 + "]" * 100_000},
    )
    assert r.status_code == 400


def test_redact_needs_boxes(client):
    r = client.post(
        "/api/redact",
        files={"file": ("doc.pdf", text_pdf("x"), "application/pdf")},
        data={"boxes": "[]"},
    )
    assert r.status_code == 400


@needs_poppler
def test_compare(client):
    a = text_pdf("The quick brown fox\njumps over the dog", "Same page")
    b = text_pdf("The quick red fox\njumps over the lazy dog", "Same page", "A new page")
    r = client.post(
        "/api/compare",
        files=[
            ("files", ("v1.pdf", a, "application/pdf")),
            ("files", ("v2.pdf", b, "application/pdf")),
        ],
    )
    assert r.status_code == 200, r.text
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        assert len(doc.pages) == 1 + 3  # summary + one per page pair
        summary = doc.pages[0].extract_text()
        assert "v1.pdf" in summary and "v2.pdf" in summary
        assert "- brown" in summary
        assert "+ red" in summary
        assert "+ lazy" in summary
        assert "Page count changed from 2 to 3" in summary
        assert "No page here" in doc.pages[3].extract_text()


def test_compare_needs_two(client):
    r = client.post("/api/compare", files=[("files", ("a.pdf", text_pdf("x"), "application/pdf"))])
    assert r.status_code == 400
