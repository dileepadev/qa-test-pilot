"""Decide whether a response is what a step expected."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from qatestpilot.models import Check, CheckResult, Step
from qatestpilot.openapi.index import Endpoint
from qatestpilot.redaction import Redactor
from qatestpilot.runtime import fill, lookup, parse_path, same_json, schema_errors


@dataclass(frozen=True)
class Reply:
    """A response before anything has been hidden or cut short."""

    status: int
    headers: Mapping[str, str]
    text: str

    def json(self) -> tuple[bool, Any]:
        """Return whether the body is JSON, and its value."""
        try:
            return True, json.loads(self.text)
        except (ValueError, RecursionError):
            return False, None


def judge(
    step: Step, endpoint: Endpoint, reply: Reply, variables: dict[str, Any], redactor: Redactor
) -> list[CheckResult]:
    """Check a response, and keep what later steps need from it.

    Captured values are added to ``variables``. The results are safe to store.
    """
    results = [
        CheckResult(
            description=f"status is {' or '.join(map(str, step.expect_status))}",
            passed=reply.status in step.expect_status,
            expected=step.expect_status,
            actual=reply.status,
        )
    ]
    is_json, body = reply.json()
    for check in step.checks:
        if check.kind == "matches_schema":
            results.extend(_check_schema(endpoint, reply.status, is_json, body, redactor))
        elif check.kind == "header_exists":
            name = check.path or ""
            results.append(
                CheckResult(
                    description=f"header {name} exists",
                    passed=name.lower() in {key.lower() for key in reply.headers},
                )
            )
        else:
            results.append(_check_json(check, is_json, body, variables, redactor))
    for capture in step.captures:
        found, value = lookup(body, capture.path) if is_json else (False, None)
        if found:
            variables[capture.name] = value
        else:
            results.append(
                CheckResult(
                    description=f"{capture.path} exists, to be used as {capture.name}",
                    passed=False,
                )
            )
    return results


def _check_schema(
    endpoint: Endpoint, status: int, is_json: bool, body: Any, redactor: Redactor
) -> list[CheckResult]:
    declared = endpoint.response_for(status)
    if declared is None or declared.json_schema is None:
        return []  # The status check already covers an undeclared status.
    errors = schema_errors(body, declared.json_schema) if is_json else ["the body is not JSON"]
    return [
        CheckResult(
            description=f"the body matches the schema declared for {status}",
            passed=not errors,
            actual=[redactor.text(error) for error in errors[:10]] or None,
        )
    ]


def _check_json(
    check: Check, is_json: bool, body: Any, variables: Mapping[str, Any], redactor: Redactor
) -> CheckResult:
    path = check.path or "$"
    found, actual = lookup(body, path) if is_json else (False, None)
    parts = parse_path(path)
    name = str(parts[-1]) if parts else ""
    shown = redactor.value(actual, name)
    if check.kind == "json_exists":
        return CheckResult(description=f"{path} exists", passed=found, actual=shown)
    if check.kind == "json_absent":
        # A body that is not JSON cannot show that something was left out of it.
        return CheckResult(
            description=f"{path} is absent", passed=is_json and not found, actual=shown
        )
    expected = fill(check.value, variables)
    return CheckResult(
        description=f"{path} equals the expected value",
        passed=found and same_json(actual, expected),
        expected=redactor.value(expected, name),
        actual=shown,
    )
