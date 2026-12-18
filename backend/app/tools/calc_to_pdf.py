"""Spreadsheets to PDF through LibreOffice's UNO API, laid out for paper.

`soffice --convert-to pdf` prints a sheet exactly as its page setup says,
which for most spreadsheets means none: columns that don't fit the page
width spill onto extra pages, and text longer than its column is cut off
where the next cell starts. Before exporting, this script:

* widens columns whose text or numbers would otherwise be clipped (never
  narrows one, and ignores text that only spills into empty cells or wraps);
* turns a page style to landscape when its sheets are wider than portrait;
* scales sheets down to one page wide (rows still flow onto further pages).

Sheets whose author already chose a print scale are left as they are.

It imports `uno`, which only the system Python has (Debian/Ubuntu package
python3-uno), so the app runs it as a separate process:

    /usr/bin/python3 calc_to_pdf.py PROFILE_URL OUTDIR SINGLE_PAGE INPUT...

SINGLE_PAGE is 1 to put each sheet on one page. Each INPUT is written to
OUTDIR/<stem>.pdf; an input that fails is reported on stderr and skipped,
and the caller notices the missing output.
"""

import os
import subprocess
import sys
import time
import uuid

import uno
from com.sun.star.beans import PropertyValue
from com.sun.star.connection import NoConnectException
from com.sun.star.table import CellRangeAddress

# Widths are in 1/100 mm. Cap the widening so one long note can't take the page.
MAX_COLUMN_WIDTH = 10_000
CONNECT_TIMEOUT = 60  # seconds for soffice to start listening
TEMP_SHEET = "__pdfyard_measure__"
# com.sun.star.sheet.CellFlags
VALUE, DATETIME, STRING, FORMULA = 1, 2, 4, 16


def props(**values) -> tuple:
    out = []
    for name, value in values.items():
        p = PropertyValue()
        p.Name, p.Value = name, value
        out.append(p)
    return tuple(out)


