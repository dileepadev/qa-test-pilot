"""Whole runs: pipeline, report, generated suite, grading and the command line."""

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from tests.helpers import execute, sample_index, scenario
from typer.testing import CliRunner

from qatestpilot.cli import app
from qatestpilot.evals import grade_plan
from qatestpilot.execution import Limits
from qatestpilot.generate import generate_suite
from qatestpilot.models import (
    Classification,
    Finding,
    Level,
    Run,
    RunInfo,
    RunStatus,
    Scenario,
    ScenarioResult,
    Verdict,
)
from qatestpilot.pipeline import ModelThinker, RunRequest, execute_run
from qatestpilot.report import build_report, render_markdown
from qatestpilot.sample import ALL_BUG_IDS, create_sample_app, load_sample_spec
from qatestpilot.sample.recording import RecordedThinker
from qatestpilot.store import SqlRunStore

HOSTILE = "`x` | </td> \x1b[31m\n# h \"\"\" ''' \\ {{unique}} "


def do_run(thinker: Any = None, **changes: Any) -> Run:
    store = SqlRunStore()
    options: dict[str, Any] = {
        "source": "sample",
        "document": load_sample_spec(),
        "limits": Limits(allow_destructive=True),
        "transport": httpx.ASGITransport(app=create_sample_app()),
    }
    request = RunRequest(**(options | changes))
    info = RunInfo(source="sample", model="test")
    run = asyncio.run(execute_run(info, request, thinker or RecordedThinker(), store))
    store.close()
    return run


def made_up_run(
    planned: Scenario, result: ScenarioResult | None = None, finding: Finding | None = None
) -> Run:
    return Run(
        info=RunInfo(source=HOSTILE, model=HOSTILE, base_url="http://localhost:1", error=HOSTILE),
        index=sample_index(),
        scenarios=[planned],
        results=[result or ScenarioResult(scenario_id=planned.id, verdict=Verdict.PASSED)],
        findings=[finding] if finding else [],
    )


def found(classification: Classification, text: str = "t") -> Finding:
    return Finding(
        scenario_id="S01",
        classification=classification,
        severity=Level.HIGH,
        confidence=Level.LOW,
        title=text,
        explanation=text,
        suggestion=text,
    )


# --- The pipeline


def test_a_run_catches_the_duplicate_email_bug() -> None:
    run = do_run()
    assert run.info.status is RunStatus.COMPLETED
    assert run.info.base_url == "http://127.0.0.1:8900"
    titles = {finding.title for finding in run.findings}
    assert "A duplicate email address is accepted" in titles
    assert len(run.findings) == 8


def test_a_model_drives_both_decisions() -> None:
    step = {"name": "n", "operation_id": "listUsers", "query": {"limit": 0}, "expect_status": [422]}
    planned = {"title": "t", "category": "boundary", "rationale": "r", "steps": [step]}
    answers = [
        {"scenarios": [planned]},
        {"findings": [found(Classification.IMPLEMENTATION_BUG).model_dump()]},
    ]

    def reply(_: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse([ToolCallPart(info.output_tools[0].name, answers.pop(0))])

    run = do_run(ModelThinker(FunctionModel(reply), 100_000))
    assert run.results[0].verdict is Verdict.FAILED
    assert run.findings[0].classification is Classification.IMPLEMENTATION_BUG
    assert run.info.usage.requests == 2


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"document": {"openapi": "3.1.0"}}, "no paths"),
        ({"base_url": "https://example.com"}, "nobody has approved"),
        ({"document": {**load_sample_spec(), "servers": []}}, "Give a base URL"),
    ],
)
def test_a_run_that_cannot_start_says_why(changes: dict[str, Any], message: str) -> None:
    run = do_run(**changes)
    assert run.info.status is RunStatus.FAILED
    assert run.info.error is not None
    assert message in run.info.error
    assert run.results == []


def test_a_stopped_run_is_marked_interrupted() -> None:
    class Stopped(RecordedThinker):
        async def plan(self, *_: Any, **__: Any) -> Any:
            raise KeyboardInterrupt

    store = SqlRunStore()
    request = RunRequest(source="s", document=load_sample_spec())
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(execute_run(RunInfo(source="s", model="m"), request, Stopped(), store))
    assert store.recent()[0].status is RunStatus.INTERRUPTED
    store.close()


# --- Grading


def test_the_recorded_plan_finds_every_bug_without_a_false_alarm() -> None:
    grade = asyncio.run(grade_plan(RecordedThinker().scenarios()))
    assert grade.missed == []
    assert grade.false_alarms == []
    assert grade.detected["duplicate-email"] == ["S02"]


