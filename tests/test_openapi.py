"""Reading specifications, including awkward and hostile ones."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from qatestpilot.openapi import (
    SpecError,
    build_index,
    load_document,
    parse_document,
    render_index,
)
from qatestpilot.openapi.render import render_schema
from qatestpilot.safety import TargetNotAllowedError, TargetPolicy
from qatestpilot.sample import load_sample_spec


def spec(paths: dict[str, Any], version: str = "3.1.0", **rest: Any) -> dict[str, Any]:
    return {"openapi": version, "info": {"title": "T", "version": "1"}, "paths": paths, **rest}


def returning(schema: dict[str, Any]) -> dict[str, Any]:
    content = {"application/json": {"schema": schema}}
    return {"/x": {"get": {"responses": {"200": {"description": "ok", "content": content}}}}}


def schema_of(document: dict[str, Any]) -> Any:
    return build_index(document).endpoints[0].responses["200"].json_schema


# --- Loading


@pytest.mark.parametrize("name", ["api.json", "api.yaml"])
def test_a_file_can_be_json_or_yaml(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text(
        json.dumps(spec({})) if name.endswith("json") else "openapi: 3.0.3\npaths: {}\n"
    )
    assert load_document(str(path), TargetPolicy())["paths"] == {}


def test_a_url_is_fetched() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=spec({})))
    assert load_document("http://localhost/openapi.json", TargetPolicy(), transport)["paths"] == {}


def test_a_url_on_another_host_needs_approval() -> None:
    transport = httpx.MockTransport(lambda _: pytest.fail("a request was sent"))
    with pytest.raises(TargetNotAllowedError):
        load_document("https://example.com/openapi.json", TargetPolicy(), transport)


def test_a_redirect_is_not_followed() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(302, headers={"location": "https://example.com/"})
    )
    with pytest.raises(SpecError, match="302"):
        load_document("http://localhost/openapi.json", TargetPolicy(), transport)


def test_a_server_that_is_down_is_a_spec_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SpecError, match="refused"):
        load_document("http://localhost/", TargetPolicy(), httpx.MockTransport(refuse))


def test_a_missing_file_is_a_spec_error() -> None:
    with pytest.raises(SpecError, match="No such file"):
        load_document("/no/such/file.yaml", TargetPolicy())


def test_an_oversized_document_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("qatestpilot.openapi.loader.MAX_DOCUMENT_BYTES", 5)
    (tmp_path / "big.json").write_text("{      }")
    with pytest.raises(SpecError, match="larger"):
        load_document(str(tmp_path / "big.json"), TargetPolicy())
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text="{      }"))
    with pytest.raises(SpecError, match="larger"):
        load_document("http://localhost/", TargetPolicy(), transport)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "not valid"),
        ("a: [", "not valid"),
        ("!!python/object/apply:os.system ['true']", "not valid"),
        ("[" * 100_000, "not valid"),
        ("- a", "not a JSON or YAML object"),
        ("swagger: '2.0'", "Swagger 2.0"),
        ("title: hello", "not an OpenAPI 3 document"),
    ],
)
def test_unusable_documents_say_why(text: str, message: str) -> None:
    with pytest.raises(SpecError, match=message):
        parse_document(text)


def test_yaml_dates_stay_text() -> None:
    assert parse_document("openapi: 3.0.0\nx: 2026-12-31")["x"] == "2026-12-31"


# --- References


def test_recursive_schemas_end() -> None:
    node = {
        "type": "object",
        "properties": {"children": {"type": "array", "items": {"$ref": "#/components/schemas/N"}}},
    }
    document = spec(
        returning({"$ref": "#/components/schemas/N"}), components={"schemas": {"N": node}}
    )
    assert schema_of(document)["properties"]["children"]["items"] == {}


def test_a_reference_that_fans_out_is_stopped() -> None:
    schemas: dict[str, Any] = {"S0": {"type": "string"}}
    for level in range(1, 30):
        below = {"$ref": f"#/components/schemas/S{level - 1}"}
        schemas[f"S{level}"] = {"properties": {"a": below, "b": below}}
    document = spec(
        returning({"$ref": "#/components/schemas/S29"}), components={"schemas": schemas}
    )
    with pytest.raises(SpecError, match="too large"):
        build_index(document)


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("#/components/schemas/Gone", "points at nothing"),
        ("other.yaml#/A", "outside the document"),
        ("file:///etc/passwd", "outside the document"),
    ],
)
def test_bad_references_say_why(reference: str, message: str) -> None:
    with pytest.raises(SpecError, match=message):
        build_index(spec(returning({"$ref": reference})))


def test_examples_are_data_and_properties_are_names() -> None:
    schema = {
        "example": {"$ref": "not a reference"},
        "properties": {"example": {"$ref": "#/components/schemas/A"}, "$ref": {"type": "string"}},
    }
    resolved = schema_of(
        spec(returning(schema), components={"schemas": {"A": {"type": "integer"}}})
    )
    assert resolved["example"] == {"$ref": "not a reference"}
    assert resolved["properties"] == {"example": {"type": "integer"}, "$ref": {"type": "string"}}


def test_escaped_references_are_followed() -> None:
    document = spec(returning({"$ref": "#/x-parts/a~1b%20c"}))
    document["x-parts"] = {"a/b c": {"type": "boolean"}}
    assert schema_of(document) == {"type": "boolean"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ({"type": "string", "nullable": True}, {"type": ["string", "null"]}),
        ({"type": "string", "nullable": False}, {"type": "string"}),
        (
            {"type": "string", "enum": ["a"], "nullable": True},
            {"type": ["string", "null"], "enum": ["a", None]},
        ),
        ({"allOf": [{}], "nullable": True}, {"anyOf": [{"allOf": [{}]}, {"type": "null"}]}),
        ({"minimum": 1, "exclusiveMinimum": True}, {"exclusiveMinimum": 1}),
        ({"maximum": 9, "exclusiveMaximum": False}, {"maximum": 9}),
    ],
)
def test_openapi_30_schemas_become_json_schema(old: dict[str, Any], new: dict[str, Any]) -> None:
    assert schema_of(spec(returning(old), version="3.0.3")) == new


# --- The index


def test_the_sample_api_is_indexed_in_full() -> None:
    index = build_index(load_sample_spec())
    assert index.title == "Sample Shop"
    assert index.server_url == "http://127.0.0.1:8900"
    assert [endpoint.operation_id for endpoint in index.endpoints] == [
        "getHealth",
        "listUsers",
        "createUser",
        "getUser",
        "deleteUser",
        "createOrder",
        "getOrder",
    ]
    get_user = index.get("getUser")
    assert get_user is not None
    assert get_user.path_names == ["user_id"]
    assert get_user.parameters[0].json_schema == {"type": "integer"}


def test_missing_and_repeated_operation_ids_are_made_unique() -> None:
    operation: dict[str, Any] = {"responses": {}}
    index = build_index(
        spec(
            {
                "/a/{b}": {"get": operation},
                "/c": {"get": {**operation, "operationId": "same"}},
                "/d": {"get": {**operation, "operationId": "same"}},
            }
        )
    )
    assert [endpoint.operation_id for endpoint in index.endpoints] == ["get_a_b", "same", "same_2"]


def test_an_operation_parameter_replaces_the_shared_one() -> None:
    shared = {"name": "q", "in": "query", "schema": {"type": "string"}}
    own = {"name": "q", "in": "query", "schema": {"type": "integer"}}
    index = build_index(spec({"/a": {"parameters": [shared], "get": {"parameters": [own]}}}))
    assert [parameter.json_schema for parameter in index.endpoints[0].parameters] == [
        {"type": "integer"}
    ]


def test_yaml_status_codes_may_be_numbers() -> None:
    document = parse_document(
        "openapi: 3.0.0\npaths: {/a: {get: {responses: {200: {description: fine}}}}}"
    )
    assert "200" in build_index(document).endpoints[0].responses


@pytest.mark.parametrize(
    ("declared", "status", "found"),
    [("404", 404, True), ("4XX", 404, True), ("default", 500, True), ("200", 201, False)],
)
def test_a_status_matches_a_code_a_range_or_the_default(
    declared: str, status: int, found: bool
) -> None:
    index = build_index(spec({"/a": {"get": {"responses": {declared: {"description": "d"}}}}}))
    assert (index.endpoints[0].response_for(status) is not None) is found


@pytest.mark.parametrize(
    ("servers", "source", "expected"),
    [
        ([{"url": "/v1/"}], "http://localhost:1/openapi.json", "http://localhost:1/v1"),
        ([], "http://localhost:1/docs/openapi.json", "http://localhost:1"),
        ([{"url": "/v1"}], "api.yaml", None),
        (
            [{"url": "https://{r}.example.com", "variables": {"r": {"default": "eu"}}}],
            None,
            "https://eu.example.com",
        ),
    ],
)
def test_the_server_url(servers: list[Any], source: str | None, expected: str | None) -> None:
    document = spec({"/a": {"get": {}}}, servers=servers)
    assert build_index(document, source).server_url == expected


@pytest.mark.parametrize(
    ("top", "own", "secured"),
    [([{"k": []}], None, True), ([{"k": []}], [], False), (None, [{"k": []}, {}], False)],
)
def test_security_is_inherited_unless_replaced(top: Any, own: Any, secured: bool) -> None:
    operation = {} if own is None else {"security": own}
    document = spec({"/a": {"get": operation}}, security=top)
    assert build_index(document).endpoints[0].secured is secured


@pytest.mark.parametrize("paths", [{}, {"/a": {"summary": "nothing here"}}, {"/a": None}])
def test_a_document_without_endpoints_is_refused(paths: dict[str, Any]) -> None:
    with pytest.raises(SpecError, match="no endpoints"):
        build_index(spec(paths))


# --- Rendering


def test_the_rendering_keeps_what_a_planner_needs() -> None:
    text = render_index(build_index(load_sample_spec()).endpoints)
    assert "createUser: POST /users - Create a user" in text
    assert "body*: {email*: string<email>, name*: string(length>=1, length<=80)}" in text
    assert "409: Another user already has this email address" in text
    assert "query limit: integer(>=1, <=100, default=20)" in text


@pytest.mark.parametrize(
    ("schema", "text"),
    [
        ({}, "any"),
        ({"enum": ["a", 1]}, "one of 'a', 1"),
        ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "string | null"),
        ({"type": "array", "items": {"type": "integer"}, "minItems": 1}, "[integer](items>=1)"),
        ({"type": ["object", "null"], "properties": {"a": {}}}, "{a: any}|null"),
    ],
)
def test_schemas_in_one_line(schema: dict[str, Any], text: str) -> None:
    assert render_schema(schema) == text
