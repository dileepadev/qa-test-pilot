"""Grade a plan against the bugs planted in the sample API.

Each scenario runs against the sample API with no bugs, and then once with each bug
alone. If it passes without bugs and fails with one, it detects that one. If it
fails without bugs, it is a false alarm.
"""

import asyncio
from collections.abc import Collection, Sequence

import httpx
from pydantic import BaseModel

from qatestpilot.execution import Executor, Limits
from qatestpilot.models import Scenario, Verdict
from qatestpilot.openapi import build_index
from qatestpilot.safety import TargetPolicy
from qatestpilot.sample import PLANTED_BUGS, create_sample_app, load_sample_spec


class Grade(BaseModel):
    """How well a plan finds the planted bugs."""

    detected: dict[str, list[str]]
    missed: list[str]
    false_alarms: list[str]


async def grade_plan(scenarios: Sequence[Scenario]) -> Grade:
    """Find out which planted bugs a plan detects."""
    clean = await _verdicts(scenarios, ())
    sound = [item for item in scenarios if clean[item.id] is Verdict.PASSED]
    detected: dict[str, list[str]] = {}
    missed: list[str] = []
    for bug in PLANTED_BUGS:
        verdicts = await _verdicts(sound, {bug.id})
        caught = [item.id for item in sound if verdicts[item.id] is Verdict.FAILED]
        if caught:
            detected[bug.id] = caught
        else:
            missed.append(bug.id)
    return Grade(
        detected=detected,
        missed=missed,
        false_alarms=[item.id for item in scenarios if clean[item.id] is not Verdict.PASSED],
    )


async def _verdicts(scenarios: Sequence[Scenario], bugs: Collection[str]) -> dict[str, Verdict]:
    index = build_index(load_sample_spec())

    async def run(scenario: Scenario) -> Verdict:
        # A new API every time, so that no scenario sees what another left behind.
        transport = httpx.ASGITransport(app=create_sample_app(bugs))
        async with Executor(
            index,
            "http://localhost",
            TargetPolicy(),
            limits=Limits(allow_destructive=True),
            transport=transport,
        ) as executor:
            return (await executor.run(scenario)).verdict

    verdicts = await asyncio.gather(*(run(scenario) for scenario in scenarios))
    return {scenario.id: verdict for scenario, verdict in zip(scenarios, verdicts, strict=True)}