def start_office(profile_url: str):
    pipe = f"pdfyard-{uuid.uuid4().hex}"
    proc = subprocess.Popen(
        [
            "soffice",
            f"-env:UserInstallation={profile_url}",
            "--headless",
            "--invisible",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--nologo",
            f"--accept=pipe,name={pipe};urp;StarOffice.ComponentContext",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local
    )
    deadline = time.monotonic() + CONNECT_TIMEOUT
    while True:
        try:
            ctx = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
            break
        except NoConnectException:
            if proc.poll() is not None or time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("LibreOffice did not start") from None
            time.sleep(0.1)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    return proc, desktop


def print_columns(sheet) -> tuple[int, int, int] | None:
    """First and last printed column and last used row, or None if empty."""
    cursor = sheet.createCursor()
    cursor.gotoEndOfUsedArea(False)
    used = cursor.getRangeAddress()
    areas = sheet.getPrintAreas()
    if areas:
        return (
            min(a.StartColumn for a in areas),
            max(a.EndColumn for a in areas),
            max(a.EndRow for a in areas),
        )
    if used.EndColumn == 0 and used.EndRow == 0 and not sheet.getCellByPosition(0, 0).String:
        return None
    return 0, used.EndColumn, used.EndRow


def widen_clipped_columns(doc, sheet, first: int, last: int, last_row: int) -> None:
    """Widen columns whose content would be cut off by the next cell.

    LibreOffice's optimal width counts every cell, including a title that
    happily spills across empty neighbours. So measure on a scratch copy of
    the sheet with only the cells that really clip: numbers (shown as ###
    when too narrow), and text whose right neighbour isn't empty or that
    sits in the last printed column. Wrapped and shrink-to-fit cells never
    clip, so they're dropped too."""
    source = sheet.getCellRangeByPosition(0, 0, last, last_row)
    rows = source.getDataArray()
    sheets = doc.Sheets
    sheets.insertNewByName(TEMP_SHEET, sheets.Count)
    temp = sheets.getByName(TEMP_SHEET)
    try:
        temp.copyRange(temp.getCellByPosition(0, 0).getCellAddress(), source.getRangeAddress())
        # Copied formulas would point at the scratch sheet; keep their results.
        temp.getCellRangeByPosition(0, 0, last, last_row).setDataArray(rows)

        drop = []
        temp_index = sheets.Count - 1

        def add(c0, r0, c1, r1):
            a = CellRangeAddress()
            a.Sheet, a.StartColumn, a.StartRow, a.EndColumn, a.EndRow = temp_index, c0, r0, c1, r1
            drop.append(a)

        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if c < first or not isinstance(value, str) or not value or c == last:
                    continue
                if row[c + 1] == "":
                    add(c, r, c, r)  # text that only spills into an empty cell
        ranges = sheet.UniqueCellFormatRanges
        for i in range(ranges.Count):
            group = ranges.getByIndex(i)
            if group.IsTextWrapped or group.ShrinkToFit:
                for a in group.getRangeAddresses():
                    if a.StartColumn <= last and a.StartRow <= last_row:
                        add(
                            a.StartColumn,
                            a.StartRow,
                            min(a.EndColumn, last),
                            min(a.EndRow, last_row),
                        )
        if drop:
            to_clear = doc.createInstance("com.sun.star.sheet.SheetCellRanges")
            to_clear.addRangeAddresses(tuple(drop), False)
            to_clear.clearContents(VALUE | DATETIME | STRING | FORMULA)

        columns, temp_columns = sheet.Columns, temp.Columns
        for c in range(first, last + 1):
            column = columns.getByIndex(c)
            if not column.IsVisible:
                continue
            measure = temp_columns.getByIndex(c)
            measure.OptimalWidth = True
            wanted = min(measure.Width, MAX_COLUMN_WIDTH)
            if wanted > column.Width:
                column.Width = wanted
    finally:
        sheets.removeByName(TEMP_SHEET)


def has_own_scale(style) -> bool:
    return bool(
        style.ScaleToPagesX or style.ScaleToPagesY or style.ScaleToPages or style.PageScale != 100
    )


def fit_to_width(doc) -> None:
    styles = doc.StyleFamilies.getByName("PageStyles")
    widest: dict[str, int] = {}  # page style -> widest printed content
    sheets = doc.Sheets
    for i in range(sheets.Count):
        sheet = sheets.getByIndex(i)
        span = print_columns(sheet)
        if span is None:
            continue
        first, last, last_row = span
        style = styles.getByName(sheet.PageStyle)
        if has_own_scale(style):
            continue
        widen_clipped_columns(doc, sheet, first, last, last_row)
        columns = sheet.Columns
        width = sum(
            columns.getByIndex(c).Width
            for c in range(first, last + 1)
            if columns.getByIndex(c).IsVisible
        )
        if style.PrintHeaders:  # row numbers printed down the left
            width += 1_000
        widest[style.Name] = max(widest.get(style.Name, 0), width)

    for name, width in widest.items():
        style = styles.getByName(name)
        printable = style.Width - style.LeftMargin - style.RightMargin
        if width <= printable:
            continue
        if not style.IsLandscape and style.Width < style.Height:
            style.IsLandscape = True
            style.Width, style.Height = style.Height, style.Width
            printable = style.Width - style.LeftMargin - style.RightMargin
            if width <= printable:
                continue
        style.ScaleToPagesX = 1
        style.ScaleToPagesY = 0  # as many pages tall as it takes


def convert(desktop, path: str, outdir: str, single_page: bool) -> None:
    url = uno.systemPathToFileUrl(os.path.abspath(path))
    # MacroExecutionMode 0: never run macros embedded in an uploaded file.
    doc = desktop.loadComponentFromURL(
        url, "_blank", 0, props(Hidden=True, MacroExecutionMode=0, UpdateDocMode=0)
    )
    if doc is None:
        raise RuntimeError("could not be opened")
    try:
        if not doc.supportsService("com.sun.star.sheet.SpreadsheetDocument"):
            raise RuntimeError("is not a spreadsheet")
        if not single_page:  # one page per sheet sizes the page itself
            fit_to_width(doc)
        filter_data = props(SinglePageSheets=True) if single_page else ()
        stem = os.path.splitext(os.path.basename(path))[0]
        out = uno.systemPathToFileUrl(os.path.join(os.path.abspath(outdir), stem + ".pdf"))
        doc.storeToURL(
            out,
            props(
                FilterName="calc_pdf_Export",
                FilterData=uno.Any("[]com.sun.star.beans.PropertyValue", filter_data),
            ),
        )
    finally:
        doc.close(True)


def main(argv: list[str]) -> int:
    profile_url, outdir, single, *inputs = argv
    proc, desktop = start_office(profile_url)
    try:
        for path in inputs:
            try:
                convert(desktop, path, outdir, single == "1")
            except Exception as e:  # report and carry on with the other files
                print(f"{os.path.basename(path)}: {e}", file=sys.stderr)
    finally:
        try:
            desktop.terminate()
        except Exception:
            pass  # terminate() drops the bridge as LibreOffice exits
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
