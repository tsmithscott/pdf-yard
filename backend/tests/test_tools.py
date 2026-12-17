"""Stage 2 tools: compress, organize, page numbers, watermark, protect/unlock,
crop, repair, PDF to images and images to PDF."""

import io
import json
import shutil
import subprocess
import zipfile

import pikepdf
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from tests.conftest import make_pdf, widths

needs_gs = pytest.mark.skipif(not shutil.which("gs"), reason="Ghostscript not installed")
needs_poppler = pytest.mark.skipif(not shutil.which("pdftoppm"), reason="Poppler not installed")


def one(name: str, data: bytes, field: str = "file"):
    return {field: (name, data, "application/pdf")}


def form(**values):
    return {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in values.items()}


def text_pdf(pages: int = 2, size=(300, 400), rotate: int = 0, box: tuple | None = None) -> bytes:
    """Pages with a black square at `box` (x0, y0, x1, y1) or a centred label."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=size)
    for n in range(pages):
        if box:
            c.rect(box[0], box[1], box[2] - box[0], box[3] - box[1], fill=1)
        else:
            c.drawCentredString(size[0] / 2, size[1] / 2, f"Body {n + 1}")
        c.showPage()
    c.save()
    if not rotate:
        return buf.getvalue()
    with pikepdf.open(io.BytesIO(buf.getvalue())) as pdf:
        for p in pdf.pages:
            p.rotate(rotate, relative=True)
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def text_of(data: bytes) -> list[str]:
    raw = subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, check=True
    ).stdout.decode()
    return [p.strip() for p in raw.split("\f")[:-1]]


def render(data: bytes, tmp_path, page: int = 1) -> Image.Image:
    src = tmp_path / "render.pdf"
    src.write_bytes(data)
    prefix = tmp_path / "render"
    subprocess.run(
        ["pdftoppm", "-f", str(page), "-l", str(page), "-r", "36", "-singlefile", "-png"]
        + [str(src), str(prefix)],
        check=True,
    )
    return Image.open(f"{prefix}.png").convert("L")


def ink_centre(img: Image.Image) -> tuple[float, float]:
    """Centre of the dark pixels as fractions of width and height (0,0 = top left)."""
    bbox = Image.eval(img, lambda v: 255 if v < 128 else 0).getbbox()
    assert bbox, "nothing was drawn"
    return (bbox[0] + bbox[2]) / 2 / img.width, (bbox[1] + bbox[3]) / 2 / img.height


def unzip(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


# ---- compress ----


def photo_pdf() -> bytes:
    """A PDF holding a large noisy JPEG at high resolution, so there is room to shrink."""
    img = Image.effect_noise((1600, 1600), 60).convert("RGB")
    jpg = io.BytesIO()
    img.save(jpg, "JPEG", quality=95)
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(300, 300))
    from reportlab.lib.utils import ImageReader

    c.drawImage(ImageReader(io.BytesIO(jpg.getvalue())), 0, 0, 300, 300)
    c.showPage()
    c.save()
    return buf.getvalue()


@needs_gs
def test_compress_shrinks(client):
    original = photo_pdf()
    r = client.post(
        "/api/compress",
        files=[("files", ("p.pdf", original, "application/pdf"))],
        data=form(level="extreme"),
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('p_compressed.pdf"')
    assert len(r.content) < len(original) / 3
    assert len(pikepdf.open(io.BytesIO(r.content)).pages) == 1


@needs_gs
def test_compress_never_grows(client):
    original = make_pdf(2)
    r = client.post("/api/compress", files=[("files", ("a.pdf", original, "application/pdf"))])
    assert r.status_code == 200
    assert len(r.content) <= len(original)


# ---- organize ----


def test_organize_reorder_rotate_blank_duplicate(client):
    layout = [{"page": 3}, {"page": None}, {"page": 1, "rotate": 90}, {"page": 3}]
    r = client.post(
        "/api/organize", files=one("d.pdf", make_pdf(3)), data={"layout": json.dumps(layout)}
    )
    assert r.status_code == 200, r.text
    assert widths(r.content) == [202, 202, 200, 202]
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert [int(p.obj.get("/Rotate", 0)) for p in pdf.pages] == [0, 0, 90, 0]


@pytest.mark.parametrize(
    "layout",
    ["not json", "[]", '[{"page": 9}]', '[{"page": 1, "rotate": 45}]', '[{"page": "1"}]'],
)
def test_organize_rejects_bad_layout(client, layout):
    r = client.post("/api/organize", files=one("d.pdf", make_pdf(3)), data={"layout": layout})
    assert r.status_code == 400


# ---- page numbers ----


@needs_poppler
def test_page_numbers_text_and_selection(client):
    r = client.post(
        "/api/page-numbers",
        files=one("d.pdf", text_pdf(3)),
        data=form(pages="2-3", first_number=5, text="Page {n} of {total}"),
    )
    assert r.status_code == 200, r.text
    pages = text_of(r.content)
    assert "Page" not in pages[0]
    assert "Page 5 of 6" in pages[1]
    assert "Page 6 of 6" in pages[2]


@needs_poppler
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_page_numbers_follow_page_rotation(client, rotate, tmp_path):
    """The number sits where the reader sees bottom-right, whatever /Rotate says."""
    blank = make_pdf(1, 500)  # 500 x 300, so a wrong orientation shows
    with pikepdf.open(io.BytesIO(blank)) as pdf:
        pdf.pages[0].rotate(rotate, relative=True)
        buf = io.BytesIO()
        pdf.save(buf)
    r = client.post(
        "/api/page-numbers",
        files=one("d.pdf", buf.getvalue()),
        data=form(position="bottom-right", font_size=40),
    )
    x, y = ink_centre(render(r.content, tmp_path))
    assert x > 0.7 and y > 0.7, (x, y)


def test_page_numbers_requires_placeholder(client):
    r = client.post("/api/page-numbers", files=one("d.pdf", make_pdf(1)), data={"text": "x"})
    assert r.status_code == 400


# ---- watermark ----


@needs_poppler
def test_watermark_text(client):
    r = client.post(
        "/api/watermark",
        files=one("d.pdf", text_pdf(2)),
        data=form(text="CONFIDENTIAL", pages="2", rotation=0, opacity=1, color="#000"),
    )
    assert r.status_code == 200, r.text
    pages = text_of(r.content)
    assert "CONFIDENTIAL" not in pages[0]
    assert "CONFIDENTIAL" in pages[1]
    assert "Body 2" in pages[1]


@needs_poppler
def test_watermark_tiled_under(client, tmp_path):
    r = client.post(
        "/api/watermark",
        files=one("d.pdf", text_pdf(1)),
        data=form(text="DRAFT", tile=True, layer="under", opacity=1, color="#000"),
    )
    assert r.status_code == 200, r.text
    page = render(r.content, tmp_path)
    ink = Image.eval(page, lambda v: 255 if v < 128 else 0).getbbox()
    assert ink[2] - ink[0] > page.width * 0.9 and ink[3] - ink[1] > page.height * 0.9


@needs_poppler
def test_watermark_image(client, tmp_path):
    logo = io.BytesIO()
    Image.new("RGBA", (40, 20), (0, 0, 0, 255)).save(logo, "PNG")
    r = client.post(
        "/api/watermark",
        files={
            "file": ("d.pdf", make_pdf(1, 300), "application/pdf"),
            "image": ("logo.png", logo.getvalue(), "image/png"),
        },
        data=form(opacity=1, rotation=0, position="top-left", scale=0.3),
    )
    assert r.status_code == 200, r.text
    x, y = ink_centre(render(r.content, tmp_path))
    assert x < 0.4 and y < 0.3, (x, y)


def test_watermark_needs_text_or_image(client):
    r = client.post("/api/watermark", files=one("d.pdf", make_pdf(1)))
    assert r.status_code == 400


# ---- protect / unlock ----


def test_protect_then_unlock(client):
    r = client.post(
        "/api/protect",
        files=one("d.pdf", make_pdf(2)),
        data=form(password="s3cret", owner_password="boss", allow_print=False),
    )
    assert r.status_code == 200, r.text
    locked = r.content
    with pytest.raises(pikepdf.PasswordError):
        pikepdf.open(io.BytesIO(locked))
    with pikepdf.open(io.BytesIO(locked), password="s3cret") as pdf:
        assert pdf.encryption.R == 6
        assert not pdf.allow.print_highres

    wrong = client.post("/api/unlock", files=one("d.pdf", locked), data={"password": "nope"})
    assert wrong.status_code == 400
    assert "not correct" in wrong.json()["detail"]

    r = client.post("/api/unlock", files=one("d.pdf", locked), data={"password": "s3cret"})
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert not pdf.is_encrypted
        assert len(pdf.pages) == 2


def test_unlock_owner_only_restrictions_without_password(client):
    pdf = pikepdf.open(io.BytesIO(make_pdf(1)))
    buf = io.BytesIO()
    pdf.save(
        buf,
        encryption=pikepdf.Encryption(owner="o", user="", allow=pikepdf.Permissions(extract=False)),
    )
    r = client.post("/api/unlock", files=one("d.pdf", buf.getvalue()))
    assert r.status_code == 200, r.text
    assert not pikepdf.open(io.BytesIO(r.content)).is_encrypted


def test_unlock_rejects_unprotected(client):
    r = client.post("/api/unlock", files=one("d.pdf", make_pdf(1)))
    assert r.status_code == 400


def test_protect_needs_password(client):
    r = client.post("/api/protect", files=one("d.pdf", make_pdf(1)), data={"password": ""})
    assert r.status_code in (400, 422)


# ---- crop ----


def boxes(data: bytes) -> list[list[float]]:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return [[round(float(v), 1) for v in p.cropbox] for p in pdf.pages]


MM = 72 / 25.4


def test_crop_margins(client):
    r = client.post(
        "/api/crop",
        files=one("d.pdf", make_pdf(2, 300)),
        data=form(top=10, right=0, bottom=0, left=20, pages="2"),
    )
    assert r.status_code == 200, r.text
    b = boxes(r.content)
    assert b[0] == [0, 0, 300, 300]
    assert b[1] == [round(20 * MM, 1), 0, 301, round(300 - 10 * MM, 1)]


def test_crop_margins_follow_rotation(client):
    """On a page shown turned 90°, the visual top is the page's left edge."""
    data = text_pdf(1, size=(300, 400), rotate=90)
    r = client.post("/api/crop", files=one("d.pdf", data), data=form(top=10))
    assert boxes(r.content)[0] == [round(10 * MM, 1), 0, 300, 400]


