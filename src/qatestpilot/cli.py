"""The command line."""

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn

from qatestpilot import __version__
from qatestpilot.config import Settings
from qatestpilot.evals import grade_plan
from qatestpilot.execution import Limits
from qatestpilot.generate import generate_suite
from qatestpilot.models import Run, RunInfo, RunStatus, Verdict
from qatestpilot.openapi import SpecError, render_index
from qatestpilot.pipeline import (
    ModelThinker,
    Progress,
    RunRequest,
    Target,
    Thinker,
    execute_run,
    prepare,
)
from qatestpilot.report import build_report, render_markdown
from qatestpilot.safety import TargetNotAllowedError, is_loopback
from qatestpilot.sample import ALL_BUG_IDS, PLANTED_BUGS, create_sample_app, load_sample_spec
from qatestpilot.sample.recording import RecordedThinker
from qatestpilot.service import create_service
from qatestpilot.store import RunNotFoundError, SqlRunStore
from qatestpilot.text import one_line

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    help="Give it an API. Let the agent test it.",
)

SpecArgument = Annotated[str, typer.Argument(help="URL or path of an OpenAPI 3 document.")]
OutOption = Annotated[
    Path | None, typer.Option(help="Folder for the results. [default: qatestpilot-out/RUN_ID]")
]
AllowHostOption = Annotated[
    list[str] | None,
    typer.Option(help="A host, besides this machine, that may get requests. Can be repeated."),
]

FOUND_PROBLEMS = 1
COULD_NOT_RUN = 2


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"qatestpilot {__version__}")
        raise typer.Exit


@app.callback()
def main(
    _: Annotated[
        bool, typer.Option("--version", callback=_show_version, is_eager=True, help="Show version.")
    ] = False,
) -> None:
    """Give it an API. Let the agent test it."""


@app.command()
def run(
    spec: SpecArgument,
    base_url: Annotated[
        str | None, typer.Option(help="Where the API is. [default: the first server in SPEC]")
    ] = None,
    model: Annotated[
        str | None, typer.Option(help="Model to use. [default: $QATESTPILOT_MODEL]")
    ] = None,
    allow_host: AllowHostOption = None,
    allow_destructive: Annotated[
        bool, typer.Option("--allow-destructive", help="Also send PUT, PATCH and DELETE.")
    ] = False,
    header: Annotated[
        list[str] | None,
        typer.Option(help='Sent with every request, as "Name: value". Never stored.'),
    ] = None,
    max_scenarios: Annotated[int, typer.Option(min=1)] = 40,
    max_requests: Annotated[int, typer.Option(min=1)] = 200,
    timeout: Annotated[float, typer.Option(min=0.1, help="Seconds for each request.")] = 15.0,
    out: OutOption = None,
) -> None:
    """Test an API: plan, run, analyse, report, and write a pytest suite.

    Exits with 0 when everything passed, 1 when there are problems, and 2 when
    the run could not be carried out.
    """
    settings = Settings()
    request = RunRequest(
        source=spec,
        base_url=base_url,
        allowed_hosts=(*settings.allowed_host_list, *(allow_host or [])),
        headers=_parse_headers(header or []),
        limits=Limits(
            allow_destructive=allow_destructive, max_requests=max_requests, timeout_seconds=timeout
        ),
        max_scenarios=max_scenarios,
    )
    request, target = _prepare(request)
    chosen = model or settings.model
    _carry_out(
        RunInfo(source=spec, model=chosen),
        request,
        ModelThinker(chosen, settings.max_tokens),
        target,
        out,
    )


@app.command()
def demo(out: OutOption = None) -> None:
    """Test the built-in sample API. Needs no model and no API key.

    The plan and the explanations were written by hand. The requests, verdicts,
    report and test suite are real.
    """
    request = RunRequest(
        source="sample API",
        document=load_sample_spec(),
        limits=Limits(allow_destructive=True),
        transport=httpx.ASGITransport(app=create_sample_app()),
    )
    info = RunInfo(source=request.source, model="recording (no model was called)")
    _carry_out(info, request, RecordedThinker(), None, out)


@app.command()
def inspect(spec: SpecArgument, allow_host: AllowHostOption = None) -> None:
    """Show what the planner would see. Calls no model."""
    # The base URL is not used here, so it does not have to be known or approved.
    request = RunRequest(
        source=spec,
        base_url="http://localhost",
        allowed_hosts=(*Settings().allowed_host_list, *(allow_host or [])),
    )
    _, target = _prepare(request)
    typer.echo(f"{one_line(target.index.title)}: {len(target.index.endpoints)} endpoints\n")
    typer.echo(render_index(target.index.endpoints))


