"""Runs over HTTP, and the limits a caller cannot lift."""

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from qatestpilot.cli import app as cli
from qatestpilot.config import Settings
from qatestpilot.models import RunInfo, RunOwner, RunStatus
from qatestpilot.sample import load_sample_spec
from qatestpilot.sample.recording import RecordedThinker
from qatestpilot.service import create_service
from qatestpilot.store import SqlRunStore

# Nothing listens on this port, so every request ends as an error.
SPEC = {**load_sample_spec(), "servers": [{"url": "http://127.0.0.1:9"}]}


@pytest.fixture
def store() -> Iterator[SqlRunStore]:
    with SqlRunStore() as store:
        yield store


def client(store: SqlRunStore, thinker: Any = RecordedThinker, **settings: Any) -> TestClient:
    service = create_service(Settings(**settings), store=store, make_thinker=thinker)
    return TestClient(service, base_url="http://localhost")


def wait_for(api: TestClient, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        info: dict[str, Any] = api.get(f"/runs/{run_id}").json()
        if info["status"] not in {"queued", "running"}:
            return info
        time.sleep(0.02)
    pytest.fail("the run did not finish")


def test_a_run_is_accepted_and_finishes_in_the_background(store: SqlRunStore) -> None:
    with client(store) as api:
        accepted = api.post("/runs", json={"spec": SPEC, "headers": {"X-Key": "hunter2-hunter2"}})
        assert accepted.status_code == 202
        run_id = accepted.json()["id"]
        assert accepted.headers["location"] == f"/runs/{run_id}"
        info = wait_for(api, run_id)
        assert info["status"] == "completed", info["error"]
        assert api.get("/runs").json()[0]["id"] == run_id
        report = api.get(f"/runs/{run_id}/report")
        # Nine errors, and the scenario with a DELETE was skipped.
        assert report.json()["summary"]["errors"] == 9
        assert report.json()["summary"]["skipped"] == 1
        assert "hunter2" not in report.text
        assert api.get(f"/runs/{run_id}/report.md").text.startswith("# QA report: Sample Shop")
        assert "conftest.py" in api.get(f"/runs/{run_id}/tests").json()


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"spec_url": "https://example.com/openapi.json"}, 403),
        ({"spec_url": "http://169.254.169.254/latest"}, 403),
        ({"spec": SPEC, "base_url": "https://example.com"}, 403),
        ({"spec": SPEC, "allow_destructive": True}, 403),
        ({"spec_url": "/etc/passwd"}, 422),
        ({"spec_url": "file:///etc/passwd"}, 422),
        ({}, 422),
        ({"spec": SPEC, "spec_url": "http://localhost/"}, 422),
        ({"spec": SPEC, "allowed_hosts": ["example.com"]}, 422),
    ],
)
def test_what_a_caller_cannot_do(store: SqlRunStore, body: dict[str, Any], status: int) -> None:
    with client(store) as api:
        assert api.post("/runs", json=body).status_code == status
        assert api.get("/runs").json() == []


def test_a_server_url_inside_the_specification_is_checked_too(store: SqlRunStore) -> None:
    spec = {**SPEC, "servers": [{"url": "https://example.com"}]}
    with client(store) as api:
        info = wait_for(api, api.post("/runs", json={"spec": spec}).json()["id"])
    assert info["status"] == "failed"
    assert "nobody has approved" in info["error"]


def test_the_operator_can_raise_the_limits_and_caps_requests(store: SqlRunStore) -> None:
    settings: dict[str, Any] = {
        "allowed_hosts": "example.com",
        "service_allow_destructive": True,
        "service_max_requests": 1,
    }
    with client(store, **settings) as api:
        body = {"spec": SPEC, "allow_destructive": True, "max_requests": 10_000}
        run_id = api.post("/runs", json=body).json()["id"]
        wait_for(api, run_id)
        summary = api.get(f"/runs/{run_id}/report").json()["summary"]
    # The first scenario has two steps, which is over the limit already.
    assert summary["errors"] == 1
    assert summary["skipped"] == 9


def test_a_token_protects_everything_but_health(store: SqlRunStore) -> None:
    with client(store, api_token="t0ken") as api:
        assert api.get("/health").status_code == 200
        assert api.get("/runs").status_code == 401
        assert api.post("/runs", json={"spec": SPEC}).status_code == 401
        assert api.get("/runs", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert api.get("/runs", headers={"Authorization": "Bearer t0ken"}).status_code == 200


def test_a_web_page_cannot_reach_a_service_without_a_token(store: SqlRunStore) -> None:
    with client(store) as api:
        assert api.get("/runs", headers={"Host": "evil.example"}).status_code == 400
        # A form can post text without asking first, but not JSON.
        posted = api.post("/runs", content='{"spec_url": "http://localhost/"}')
        assert posted.status_code == 422
        plain = {"Content-Type": "text/plain"}
        posted = api.post("/runs", content='{"spec_url": "http://localhost/"}', headers=plain)
        assert posted.status_code == 422


class SlowThinker(RecordedThinker):
    """Never finishes planning."""

    async def plan(self, *_: Any, **__: Any) -> Any:
        """Wait for longer than any test does."""
        await asyncio.sleep(60)


def test_reports_wait_for_the_run_and_a_shutdown_interrupts_it(store: SqlRunStore) -> None:
    with client(store, SlowThinker, service_concurrency=1) as api:
        ids = [api.post("/runs", json={"spec": SPEC}).json()["id"] for _ in range(2)]
        assert api.get(f"/runs/{ids[0]}/report").status_code == 409
        assert api.get("/runs/nope").status_code == 404
    assert {store.get(run_id).info.status for run_id in ids} == {RunStatus.INTERRUPTED}


def test_too_many_waiting_runs_are_refused(
    store: SqlRunStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("qatestpilot.service.MAX_WAITING_RUNS", 1)
    with client(store, SlowThinker) as api:
        statuses = [api.post("/runs", json={"spec": SPEC}).status_code for _ in range(2)]
    assert statuses == [202, 429]


def test_a_restart_marks_runs_that_a_crash_left_behind(store: SqlRunStore) -> None:
    left = RunInfo(source="s", model="m", owner=RunOwner.SERVICE, status=RunStatus.RUNNING)
    store.save_info(left)
    with client(store) as api:
        assert api.get(f"/runs/{left.id}").json()["status"] == "interrupted"


def test_an_open_address_needs_a_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("QATESTPILOT_API_TOKEN", raising=False)
    result = CliRunner().invoke(cli, ["serve", "--host", "0.0.0.0"])  # noqa: S104
    assert result.exit_code == 2
    assert "QATESTPILOT_API_TOKEN" in result.output
