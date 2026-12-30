"""What a model may and may not put in a plan."""

from typing import Any

import pytest
from pydantic import ValidationError

from qatestpilot.models import Capture, Check, Step


def step(**changes: Any) -> Step:
    return Step.model_validate({"name": "x", "operation_id": "x", "expect_status": [200]} | changes)


def test_a_body_written_as_json_text_is_unwrapped() -> None:
    assert step(body='{"a": 1}').body == {"a": 1}


@pytest.mark.parametrize("body", ["{not json", "plain text", 5, None])
def test_any_other_body_is_left_alone(body: Any) -> None:
    assert step(body=body).body == body


@pytest.mark.parametrize("statuses", [[], [99], [200, 600]])
def test_a_step_needs_a_real_status(statuses: list[int]) -> None:
    with pytest.raises(ValidationError):
        step(expect_status=statuses)


@pytest.mark.parametrize(
    "check", [{"kind": "json_exists"}, {"kind": "json_equals", "path": "$..a"}]
)
def test_a_check_needs_a_usable_path(check: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Check.model_validate(check)


def test_a_header_name_is_not_a_json_path() -> None:
    assert Check(kind="header_exists", path="X-Rate-Limit").path == "X-Rate-Limit"


@pytest.mark.parametrize(
    "capture", [{"name": "User Id", "path": "$.id"}, {"name": "a", "path": "$.["}]
)
def test_a_capture_needs_a_plain_name_and_a_path(capture: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Capture.model_validate(capture)


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        step(url="http://evil.example")
