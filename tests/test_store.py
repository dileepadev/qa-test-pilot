"""Runs survive being written down."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from qatestpilot.models import (
    Category,
    Classification,
    Finding,
    Level,
    RunInfo,
    RunOwner,
    RunStatus,
    Scenario,
    ScenarioResult,
    Step,
    Verdict,
)
from qatestpilot.openapi import build_index
from qatestpilot.sample import load_sample_spec
from qatestpilot.store import RunNotFoundError, SqlRunStore

SCENARIO = Scenario(
    id="S01",
    title="t",
    category=Category.CONFLICT,
    rationale="r",
    steps=[Step(name="n", operation_id="createUser", body={"a": [None]}, expect_status=[409])],
)
RESULT = ScenarioResult(scenario_id="S01", verdict=Verdict.FAILED, reproduced=True)
FINDING = Finding(
    scenario_id="S01",
    classification=Classification.IMPLEMENTATION_BUG,
    severity=Level.HIGH,
    confidence=Level.HIGH,
    title="t",
    explanation="e",
    suggestion="s",
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlRunStore]:
    store = SqlRunStore(tmp_path / "new" / "runs.db")
    yield store
    store.close()


def run_info(**changes: object) -> RunInfo:
    return RunInfo.model_validate({"source": "api.yaml", "model": "test", **changes})


def test_a_run_comes_back_as_it_was(tmp_path: Path, store: SqlRunStore) -> None:
    info = run_info()
    index = build_index(load_sample_spec())
    store.save_info(info)
    store.save_index(info.id, index)
    store.save_scenarios(info.id, [SCENARIO])
    store.save_results(info.id, [RESULT])
    store.save_findings(info.id, [FINDING])

    again = SqlRunStore(tmp_path / "new" / "runs.db")
    run = again.get(info.id)
    again.close()
    assert (run.info, run.index) == (info, index)
    assert (run.scenarios, run.results, run.findings) == ([SCENARIO], [RESULT], [FINDING])


def test_saving_again_replaces(store: SqlRunStore) -> None:
    info = run_info()
    store.save_info(info)
    store.save_results(info.id, [RESULT, RESULT])
    store.save_results(info.id, [RESULT])
    assert store.get(info.id).results == [RESULT]


def test_updating_a_run_keeps_what_hangs_off_it(store: SqlRunStore) -> None:
    info = run_info()
    store.save_info(info)
    store.save_index(info.id, build_index(load_sample_spec()))
    store.save_scenarios(info.id, [SCENARIO])
    info.status = RunStatus.COMPLETED
    store.save_info(info)
    run = store.get(info.id)
    assert run.info.status is RunStatus.COMPLETED
    assert run.index is not None
    assert run.scenarios == [SCENARIO]


def test_recent_runs_are_newest_first(store: SqlRunStore) -> None:
    start = datetime(2026, 12, 31, tzinfo=UTC)
    for hour in range(3):
        store.save_info(run_info(id=f"r{hour}", created_at=start + timedelta(hours=hour)))
    assert [info.id for info in store.recent(2)] == ["r2", "r1"]


def test_an_unknown_run_is_an_error(store: SqlRunStore) -> None:
    with pytest.raises(RunNotFoundError):
        store.get("nope")
    with pytest.raises(RunNotFoundError):
        store.save_results("nope", [RESULT])


def test_a_restart_gives_up_only_on_the_services_own_unfinished_runs(store: SqlRunStore) -> None:
    store.save_info(run_info(id="cli", status=RunStatus.RUNNING))
    store.save_info(run_info(id="mine", owner=RunOwner.SERVICE, status=RunStatus.RUNNING))
    store.save_info(run_info(id="done", owner=RunOwner.SERVICE, status=RunStatus.COMPLETED))
    assert store.interrupt_unfinished(RunOwner.SERVICE) == 1
    statuses = {info.id: info.status.value for info in store.recent()}
    assert statuses == {"cli": "running", "mine": "interrupted", "done": "completed"}


def test_an_in_memory_store_works_the_same() -> None:
    store = SqlRunStore()
    info = run_info()
    store.save_info(info)
    assert store.get(info.id).info == info
    store.close()
