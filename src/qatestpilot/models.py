"""The values each stage of a run hands to the next."""

import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qatestpilot.jsonpath import parse_path
from qatestpilot.openapi.index import EndpointIndex


class Model(BaseModel):
    """Base for every model: unknown fields are mistakes, not extras."""

    model_config = ConfigDict(extra="forbid")


# --- The plan ---------------------------------------------------------------


class Category(StrEnum):
    """What kind of question a scenario asks."""

    HAPPY_PATH = "happy_path"
    VALIDATION = "validation"
    BOUNDARY = "boundary"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    IDEMPOTENCY = "idempotency"
    CONTRACT = "contract"


class Check(Model):
    """One thing that must be true of a response, besides its status."""

    kind: Literal[
        "json_equals", "json_exists", "json_absent", "header_exists", "matches_schema"
    ] = Field(
        description=(
            "json_equals: the value at path equals value. "
            "json_exists / json_absent: path is or is not in the body. "
            "header_exists: the response has the header named in path. "
            "matches_schema: the body fits the schema the specification declares."
        )
    )
    path: str | None = Field(
        default=None, description="A path like $.items[0].id, or a header name for header_exists."
    )
    value: Any = Field(default=None, description="The expected value, for json_equals only.")

    @model_validator(mode="after")
    def _path_fits_the_kind(self) -> Self:
        if self.kind == "matches_schema":
            return self
        if not self.path:
            raise ValueError(f"{self.kind} needs a path")
        if self.kind != "header_exists":
            parse_path(self.path)
        return self


class Capture(Model):
    """A value kept from a response so that a later step can use it."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", description="Later steps write it as {{name}}.")
    path: str = Field(description="Where the value is in the response body, like $.id.")

    @field_validator("path")
    @classmethod
    def _path_is_valid(cls, path: str) -> str:
        parse_path(path)
        return path


class Step(Model):
    """One request, and what its response has to look like."""

    name: str = Field(description="A few words saying what this step does.")
    operation_id: str = Field(description="An operation id from the specification.")
    path_params: dict[str, Any] = Field(default_factory=dict)
    query: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = Field(default=None, description="The JSON body. Leave it out to send none.")
    expect_status: list[int] = Field(
        min_length=1, description="The status codes the specification calls for here."
    )
    checks: list[Check] = Field(default_factory=list)
    captures: list[Capture] = Field(default_factory=list)

    @field_validator("body")
    @classmethod
    def _unwrap_json_text(cls, body: Any) -> Any:
        """Accept an object that a model wrote as a string of JSON."""
        if isinstance(body, str) and body.lstrip()[:1] in {"{", "["}:
            try:
                return json.loads(body)
            except ValueError:
                return body
        return body

    @field_validator("expect_status")
    @classmethod
    def _statuses_are_real(cls, statuses: list[int]) -> list[int]:
        if any(not 100 <= status <= 599 for status in statuses):
            raise ValueError("status codes run from 100 to 599")
        return statuses


class PlannedScenario(Model):
    """A scenario as the planner writes it, before it has an id."""

    title: str = Field(description="What is being tested, in one short sentence.")
    category: Category
    rationale: str = Field(description="What the specification says that makes this worth testing.")
    steps: list[Step] = Field(min_length=1, max_length=10)


class TestPlan(Model):
    """What the planning agent returns."""

    __test__: ClassVar[bool] = False  # pytest would otherwise try to collect it

    scenarios: list[PlannedScenario]


class Scenario(PlannedScenario):
    """A planned scenario with the id used everywhere after planning."""

    id: str


# --- What happened ----------------------------------------------------------


class Verdict(StrEnum):
    """How a scenario ended. Code decides this, never a model."""

    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"


class CheckResult(Model):
    """The outcome of one check."""

    description: str
    passed: bool
    expected: Any = None
    actual: Any = None


class RequestRecord(Model):
    """A request as it was sent, with secrets taken out."""

    method: str
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None


class ResponseRecord(Model):
    """A response as it arrived, with secrets taken out."""

    status: int
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    truncated: bool = False
    elapsed_ms: float


class StepResult(Model):
    """One step that ran."""

    name: str
    operation_id: str
    request: RequestRecord
    response: ResponseRecord | None = None
    error: str | None = None
    checks: list[CheckResult] = Field(default_factory=list)


class ScenarioResult(Model):
    """One scenario that ran, or the reason it did not."""

    scenario_id: str
    verdict: Verdict
    reason: str | None = None
    steps: list[StepResult] = Field(default_factory=list)
    reproduced: bool | None = Field(
        default=None, description="Whether a failure happened again when the scenario was repeated."
    )


# --- What it means ----------------------------------------------------------


class Classification(StrEnum):
    """Whose problem a failure is."""

    IMPLEMENTATION_BUG = "implementation_bug"
    SPECIFICATION_DEFECT = "specification_defect"
    SCENARIO_DEFECT = "scenario_defect"
    ENVIRONMENT_PROBLEM = "environment_problem"


class Level(StrEnum):
    """Three steps, because a percentage would claim precision nobody has."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Finding(Model):
    """The analyst's explanation of one failed scenario."""

    scenario_id: str
    classification: Classification = Field(
        description=(
            "implementation_bug: the API breaks a promise the specification makes. "
            "specification_defect: the API is reasonable, but the document is wrong or silent. "
            "scenario_defect: the test expected something the specification does not promise. "
            "environment_problem: the API was unreachable, or its state got in the way."
        )
    )
    severity: Level
    confidence: Level = Field(
        description=(
            "high: the response contradicts something the specification states outright. "
            "medium: it contradicts something the specification implies. "
            "low: there is another reasonable explanation."
        )
    )
    title: str = Field(description="The problem in one line.")
    explanation: str = Field(description="What the specification says, and what happened instead.")
    suggestion: str = Field(description="What to change, and where.")


# --- The run ----------------------------------------------------------------


class RunStatus(StrEnum):
    """Where a run is."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class RunOwner(StrEnum):
    """What started a run. A restarted service only gives up on its own runs."""

    CLI = "cli"
    SERVICE = "service"


class TokenUsage(Model):
    """What the run's model calls used."""

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class RunInfo(Model):
    """Everything about a run except its scenarios."""

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    owner: RunOwner = RunOwner.CLI
    status: RunStatus = RunStatus.QUEUED
    source: str
    base_url: str | None = None
    model: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    error: str | None = None
    notes: list[str] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)


class Run(Model):
    """A run and everything it produced."""

    info: RunInfo
    index: EndpointIndex | None = None
    scenarios: list[Scenario] = Field(default_factory=list)
    results: list[ScenarioResult] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
