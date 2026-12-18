"""Parsing of page selections like "1-3, 5, 8-" (1-based, inclusive)."""


class PageSpecError(ValueError):
    pass


def parse_ranges(spec: str, page_count: int) -> list[list[int]]:
    """Return one list of 0-based page indexes per comma-separated range."""
    ranges: list[list[int]] = []
    for raw in spec.replace(";", ",").split(","):
        part = raw.strip().replace(" ", "")
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            start = _num(a, part) if a else 1
            end = _num(b, part) if b else page_count
        else:
            start = end = _num(part, part)
        if start < 1 or end > page_count or start > end:
            raise PageSpecError(
                f"Range '{part[:40]}' is outside the document (it has {page_count} pages)"
            )
        ranges.append(list(range(start - 1, end)))
    if not ranges:
        raise PageSpecError("No pages selected")
    return ranges


def parse_pages(spec: str, page_count: int) -> list[int]:
    """Flatten a selection to unique 0-based indexes, in document order."""
    return sorted({i for r in parse_ranges(spec, page_count) for i in r})


def _num(text: str, part: str) -> int:
    if not (text.isascii() and text.isdigit()):
        raise PageSpecError(f"'{part[:40]}' is not a valid page range")
    # A page number longer than this can't exist, and int() refuses very long ones.
    return int(text) if len(text) <= 9 else 10**9
