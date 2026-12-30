"""Paths into a response body."""

from typing import Any

import pytest

from qatestpilot.jsonpath import lookup, parse_path

DOCUMENT = {"items": [{"id": 7, "a.b": None}], "total": 1}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("$", (True, DOCUMENT)),
        ("$.items[0].id", (True, 7)),
        ("items[-1].id", (True, 7)),
        ("$.items[0]['a.b']", (True, None)),
        ("$.items[1].id", (False, None)),
        ("$.items.id", (False, None)),
        ("$.total[0]", (False, None)),
        ("$.missing", (False, None)),
    ],
)
def test_lookup(path: str, expected: tuple[bool, Any]) -> None:
    assert lookup(DOCUMENT, path) == expected


def test_a_top_level_list() -> None:
    assert lookup([1, 2], "[1]") == (True, 2)


@pytest.mark.parametrize("path", ["$..id", "$.items[*]", "$.items[?(@.id)]", "$.", "$.items[0", ""])
def test_anything_beyond_the_subset_is_refused(path: str) -> None:
    with pytest.raises(ValueError, match="is not a path"):
        parse_path(path)
