"""Compare two PDFs and produce a report PDF.

Text: the words of both documents are diffed as one sequence (so text that
reflows onto the next page isn't reported as changed), then removed words are
marked red on the original and added words green on the new version.
Visual: each pair of pages is rendered and compared pixel by pixel, and areas
that look different (pictures, drawings, layout) are outlined in orange.

The report starts with a summary of every text change, followed by one page
per page pair showing both versions side by side."""

import difflib
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
from PIL import Image, ImageChops
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from .common import open_pdf, render_dpi, run

RENDER_DPI = 100
CELL = 10  # px; changed pixels are grouped into cells of this size
PIXEL_THRESHOLD = 48  # 0-255 grey difference that counts as a change
MAX_SUMMARY_LINES = 400

RED = (0.86, 0.15, 0.15)
GREEN = (0.13, 0.6, 0.3)
ORANGE = (0.95, 0.55, 0.05)


@dataclass
class Word:
    page: int
    text: str
    x0: float  # fractions of the visual page, top-left origin
    top: float
    x1: float
    bottom: float


@dataclass
class PageInfo:
    width: float  # points
    height: float
    image: Path | None = None


def _words(path: Path) -> tuple[list[Word], list[PageInfo]]:
    words: list[Word] = []
    pages: list[PageInfo] = []
    with pdfplumber.open(path) as doc:
        for n, page in enumerate(doc.pages):
            w, h = float(page.width), float(page.height)
            pages.append(PageInfo(w, h))
            for d in page.extract_words(keep_blank_chars=False, use_text_flow=True):
                words.append(
                    Word(n, d["text"], d["x0"] / w, d["top"] / h, d["x1"] / w, d["bottom"] / h)
                )
    return words, pages


def _render(path: Path, label: str, prefix: Path, pages: list[PageInfo], dpi: int) -> None:
    run(
        ["pdftoppm", "-r", dpi, "-cropbox", "-jpeg", "-jpegopt", "quality=80", path, prefix],
        label,
        "Rendering pages",
    )
    rendered = sorted(
        prefix.parent.glob(prefix.name + "-*.jpg"), key=lambda p: int(p.stem.rsplit("-", 1)[1])
    )
    for info, img in zip(pages, rendered, strict=False):
        info.image = img


def _visual_boxes(a: Path, b: Path) -> list[tuple[float, float, float, float]]:
    """Areas that differ, as (x, y, w, h) fractions of the page."""
    with Image.open(a) as ia, Image.open(b) as ib:
        ga = ia.convert("L")
        gb = ib.convert("L")
        if gb.size != ga.size:
            gb = gb.resize(ga.size)
        diff = ImageChops.difference(ga, gb).point(lambda v: 255 if v > PIXEL_THRESHOLD else 0)
    # A cell is changed if any pixel in it is: averaging a 0/255 image keeps
    # every cell with a changed pixel above zero.
    small = diff.reduce(CELL)
    cols, rows = small.size
    px = small.load()
    changed = {(c, r) for r in range(rows) for c in range(cols) if px[c, r]}
    boxes = []
    while changed:
        stack = [changed.pop()]
        c0 = c1 = stack[0][0]
        r0 = r1 = stack[0][1]
        while stack:
            c, r = stack.pop()
            c0, c1, r0, r1 = min(c0, c), max(c1, c), min(r0, r), max(r1, r)
            # Neighbours up to two cells away join the same area, so a
            # changed word becomes one box rather than one per letter.
            for dc in range(-2, 3):
                for dr in range(-2, 3):
                    n = (c + dc, r + dr)
                    if n in changed:
                        changed.remove(n)
                        stack.append(n)
        boxes.append((c0 / cols, r0 / rows, (c1 + 1 - c0) / cols, (r1 + 1 - r0) / rows))
    return boxes


def compare(a: Path, a_name: str, b: Path, b_name: str, out: Path, workdir: Path) -> dict:
    dpi = RENDER_DPI
    for path, label in ((a, a_name), (b, b_name)):
        with open_pdf(path, label) as pdf:
            # One resolution for the whole report, low enough for the largest page.
            dpi = min([dpi, *(render_dpi(page, RENDER_DPI) for page in pdf.pages)])
    words_a, pages_a = _words(a)
    words_b, pages_b = _words(b)
    _render(a, a_name, workdir / "a", pages_a, dpi)
    _render(b, b_name, workdir / "b", pages_b, dpi)

    removed: list[Word] = []
    added: list[Word] = []
    changes: list[tuple[str, int, str]] = []  # (sign, page, text)
    matcher = difflib.SequenceMatcher(
        None, [w.text for w in words_a], [w.text for w in words_b], autojunk=False
    )
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        gone, new = words_a[i1:i2], words_b[j1:j2]
        removed += gone
        added += new
        if gone:
            changes.append(("−", gone[0].page, " ".join(w.text for w in gone)))
        if new:
            changes.append(("+", new[0].page, " ".join(w.text for w in new)))

    count = max(len(pages_a), len(pages_b))
    visual: dict[int, list[tuple[float, float, float, float]]] = {}
    for i in range(min(len(pages_a), len(pages_b))):
        ia, ib = pages_a[i].image, pages_b[i].image
        if ia and ib:
            visual[i] = _visual_boxes(ia, ib)

    c = Canvas(str(out), pageCompression=1)
    c.setTitle(f"Comparison of {a_name} and {b_name}")
    c.setCreator("PDFYard")
    _summary(c, a_name, b_name, pages_a, pages_b, changes, visual)
    for i in range(count):
        _pair(
            c,
            i,
            pages_a[i] if i < len(pages_a) else None,
            pages_b[i] if i < len(pages_b) else None,
            [w for w in removed if w.page == i],
            [w for w in added if w.page == i],
            visual.get(i, []),
        )
    c.save()
    return {
        "removed": len(removed),
        "added": len(added),
        "pages_with_visual_changes": sum(1 for v in visual.values() if v),
    }


