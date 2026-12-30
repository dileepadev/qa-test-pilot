"""One run, from a specification to findings. Every surface goes through here."""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from pydantic_ai.models import Model

from qatestpilot.agents import Budget, analyse_failures, plan_scenarios, resolve_model
from qatestpilot.execution import Executor, Limits
from qatestpilot.models import (
    Finding,
    Run,
    RunInfo,
    RunStatus,
    Scenario,
    ScenarioResult,
    TokenUsage,
)
from qatestpilot.openapi import EndpointIndex, SpecError, build_index, load_document
from qatestpilot.redaction import Redactor
from qatestpilot.safety import TargetPolicy
from qatestpilot.store import RunStore


class Thinker(Protocol):
    """The two decisions in a run that are not made by code."""

    async def plan(
        self, index: EndpointIndex, *, max_scenarios: int, allow_destructive: bool
    ) -> tuple[list[Scenario], list[str]]:
        """Decide what is worth testing. Also returns notes for the report."""

    async def analyse(
        self,
        index: EndpointIndex,
        scenarios: Sequence[Scenario],
        results: Sequence[ScenarioResult],
    ) -> tuple[list[Finding], list[str]]:
        """Explain the failures. Also returns notes for the report."""

    def used(self) -> TokenUsage:
        """Say what the decisions have cost so far."""


class ModelThinker:
    """Asks a model."""

    def __init__(self, model: Model | str, max_tokens: int) -> None:
        self._name = model
        self._budget = Budget(max_tokens)

    async def plan(
        self, index: EndpointIndex, *, max_scenarios: int, allow_destructive: bool
    ) -> tuple[list[Scenario], list[str]]:
        """Decide what is worth testing."""
        return await plan_scenarios(
            index,
            resolve_model(self._name),
            self._budget,
            max_scenarios=max_scenarios,
            allow_destructive=allow_destructive,
        )

    async def analyse(
        self,
        index: EndpointIndex,
        scenarios: Sequence[Scenario],
        results: Sequence[ScenarioResult],
    ) -> tuple[list[Finding], list[str]]:
        """Explain the failures."""
        model = resolve_model(self._name)
        return await analyse_failures(index, scenarios, results, model, self._budget)

    def used(self) -> TokenUsage:
        """Say what the model calls have used."""
        return self._budget.used()


@dataclass(frozen=True)
class RunRequest:
    """What to test, and what the run may do."""

    source: str
    document: dict[str, Any] | None = None
    base_url: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    limits: Limits = field(default_factory=Limits)
    max_scenarios: int = 40
    transport: httpx.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class Target:
    """An API that is ready to be tested."""

    index: EndpointIndex
    base_url: str


@dataclass(frozen=True)
class Progress:
    """Something worth telling the person who is waiting."""

    stage: str
    message: str


def prepare(request: RunRequest) -> Target:
    """Read the specification and settle where the API is. Sends no other request.

    Raises:
        SpecError: If the specification cannot be used, or no base URL is known.
        TargetNotAllowedError: If the specification or the API is on a host
            that has not been approved.
    """
    policy = TargetPolicy(request.allowed_hosts)
    document = request.document or load_document(request.source, policy)
    index = build_index(document, request.source)
    base_url = request.base_url or index.server_url
    if base_url is None:
        raise SpecError("The specification does not say where the API is. Give a base URL")
    policy.check(base_url)
    return Target(index, base_url.rstrip("/"))


async def execute_run(
    info: RunInfo,
    request: RunRequest,
    thinker: Thinker,
    store: RunStore,
    *,
    target: Target | None = None,
    on_progress: Callable[[Progress], None] = lambda _: None,
) -> Run:
    """Carry out a run, saving each stage as it finishes.

    A run that cannot be carried out ends as ``failed`` with the reason in
    ``info.error``. It does not raise.
    """
    info.status = RunStatus.RUNNING
    store.save_info(info)
    try:
        target = target or await asyncio.to_thread(prepare, request)
        await _stages(info, request, target, thinker, store, on_progress)
        info.status = RunStatus.COMPLETED
    except Exception as error:
        info.status = RunStatus.FAILED
        info.error = Redactor(request.headers).text(str(error) or type(error).__name__)[:1000]
    except BaseException:
        info.status = RunStatus.INTERRUPTED
        info.error = "The run was stopped before it finished"
        raise
    finally:
        info.finished_at = datetime.now(UTC)
        info.usage = thinker.used()
        store.save_info(info)
    return store.get(info.id)


async def _stages(
    info: RunInfo,
    request: RunRequest,
    target: Target,
    thinker: Thinker,
    store: RunStore,
    on_progress: Callable[[Progress], None],
) -> None:
    index = target.index
    info.base_url = target.base_url
    store.save_info(info)
    store.save_index(info.id, index)

    count = len(index.endpoints)
    on_progress(Progress("plan", f"Planning tests for {count} endpoints of {index.title}"))
    scenarios, notes = await thinker.plan(
        index,
        max_scenarios=request.max_scenarios,
        allow_destructive=request.limits.allow_destructive,
    )
    info.notes.extend(notes)
    store.save_scenarios(info.id, scenarios)

    on_progress(Progress("run", f"Running {len(scenarios)} scenarios against {target.base_url}"))

    def report(scenario: Scenario, result: ScenarioResult) -> None:
        text = f"{scenario.id} {result.verdict.value}: {scenario.title}"
        on_progress(Progress("result", text))

    async with Executor(
        index,
        target.base_url,
        TargetPolicy(request.allowed_hosts),
        limits=request.limits,
        headers=request.headers,
        transport=request.transport,
    ) as executor:
        results = await executor.run_all(scenarios, report)
    store.save_results(info.id, results)

    on_progress(Progress("analyse", "Looking into the failures"))
    findings, notes = await thinker.analyse(index, scenarios, results)
    info.notes.extend(notes)
    store.save_findings(info.id, findings)
