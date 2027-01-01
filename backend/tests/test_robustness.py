"""Bad, odd and hostile input: every tool should answer with a clear 400, never
a crash, and never leave scratch files behind (checked by conftest)."""

import io
import json
import os
import shutil
import time

import pikepdf
import pytest
from PIL import Image

from app.config import settings
from app.jobs import sweep_stale_jobs
from app.pages import PageSpecError, parse_pages
from app.tools.common import MAX_RENDER_PIXELS, page_rotation, render_dpi, visible_box
from app.tools.html import BlockedURL, check_url
from tests.conftest import make_pdf

needs_gs = pytest.mark.skipif(not shutil.which("gs"), reason="Ghostscript not installed")
needs_poppler = pytest.mark.skipif(not shutil.which("pdftoppm"), reason="Poppler not installed")


def save(pdf: pikepdf.Pdf) -> bytes:
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def zero_pages() -> bytes:
    return save(pikepdf.new())


def zero_size_page() -> bytes:
    pdf = pikepdf.open(io.BytesIO(make_pdf(1)))
    pdf.pages[0].obj.MediaBox = pikepdf.Array([0, 0, 0, 0])
    return save(pdf)


def png(mode: str = "RGB", size=(40, 30), fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, 0).save(buf, fmt)
    return buf.getvalue()


# Endpoint, field name, form data: one cheap call per PDF tool.
PDF_TOOLS = [
    ("/api/split", "file", {"mode": "every", "every": "1"}),
    ("/api/rotate", "files", {"angle": "90"}),
    ("/api/organize", "file", {"layout": '[{"page": 1}]'}),
    ("/api/page-numbers", "file", {}),
    ("/api/watermark", "file", {"text": "DRAFT"}),
    ("/api/protect", "file", {"password": "x"}),
    ("/api/crop", "file", {"mode": "margins", "top": "5"}),
    ("/api/pdf-to-word", "file", {}),
    ("/api/pdf-to-excel", "file", {}),
    ("/api/pdf-to-powerpoint", "file", {}),
    ("/api/edit/text", "file", {}),
    ("/api/edit", "file", {"objects": '[{"page": 1, "kind": "note", "x": 0.5, "y": 0.5}]'}),
    ("/api/redact/find", "file", {"terms": "x"}),
]


@pytest.mark.parametrize("endpoint,field,data", PDF_TOOLS)
@pytest.mark.parametrize(
    "make,message", [(zero_pages, "has no pages"), (zero_size_page, "no size")]
)
def test_unusable_pdfs_are_refused_clearly(client, endpoint, field, data, make, message):
    r = client.post(endpoint, files={field: ("bad.pdf", make(), "application/pdf")}, data=data)
    assert r.status_code == 400, r.text
    assert message in r.json()["detail"]


@needs_gs
def test_repair_gives_zero_size_pages_a_size(client):
    r = client.post("/api/repair", files={"files": ("bad.pdf", zero_size_page(), "x")})
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert [float(v) for v in pdf.pages[0].mediabox] == [0, 0, 612, 792]


@pytest.mark.parametrize(
    "endpoint,data",
    [
        ("/api/watermark", {"text": "X", "rotation": "nan"}),
        ("/api/watermark", {"text": "X", "rotation": "inf"}),
        ("/api/crop", {"mode": "margins", "top": "nan"}),
        ("/api/crop", {"mode": "auto", "padding": "inf"}),
    ],
)
def test_nan_and_infinity_are_refused(client, endpoint, data):
    r = client.post(endpoint, files={"file": ("a.pdf", make_pdf(1), "x")}, data=data)
    assert r.status_code == 400, r.text
    assert "must be a number" in r.json()["detail"]


def test_absurd_page_numbers():
    with pytest.raises(PageSpecError):
        parse_pages("1-" + "9" * 5000, 3)
    with pytest.raises(PageSpecError):
        parse_pages("²", 3)  # a digit to str.isdigit(), not to int()
    assert parse_pages("2-", 3) == [1, 2]


@pytest.mark.parametrize("endpoint,field", [("/api/organize", "layout"), ("/api/edit", "objects")])
def test_deeply_nested_json_is_refused(client, endpoint, field):
    nested = "[" * 100_000 + "]" * 100_000
    r = client.post(endpoint, files={"file": ("a.pdf", make_pdf(1), "x")}, data={field: nested})
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("bad", [{"font": ["x"]}, {"kind": ["text"]}, {"kind": {"a": 1}}])
def test_edit_rejects_wrong_types(client, bad):
    obj = {"page": 1, "kind": "text", "text": "hi", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.1, **bad}
    r = client.post(
        "/api/edit",
        files={"file": ("a.pdf", make_pdf(1), "x")},
        data={"objects": json.dumps([obj])},
    )
    assert r.status_code == 400, r.text