def test_a_wrong_scenario_is_a_false_alarm_and_detects_nothing() -> None:
    wrong = scenario({"operation_id": "listUsers", "expect_status": [422]})
    grade = asyncio.run(grade_plan([wrong]))
    assert grade.false_alarms == ["S01"]
    assert grade.detected == {}


# --- The report


def test_the_report_states_results_and_gaps() -> None:
    report = build_report(do_run())
    assert report.summary.model_dump() == {
        "scenarios": 10,
        "passed": 2,
        "failed": 8,
        "errors": 0,
        "skipped": 0,
    }
    coverage = {item.operation_id: item for item in report.coverage}
    assert coverage["getHealth"].requests == 0
    assert coverage["createOrder"].undeclared == [400]
    assert "404" in coverage["getOrder"].not_seen
    text = render_markdown(report)
    assert "Never called: `GET /health`" in text
    assert "**Specification defect** · severity low" in text
    assert "| status is 409 | `[409]` | `201` |" in text


def test_the_json_report_can_be_read_back() -> None:
    report = build_report(do_run())
    data = json.loads(report.model_dump_json())
    assert data["schema_version"] == "1"
    assert type(report).model_validate(data) == report


def test_skipped_scenarios_and_unexplained_failures_are_shown() -> None:
    run = do_run(limits=Limits(allow_destructive=False))
    assert "DELETE requests are off" in render_markdown(build_report(run))
    failing = scenario({"expect_status": [500]})
    [result] = execute(failing)
    text = render_markdown(build_report(made_up_run(failing, result)))
    assert "**Not explained** · happened again: yes" in text


def test_text_from_outside_cannot_break_the_report() -> None:
    failing = scenario({"expect_status": [500], "body": {"a": "```\n# x"}, "name": HOSTILE})
    failing.title = failing.rationale = HOSTILE
    [result] = execute(failing)
    finding = found(Classification.IMPLEMENTATION_BUG, HOSTILE)
    text = render_markdown(build_report(made_up_run(failing, result, finding)))
    assert "\x1b" not in text
    assert "\n# h" not in text
    assert "</td>" not in re.sub(r"`[^\n]*`", "", text)


# --- The generated suite


