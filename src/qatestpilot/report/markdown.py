"""The report for people."""

import json
import re
from typing import Any

from qatestpilot.models import (
    Classification,
    Finding,
    Level,
    Scenario,
    ScenarioResult,
    StepResult,
    Verdict,
)
from qatestpilot.report.document import Report
from qatestpilot.text import one_line

_LABELS = {
    Classification.IMPLEMENTATION_BUG: "Implementation bug",
    Classification.SPECIFICATION_DEFECT: "Specification defect",
    Classification.SCENARIO_DEFECT: "Scenario defect",
    Classification.ENVIRONMENT_PROBLEM: "Environment problem",
}
_ORDER = {Level.HIGH: 0, Level.MEDIUM: 1, Level.LOW: 2}
_MAX_BLOCK = 2_000


def render_markdown(report: Report) -> str:
    """Write a report as Markdown.

    Titles, bodies and explanations come from the API, its specification or a
    model, so all of them are escaped.
    """
    run, summary = report.run, report.summary
    title = run.index.title if run.index else run.info.source
    parts = [
        f"# QA report: {_text(title)}",
        _table(
            ["Run", "Value"],
            [
                ["Id", _code(run.info.id)],
                ["Status", run.info.status.value],
                ["Specification", _code(run.info.source)],
                ["API", _code(run.info.base_url or "unknown")],
                ["Planned by", _code(run.info.model)],
                ["Started", f"{run.info.created_at:%Y-%m-%d %H:%M} UTC"],
                [
                    "Tokens",
                    f"{run.info.usage.input_tokens:,} in, {run.info.usage.output_tokens:,} out",
                ],
            ],
        ),
    ]
    if run.info.error:
        parts.append(f"**The run did not finish:** {_text(run.info.error)}")
    parts += [
        "## Summary",
        _table(
            ["Scenarios", "Passed", "Failed", "Errors", "Skipped"],
            [
                [
                    str(summary.scenarios),
                    str(summary.passed),
                    str(summary.failed),
                    str(summary.errors),
                    str(summary.skipped),
                ]
            ],
        ),
        "Code decided every verdict. The scenarios and the explanations come from the planner "
        "named above, so check an explanation before you act on it.",
        *_problems(report),
        *_scenarios(report),
        *_coverage(report),
    ]
    return "\n\n".join(parts) + "\n"


def _problems(report: Report) -> list[str]:
    scenarios = {scenario.id: scenario for scenario in report.run.scenarios}
    findings = {finding.scenario_id: finding for finding in report.run.findings}
    failed = [
        result for result in report.run.results if result.verdict in {Verdict.FAILED, Verdict.ERROR}
    ]
    if not failed:
        return []

    def rank(result: ScenarioResult) -> tuple[int, str]:
        finding = findings.get(result.scenario_id)
        return (_ORDER[finding.severity] if finding else 3, result.scenario_id)

    parts = ["## Problems"]
    for result in sorted(failed, key=rank):
        scenario = scenarios[result.scenario_id]
        parts += _problem(scenario, result, findings.get(result.scenario_id))
    return parts


def _problem(scenario: Scenario, result: ScenarioResult, finding: Finding | None) -> list[str]:
    repeated = {True: "yes", False: "no, it passed or failed differently", None: "not tried"}
    parts = [f"### {scenario.id}: {_text(finding.title if finding else scenario.title)}"]
    if finding:
        parts.append(
            f"**{_LABELS[finding.classification]}** · severity {finding.severity.value} · "
            f"confidence {finding.confidence.value} · happened again: "
            f"{repeated[result.reproduced]}"
        )
        parts.append(_text(finding.explanation, 2000))
        parts.append(f"**Suggestion:** {_text(finding.suggestion, 2000)}")
    else:
        parts.append(f"**Not explained** · happened again: {repeated[result.reproduced]}")
    parts.append(f"Tested because: {_text(scenario.rationale, 1000)}")
    if result.reason:
        parts.append(f"Error: {_text(result.reason, 500)}")
    if result.steps:
        parts += _evidence(result.steps[-1], len(result.steps))
    return parts


def _evidence(step: StepResult, number: int) -> list[str]:
    answer = f"answered {step.response.status}" if step.response else "got no usable answer"
    parts = [f"Step {number}, {_code(f'{step.request.method} {step.request.url}')}, {answer}."]
    failed = [check for check in step.checks if not check.passed]
    if failed:
        parts.append(
            _table(
                ["Failed check", "Expected", "Actual"],
                [
                    [_text(check.description), _value(check.expected), _value(check.actual)]
                    for check in failed
                ],
            )
        )
    if step.request.body is not None:
        parts += ["Request body:", _block(step.request.body)]
    if step.response is not None and step.response.body is not None:
        parts += ["Response body:", _block(step.response.body)]
    return parts


def _scenarios(report: Report) -> list[str]:
    results = {result.scenario_id: result for result in report.run.results}
    rows = []
    for scenario in report.run.scenarios:
        result = results.get(scenario.id)
        verdict = result.verdict.value if result else "not run"
        if result and result.verdict is Verdict.SKIPPED and result.reason:
            verdict += f": {_text(result.reason)}"
        kind = scenario.category.value.replace("_", " ")
        rows.append([scenario.id, _text(scenario.title), kind, verdict])
    if not rows:
        return []
    return ["## Scenarios", _table(["Id", "Scenario", "Kind", "Verdict"], rows)]


def _coverage(report: Report) -> list[str]:
    parts = ["## What this run did not cover"]
    gaps = [f"- {_text(note, 1000)}" for note in report.run.info.notes]
    if untested := [item for item in report.coverage if not item.requests]:
        names = ", ".join(_code(f"{item.method} {item.path}") for item in untested)
        gaps.append(f"- Never called: {names}")
    if report.summary.skipped:
        gaps.append(f"- {report.summary.skipped} planned scenario(s) were skipped")
    gaps.append(
        "- Not tested at all: load, performance, security and anything the specification "
        "does not mention"
    )
    parts.append("\n".join(gaps))
    if report.coverage:
        rows = [
            [
                _code(f"{item.method} {item.path}"),
                str(item.requests),
                ", ".join(item.seen) or "none",
                ", ".join(item.not_seen) or "none",
                ", ".join(map(str, item.undeclared)) or "none",
            ]
            for item in report.coverage
        ]
        header = ["Endpoint", "Requests", "Responses seen", "Declared, not seen", "Undeclared"]
        parts.append(_table(header, rows))
    return parts


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(f"| {' | '.join(cells)} |" for cells in lines)


def _text(text: str, limit: int = 300) -> str:
    return re.sub(r"([\\`*_{}\[\]<>|#~!&])", r"\\\1", one_line(text, limit))


def _code(text: str) -> str:
    # A pipe would end a table cell, even inside code.
    clean = one_line(text).replace("|", "¦")
    fence = "`" * (max((len(run) for run in re.findall("`+", clean)), default=0) + 1)
    pad = " " if "`" in clean else ""
    return f"{fence}{pad}{clean}{pad}{fence}"


def _value(value: Any) -> str:
    return "" if value is None else _code(json.dumps(value, ensure_ascii=False))


def _block(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
    lines = (
        "".join(character for character in line if character.isprintable() or character == "\t")
        for line in text.splitlines()
    )
    text = "\n".join(lines)
    if len(text) > _MAX_BLOCK:
        text = text[:_MAX_BLOCK] + "\n... (cut)"
    fence = "`" * max(3, max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    return f"{fence}{'text' if isinstance(value, str) else 'json'}\n{text}\n{fence}"
