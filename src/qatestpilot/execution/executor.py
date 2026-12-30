"""Send the requests of a plan, within limits, and write down what happened."""

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self

import httpx

from qatestpilot.execution.checks import Reply, judge
from qatestpilot.models import (
    RequestRecord,
    ResponseRecord,
    Scenario,
    ScenarioResult,
    Step,
    StepResult,
    Verdict,
)
from qatestpilot.openapi.index import Endpoint, EndpointIndex
from qatestpilot.redaction import Redactor
from qatestpilot.runtime import build_path, build_query, fill, new_variables
from qatestpilot.safety import TargetPolicy

GATED_METHODS = frozenset({"PUT", "PATCH", "DELETE"})
MAX_RESPONSE_BYTES = 1_000_000
MAX_STORED_CHARACTERS = 20_000

# These describe the connection, so a plan does not get to choose them.
_RESERVED_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})


@dataclass(frozen=True)
class Limits:
    """What one run is allowed to do to an API."""

    allow_destructive: bool = False
    max_requests: int = 200
    timeout_seconds: float = 15.0


@dataclass
class _Attempt:
    verdict: Verdict
    steps: list[StepResult] = field(default_factory=list)

    def signature(self) -> tuple[Any, ...]:
        """What has to be the same for a failure to count as reproduced."""
        last = self.steps[-1]
        return (
            self.verdict,
            len(self.steps),
            last.response.status if last.response else None,
            tuple(check.description for check in last.checks if not check.passed),
        )


