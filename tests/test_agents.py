"""The agents, with scripted models: no API key and no network."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.test import TestModel
from tests.helpers import execute, sample_index, scenario

from qatestpilot.agents import (
    Budget,
    analyse_failures,
    plan_problems,
    plan_scenarios,
    resolve_model,
)
from qatestpilot.models import Classification, Finding, Scenario, ScenarioResult, TestPlan

HEALTH = {"name": "ask", "operation_id": "getHealth", "expect_status": [200]}
Answer = Callable[[int, list[ModelMessage]], dict[str, Any]]


def scripted(answer: Answer) -> FunctionModel:
    """A model whose nth reply is whatever ``answer`` returns."""
    calls = 0

    def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        return ModelResponse([ToolCallPart(info.output_tools[0].name, answer(calls, messages))])

    return FunctionModel(reply)


def planned(*steps: dict[str, Any], title: str = "t") -> dict[str, Any]:
    return {
        "title": title,
        "category": "happy_path",
        "rationale": "r",
        "steps": [{**HEALTH, **step} for step in steps or ({},)],
    }


def finding(scenario_id: str) -> dict[str, Any]:
    return {
        "scenario_id": scenario_id,
        "classification": "implementation_bug",
        "severity": "high",
        "confidence": "high",
        "title": "t",
        "explanation": "e",
        "suggestion": "s",
    }


def prompt_text(messages: list[ModelMessage]) -> str:
    return "\n".join(
        str(part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart | RetryPromptPart | ToolReturnPart)
    )


def plan(
    model: Any, budget: Budget | None = None, **options: Any
) -> tuple[list[Scenario], list[str]]:
    return asyncio.run(plan_scenarios(sample_index(), model, budget or Budget(), **options))


# --- Planning


def test_a_plan_gets_ids_and_its_usage_is_counted() -> None:
    budget = Budget()
    scenarios, notes = plan(
        scripted(lambda *_: {"scenarios": [planned(title="a"), planned(title="b")]}), budget
    )
    assert [(item.id, item.title) for item in scenarios] == [("S01", "a"), ("S02", "b")]
    assert notes == []
    assert budget.used().requests == 1
    assert budget.used().output_tokens > 0


def test_the_planner_sees_the_specification_and_the_limits() -> None:
    def answer(_: int, messages: list[ModelMessage]) -> dict[str, Any]:
        text = prompt_text(messages)
        assert "createUser: POST /users" in text
        assert "at most 5 scenarios" in text
        assert ("turned off" in text) is not allow
        return {"scenarios": [planned()]}

    for allow in (True, False):
        plan(scripted(answer), max_scenarios=5, allow_destructive=allow)


def test_a_plan_that_does_not_fit_is_sent_back_with_reasons() -> None:
    def answer(call: int, messages: list[ModelMessage]) -> dict[str, Any]:
        if call == 1:
            return {"scenarios": [planned({"operation_id": "nope"})]}
        assert "there is no operation 'nope'" in prompt_text(messages)
        return {"scenarios": [planned()]}

    scenarios, notes = plan(scripted(answer))
    assert len(scenarios) == 1
    assert notes == []


def test_the_last_attempt_keeps_the_scenarios_that_fit() -> None:
    bad = planned({"operation_id": "nope"})
    scenarios, notes = plan(scripted(lambda *_: {"scenarios": [planned(title="good"), bad]}))
    assert [item.title for item in scenarios] == ["good"]
    assert "1 scenario(s)" in notes[0]


@pytest.mark.parametrize("answer", [{"scenarios": []}, {"scenarios": "?"}])
def test_a_model_that_never_plans_is_an_error(answer: dict[str, Any]) -> None:
    with pytest.raises(UnexpectedModelBehavior):
        plan(scripted(lambda *_: answer))


def test_the_token_limit_ends_planning() -> None:
    bad = {"scenarios": [planned({"operation_id": "nope"})]}
    with pytest.raises(UsageLimitExceeded):
        plan(scripted(lambda *_: bad), Budget(max_tokens=10))


def test_a_large_api_is_planned_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("qatestpilot.agents.planner.MAX_BATCH_ENDPOINTS", 3)
    prompts: list[str] = []

    def answer(_: int, messages: list[ModelMessage]) -> dict[str, Any]:
        prompts.append(prompt_text(messages))
        return {"scenarios": [planned()] * 10}

    scenarios, _ = plan(scripted(answer), max_scenarios=7)
    assert len(prompts) == 3  # seven endpoints, three at a time
    assert "Other operations exist" in prompts[0]
    assert len(scenarios) == 7
    assert scenarios[-1].id == "S07"


def test_one_failed_batch_does_not_lose_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("qatestpilot.agents.planner.MAX_BATCH_ENDPOINTS", 4)

    def answer(_: int, messages: list[ModelMessage]) -> dict[str, Any]:
        first = "createUser: POST /users - " in prompt_text(messages)
        return {"scenarios": [planned()] if first else []}

    scenarios, notes = plan(scripted(answer))
    assert len(scenarios) == 1
    assert notes == [
        "Not planned, because the model gave no usable plan: deleteUser, createOrder, getOrder"
    ]


def test_the_planner_can_read_an_endpoint() -> None:
    def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = prompt_text(messages)
        if "There is no operation" not in text:
            calls = [
                ToolCallPart("get_endpoint", {"operation_id": name}) for name in ("getUser", "x")
            ]
            return ModelResponse(calls)
        assert "getUser: GET /users/{user_id}" in text
        return ModelResponse([ToolCallPart(info.output_tools[0].name, {"scenarios": [planned()]})])

    assert len(plan(FunctionModel(reply))[0]) == 1


def test_the_output_type_works_as_a_tool_schema() -> None:
    """TestModel builds an answer from the JSON schema alone, as a real model must."""
    model = TestModel(custom_output_args={"scenarios": [planned()]}, call_tools=[])
    scenarios, _ = plan(model)
    assert scenarios[0].steps[0].operation_id == "getHealth"
    parameters = model.last_model_request_parameters
    assert parameters is not None
    assert "scenarios" in parameters.output_tools[0].parameters_json_schema["properties"]


@pytest.mark.parametrize(
    ("steps", "problem"),
    [
        ([{"operation_id": "getUser"}], "needs path_params for user_id"),
        ([{"expect_status": [418]}], "expects 418, but getHealth declares only 200"),
        ([{"query": {"q": "{{user_id}}"}}], "uses {{user_id}}, which no earlier step captures"),
        (
            [{"checks": [{"kind": "json_equals", "path": "$.a", "value": "{{x}}"}]}],
            "uses {{x}}",
        ),
        (
            [
                {
                    "operation_id": "createUser",
                    "expect_status": [409],
                    "captures": [{"name": "id", "path": "$.id"}],
                }
            ],
            "expects an error, so it cannot capture values",
        ),
    ],
)
def test_plan_problems(steps: list[dict[str, Any]], problem: str) -> None:
    [found] = plan_problems(scenario(*steps), sample_index())
    assert problem in found


def test_a_capture_can_be_used_by_later_steps_only() -> None:
    keep = {"captures": [{"name": "s", "path": "$.status"}]}
    use = {"query": {"q": "{{s}}-{{unique}}"}}
    assert plan_problems(scenario(keep, use), sample_index()) == []
    assert plan_problems(scenario(use, keep), sample_index()) != []


def test_no_agent_has_a_tool_that_sends_requests() -> None:
    model = TestModel(custom_output_args={"scenarios": [planned()]}, call_tools=[])
    plan(model)
    parameters = model.last_model_request_parameters
    assert parameters is not None
    assert [tool.name for tool in parameters.function_tools] == ["get_endpoint"]


# --- Analysis

BAD_LIMIT = {"operation_id": "listUsers", "query": {"limit": 0}, "expect_status": [422]}


def failures(count: int) -> tuple[list[Scenario], list[ScenarioResult]]:
    scenarios = [scenario({}, scenario_id="S00")]
    scenarios += [scenario(BAD_LIMIT, scenario_id=f"S{n:02}") for n in range(1, count + 1)]
    return scenarios, execute(*scenarios)


def analyse(
    model: Any, count: int = 1, budget: Budget | None = None
) -> tuple[list[Finding], list[str]]:
    scenarios, results = failures(count)
    return asyncio.run(
        analyse_failures(sample_index(), scenarios, results, model, budget or Budget())
    )


def test_a_failure_is_explained_from_the_record() -> None:
    def answer(_: int, messages: list[ModelMessage]) -> dict[str, Any]:
        text = prompt_text(messages)
        assert "listUsers: GET /users" in text
        assert '"actual": 200' in text
        assert '"scenario_id": "S00"' not in text  # it passed
        return {"findings": [finding("S01")]}

    findings, notes = analyse(scripted(answer))
    assert findings[0].classification is Classification.IMPLEMENTATION_BUG
    assert notes == []


def test_the_analyst_has_to_cover_every_failure_once() -> None:
    def answer(call: int, messages: list[ModelMessage]) -> dict[str, Any]:
        if call == 1:
            return {"findings": [finding("S01"), finding("S99")]}
        assert "S01, S02" in prompt_text(messages)
        return {"findings": [finding("S02"), finding("S01")]}

    findings, _ = analyse(scripted(answer), count=2)
    assert [item.scenario_id for item in findings] == ["S01", "S02"]


def test_what_nobody_explained_is_noted() -> None:
    findings, notes = analyse(scripted(lambda *_: {"findings": [finding("S01")]}), count=2)
    assert [item.scenario_id for item in findings] == ["S01"]
    assert notes == ["The analyst did not explain: S02"]


def test_failures_survive_a_broken_analyst() -> None:
    assert analyse(scripted(lambda *_: {"findings": []})) == (
        [],
        ["The analyst did not explain: S01"],
    )
    spent = Budget(max_tokens=1)
    assert analyse(scripted(lambda *_: {"findings": []}), budget=spent)[0] == []


def test_many_failures_are_split_up() -> None:
    sizes: list[int] = []

    def answer(_: int, messages: list[ModelMessage]) -> dict[str, Any]:
        text = prompt_text(messages)
        ids = [f"S{n:02}" for n in range(1, 11) if f'"scenario_id": "S{n:02}"' in text]
        sizes.append(len(ids))
        return {"findings": [finding(item) for item in ids]}

    findings, _ = analyse(scripted(answer), count=10)
    assert sizes == [8, 2]
    assert len(findings) == 10


def test_nothing_is_asked_when_nothing_failed_or_nothing_answered() -> None:
    def never(*_: object) -> dict[str, Any]:
        pytest.fail("the model was called")

    assert analyse(scripted(never), count=0) == ([], [])

    def refuse(_: object) -> Any:
        raise OSError("no route")

    only = [scenario({})]
    results = execute(*only, handler=refuse)
    findings, notes = asyncio.run(
        analyse_failures(sample_index(), only, results, scripted(never), Budget())
    )
    assert findings == []
    assert "No request got a usable answer" in notes[0]


def test_the_analyst_can_look_at_other_results() -> None:
    def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = prompt_text(messages)
        if "No scenario called" not in text:
            return ModelResponse(
                [
                    ToolCallPart("get_other_results", {"operation_id": name})
                    for name in ("getHealth", "getOrder")
                ]
            )
        assert "S00 passed: A scenario (answered 200)" in text
        return ModelResponse(
            [ToolCallPart(info.output_tools[0].name, {"findings": [finding("S01")]})]
        )

    assert len(analyse(FunctionModel(reply))[0]) == 1


def test_the_plan_model_is_not_collected_by_pytest() -> None:
    assert TestPlan.__test__ is False


def test_ollama_is_asked_for_output_that_fits_the_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    model = resolve_model("ollama:qwen3:4b-instruct")
    assert isinstance(model, OllamaModel)
    assert model.model_name == "qwen3:4b-instruct"
    assert model.profile["default_structured_output_mode"] == "native"


def test_other_models_are_left_to_pydantic_ai() -> None:
    scripted_model = TestModel()
    assert resolve_model("anthropic:claude-opus-5") == "anthropic:claude-opus-5"
    assert resolve_model(scripted_model) is scripted_model