def test_inherited_page_attributes_survive_merge(client):
    """Size and rotation set on the page tree (not the page) must not be lost
    when pages are copied into a new PDF."""
    src = pikepdf.new()
    src.add_blank_page(page_size=(100, 100))
    src.Root.Pages.MediaBox = pikepdf.Array([0, 0, 300, 400])
    src.Root.Pages.Rotate = 90
    del src.pages[0].obj["/MediaBox"]
    files = [("files", ("a.pdf", save(src), "x")), ("files", ("b.pdf", make_pdf(1), "x"))]
    r = client.post("/api/merge", files=files)
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert [float(v) for v in pdf.pages[0].mediabox] == [0, 0, 300, 400]
        assert page_rotation(pdf.pages[0]) == 90


def test_odd_rotate_values_count_as_upright():
    pdf = pikepdf.new()
    pdf.add_blank_page()
    page = pdf.pages[0]
    for value, expected in ((45, 0), (-90, 270), (450, 90), (pikepdf.Name.X, 0)):
        page.obj.Rotate = value
        assert page_rotation(page) == expected


def test_rotate_tool_fixes_odd_rotation(client):
    src = pikepdf.open(io.BytesIO(make_pdf(1)))
    src.pages[0].obj.Rotate = 45
    r = client.post("/api/rotate", files={"files": ("a.pdf", save(src), "x")}, data={"angle": "90"})
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert int(pdf.pages[0].obj.Rotate) == 90


def test_visible_box_is_crop_box_clipped_to_page():
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(200, 300))
    page = pdf.pages[0]
    page.obj.CropBox = pikepdf.Array([-50, 10, 1000, 1000])
    assert visible_box(page) == (0, 10, 200, 300)
    page.obj.CropBox = pikepdf.Array([500, 500, 600, 600])  # entirely off the page
    assert visible_box(page) == (0, 0, 200, 300)


def test_render_dpi_is_capped_for_huge_pages():
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.add_blank_page(page_size=(14400, 14400))
    assert render_dpi(pdf.pages[0], 300) == 300
    dpi = render_dpi(pdf.pages[1], 600)
    assert dpi < 600 and (200 * dpi) ** 2 <= MAX_RENDER_PIXELS


@needs_poppler
def test_huge_page_renders_at_lower_resolution(client):
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(14400, 14400))
    r = client.post(
        "/api/pdf-to-images",
        files={"file": ("big.pdf", save(pdf), "x")},
        data={"dpi": "600", "format": "png"},
    )
    assert r.status_code == 200, r.text
    with Image.open(io.BytesIO(r.content)) as img:
        assert 1000 < img.width * img.height <= MAX_RENDER_PIXELS * 1.01


def test_unlock_owner_only_file_ignores_a_typed_password(client):
    src = pikepdf.open(io.BytesIO(make_pdf(1)))
    buf = io.BytesIO()
    src.save(buf, encryption=pikepdf.Encryption(user="", owner="owner", R=6))
    r = client.post(
        "/api/unlock", files={"file": ("a.pdf", buf.getvalue(), "x")}, data={"password": "typo"}
    )
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        assert not pdf.is_encrypted


def test_unlock_asks_for_missing_password(client):
    src = pikepdf.open(io.BytesIO(make_pdf(1)))
    buf = io.BytesIO()
    src.save(buf, encryption=pikepdf.Encryption(user="u", owner="o", R=6))
    r = client.post("/api/unlock", files={"file": ("a.pdf", buf.getvalue(), "x")})
    assert r.status_code == 400
    assert "Enter the password" in r.json()["detail"]


@pytest.mark.parametrize(
    "name,data",
    [
        ("tiny", png(size=(1, 1))),
        ("thin", png(size=(1, 30000))),
        ("16bit-tiff", png("I", fmt="TIFF")),
        ("float-tiff", png("F", fmt="TIFF")),
        ("16bit-png", png("I;16")),
    ],
)
def test_images_to_pdf_accepts_awkward_images(client, name, data):
    r = client.post("/api/images-to-pdf", files={"files": (f"{name}.img", data, "image/png")})
    assert r.status_code == 200, r.text
    with pikepdf.open(io.BytesIO(r.content)) as pdf:
        w, h = (float(v) for v in pdf.pages[0].mediabox[2:])
        assert 3 <= w <= 14400 and 3 <= h <= 14400


@pytest.mark.parametrize(
    "url",
    ["http://a:99999/", "https://javascript:alert(1)", "http://" + "x" * 5000 + ".com/"],
)
def test_check_url_rejects_malformed_addresses(url):
    with pytest.raises(BlockedURL):
        check_url(url, allow_private=False)


def test_html_to_pdf_malformed_url_is_a_400(client):
    r = client.post("/api/html-to-pdf", data={"url": "javascript:alert(1)"})
    assert r.status_code == 400


def test_sweep_removes_only_old_job_folders():
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    old, new = settings.work_dir / "job-old", settings.work_dir / "job-new"
    old.mkdir()
    new.mkdir()
    long_ago = time.time() - 10 * 3600
    os.utime(old, (long_ago, long_ago))
    sweep_stale_jobs(older_than=3600)
    assert not old.exists() and new.exists()
    sweep_stale_jobs()
    assert not new.exists()
