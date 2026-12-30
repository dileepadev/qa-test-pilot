"""Requests, verdicts and limits."""

import json
from typing import Any

import httpx
import pytest
from tests.helpers import execute, sample_index, scenario

from qatestpilot.execution import Executor, Limits
from qatestpilot.models import Verdict
from qatestpilot.redaction import REDACTED
from qatestpilot.safety import TargetNotAllowedError, TargetPolicy

CREATE = {
    "operation_id": "createUser",
    "body": {"email": "{{unique}}@example.com", "name": "Grace"},
    "expect_status": [201],
    "captures": [{"name": "user_id", "path": "$.id"}, {"name": "email", "path": "$.email"}],
}
DUPLICATE = {
    "operation_id": "createUser",
    "body": {"email": "{{email}}", "name": "G"},
    "expect_status": [409],
}


def ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"status": "ok"})


def test_a_captured_value_reaches_the_next_step() -> None:
    read = {
        "operation_id": "getUser",
        "path_params": {"user_id": "{{user_id}}"},
        "checks": [
            {"kind": "json_equals", "path": "$.id", "value": "{{user_id}}"},
            {"kind": "matches_schema"},
        ],
    }
    [result] = execute(scenario(CREATE, read))
    assert result.verdict is Verdict.PASSED
    assert result.reproduced is None
    assert result.steps[1].request.url == "http://localhost:8900/users/3"


def test_the_duplicate_email_bug_is_caught_and_reproduced() -> None:
    [result] = execute(scenario({**CREATE, "captures": []}, CREATE, DUPLICATE))
    assert result.verdict is Verdict.FAILED
    assert result.reproduced is True
    assert result.steps[-1].checks[0].model_dump() == {
        "description": "status is 409",
        "passed": False,
        "expected": [409],
        "actual": 201,
    }


def test_the_same_scenario_passes_without_the_bug() -> None:
    [result] = execute(scenario(CREATE, DUPLICATE), bugs=())
    assert result.verdict is Verdict.PASSED


def test_a_scenario_stops_at_its_first_failure() -> None:
    seen: list[str] = []

    def down(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(503)

    [result] = execute(scenario({}, {"operation_id": "listUsers"}), handler=down)
    assert len(result.steps) == 1
    assert seen == ["/health", "/health"]  # once, and once more to reproduce it


def test_a_failure_that_goes_away_is_not_reproduced() -> None:
    answers = iter([500, 200])
    [result] = execute(scenario({}), handler=lambda _: httpx.Response(next(answers)))
    assert result.verdict is Verdict.FAILED
    assert result.reproduced is False


def test_an_unreachable_api_is_an_error_and_not_a_failure() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    [result] = execute(scenario({}), handler=refuse)
    assert result.verdict is Verdict.ERROR
    assert result.reason == "ConnectError: connection refused"


@pytest.mark.parametrize(
    ("check", "body", "passes"),
    [
        ({"kind": "json_exists", "path": "$.a"}, {"a": None}, True),
        ({"kind": "json_exists", "path": "$.b"}, {"a": 1}, False),
        ({"kind": "json_absent", "path": "$.b"}, {"a": 1}, True),
        ({"kind": "json_absent", "path": "$.a"}, {"a": 1}, False),
        ({"kind": "json_absent", "path": "$.a"}, "<html>", False),
        ({"kind": "json_equals", "path": "$.a", "value": 1}, {"a": True}, False),
        ({"kind": "header_exists", "path": "Content-TYPE"}, {}, True),
        ({"kind": "header_exists", "path": "X-Gone"}, {}, False),
        ({"kind": "matches_schema"}, {"status": "ok"}, True),
        ({"kind": "matches_schema"}, {"status": "bad"}, False),
        ({"kind": "matches_schema"}, "<html>", False),
    ],
)
def test_checks(check: dict[str, Any], body: Any, passes: bool) -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(200, html=body)
            if isinstance(body, str)
            else httpx.Response(200, json=body)
        )

    [result] = execute(scenario({"checks": [check]}), handler=answer)
    assert (result.verdict is Verdict.PASSED) is passes


def test_a_missing_capture_is_a_failure() -> None:
    step = {"captures": [{"name": "id", "path": "$.id"}]}
    [result] = execute(scenario(step, {}), handler=ok)
    assert result.verdict is Verdict.FAILED
    assert result.steps[-1].checks[-1].description == "$.id exists, to be used as id"


# --- Limits