@app.command()
def runs(limit: Annotated[int, typer.Option(min=1)] = 20) -> None:
    """List earlier runs, newest first."""
    with _open_store() as store:
        recent = store.recent(limit)
    for info in recent:
        started = f"{info.created_at:%Y-%m-%d %H:%M}"
        typer.echo(f"{info.id}  {started}  {info.status.value:<11}  {one_line(info.source)}")


@app.command()
def export(run_id: Annotated[str, typer.Argument()], out: OutOption = None) -> None:
    """Write the report and the test suite of an earlier run again."""
    _write(_load(run_id), out)


@app.command(name="eval")
def evaluate(
    run_id: Annotated[
        str | None, typer.Argument(help="A run against the sample API. [default: the demo's plan]")
    ] = None,
) -> None:
    """Count how many planted bugs a plan finds in the sample API."""
    scenarios = _load(run_id).scenarios if run_id else RecordedThinker().scenarios()
    grade = asyncio.run(grade_plan(scenarios))
    for bug in PLANTED_BUGS:
        caught = grade.detected.get(bug.id)
        typer.echo(f"{'found ' if caught else 'missed'}  {bug.id:<22} {', '.join(caught or [])}")
    typer.echo(
        f"\n{len(grade.detected)} of {len(PLANTED_BUGS)} bugs found, "
        f"{len(grade.false_alarms)} false alarms in {len(scenarios)} scenarios"
    )


@app.command()
def sample_api(
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8900,
    fixed: Annotated[bool, typer.Option("--fixed", help="Turn every planted bug off.")] = False,
) -> None:
    """Serve the sample API on this machine."""
    uvicorn.run(create_sample_app(() if fixed else ALL_BUG_IDS), host="127.0.0.1", port=port)


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Address to listen on.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8800,
) -> None:
    """Serve runs over HTTP. The limits come from QATESTPILOT_* variables."""
    settings = Settings()
    if not is_loopback(host) and not settings.api_token.get_secret_value():
        raise _stop("Set QATESTPILOT_API_TOKEN before listening on an address others can reach")
    uvicorn.run(create_service(settings), host=host, port=port)


def _prepare(request: RunRequest) -> tuple[RunRequest, Target]:
    """Read the specification, asking about each host that is not this machine."""
    while True:
        try:
            return request, prepare(request)
        except TargetNotAllowedError as error:
            if error.host is None or not _confirm(error.host):
                raise _stop(str(error)) from None
            request = replace(request, allowed_hosts=(*request.allowed_hosts, error.host))
        except SpecError as error:
            raise _stop(str(error)) from None


def _confirm(host: str) -> bool:
    question = f"{one_line(host)} is not this machine. Are you allowed to send test requests to it?"
    try:
        return typer.confirm(question, err=True)
    except typer.Abort:  # There is nobody to ask, for example in CI.
        typer.echo(f"Use --allow-host {one_line(host)} to approve it", err=True)
        return False


def _carry_out(
    info: RunInfo, request: RunRequest, thinker: Thinker, target: Target | None, out: Path | None
) -> None:
    def show(progress: Progress) -> None:
        indent = "  " if progress.stage == "result" else ""
        typer.echo(indent + one_line(progress.message))

    with _open_store() as store:
        finished = asyncio.run(
            execute_run(info, request, thinker, store, target=target, on_progress=show)
        )
    if finished.info.status is not RunStatus.COMPLETED:
        raise _stop(finished.info.error or "The run did not finish")
    _write(finished, out)
    if any(item.verdict in {Verdict.FAILED, Verdict.ERROR} for item in finished.results):
        raise typer.Exit(FOUND_PROBLEMS)


def _write(finished: Run, out: Path | None) -> None:
    folder = out or Path("qatestpilot-out") / finished.info.id
    report = build_report(finished)
    files = {"report.md": render_markdown(report), "report.json": report.model_dump_json(indent=2)}
    files |= {f"tests/{name}": text for name, text in generate_suite(finished).items()}
    (folder / "tests").mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    total = report.summary
    typer.echo(
        f"\n{total.passed} passed, {total.failed} failed, {total.errors} errors, "
        f"{total.skipped} skipped"
    )
    typer.echo(f"Report: {folder / 'report.md'}\nTests:  {folder / 'tests'}")


def _parse_headers(values: list[str]) -> dict[str, str]:
    headers = {}
    for value in values:
        name, colon, content = value.partition(":")
        if not colon or not name.strip():
            # The value may be a credential, so it is not repeated here.
            raise _stop('A header must look like "Name: value"')
        headers[name.strip()] = content.strip()
    return headers


def _open_store() -> SqlRunStore:
    return SqlRunStore(Settings().database)


def _load(run_id: str) -> Run:
    try:
        with _open_store() as store:
            return store.get(run_id)
    except RunNotFoundError as error:
        raise _stop(str(error)) from None


def _stop(message: str) -> typer.Exit:
    typer.echo(f"Error: {one_line(message, 1000)}", err=True)
    return typer.Exit(COULD_NOT_RUN)
