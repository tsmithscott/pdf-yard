"""PDF to Word, Excel and PowerPoint.

Text, fonts, tables and pictures are read with pdfplumber (pdfminer.six), and
written with python-docx, openpyxl and python-pptx:

- Word: text is reflowed into paragraphs (keeping size, bold, italic and
  colour), ruled tables become Word tables and pictures are placed in reading
  order, so the result can be edited like any document.
- Excel: each page becomes a sheet holding the tables found on it.
- PowerPoint: each page becomes a slide. Everything except the text is drawn
  as the slide background and every line of text is an editable text box on
  top, so slides look like the PDF and the words can still be changed.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
from fastapi import HTTPException

from .common import ghostscript, open_pdf, render_dpi, run, select_pages

PT_TO_EMU = 12700
STYLE_KEYS = ("bold", "italic", "size", "color", "font")


# ---------------------------------------------------------------- reading ---


@dataclass
class Run:
    text: str
    bold: bool
    italic: bool
    size: float
    color: str  # RRGGBB
    font: str


@dataclass
class Line:
    x0: float
    x1: float
    top: float
    bottom: float
    runs: list[Run]

    @property
    def size(self) -> float:
        return max((r.size for r in self.runs), default=10)

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass
class Block:
    """Something placed on a page, in reading order by `top`."""

    top: float
    kind: str  # "para", "table" or "image"
    lines: list[Line] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)


def _color(value) -> str:
    """pdfminer colours are gray (1), RGB (3) or CMYK (4) tuples of 0..1."""
    try:
        v = [float(c) for c in (value if isinstance(value, list | tuple) else [value])]
    except (TypeError, ValueError):
        return "000000"
    if len(v) == 1:
        rgb = (v[0],) * 3
    elif len(v) == 3:
        rgb = tuple(v)
    elif len(v) == 4:
        c, m, y, k = v
        rgb = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    else:
        return "000000"
    return "".join(f"{round(min(max(x, 0), 1) * 255):02X}" for x in rgb)


def _font_name(fontname: str) -> str:
    """'ABCDEF+Calibri-BoldItalic' -> 'Calibri'; 'ArialMT' -> 'Arial'."""
    name = fontname.split("+")[-1]
    name = re.split(r"[-,]", name)[0]
    name = re.sub(r"(MT|PS|PSMT)$", "", name)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name) or "Arial"


PRIVATE_USE = re.compile("[\ue000-\uf8ff]")


def _run_from_word(w: dict) -> Run:
    fontname = w.get("fontname", "")
    lower = fontname.lower()
    # Symbol fonts put bullets in the private use area, which shows as boxes
    # in any other font.
    text = PRIVATE_USE.sub("•", w["text"])
    if text != w["text"]:
        fontname = "Arial"
        lower = ""
    return Run(
        text=text,
        bold=any(k in lower for k in ("bold", "black", "heavy", "semibold")),
        italic="italic" in lower or "oblique" in lower,
        size=round(float(w.get("size", 10)) * 2) / 2,
        color=_color(w.get("non_stroking_color")),
        font=_font_name(fontname),
    )


def _inside(obj: dict, boxes: list[tuple[float, float, float, float]]) -> bool:
    cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
    return any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)


def _lines(page, skip: list[tuple[float, float, float, float]]) -> list[Line]:
    """Words grouped into lines, each a list of runs of the same style."""
    words = page.extract_words(
        extra_attrs=["fontname", "size", "non_stroking_color"],
        keep_blank_chars=False,
        use_text_flow=False,
    )
    words = [w for w in words if not _inside(w, skip) and w["text"].strip()]
    words.sort(key=lambda w: (round(w["bottom"]), w["x0"]))
    rows: list[list[dict]] = []
    for w in words:
        if rows:
            last = rows[-1]
            height = max(last[-1]["bottom"] - last[-1]["top"], 1)
            overlaps = min(w["bottom"], last[-1]["bottom"]) - max(w["top"], last[-1]["top"])
            if overlaps > 0.5 * height:
                last.append(w)
                continue
        rows.append([w])

    # Words far apart on one row (columns, table cells) are separate lines.
    split_rows: list[list[dict]] = []
    for row in rows:
        row.sort(key=lambda w: w["x0"])
        current = [row[0]]
        for w in row[1:]:
            if w["x0"] - current[-1]["x1"] > 2 * float(w.get("size", 10)):
                split_rows.append(current)
                current = []
            current.append(w)
        split_rows.append(current)
    rows = split_rows

    lines = []
    for row in rows:
        runs: list[Run] = []
        prev = None
        for w in row:
            run_ = _run_from_word(w)
            gap = w["x0"] - prev["x1"] if prev else 0
            spaced = prev is not None and gap > 0.15 * run_.size
            if runs and all(getattr(runs[-1], k) == getattr(run_, k) for k in STYLE_KEYS):
                runs[-1].text += (" " if spaced else "") + run_.text
            else:
                if spaced:
                    runs[-1].text += " "
                runs.append(run_)
            prev = w
        lines.append(
            Line(
                x0=row[0]["x0"],
                x1=row[-1]["x1"],
                top=min(w["top"] for w in row),
                bottom=max(w["bottom"] for w in row),
                runs=runs,
            )
        )
    return lines


BULLET = re.compile(r"^([•◦▪▫●○■□\-–—*]|\d{1,3}[.)]|[a-z]\))\s")


def _paragraphs(lines: list[Line]) -> list[list[Line]]:
    """Join lines that continue the same paragraph."""
    paras: list[list[Line]] = []
    for line in lines:
        if paras:
            prev = paras[-1][-1]
            gap = line.top - prev.bottom
            same_size = abs(line.size - prev.size) <= 1
            aligned = abs(line.x0 - paras[-1][0].x0) < 2 * line.size or (
                len(paras[-1]) == 1 and abs(line.x0 - prev.x0) < 3 * line.size
            )
            if (
                -0.2 * line.size < gap < 0.7 * line.size
                and same_size
                and aligned
                and not BULLET.match(line.text)
            ):
                paras[-1].append(line)
                continue
        paras.append([line])
    return paras


def _table_settings(strategy: str) -> dict:
    if strategy == "lines":
        return {"vertical_strategy": "lines", "horizontal_strategy": "lines"}
    return {
        "vertical_strategy": "text",
        "horizontal_strategy": "text",
        "min_words_vertical": 3,
        "min_words_horizontal": 2,
    }


def _clean_rows(rows: list[list[str | None]]) -> list[list[str]]:
    cleaned = [[(c or "").strip() for c in row] for row in rows]
    return [row for row in cleaned if any(row)]


def _page_blocks(page) -> list[Block]:
    blocks: list[Block] = []
    tables = page.find_tables(_table_settings("lines"))
    boxes = [t.bbox for t in tables]
    for t in tables:
        rows = _clean_rows(t.extract())
        if rows:
            blocks.append(Block(top=t.bbox[1], kind="table", rows=rows, bbox=t.bbox))
    for img in page.images:
        x0, top = max(img["x0"], 0), max(img["top"], 0)
        x1, bottom = min(img["x1"], page.width), min(img["bottom"], page.height)
        if x1 - x0 >= 12 and bottom - top >= 12:
            blocks.append(Block(top=top, kind="image", bbox=(x0, top, x1, bottom)))
    for para in _paragraphs(_lines(page, boxes)):
        blocks.append(Block(top=para[0].top, kind="para", lines=para))
    blocks.sort(key=lambda b: b.top)
    return blocks


def _open(src: Path, label: str, dpis: dict[int, int] | None = None):
    # Check password and damage with pikepdf first for the usual clear messages.
    with open_pdf(src, label) as pdf:
        if dpis is not None:  # background resolution per page, capped for huge pages
            dpis.update({i: render_dpi(page, 150) for i, page in enumerate(pdf.pages)})
    try:
        return pdfplumber.open(src)
    except Exception as e:
        raise HTTPException(400, f"{label} could not be read. Try Repair PDF first.") from e


def _no_text(label: str) -> HTTPException:
    return HTTPException(
        400, f"{label} has no selectable text. Run OCR PDF on it first, then convert the result."
    )


# ------------------------------------------------------------------ Word ---


def pdf_to_word(src: Path, label: str, out: Path, pages: str = "") -> None:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_BREAK
    from docx.shared import Pt

    with _open(src, label) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        page_blocks = [(pdf.pages[i], _page_blocks(pdf.pages[i])) for i in indexes]
        if not any(b.kind in ("para", "table") for _, bl in page_blocks for b in bl):
            raise _no_text(label)

        sizes: Counter[float] = Counter()
        for _, bl in page_blocks:
            for b in bl:
                for line in b.lines:
                    for r in line.runs:
                        sizes[r.size] += len(r.text)
        body_size = sizes.most_common(1)[0][0] if sizes else 11

        first = page_blocks[0][0]
        width, height = float(first.width), float(first.height)
        xs = [ln.x0 for _, bl in page_blocks for b in bl for ln in b.lines] or [72]
        x1s = [ln.x1 for _, bl in page_blocks for b in bl for ln in b.lines] or [width - 72]
        left = min(max(min(xs) - 2, 18), width / 3)
        right = min(max(width - max(x1s) - 2, 18), width / 3)

        doc = Document()
        section = doc.sections[0]
        section.page_width, section.page_height = Pt(width), Pt(height)
        if width > height:
            section.orientation = WD_ORIENT.LANDSCAPE
        section.left_margin, section.right_margin = Pt(left), Pt(right)
        section.top_margin = section.bottom_margin = Pt(36)
        normal = doc.styles["Normal"]
        normal.font.size = Pt(body_size)
        normal.paragraph_format.space_after = Pt(0)
        content_width = width - left - right

        for n, (page, blocks) in enumerate(page_blocks):
            for k, block in enumerate(blocks):
                next_top = blocks[k + 1].top if k + 1 < len(blocks) else None
                if block.kind == "para":
                    _word_paragraph(doc, block, next_top, left, content_width)
                elif block.kind == "table":
                    cols = max(len(r) for r in block.rows)
                    table = doc.add_table(rows=0, cols=cols)
                    table.style = "Table Grid"
                    table.alignment = WD_TABLE_ALIGNMENT.CENTER
                    table.autofit = False
                    col_width = Pt(min(block.bbox[2] - block.bbox[0], content_width) / cols)
                    for column in table.columns:
                        column.width = col_width
                    for row in block.rows:
                        cells = table.add_row().cells
                        for cell, value in zip(cells, row, strict=False):
                            cell.width = col_width
                            cell.text = value
                    doc.add_paragraph().paragraph_format.space_after = Pt(4)
                else:
                    picture = _crop_image(page, block.bbox)
                    if picture is None:
                        continue
                    w = min(block.bbox[2] - block.bbox[0], content_width)
                    para = doc.add_paragraph()
                    para.paragraph_format.left_indent = Pt(
                        max(0, min(block.bbox[0] - left, content_width - w))
                    )
                    para.add_run().add_picture(picture, width=Pt(w))
            if n + 1 < len(page_blocks):
                doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        doc.save(out)


def _word_paragraph(doc, block: Block, next_top, left: float, content_width: float) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    lines = block.lines
    para = doc.add_paragraph()
    fmt = para.paragraph_format
    mid = left + content_width / 2
    centred = all(
        abs((ln.x0 + ln.x1) / 2 - mid) < 6 and ln.x1 - ln.x0 < 0.85 * content_width for ln in lines
    )
    if centred:
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    else:
        rest = lines[1:] or lines
        indent = max(0.0, min(ln.x0 for ln in rest) - left)
        first = max(0.0, lines[0].x0 - left)
        fmt.left_indent = Pt(indent)
        fmt.first_line_indent = Pt(first - indent)
    if next_top is not None:
        gap = next_top - lines[-1].bottom
        fmt.space_after = Pt(max(0, min(gap - 0.3 * lines[-1].size, 36)))

    for i, line in enumerate(lines):
        runs = list(line.runs)
        if i + 1 < len(lines):
            # Join lines with a space, or glue a word hyphenated across lines.
            last = runs[-1]
            if last.text.endswith("-") and len(last.text) > 1 and last.text[-2].isalpha():
                runs[-1] = Run(**{**last.__dict__, "text": last.text[:-1]})
            else:
                runs[-1] = Run(**{**last.__dict__, "text": last.text + " "})
        for r in runs:
            run_ = para.add_run(r.text)
            run_.bold = r.bold or None
            run_.italic = r.italic or None
            run_.font.size = Pt(r.size)
            run_.font.name = r.font
            if r.color != "000000":
                run_.font.color.rgb = RGBColor.from_string(r.color)


def _crop_image(page, bbox):
    import io

    try:
        img = page.crop(bbox, strict=False).to_image(resolution=200).original
    except Exception:
        return None
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    buf.seek(0)
    return buf


# ----------------------------------------------------------------- Excel ---

NUMBER = re.compile(r"^[-+]?(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?$")


def _cell_value(text: str):
    """Numbers become numbers so they can be summed; everything else stays text."""
    t = text.replace("\n", " ").strip()
    if not t:
        return None, None
    percent = t.endswith("%")
    core = t[:-1].strip() if percent else t
    negative = core.startswith("(") and core.endswith(")")
    if negative:
        core = core[1:-1]
    if core and NUMBER.match(core) and any(ch.isdigit() for ch in core):
        value = float(core.replace(",", ""))
        if negative:
            value = -value
        if percent:
            return value / 100, "0%" if value == int(value) else "0.0%"
        if "," in core:
            return (int(value) if value == int(value) and "." not in core else value), "#,##0"
        return (int(value) if "." not in core else value), None
    return text.strip(), None


def pdf_to_excel(src: Path, label: str, out: Path, pages: str = "") -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    with _open(src, label) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        wb = Workbook()
        wb.remove(wb.active)
        found_text = False
        for i in indexes:
            page = pdf.pages[i]
            tables = [_clean_rows(t) for t in page.extract_tables(_table_settings("lines"))]
            tables = [t for t in tables if t]
            if not tables:
                tables = [_clean_rows(t) for t in page.extract_tables(_table_settings("text"))]
                tables = [t for t in tables if t and max(len(r) for r in t) > 1]
            if not tables:
                text = [ln.text for ln in _lines(page, [])]
                tables = [[[t] for t in text]] if text else []
            ws = wb.create_sheet(f"Page {i + 1}")
            row_no = 1
            for table in tables:
                found_text = True
                for r, row in enumerate(table):
                    for c, text in enumerate(row, 1):
                        value, number_format = _cell_value(text)
                        if value is None:
                            continue
                        cell = ws.cell(row=row_no, column=c, value=value)
                        if number_format:
                            cell.number_format = number_format
                        if "\n" in text:
                            cell.alignment = Alignment(wrap_text=True, vertical="top")
                        if r == 0 and len(table) > 1:
                            cell.font = Font(bold=True)
                    row_no += 1
                row_no += 1  # blank row between tables
            for column in ws.columns:
                longest = max((len(str(c.value or "")) for c in column), default=0)
                ws.column_dimensions[column[0].column_letter].width = min(max(longest + 2, 8), 60)
        if not found_text:
            raise _no_text(label)
        wb.save(out)


# ------------------------------------------------------------ PowerPoint ---


def pdf_to_powerpoint(src: Path, label: str, out: Path, workdir: Path, pages: str = "") -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Pt

    dpis: dict[int, int] = {}
    with _open(src, label, dpis) as pdf:
        indexes = select_pages(pages, len(pdf.pages))
        sizes = [(float(pdf.pages[i].width), float(pdf.pages[i].height)) for i in indexes]
        page_lines = [_lines(pdf.pages[i], []) for i in indexes]

    # Backgrounds: every page drawn without its text, at 150 dpi.
    backgrounds = []
    for i in indexes:
        bg = workdir / f"bg-{i + 1:05d}.png"
        run(
            ghostscript(
                "-sDEVICE=png16m",
                f"-r{dpis[i]}",
                "-dFILTERTEXT",
                "-dTextAlphaBits=4",
                "-dGraphicsAlphaBits=4",
                f"-dFirstPage={i + 1}",
                f"-dLastPage={i + 1}",
                f"-sOutputFile={bg}",
                src,
            ),
            label,
            "Rendering pages",
        )
        backgrounds.append(bg)

    # Slide size from the first page, within PowerPoint's 1 to 56 inch limits.
    slide_w = min(max(sizes[0][0], 72), 4032)
    slide_h = min(max(sizes[0][1], 72), 4032)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(int(slide_w * PT_TO_EMU)), Emu(int(slide_h * PT_TO_EMU))
    blank = prs.slide_layouts[6]

    for (w, h), lines, bg in zip(sizes, page_lines, backgrounds, strict=True):
        slide = prs.slides.add_slide(blank)
        scale = min(slide_w / w, slide_h / h)
        ox, oy = (slide_w - w * scale) / 2, (slide_h - h * scale) / 2

        def emu(points: float) -> Emu:
            return Emu(int(points * PT_TO_EMU))

        if bg.is_file():
            slide.shapes.add_picture(str(bg), emu(ox), emu(oy), emu(w * scale), emu(h * scale))
        for line in lines:
            box = slide.shapes.add_textbox(
                emu(ox + line.x0 * scale),
                emu(oy + line.top * scale - line.size * scale * 0.12),
                emu((line.x1 - line.x0) * scale + line.size * scale),
                emu((line.bottom - line.top) * scale * 1.2),
            )
            frame = box.text_frame
            frame.word_wrap = False
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            para = frame.paragraphs[0]
            for r in line.runs:
                run_ = para.add_run()
                run_.text = r.text
                run_.font.size = Pt(max(r.size * scale, 1))
                run_.font.bold = r.bold
                run_.font.italic = r.italic
                run_.font.name = r.font
                run_.font.color.rgb = RGBColor.from_string(r.color)
    prs.save(out)