def _summary(c, a_name, b_name, pages_a, pages_b, changes, visual) -> None:
    w, h = A4
    margin = 50
    y = h - margin

    def line(text: str, size: float = 10, color=(0.1, 0.1, 0.1), font="Helvetica", indent=0.0):
        nonlocal y
        for part in simpleSplit(text, font, size, w - 2 * margin - indent) or [""]:
            if y < margin:
                c.showPage()
                y = h - margin
            c.setFont(font, size)
            c.setFillColorRGB(*color)
            c.drawString(margin + indent, y, part)
            y -= size * 1.35

    c.setPageSize(A4)
    line("PDF comparison", 20, font="Helvetica-Bold")
    y -= 6
    line(f"Original: {a_name} ({len(pages_a)} pages)", 10, RED)
    line(f"Changed:  {b_name} ({len(pages_b)} pages)", 10, GREEN)
    y -= 6
    removed_words = sum(len(t.split()) for s, _, t in changes if s == "−")
    added_words = sum(len(t.split()) for s, _, t in changes if s == "+")
    visual_pages = [i + 1 for i, boxes in sorted(visual.items()) if boxes]
    if not changes and not visual_pages and len(pages_a) == len(pages_b):
        line("No differences found.", 12, font="Helvetica-Bold")
    else:
        line(
            f"{removed_words} words removed, {added_words} words added.", 12, font="Helvetica-Bold"
        )
        if visual_pages:
            pages = ", ".join(map(str, visual_pages[:40])) + ("…" if len(visual_pages) > 40 else "")
            line(f"Pages that look different: {pages}", 10)
        if len(pages_a) != len(pages_b):
            line(f"Page count changed from {len(pages_a)} to {len(pages_b)}.", 10)
    if changes:
        y -= 8
        line("Text changes", 13, font="Helvetica-Bold")
        for sign, page, text in changes[:MAX_SUMMARY_LINES]:
            color = RED if sign == "−" else GREEN
            line(f"Page {page + 1}  {'-' if sign == '−' else '+'}  {text[:600]}", 9, color)
        if len(changes) > MAX_SUMMARY_LINES:
            line(
                f"…and {len(changes) - MAX_SUMMARY_LINES} more changes, marked on the pages below.",
                9,
            )
    c.showPage()


def _pair(c, i, pa: PageInfo | None, pb: PageInfo | None, removed, added, boxes) -> None:
    margin, gutter, header = 24, 24, 34
    wa, ha = (pa.width, pa.height) if pa else (pb.width, pb.height)  # type: ignore[union-attr]
    wb, hb = (pb.width, pb.height) if pb else (wa, ha)
    width = margin * 2 + wa + gutter + wb
    height = margin * 2 + header + max(ha, hb)
    c.setPageSize((width, height))
    top = height - margin - header
    c.setFont("Helvetica-Bold", 12)
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.drawString(margin, height - margin - 14, f"Page {i + 1}")
    c.setFont("Helvetica", 9)
    note = f"{len(removed)} words removed, {len(added)} added"
    if boxes:
        note += f", {len(boxes)} area{'s' if len(boxes) > 1 else ''} look different"
    c.drawRightString(width - margin, height - margin - 14, note)
    c.setFillColorRGB(*RED)
    c.drawString(margin + 70, height - margin - 14, "Original")
    c.setFillColorRGB(*GREEN)
    c.drawString(margin + wa + gutter, height - margin - 14, "Changed")

    for info, x0, words, color in (
        (pa, margin, removed, RED),
        (pb, margin + wa + gutter, added, GREEN),
    ):
        if info is None:
            c.setFillColorRGB(0.92, 0.92, 0.92)
            c.rect(x0, top - ha, wa, ha, stroke=0, fill=1)
            c.setFillColorRGB(0.4, 0.4, 0.4)
            c.setFont("Helvetica", 12)
            c.drawCentredString(x0 + wa / 2, top - ha / 2, "No page here")
            continue
        pw, ph = info.width, info.height
        if info.image:
            c.drawImage(str(info.image), x0, top - ph, pw, ph)
        c.setStrokeColorRGB(0.75, 0.75, 0.75)
        c.setLineWidth(0.5)
        c.rect(x0, top - ph, pw, ph, stroke=1, fill=0)
        c.saveState()
        c.setFillColorRGB(*color)
        c.setFillAlpha(0.3)
        c.setStrokeColorRGB(*color)
        c.setLineWidth(0.8)
        for wd in words:
            c.rect(
                x0 + wd.x0 * pw - 1,
                top - wd.bottom * ph - 1,
                (wd.x1 - wd.x0) * pw + 2,
                (wd.bottom - wd.top) * ph + 2,
                stroke=1,
                fill=1,
            )
        c.restoreState()
        c.saveState()
        c.setStrokeColorRGB(*ORANGE)
        c.setLineWidth(1.2)
        c.setDash(4, 2)
        for bx, by, bw, bh in boxes:
            c.rect(
                x0 + bx * pw - 2,
                top - (by + bh) * ph - 2,
                bw * pw + 4,
                bh * ph + 4,
                stroke=1,
                fill=0,
            )
        c.restoreState()
    c.showPage()