@pytest.fixture
def servers() -> Iterator[Any]:
    """Serve the sample API over real HTTP."""
    started: list[tuple[uvicorn.Server, threading.Thread]] = []

    def serve(bugs: Any) -> str:
        config = uvicorn.Config(create_sample_app(bugs), port=0, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        started.append((server, thread))
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    yield serve
    for server, thread in started:
        server.should_exit = True
        thread.join(5)


def run_suite(folder: Path, base_url: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(folder)],
        cwd=folder,
        env={**os.environ, "QA_BASE_URL": base_url},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.stdout.strip().splitlines()[-1]


def test_the_suite_agrees_with_the_run(tmp_path: Path, servers: Any) -> None:
    for name, text in generate_suite(do_run()).items():
        (tmp_path / name).write_text(text)
    assert "2 passed, 8 xfailed" in run_suite(tmp_path, servers(ALL_BUG_IDS))
    # When the bugs are fixed, the strict marks fail and ask to be removed.
    assert "8 failed, 2 passed" in run_suite(tmp_path, servers(()))
    # An API that is down is never mistaken for a known bug.
    assert "10 failed" in run_suite(tmp_path, "http://127.0.0.1:9")


def test_the_same_run_gives_the_same_suite() -> None:
    run = do_run()
    assert generate_suite(run) == generate_suite(run)
    assert run.info.id not in "".join(generate_suite(run).values())


def test_text_from_outside_cannot_become_code() -> None:
    value = "x\"\"\"\nimport os'''\\"
    planned = scenario(
        {
            "name": HOSTILE,
            "headers": {"X-A": value, "Host": "evil"},
            "body": {value: [value * 20, None, True, 1.5]},
            "checks": [
                {"kind": "json_equals", "path": "$['a\"b']", "value": value},
                {"kind": "json_exists", "path": "$.a"},
                {"kind": "json_absent", "path": "$.b"},
                {"kind": "header_exists", "path": value},
                {"kind": "matches_schema"},
            ],
        }
    )
    planned.title = planned.rationale = HOSTILE + "\nraise SystemExit"
    code = generate_suite(made_up_run(planned))["test_sample_shop.py"]
    compile(code, "suite", "exec")
    assert "evil" not in code
    assert not re.search(r"^\s*(import os|raise)", code, re.MULTILINE)


@pytest.mark.parametrize(
    ("classification", "reproduced", "marked"),
    [
        (Classification.IMPLEMENTATION_BUG, True, True),
        (Classification.SPECIFICATION_DEFECT, True, True),
        (Classification.IMPLEMENTATION_BUG, False, False),
        (Classification.ENVIRONMENT_PROBLEM, True, False),
    ],
)
def test_only_confirmed_defects_are_marked(
    classification: Classification, reproduced: bool, marked: bool
) -> None:
    result = ScenarioResult(scenario_id="S01", verdict=Verdict.FAILED, reproduced=reproduced)
    code = generate_suite(made_up_run(scenario({}), result, found(classification)))
    assert ("xfail" in code["test_sample_shop.py"]) is marked


@pytest.mark.parametrize(
    ("planned", "result", "finding", "reason"),
    [
        (
            scenario({}),
            ScenarioResult(scenario_id="S01", verdict=Verdict.SKIPPED),
            None,
            "it did not run",
        ),
        (
            scenario({}),
            ScenarioResult(scenario_id="S01", verdict=Verdict.FAILED),
            found(Classification.SCENARIO_DEFECT),
            "the scenario itself was wrong",
        ),
        (scenario({"body": float("nan")}), None, None, "cannot be written as Python"),
        (scenario({"operation_id": "x"}), None, None, "no such operation"),
    ],
)
def test_what_cannot_be_a_test_is_listed(
    planned: Scenario, result: ScenarioResult | None, finding: Finding | None, reason: str
) -> None:
    code = generate_suite(made_up_run(planned, result, finding))["test_sample_shop.py"]
    compile(code, "suite", "exec")
    assert "def test_" not in code
    assert reason in code


# --- The command line


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("QATESTPILOT_ALLOWED_HOSTS", raising=False)

    def call(*arguments: str, **options: Any) -> Any:
        return CliRunner().invoke(app, arguments, **options)

    return call


@pytest.fixture
def spec_file(tmp_path: Path) -> str:
    path = tmp_path / "api.json"
    path.write_text(json.dumps(load_sample_spec()))
    return str(path)


def test_the_demo_writes_everything_and_can_be_graded(cli: Any) -> None:
    result = cli("demo", "--out", "out")
    assert result.exit_code == 1, result.output  # it found problems
    assert "2 passed, 8 failed" in result.output
    assert sorted(path.name for path in Path("out").rglob("*.*")) == [
        "conftest.py",
        "qa_runtime.py",
        "report.json",
        "report.md",
        "test_sample_shop.py",
    ]
    run_id = json.loads(Path("out/report.json").read_text())["run"]["info"]["id"]
    assert run_id in cli("runs").output
    assert cli("export", run_id, "--out", "again").exit_code == 0
    assert Path("again/report.md").read_text() == Path("out/report.md").read_text()
    assert "8 of 8 bugs found, 0 false alarms" in cli("eval", run_id).output


def test_inspect_shows_the_endpoints(cli: Any, spec_file: str) -> None:
    result = cli("inspect", spec_file)
    assert result.exit_code == 0
    assert "Sample Shop: 7 endpoints" in result.output


def test_another_host_has_to_be_confirmed(cli: Any, spec_file: str) -> None:
    options = ("run", spec_file, "--base-url", "https://api.example.com")
    refused = cli(*options, input="n\n")
    assert refused.exit_code == 2
    assert "nobody has approved" in refused.output
    unattended = cli(*options)
    assert unattended.exit_code == 2
    assert "--allow-host api.example.com" in unattended.output


@pytest.mark.parametrize(
    "arguments",
    [
        ("run", "/no/such/file"),
        ("export", "nope"),
        ("run", "x", "--header", "hunter2"),
        ("inspect", "http://user:hunter2@localhost/"),
    ],
)
def test_mistakes_exit_with_2_and_leak_nothing(cli: Any, arguments: tuple[str, ...]) -> None:
    result = cli(*arguments)
    assert result.exit_code == 2
    assert "Error: " in result.output
    assert "hunter2" not in result.output


def test_a_model_that_cannot_be_used_ends_the_run(cli: Any, spec_file: str) -> None:
    result = cli("run", spec_file, "--model", "nonsense:model")
    assert result.exit_code == 2
    assert "Error: " in result.output


def test_version(cli: Any) -> None:
    assert cli("--version").output.startswith("qatestpilot 0.")
