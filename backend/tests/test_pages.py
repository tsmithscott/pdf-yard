import pytest

from app.pages import PageSpecError, parse_pages, parse_ranges


def test_ranges():
    assert parse_ranges("1-3, 5, 7-", 8) == [[0, 1, 2], [4], [6, 7]]
    assert parse_ranges("-2", 5) == [[0, 1]]


def test_pages_dedup_sorted():
    assert parse_pages("3,1-2,2", 5) == [0, 1, 2]


@pytest.mark.parametrize("spec", ["", "0", "6", "3-2", "a", "1-x"])
def test_invalid(spec):
    with pytest.raises(PageSpecError):
        parse_ranges(spec, 5)
