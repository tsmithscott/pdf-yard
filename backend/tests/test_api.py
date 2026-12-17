import io
import zipfile

import pikepdf

from tests.conftest import make_pdf, widths


def pdf_file(name: str, data: bytes):
    return ("files", (name, data, "application/pdf"))


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_merge_keeps_order(client):
    a, b = make_pdf(2, 100), make_pdf(3, 500)
    r = client.post("/api/merge", files=[pdf_file("b.pdf", b), pdf_file("a.pdf", a)])
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert widths(r.content) == [500, 501, 502, 100, 101]


def test_merge_needs_two(client):
    r = client.post("/api/merge", files=[pdf_file("a.pdf", make_pdf(1))])
    assert r.status_code == 400


def test_rejects_non_pdf(client):
    r = client.post(
        "/api/merge", files=[pdf_file("a.pdf", b"hello"), pdf_file("b.pdf", make_pdf(1))]
    )
    assert r.status_code == 400
    assert "not a PDF" in r.json()["detail"]


def test_rejects_encrypted(client):
    pdf = pikepdf.open(io.BytesIO(make_pdf(1)))
    buf = io.BytesIO()
    pdf.save(buf, encryption=pikepdf.Encryption(owner="o", user="secret"))
    r = client.post("/api/rotate", files=[pdf_file("locked.pdf", buf.getvalue())])
    assert r.status_code == 400
    assert "password" in r.json()["detail"]


def split(client, data=None, **form):
    data = data or make_pdf(6)
    return client.post(
        "/api/split",
        files={"file": ("doc.pdf", data, "application/pdf")},
        data={k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in form.items()},
    )


def unzip(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def test_split_ranges_zip(client):
    r = split(client, mode="ranges", ranges="1-2, 5-")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    files = unzip(r.content)
    assert sorted(files) == ["doc_1-2.pdf", "doc_5-6.pdf"]
    assert widths(files["doc_5-6.pdf"]) == [204, 205]


def test_split_ranges_merged(client):
    r = split(client, mode="ranges", ranges="1, 4-5", merge_ranges=True)
    assert r.headers["content-type"] == "application/pdf"
    assert widths(r.content) == [200, 203, 204]


def test_split_every(client):
    files = unzip(split(client, mode="every", every=4).content)
    assert sorted(files) == ["doc_1-4.pdf", "doc_5-6.pdf"]


def test_split_extract(client):
    r = split(client, mode="extract", ranges="6,2")
    assert widths(r.content) == [201, 205]


def test_split_bad_range(client):
    r = split(client, mode="ranges", ranges="4-9")
    assert r.status_code == 400
    assert "outside" in r.json()["detail"]


def rotations(data: bytes) -> list[int]:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return [int(p.obj.get("/Rotate", 0)) for p in pdf.pages]


def test_rotate_all(client):
    r = client.post("/api/rotate", files=[pdf_file("a.pdf", make_pdf(3))], data={"angle": "90"})
    assert r.status_code == 200, r.text
    assert rotations(r.content) == [90, 90, 90]


def test_rotate_selected_counterclockwise(client):
    r = client.post(
        "/api/rotate",
        files=[pdf_file("a.pdf", make_pdf(3))],
        data={"angle": "-90", "pages": "2"},
    )
    assert rotations(r.content) == [0, 270, 0]


def test_rotate_many_files_zip_unique_names(client):
    r = client.post(
        "/api/rotate",
        files=[pdf_file("a.pdf", make_pdf(1)), pdf_file("a.pdf", make_pdf(1))],
        data={"angle": "180"},
    )
    assert sorted(unzip(r.content)) == ["a_rotated (2).pdf", "a_rotated.pdf"]


def test_rotate_bad_angle(client):
    r = client.post("/api/rotate", files=[pdf_file("a.pdf", make_pdf(1))], data={"angle": "45"})
    assert r.status_code == 400