def test_crop_margins_too_big(client):
    r = client.post("/api/crop", files=one("d.pdf", make_pdf(1)), data=form(left=200))
    assert r.status_code == 400


@needs_gs
def test_crop_auto_trims_whitespace(client):
    data = text_pdf(1, size=(400, 400), box=(100, 150, 200, 250))
    r = client.post("/api/crop", files=one("d.pdf", data), data=form(mode="auto", padding=0))
    assert r.status_code == 200, r.text
    x0, y0, x1, y1 = boxes(r.content)[0]
    assert abs(x0 - 100) < 2 and abs(y0 - 150) < 2 and abs(x1 - 200) < 2 and abs(y1 - 250) < 2


@needs_gs
def test_crop_auto_blank(client):
    r = client.post("/api/crop", files=one("d.pdf", make_pdf(1)), data=form(mode="auto"))
    assert r.status_code == 400


# ---- repair ----


def test_repair_broken_xref(client):
    data = bytearray(text_pdf(2))
    # Point startxref somewhere wrong and cut off the trailer.
    data = bytes(data[: data.rindex(b"startxref")]) + b"startxref\n12345\n%%EOF\n"
    r = client.post("/api/repair", files=[("files", ("bad.pdf", data, "application/pdf"))])
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert len(pdf.pages) == 2


