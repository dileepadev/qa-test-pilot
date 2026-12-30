"""Replace every ``$ref`` in a document with what it points at."""

from typing import Any
from urllib.parse import unquote

from qatestpilot.openapi.loader import SpecError

# Expanding references can grow a small document enormously, by accident or on purpose.
MAX_NODES = 200_000

# Keywords whose value is data. A "$ref" in there is somebody's example.
_DATA_KEYS = frozenset({"example", "examples", "default", "enum", "const"})

# Keywords whose keys are names somebody chose, so "example" is a property there.
_NAME_MAPS = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "responses", "content", "headers"}
)


class Resolver:
    """Expands the references of one document.

    A recursive reference becomes an empty schema, which accepts anything: a tree
    of unknown depth cannot be written out in full.
    """

    def __init__(self, document: dict[str, Any]) -> None:
        self._document = document
        self._is_30 = str(document.get("openapi", "")).startswith("3.0")
        self._nodes = 0

    def expand(self, node: Any) -> Any:
        """Return a copy of a node with its references replaced."""
        try:
            return self._expand(node, (), names=False)
        except RecursionError as error:
            raise SpecError("The specification is nested too deeply") from error

    def _expand(self, node: Any, trail: tuple[str, ...], *, names: bool) -> Any:
        self._nodes += 1
        if self._nodes > MAX_NODES:
            raise SpecError("The specification is too large once its references are expanded")
        if isinstance(node, list):
            return [self._expand(item, trail, names=False) for item in node]
        if not isinstance(node, dict):
            return node
        reference = node.get("$ref")
        if isinstance(reference, str) and not names:
            if reference in trail:
                return {}
            target = self._expand(self._find(reference), (*trail, reference), names=False)
            siblings = {key: value for key, value in node.items() if key != "$ref"}
            if not siblings or not isinstance(target, dict):
                return target
            return {**target, **self._expand(siblings, trail, names=False)}
        expanded = {
            str(key): value
            if key in _DATA_KEYS and not names
            else self._expand(value, trail, names=key in _NAME_MAPS and not names)
            for key, value in node.items()
        }
        return expanded if names or not self._is_30 else _modernise(expanded)

    def _find(self, reference: str) -> Any:
        if not reference.startswith("#/"):
            raise SpecError(
                f"{reference!r} points outside the document. Bundle the specification into one file"
            )
        node: Any = self._document
        for part in reference[2:].split("/"):
            key = unquote(part).replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and key in node:
                node = node[key]
            elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
                node = node[int(key)]
            else:
                raise SpecError(f"{reference!r} points at nothing")
        return node


def _modernise(schema: dict[str, Any]) -> dict[str, Any]:
    """Turn OpenAPI 3.0's own schema keywords into JSON Schema."""
    result = dict(schema)
    for limit, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if isinstance(result.get(exclusive), bool) and result.pop(exclusive) and limit in result:
            result[exclusive] = result.pop(limit)
    if isinstance(result.get("nullable"), bool) and result.pop("nullable"):
        if isinstance(result.get("enum"), list) and None not in result["enum"]:
            result["enum"] = [*result["enum"], None]
        if isinstance(result.get("type"), str):
            result["type"] = [result["type"], "null"]
        else:
            result = {"anyOf": [result, {"type": "null"}]}
    return result
