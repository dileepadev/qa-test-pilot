"""The code that generated suites share with the executor."""

from pathlib import Path
from typing import Any

import pytest

from qatestpilot import runtime
from qatestpilot.runtime import (
    build_path,
    build_query,
    fill,
    lookup,
    new_variables,
    parse_path,
    placeholders,
    same_json,
    schema_errors,
)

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


def test_a_placeholder_on_its_own_keeps_its_type() -> None:
    value = {"id": "{{id}}", "path": "/u/{{ id }}", "list": ["{{id}}"], "n": 1}
    assert fill(value, {"id": 7}) == {"id": 7, "path": "/u/7", "list": [7], "n": 1}
    assert placeholders(value) == {"id"}


def test_a_filled_value_is_not_filled_again() -> None:
    assert fill("{{a}} {{b}}", {"a": "{{b}}", "b": "x"}) == "{{b}} x"


def test_unique_differs_every_time() -> None:
    assert new_variables() != new_variables()


@pytest.mark.parametrize(
    ("value", "path"),
    [
        ("../admin", "/u/..%2Fadmin"),
        ("..", "/u/%2E%2E"),
        ("a?b#c", "/u/a%3Fb%23c"),
        (True, "/u/true"),
    ],
)
def test_a_path_parameter_stays_in_its_segment(value: Any, path: str) -> None:
    assert build_path("/u/{id}", {"id": value}) == path


def test_query_values() -> None:
    query = build_query({"a": [1, 2], "b": False, "c": None, "d": ""})
    assert query == [("a", "1"), ("a", "2"), ("b", "false"), ("d", "")]


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        (1, 1.0, True),
        (1, True, False),
        (0, False, False),
        ([1], [True], False),
        ({"a": 1}, {"a": 1, "b": 2}, False),
        ({"a": [None]}, {"a": [None]}, True),
        ("1", 1, False),
        ([1], [1, 2], False),
    ],
)
def test_json_equality(left: Any, right: Any, same: bool) -> None:
    assert same_json(left, right) is same


def test_schema_errors_say_where() -> None:
    schema = {"type": "object", "properties": {"total": {"type": "number"}}}
    assert schema_errors({"total": 1.5}, schema) == []
    assert schema_errors({"total": "1.5"}, schema) == ["$.total: '1.5' is not of type 'number'"]


def test_the_runtime_can_be_copied_out_of_the_package() -> None:
    source = Path(runtime.__file__).read_text("utf-8")
    assert "import qatestpilot" not in source
    assert "from qatestpilot" not in source
