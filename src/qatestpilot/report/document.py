"""The report as data. This is also the JSON report."""

from typing import Literal

from qatestpilot.models import Model, Run, Verdict


class Summary(Model):
    """The run in numbers."""

    scenarios: int
    passed: int
    failed: int
    errors: int
    skipped: int


class EndpointCoverage(Model):
    """Which of an endpoint's declared responses were actually seen."""

    operation_id: str
    method: str
    path: str
    requests: int
    seen: list[str]
    not_seen: list[str]
    undeclared: list[int]


class Report(Model):
    """A finished run, with its totals and what it did not cover.

    ``schema_version`` changes when a field is removed or changes meaning, not
    when one is added.
    """

    schema_version: Literal["1"] = "1"
    summary: Summary
    coverage: list[EndpointCoverage]
    run: Run


def build_report(run: Run) -> Report:
    """Work out the totals and the coverage of a run."""
    verdicts = [result.verdict for result in run.results]
    return Report(
        summary=Summary(
            scenarios=len(run.scenarios),
            passed=verdicts.count(Verdict.PASSED),
            failed=verdicts.count(Verdict.FAILED),
            errors=verdicts.count(Verdict.ERROR),
            skipped=verdicts.count(Verdict.SKIPPED),
        ),
        coverage=_coverage(run),
        run=run,
    )


def _coverage(run: Run) -> list[EndpointCoverage]:
    statuses: dict[str, list[int]] = {}
    for result in run.results:
        for step in result.steps:
            if step.response is not None:
                statuses.setdefault(step.operation_id, []).append(step.response.status)

    coverage = []
    for endpoint in run.index.endpoints if run.index else []:
        observed = statuses.get(endpoint.operation_id, [])
        seen: set[str] = set()
        undeclared: set[int] = set()
        for status in observed:
            declared = endpoint.response_for(status)
            if declared is None:
                undeclared.add(status)
            else:
                seen |= {key for key, value in endpoint.responses.items() if value is declared}
        coverage.append(
            EndpointCoverage(
                operation_id=endpoint.operation_id,
                method=endpoint.method,
                path=endpoint.path,
                requests=len(observed),
                seen=[key for key in endpoint.responses if key in seen],
                not_seen=[key for key in endpoint.responses if key not in seen],
                undeclared=sorted(undeclared),
            )
        )
    return coverage
