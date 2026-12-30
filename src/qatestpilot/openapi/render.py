"""Write endpoints in few words, because a model pays for every one of them."""

from collections.abc import Iterable
from typing import Any

from qatestpilot.openapi.index import Endpoint

_MAX_DEPTH = 5
_LIMITS = (
    ("minimum", ">="),
    ("maximum", "<="),
    ("exclusiveMinimum", ">"),
    ("exclusiveMaximum", "<"),
    ("minLength", "length>="),
    ("maxLength", "length<="),
    ("minItems", "items>="),
    ("maxItems", "items<="),
    ("pattern", "pattern="),
    ("const", "="),
    ("default", "default="),
)


def render_index(endpoints: Iterable[Endpoint]) -> str:
    """Describe endpoints for a prompt. A ``*`` marks what is required."""
    return "\n\n".join(render_endpoint(endpoint) for endpoint in endpoints)


def render_endpoint(endpoint: Endpoint) -> str:
    """Describe one endpoint for a prompt."""
    lines = [f"{endpoint.operation_id}: {endpoint.method} {endpoint.path}"]
    if endpoint.summary:
        lines[0] += f" - {endpoint.summary}"
    if endpoint.secured:
        lines.append("  requires credentials")
    for parameter in endpoint.parameters:
        mark = "*" if parameter.required else ""
        note = f" - {parameter.description}" if parameter.description else ""
        lines.append(
            f"  {parameter.location} {parameter.name}{mark}: "
            f"{render_schema(parameter.json_schema)}{note}"
        )
    if endpoint.body is not None:
        mark = "*" if endpoint.body.required else ""
        lines.append(f"  body{mark}: {render_schema(endpoint.body.json_schema)}")
    if endpoint.other_body_types:
        lines.append(f"  body is not JSON: {', '.join(endpoint.other_body_types)}")
    for status, response in endpoint.responses.items():
        line = f"  {status}: {response.description}".rstrip(": ")
        if response.json_schema:
            line += f" -> {render_schema(response.json_schema)}"
        lines.append(line)
    return "\n".join(lines)


def render_schema(schema: Any, depth: int = 0) -> str:
    """Describe a JSON schema in one line."""
    if not isinstance(schema, dict) or not schema:
        return "any"
    if depth >= _MAX_DEPTH:
        return "..."
    for keyword, joiner in (("allOf", " & "), ("oneOf", " | "), ("anyOf", " | ")):
        if isinstance(schema.get(keyword), list):
            return joiner.join(render_schema(part, depth + 1) for part in schema[keyword])
    if isinstance(schema.get("enum"), list):
        return "one of " + ", ".join(repr(value) for value in schema["enum"][:20])

    kind = schema.get("type")
    name = "|".join(str(part) for part in kind) if isinstance(kind, list) else str(kind or "any")
    if isinstance(properties := schema.get("properties"), dict):
        required = schema.get("required")
        needed = set(required) if isinstance(required, list) else set()
        fields = ", ".join(
            f"{field}{'*' if field in needed else ''}: {render_schema(value, depth + 1)}"
            for field, value in properties.items()
        )
        closed = " no other fields" if schema.get("additionalProperties") is False else ""
        return f"{{{fields}}}{closed}" + ("|null" if "null" in name else "")
    if "items" in schema:
        return f"[{render_schema(schema['items'], depth + 1)}]" + _limits(schema)
    if schema.get("format"):
        name += f"<{schema['format']}>"
    return name + _limits(schema)


def _limits(schema: dict[str, Any]) -> str:
    limits = [f"{sign}{schema[key]}" for key, sign in _LIMITS if key in schema]
    return f"({', '.join(limits)})" if limits else ""