def test_repair_hopeless(client):
    junk = b"%PDF-1.7\n" + b"\x00garbage" * 50
    r = client.post("/api/repair", files=[("files", ("x.pdf", junk, "application/pdf"))])
    assert r.status_code == 400


# ---- PDF to images ----


@needs_poppler
def test_pdf_to_jpg_zip(client):
    r = client.post(
        "/api/pdf-to-images", files=one("doc.pdf", text_pdf(3)), data=form(dpi=72, pages="1,3")
    )
    assert r.status_code == 200, r.text
    files = unzip(r.content)
    assert sorted(files) == ["doc-page-1.jpg", "doc-page-3.jpg"]
    img = Image.open(io.BytesIO(files["doc-page-1.jpg"]))
    assert img.format == "JPEG" and img.size == (300, 400)


@needs_poppler
def test_pdf_to_png_single(client):
    r = client.post(
        "/api/pdf-to-images", files=one("doc.pdf", text_pdf(1)), data=form(format="png", dpi=144)
    )
    assert r.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(r.content)).size == (600, 800)


def test_pdf_extract_images(client):
    r = client.post(
        "/api/pdf-to-images", files=one("p.pdf", photo_pdf()), data=form(mode="extract")
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["content-disposition"].endswith('p-page-1-image-1.jpg"')
    assert Image.open(io.BytesIO(r.content)).size == (1600, 1600)


def test_pdf_extract_none(client):
    r = client.post(
        "/api/pdf-to-images", files=one("p.pdf", make_pdf(1)), data=form(mode="extract")
    )
    assert r.status_code == 400


# ---- images to PDF ----


def image_bytes(fmt: str, size=(200, 100), mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, "red" if mode != "RGBA" else (255, 0, 0, 128)).save(buf, fmt)
    return buf.getvalue()


def img(name: str, data: bytes):
    return ("files", (name, data, "application/octet-stream"))


def test_images_to_pdf_fit(client):
    r = client.post(
        "/api/images-to-pdf",
        files=[
            img("a.jpg", image_bytes("JPEG")),
            img("b.png", image_bytes("PNG", mode="RGBA")),
            img("c.webp", image_bytes("WEBP", size=(50, 80))),
        ],
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('images.pdf"')
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        sizes = [(round(float(p.mediabox[2])), round(float(p.mediabox[3]))) for p in pdf.pages]
    # img2pdf assumes 96 dpi for images without a resolution: 1px = 0.75pt
    assert sizes == [(150, 75), (150, 75), (38, 60)]


def test_images_to_pdf_a4_auto_orientation_separate(client):
    r = client.post(
        "/api/images-to-pdf",
        files=[
            img("wide.jpg", image_bytes("JPEG")),
            img("tall.jpg", image_bytes("JPEG", (50, 80))),
        ],
        data=form(page_size="a4", margin="small", merge=False),
    )
    files = unzip(r.content)
    assert sorted(files) == ["tall.pdf", "wide.pdf"]
    with pikepdf.open(io.BytesIO(files["wide.pdf"])) as pdf:
        assert round(float(pdf.pages[0].mediabox[2])) == 842  # landscape A4
    with pikepdf.open(io.BytesIO(files["tall.pdf"])) as pdf:
        assert round(float(pdf.pages[0].mediabox[2])) == 595


def test_images_to_pdf_rejects_non_image(client):
    r = client.post("/api/images-to-pdf", files=[img("a.jpg", b"not an image")])
    assert r.status_code == 400
    assert "not an image" in r.json()["detail"]


@needs_gs
@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_crop_auto_rotated_page(client, rotate):
    data = text_pdf(1, size=(400, 500), box=(100, 150, 200, 250), rotate=rotate)
    r = client.post("/api/crop", files=one("d.pdf", data), data=form(mode="auto", padding=0))
    x0, y0, x1, y1 = boxes(r.content)[0]
    assert abs(x0 - 100) < 2 and abs(y0 - 150) < 2 and abs(x1 - 200) < 2 and abs(y1 - 250) < 2


@needs_gs
def test_crop_auto_offset_cropbox(client):
    data = text_pdf(1, size=(400, 500), box=(100, 150, 200, 250))
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.pages[0].obj.CropBox = pikepdf.Array([50, 50, 400, 500])
        buf = io.BytesIO()
        pdf.save(buf)
    r = client.post(
        "/api/crop", files=one("d.pdf", buf.getvalue()), data=form(mode="auto", padding=0)
    )
    x0, y0, x1, y1 = boxes(r.content)[0]
    assert abs(x0 - 100) < 2 and abs(y0 - 150) < 2 and abs(x1 - 200) < 2 and abs(y1 - 250) < 2