class Executor:
    """Runs scenarios against one API.

    Args:
        index: The endpoints that steps refer to.
        base_url: Where the API is.
        policy: The hosts this run may talk to.
        limits: What this run may do.
        headers: Credentials to send with every request. They are never stored.
        transport: Replaces the network, for tests and for grading.

    Raises:
        TargetNotAllowedError: If the base URL's host is not approved.
    """

    def __init__(
        self,
        index: EndpointIndex,
        base_url: str,
        policy: TargetPolicy,
        *,
        limits: Limits | None = None,
        headers: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        policy.check(base_url)
        self._index = index
        self._base_url = base_url.rstrip("/")
        self._limits = limits or Limits()
        self._remaining = self._limits.max_requests
        self._redactor = Redactor(headers)
        # Redirects are reported, not followed: they could lead to another host.
        # The environment is ignored, or a proxy or .netrc could change the target.
        self._client = httpx.AsyncClient(
            headers=dict(headers or {}),
            transport=transport,
            timeout=self._limits.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )

    async def __aenter__(self) -> Self:
        """Open the connection pool."""
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close the connection pool."""
        await self._client.aclose()

    async def run_all(
        self,
        scenarios: Iterable[Scenario],
        on_result: Callable[[Scenario, ScenarioResult], None] | None = None,
    ) -> list[ScenarioResult]:
        """Run scenarios one after another, because they share the API's state."""
        results = []
        for scenario in scenarios:
            result = await self.run(scenario)
            results.append(result)
            if on_result is not None:
                on_result(scenario, result)
        return results

    async def run(self, scenario: Scenario) -> ScenarioResult:
        """Run one scenario. A failure is repeated once to see if it holds."""
        if reason := self._reason_to_skip(scenario):
            return ScenarioResult(scenario_id=scenario.id, verdict=Verdict.SKIPPED, reason=reason)
        attempt = await self._attempt(scenario)
        reproduced = None
        if attempt.verdict is not Verdict.PASSED and self._remaining >= len(scenario.steps):
            again = await self._attempt(scenario)
            reproduced = again.signature() == attempt.signature()
        return ScenarioResult(
            scenario_id=scenario.id,
            verdict=attempt.verdict,
            reason=attempt.steps[-1].error,
            steps=attempt.steps,
            reproduced=reproduced,
        )

    def _reason_to_skip(self, scenario: Scenario) -> str | None:
        for step in scenario.steps:
            endpoint = self._index.get(step.operation_id)
            if endpoint is None:
                return f"The specification has no operation {step.operation_id!r}"
            if endpoint.method in GATED_METHODS and not self._limits.allow_destructive:
                return f"{endpoint.method} requests are off. Allow destructive methods to run this"
        if len(scenario.steps) > self._remaining:
            return f"The limit of {self._limits.max_requests} requests was reached"
        return None

    async def _attempt(self, scenario: Scenario) -> _Attempt:
        variables = new_variables()
        attempt = _Attempt(Verdict.PASSED)
        for step in scenario.steps:
            result = await self._run_step(step, variables)
            attempt.steps.append(result)
            if result.error is not None:
                attempt.verdict = Verdict.ERROR
            elif not all(check.passed for check in result.checks):
                attempt.verdict = Verdict.FAILED
            if attempt.verdict is not Verdict.PASSED:
                break  # Later steps build on this one.
        return attempt

    async def _run_step(self, step: Step, variables: dict[str, Any]) -> StepResult:
        endpoint = self._index.get(step.operation_id)
        assert endpoint is not None  # noqa: S101 - _reason_to_skip checked it
        result = StepResult(
            name=step.name,
            operation_id=step.operation_id,
            request=RequestRecord(method=endpoint.method, url=self._base_url + endpoint.path),
        )
        try:
            request = self._build(step, endpoint, variables)
            result.request = self._record_request(request, fill(step.body, variables))
            reply, elapsed_ms = await self._send(request)
            result.response = self._record_response(reply, elapsed_ms)
            result.checks = judge(step, endpoint, reply, variables, self._redactor)
        except TimeoutError:
            result.error = f"No full response within {self._limits.timeout_seconds:g} seconds"
        except KeyError as error:
            result.error = f"The scenario uses {error}, which has no value"
        except Exception as error:
            text = self._redactor.text(str(error)) or "no details"
            result.error = f"{type(error).__name__}: {text}"[:500]
        return result

    def _build(self, step: Step, endpoint: Endpoint, variables: dict[str, Any]) -> httpx.Request:
        body = fill(step.body, variables)
        query: list[tuple[str, str | int | float | bool | None]] = [
            *build_query(fill(step.query, variables))
        ]
        headers = {
            name: str(value)
            for name, value in fill(step.headers, variables).items()
            if name.lower() not in _RESERVED_HEADERS
        }
        return self._client.build_request(
            endpoint.method,
            self._base_url + build_path(endpoint.path, fill(step.path_params, variables)),
            params=query,
            headers=headers,
            json=body,
        )

    async def _send(self, request: httpx.Request) -> tuple[Reply, float]:
        self._remaining -= 1
        started = time.perf_counter()
        async with asyncio.timeout(self._limits.timeout_seconds):
            response = await self._client.send(request, stream=True)
            try:
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ValueError(f"the response is over {MAX_RESPONSE_BYTES:,} bytes")
            finally:
                await response.aclose()
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        text = content.decode(response.encoding or "utf-8", errors="replace")
        return Reply(response.status_code, dict(response.headers), text), elapsed_ms

    def _record_request(self, request: httpx.Request, body: Any) -> RequestRecord:
        return RequestRecord(
            method=request.method,
            url=self._redactor.url(str(request.url)),
            headers=self._redactor.headers(dict(request.headers)),
            body=self._redactor.value(body),
        )

    def _record_response(self, reply: Reply, elapsed_ms: float) -> ResponseRecord:
        is_json, body = reply.json()
        too_long = len(reply.text) > MAX_STORED_CHARACTERS
        if is_json and not too_long:
            shown = self._redactor.value(body)
        elif is_json:
            # Hide secrets before cutting: the cut text can no longer be parsed.
            shown = str(self._redactor.value(body))[:MAX_STORED_CHARACTERS]
        else:
            shown = self._redactor.text(reply.text)[:MAX_STORED_CHARACTERS] or None
        return ResponseRecord(
            status=reply.status,
            headers=self._redactor.headers(reply.headers),
            body=shown,
            truncated=too_long,
            elapsed_ms=elapsed_ms,
        )
