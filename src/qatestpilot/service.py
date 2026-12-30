"""Runs over HTTP.

This service sends requests to URLs that callers give it, so whoever runs it sets
the limits. A caller can ask for less than the settings allow, and never for more.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, Self

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from qatestpilot import __version__
from qatestpilot.config import Settings
from qatestpilot.execution import Limits
from qatestpilot.generate import generate_suite
from qatestpilot.models import Run, RunInfo, RunOwner, RunStatus
from qatestpilot.openapi.loader import is_url
from qatestpilot.pipeline import ModelThinker, RunRequest, Thinker, execute_run
from qatestpilot.report import Report, build_report, render_markdown
from qatestpilot.safety import TargetNotAllowedError, TargetPolicy
from qatestpilot.store import RunNotFoundError, RunStore, SqlRunStore

MAX_WAITING_RUNS = 20


class NewRun(BaseModel):
    """What a caller may choose."""

    model_config = ConfigDict(extra="forbid")

    spec_url: str | None = Field(default=None, description="URL of an OpenAPI 3 document.")
    spec: dict[str, Any] | None = Field(default=None, description="Or the document itself.")
    base_url: str | None = Field(default=None, description="Where the API is.")
    headers: dict[str, str] = Field(
        default_factory=dict, description="Sent with every request. Never stored.", repr=False
    )
    allow_destructive: bool = False
    max_scenarios: int = Field(default=40, ge=1, le=200)
    max_requests: int = Field(default=200, ge=1)

    @model_validator(mode="after")
    def _one_specification(self) -> Self:
        if (self.spec_url is None) == (self.spec is None):
            raise ValueError("give either spec_url or spec")
        # A path would read files from the machine the service runs on.
        if self.spec_url is not None and not is_url(self.spec_url):
            raise ValueError("spec_url must be an http or https URL")
        return self


class Accepted(BaseModel):
    """A run that will start soon."""

    id: str
    status_url: str


def create_service(
    settings: Settings | None = None,
    *,
    store: RunStore | None = None,
    make_thinker: Callable[[], Thinker] | None = None,
) -> FastAPI:
    """Build the service.

    Args:
        settings: The limits for every caller. Read from the environment by default.
        store: Where runs are kept. A SQLite file by default.
        make_thinker: Makes the planner and analyst for each run. A model by default.
    """
    settings = settings or Settings()
    runs = store or SqlRunStore(settings.database)
    policy = TargetPolicy(settings.allowed_host_list)
    slots = asyncio.Semaphore(settings.service_concurrency)
    tasks: set[asyncio.Task[None]] = set()

    def model_thinker() -> Thinker:
        return ModelThinker(settings.model, settings.max_tokens)

    new_thinker = make_thinker or model_thinker

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Whatever this service left unfinished last time will never finish.
        runs.interrupt_unfinished(RunOwner.SERVICE)
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        runs.interrupt_unfinished(RunOwner.SERVICE)

    def authorise(authorization: Annotated[str, Header()] = "") -> None:
        token = settings.api_token.get_secret_value()
        expected = f"Bearer {token}"
        if token and not secrets.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(401, "Send the service's token", {"WWW-Authenticate": "Bearer"})

    def load(run_id: str) -> Run:
        try:
            return runs.get(run_id)
        except RunNotFoundError as error:
            raise HTTPException(404, str(error)) from error

    def load_finished(run_id: str) -> Run:
        run = load(run_id)
        if run.info.status in {RunStatus.QUEUED, RunStatus.RUNNING}:
            raise HTTPException(409, f"The run is still {run.info.status.value}")
        return run

    async def work(info: RunInfo, request: RunRequest) -> None:
        async with slots:
            await execute_run(info, request, new_thinker(), runs)

    app = FastAPI(title="QATestPilot", version=__version__, lifespan=lifespan, redoc_url=None)
    if not settings.api_token.get_secret_value():
        # Without a token, a web page could reach this service by pointing a name
        # of its own at 127.0.0.1. Such a request carries that name as its host.
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Say that the service is up."""
        return {"status": "ok"}

    @app.post("/runs", status_code=202, dependencies=[Depends(authorise)])
    async def start_run(new: NewRun, response: Response) -> Accepted:
        """Queue a run, and return its id at once."""
        if new.allow_destructive and not settings.service_allow_destructive:
            raise HTTPException(403, "This service does not allow PUT, PATCH and DELETE")
        for url in (new.spec_url, new.base_url):
            if url is not None:
                try:
                    policy.check(url)
                except TargetNotAllowedError as error:
                    raise HTTPException(403, str(error)) from error
        if len(tasks) >= MAX_WAITING_RUNS:
            raise HTTPException(429, "Too many runs are waiting. Try again later")

        info = RunInfo(
            owner=RunOwner.SERVICE, source=new.spec_url or "sent by caller", model=settings.model
        )
        request = RunRequest(
            source=info.source,
            document=new.spec,
            base_url=new.base_url,
            allowed_hosts=tuple(settings.allowed_host_list),
            headers=new.headers,
            limits=Limits(
                allow_destructive=new.allow_destructive,
                max_requests=min(new.max_requests, settings.service_max_requests),
            ),
            max_scenarios=new.max_scenarios,
        )
        runs.save_info(info)
        task = asyncio.create_task(work(info, request))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        response.headers["Location"] = f"/runs/{info.id}"
        return Accepted(id=info.id, status_url=f"/runs/{info.id}")

    @app.get("/runs", dependencies=[Depends(authorise)])
    def list_runs() -> list[RunInfo]:
        """List recent runs, newest first."""
        return runs.recent(50)

    @app.get("/runs/{run_id}", dependencies=[Depends(authorise)])
    def get_run(run_id: str) -> RunInfo:
        """Say where a run is."""
        return load(run_id).info

    @app.get("/runs/{run_id}/report", dependencies=[Depends(authorise)])
    def get_report(run_id: str) -> Report:
        """Return the report as JSON."""
        return build_report(load_finished(run_id))

    @app.get("/runs/{run_id}/report.md", dependencies=[Depends(authorise)])
    def get_markdown_report(run_id: str) -> PlainTextResponse:
        """Return the report as Markdown."""
        text = render_markdown(build_report(load_finished(run_id)))
        return PlainTextResponse(text, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/runs/{run_id}/tests", dependencies=[Depends(authorise)])
    def get_tests(run_id: str) -> dict[str, str]:
        """Return the generated suite, as file names and their content."""
        return generate_suite(load_finished(run_id))

    return app
