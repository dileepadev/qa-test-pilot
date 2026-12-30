"""A plan and findings for the sample API, written by hand.

They stand in for a model in the demo and in tests, so both work without a key.
They say nothing about how well a real model does.
"""

from collections.abc import Sequence
from importlib import resources
from typing import Any

import yaml

from qatestpilot.models import (
    Finding,
    PlannedScenario,
    Scenario,
    ScenarioResult,
    TokenUsage,
    Verdict,
)
from qatestpilot.openapi import EndpointIndex


class RecordedThinker:
    """Answers from ``recording.yaml`` instead of asking a model."""

    def __init__(self) -> None:
        text = resources.files("qatestpilot.sample").joinpath("recording.yaml").read_text("utf-8")
        self._entries: list[dict[str, Any]] = yaml.safe_load(text)

    async def plan(
        self, index: EndpointIndex, *, max_scenarios: int, allow_destructive: bool
    ) -> tuple[list[Scenario], list[str]]:
        """Return the recorded scenarios."""
        del index, allow_destructive  # A recording cannot react to them.
        return self.scenarios()[:max_scenarios], []

    async def analyse(
        self,
        index: EndpointIndex,
        scenarios: Sequence[Scenario],
        results: Sequence[ScenarioResult],
    ) -> tuple[list[Finding], list[str]]:
        """Return the recorded findings for the scenarios that failed."""
        del index, scenarios
        failed = {item.scenario_id for item in results if item.verdict is Verdict.FAILED}
        recorded = {
            scenario.id: entry.get("finding")
            for scenario, entry in zip(self.scenarios(), self._entries, strict=True)
        }
        findings = [
            Finding.model_validate({"scenario_id": key, **value})
            for key, value in recorded.items()
            if key in failed and value is not None
        ]
        return findings, []

    def used(self) -> TokenUsage:
        """No model was asked, so nothing was used."""
        return TokenUsage()

    def scenarios(self) -> list[Scenario]:
        """Return every recorded scenario."""
        planned = [PlannedScenario.model_validate(entry["scenario"]) for entry in self._entries]
        return [
            Scenario(id=f"S{number:02}", **item.model_dump())
            for number, item in enumerate(planned, start=1)
        ]
