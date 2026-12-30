"""The small part of JSONPath that checks and captures use.

A path is ``$`` followed by ``.name``, ``['name']`` or ``[0]``. It names one
place in a document, so there are no wildcards, filters or slices.
"""

import re
from typing import Any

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
