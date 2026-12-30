"""How a request is built and a response is judged.

QATestPilot uses this module while it runs, and copies it next to every test
suite it generates. Both give the same verdict because both are this code. So
that it can be copied, it imports nothing from the rest of the package.

Paths are the small part of JSONPath that names one place in a document: ``$``
followed by ``.name``, ``['name']`` or ``[0]``. There are no wildcards or filters.
"""

import re
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from jsonschema import Draft202012Validator

_PLACEHOLDER = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
_PART = re.compile(r"\.(?P<name>[^.\[\]'\s]+)|\[(?P<index>-?\d+)\]|\['(?P<quoted>[^']+)'\]")


def parse_path(path: str) -> list[str | int]:
    """Split a path into names and indexes.

    Raises:
        ValueError: If the path uses anything outside the supported subset.
    """
    text = path.strip()
    if not text.startswith("$"):
        text = f"${text}" if text.startswith("[") else f"$.{text}"
    parts: list[str | int] = []
    position = 1
    while position < len(text):
        match = _PART.match(text, position)
        if match is None:
            raise ValueError(f"{path!r} is not a path like $.items[0].id")
        index = match["index"]
        parts.append(int(index) if index is not None else match["name"] or match["quoted"])
        position = match.end()
    return parts


def lookup(document: Any, path: str) -> tuple[bool, Any]:
    """Return whether the path exists in a document, and the value there."""
    value = document
    for part in parse_path(path):
        if isinstance(part, int):
            if not isinstance(value, list) or not -len(value) <= part < len(value):
                return False, None
            value = value[part]
        else:
            if not isinstance(value, dict) or part not in value:
                return False, None
            value = value[part]
    return True, value


def new_variables() -> dict[str, Any]:
    """Start a scenario's variables. ``unique`` differs on every attempt."""
    return {"unique": f"q{secrets.token_hex(4)}"}


def placeholders(value: Any) -> set[str]:
    """Find the names a value refers to as ``{{name}}``."""
    if isinstance(value, str):
        return set(_PLACEHOLDER.findall(value))
    if isinstance(value, dict):
        return {name for pair in value.items() for part in pair for name in placeholders(part)}
    if isinstance(value, list):
        return {name for item in value for name in placeholders(item)}
    return set()


def fill(value: Any, variables: Mapping[str, Any]) -> Any:
    """Replace every ``{{name}}``. One that stands alone keeps its type."""
    if isinstance(value, str):
        if whole := _PLACEHOLDER.fullmatch(value):
            return variables[whole[1]]
        return _PLACEHOLDER.sub(lambda match: str(variables[match[1]]), value)
    if isinstance(value, dict):
        return {fill(key, variables): fill(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item, variables) for item in value]
    return value


def build_path(template: str, params: Mapping[str, Any]) -> str:
    """Put parameters into a path. A value can never add a segment of its own."""

    def replace(match: re.Match[str]) -> str:
        text = quote(_text(params[match[1]]), safe="")
        return text.replace(".", "%2E") if text in {".", ".."} else text

    return re.sub(r"\{([^{}]+)\}", replace, template)


def build_query(params: Mapping[str, Any]) -> list[tuple[str, str]]:
    """List query parameters, repeating the name for each item of a list."""
    return [
        (name, _text(item))
        for name, value in params.items()
        for item in (value if isinstance(value, list) else [value])
        if item is not None
    ]


def same_json(left: Any, right: Any) -> bool:
    """Compare two JSON values. Unlike in Python, ``1`` is not ``true``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_json(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(same_json, left, right))
    return bool(left == right)


def schema_errors(body: Any, schema: Mapping[str, Any]) -> list[str]:
    """Say how a body breaks a JSON schema. ``format`` is not checked."""
    errors = Draft202012Validator(schema).iter_errors(body)
    return sorted(f"{error.json_path}: {error.message}"[:300] for error in errors)


def _text(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)
