import io
import os
import tempfile

import pikepdf
import pytest

os.environ.setdefault("PDFYARD_WORK_DIR", tempfile.mkdtemp(prefix="pdfyard-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402


def make_pdf(pages: int, width: int = 200) -> bytes:
    """A PDF whose page N has MediaBox width `width + N` so pages can be told apart."""
    pdf = pikepdf.new()
    for n in range(pages):
        pdf.add_blank_page(page_size=(width + n, 300))
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def widths(data: bytes) -> list[int]:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return [int(p.mediabox[2]) for p in pdf.pages]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_leftovers():
    yield
    leftovers = list(settings.work_dir.glob("job-*"))
    assert leftovers == [], f"scratch folders not cleaned up: {leftovers}"
