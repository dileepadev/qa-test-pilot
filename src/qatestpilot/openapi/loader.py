"""Get an OpenAPI document from a URL or a file."""

import json
from pathlib import Path
from typing import Any

import httpx
import yaml

from qatestpilot.safety import TargetPolicy

MAX_DOCUMENT_BYTES = 10_000_000


class SpecError(Exception):
    """The specification cannot be read or used."""


class _Loader(yaml.SafeLoader):
    """A safe loader that leaves dates as text, because JSON has no dates."""


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def is_url(source: str) -> bool:
    """Say whether a source is a URL rather than a file path."""
    return source.lower().startswith(("http://", "https://"))


def load_document(
    source: str, policy: TargetPolicy, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Read an OpenAPI document.

    Args:
        source: An http or https URL, or the path of a local file.
        policy: The hosts this run may talk to. It applies to the document too.
        transport: Replaces the network in tests.

    Raises:
        SpecError: If the document cannot be read or is not OpenAPI 3.
        TargetNotAllowedError: If the URL's host is not approved.
    """
    if is_url(source):
        policy.check(source)
        return parse_document(_fetch(source, transport))
    try:
        path = Path(source)
        if path.stat().st_size > MAX_DOCUMENT_BYTES:
            raise SpecError(f"{source} is larger than {MAX_DOCUMENT_BYTES:,} bytes")
        return parse_document(path.read_bytes())
    except OSError as error:
        raise SpecError(f"Cannot read {source}: {error.strerror or error}") from error


def parse_document(content: bytes | str) -> dict[str, Any]:
    """Parse JSON or YAML, and check that it is an OpenAPI 3 document."""
    try:
        text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
        document = json.loads(text) if text.lstrip().startswith("{") else _load_yaml(text)
    except (ValueError, yaml.YAMLError, RecursionError) as error:
        raise SpecError(f"The specification is not valid JSON or YAML: {error}") from error
    if not isinstance(document, dict):
        raise SpecError("The specification is not a JSON or YAML object")
    if "swagger" in document:
        raise SpecError("This is a Swagger 2.0 document. Convert it to OpenAPI 3 first")
    if not str(document.get("openapi", "")).startswith("3."):
        raise SpecError("This is not an OpenAPI 3 document: it has no 'openapi: 3.x' field")
    return document


def _load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - _Loader is a SafeLoader


def _fetch(url: str, transport: httpx.BaseTransport | None) -> bytes:
    content = bytearray()
    try:
        # Redirects are not followed: they could lead to a host nobody approved.
        with (
            httpx.Client(transport=transport, timeout=30, trust_env=False) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                raise SpecError(f"{url} answered {response.status_code} instead of 200")
            for chunk in response.iter_bytes():
                content += chunk
                if len(content) > MAX_DOCUMENT_BYTES:
                    raise SpecError(f"{url} is larger than {MAX_DOCUMENT_BYTES:,} bytes")
    except httpx.HTTPError as error:
        raise SpecError(f"Cannot fetch {url}: {error or type(error).__name__}") from error
    return bytes(content)