def test_another_host_needs_approval() -> None:
    with pytest.raises(TargetNotAllowedError):
        Executor(sample_index(), "https://api.example.com", TargetPolicy())


def test_destructive_methods_are_off_by_default() -> None:
    def refuse(_: httpx.Request) -> httpx.Response:
        pytest.fail("a request was sent")

    delete = {
        "operation_id": "deleteUser",
        "path_params": {"user_id": 1},
        "expect_status": [204],
    }
    # The step before the DELETE must not run either: it would leave data behind.
    [result] = execute(scenario(CREATE, delete), handler=refuse, limits=Limits())
    assert result.verdict is Verdict.SKIPPED
    assert result.reason is not None
    assert "DELETE" in result.reason


def test_the_request_limit_holds_and_no_scenario_is_cut_in_half() -> None:
    seen: list[httpx.Request] = []

    def count(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok(request)

    pair = scenario({}, {})
    results = execute(pair, pair, handler=count, limits=Limits(max_requests=3))
    assert [result.verdict for result in results] == [Verdict.PASSED, Verdict.SKIPPED]
    assert len(seen) == 2


def test_repeating_a_failure_counts_towards_the_limit() -> None:
    [result] = execute(
        scenario({}), handler=lambda _: httpx.Response(500), limits=Limits(max_requests=1)
    )
    assert result.verdict is Verdict.FAILED
    assert result.reproduced is None


def test_a_redirect_is_reported_and_not_followed() -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "localhost"
        return httpx.Response(302, headers={"location": "https://example.com/"})

    [result] = execute(scenario({}), handler=redirect)
    assert result.steps[0].checks[0].actual == 302


def test_a_huge_response_is_not_read_to_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("qatestpilot.execution.executor.MAX_RESPONSE_BYTES", 10)
    [result] = execute(scenario({}), handler=lambda _: httpx.Response(200, text="x" * 11))
    assert result.verdict is Verdict.ERROR


def test_a_slow_response_times_out() -> None:
    async def body() -> Any:
        import asyncio

        yield b"{"
        await asyncio.sleep(5)

    [result] = execute(
        scenario({}),
        handler=lambda _: httpx.Response(200, content=body()),
        limits=Limits(timeout_seconds=0.05),
    )
    assert result.reason == "No full response within 0.05 seconds"


def test_a_plan_cannot_choose_the_host_header() -> None:
    def inspect(request: httpx.Request) -> httpx.Response:
        assert request.headers["host"] == "localhost:8900"
        assert request.headers["x-own"] == "1"
        return ok(request)

    [result] = execute(scenario({"headers": {"Host": "evil", "X-Own": "1"}}), handler=inspect)
    assert result.verdict is Verdict.PASSED


def test_values_that_cannot_be_sent_are_errors() -> None:
    results = execute(
        scenario({"headers": {"X-Name": "caf\u00e9\u4e2d"}}),
        scenario({"operation_id": "getUser"}),
        scenario({"operation_id": "nope"}),
        handler=ok,
    )
    assert [result.verdict.value for result in results] == ["error", "error", "skipped"]


# --- Records


def test_credentials_are_sent_but_never_recorded() -> None:
    def echo(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer s3cret-value"
        return httpx.Response(
            500, json={"you_sent": "s3cret-value", "access_token": "other"}, headers={"X-A": "1"}
        )

    step = {
        "query": {"q": "s3cret-value"},
        "checks": [{"kind": "json_equals", "path": "$.access_token", "value": "x"}],
    }
    [result] = execute(
        scenario(step), handler=echo, headers={"Authorization": "Bearer s3cret-value"}
    )
    text = result.model_dump_json()
    assert "s3cret" not in text
    assert "other" not in text
    assert text.count(REDACTED) >= 4


def test_a_scenario_can_replace_the_runs_credentials() -> None:
    def inspect(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer wrong"
        return ok(request)

    [result] = execute(
        scenario({"headers": {"authorization": "Bearer wrong"}}),
        handler=inspect,
        headers={"Authorization": "Bearer right-one"},
    )
    assert result.verdict is Verdict.PASSED


def test_a_long_body_is_cut_after_secrets_are_hidden() -> None:
    body = json.dumps({"token": "hide-me", "text": "x" * 30_000})
    [result] = execute(scenario({}), handler=lambda _: httpx.Response(200, text=body))
    response = result.steps[0].response
    assert response is not None
    assert response.truncated
    assert "hide-me" not in response.body
    assert len(response.body) == 20_000
