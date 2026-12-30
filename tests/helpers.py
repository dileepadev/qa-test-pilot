"""Shared pieces for tests."""

import asyncio
from collections.abc import Callable, Collection
from typing import Any

import httpx

from qatestpilot.execution import Executor, Limits
from qatestpilot.models import Category, Scenario, ScenarioResult
from qatestpilot.openapi import EndpointIndex, build_index
from qatestpilot.safety import TargetPolicy
from qatestpilot.sample import ALL_BUG_IDS, create_sample_app, load_sample_spec

BASE_URL = "http://localhost:8900"
Handler = Callable[[httpx.Request], httpx.Response]


def sample_index() -> EndpointIndex:
    return build_index(load_sample_spec())


def scenario(*steps: dict[str, Any], scenario_id: str = "S01") -> Scenario:
    return Scenario.model_validate(
        {
            "id": scenario_id,
            "title": "A scenario",
            "category": Category.HAPPY_PATH,
            "rationale": "Because the document says so.",
            "steps": [
                {"name": "step", "operation_id": "getHealth", "expect_status": [200], **step}
                for step in steps
            ],
        }
    )


def execute(
    *scenarios: Scenario,
    handler: Handler | None = None,
    bugs: Collection[str] = ALL_BUG_IDS,
    limits: Limits | None = None,
    headers: dict[str, str] | None = None,
) -> list[ScenarioResult]:
    """Run scenarios against a handler, or against the sample API."""
    transport: httpx.AsyncBaseTransport = (
        httpx.MockTransport(handler)
        if handler is not None
        else httpx.ASGITransport(app=create_sample_app(bugs))
    )

    async def run() -> list[ScenarioResult]:
        async with Executor(
            sample_index(),
            BASE_URL,
            TargetPolicy(),
            limits=limits or Limits(allow_destructive=True),
            headers=headers,
            transport=transport,
        ) as executor:
            return await executor.run_all(scenarios)

    return asyncio.run(run())
