"""One flat list of endpoints, whatever the document looked like."""

import re
from typing import Any
from urllib.parse import urljoin

from pydantic import BaseModel, ConfigDict, Field

from qatestpilot.openapi.loader import SpecError, is_url

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


class Parameter(BaseModel):
    """A path, query, header or cookie parameter."""

    model_config = ConfigDict(extra="forbid")

    name: str
    location: str
    required: bool = False
    description: str = ""
    json_schema: dict[str, Any] = Field(default_factory=dict)


class Body(BaseModel):
    """The JSON body an endpoint accepts."""

    model_config = ConfigDict(extra="forbid")

    required: bool = False
    json_schema: dict[str, Any] = Field(default_factory=dict)


class Response(BaseModel):
    """A response the document declares."""

    model_config = ConfigDict(extra="forbid")

    description: str = ""
    json_schema: dict[str, Any] | None = None


class Endpoint(BaseModel):
    """One method on one path."""

    model_config = ConfigDict(extra="forbid")

    operation_id: str
    method: str
    path: str
    summary: str = ""
    secured: bool = False
    parameters: list[Parameter] = Field(default_factory=list)
    body: Body | None = None
    other_body_types: list[str] = Field(default_factory=list)
    responses: dict[str, Response] = Field(default_factory=dict)

    @property
    def path_names(self) -> list[str]:
        """The placeholders in the path, in order."""
        return re.findall(r"\{([^{}]+)\}", self.path)

    def response_for(self, status: int) -> Response | None:
        """Find the declared response for a status, by code, range or default."""
        for key in (str(status), f"{status // 100}XX", f"{status // 100}xx", "default"):
            if key in self.responses:
                return self.responses[key]
        return None


class EndpointIndex(BaseModel):
    """Every endpoint of one API."""

    model_config = ConfigDict(extra="forbid")

    title: str
    version: str = ""
    server_url: str | None = None
    endpoints: list[Endpoint]

    def get(self, operation_id: str) -> Endpoint | None:
        """Find an endpoint by its operation id."""
        return next((item for item in self.endpoints if item.operation_id == operation_id), None)


def build_index(document: dict[str, Any], source: str | None = None) -> EndpointIndex:
    """Turn an OpenAPI document into an index.

    Args:
        document: A parsed OpenAPI 3 document.
        source: Where it came from. A relative server URL is resolved against it.

    Raises:
        SpecError: If the document has no usable endpoint, or a reference is broken.
    """
    # Imported here because the resolver raises the loader's errors too.
    from qatestpilot.openapi.resolve import Resolver

    resolver = Resolver(document)
    paths = document.get("paths")
    if not isinstance(paths, dict):
        raise SpecError("The specification has no paths")

    endpoints: list[Endpoint] = []
    taken: set[str] = set()
    for path, raw_item in paths.items():
        item = resolver.expand(raw_item)
        if not isinstance(item, dict):
            continue
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            wanted = str(operation.get("operationId") or f"{method}{path}")
            operation_id = _unique(_identifier(wanted), taken)
            endpoints.append(_endpoint(operation_id, method, str(path), operation, item, document))
    if not endpoints:
        raise SpecError("The specification has no endpoints")

    info = _mapping(document.get("info"))
    return EndpointIndex(
        title=str(info.get("title") or "Untitled API"),
        version=str(info.get("version") or ""),
        server_url=_server_url(document, source),
        endpoints=endpoints,
    )


def _endpoint(
    operation_id: str,
    method: str,
    path: str,
    operation: dict[str, Any],
    item: dict[str, Any],
    document: dict[str, Any],
) -> Endpoint:
    # An operation's parameter replaces the path's parameter of the same name and place.
    parameters: dict[tuple[str, str], Parameter] = {}
    for raw in [*_list(item.get("parameters")), *_list(operation.get("parameters"))]:
        if isinstance(raw, dict) and "name" in raw and "in" in raw:
            parameter = Parameter(
                name=str(raw["name"]),
                location=str(raw["in"]),
                required=bool(raw.get("required")) or raw["in"] == "path",
                description=_line(raw.get("description")),
                json_schema=_mapping(raw.get("schema")),
            )
            parameters[(parameter.name, parameter.location)] = parameter

    body, other_types = None, []
    if isinstance(raw_body := operation.get("requestBody"), dict):
        content = _mapping(raw_body.get("content"))
        schema = _json_schema(content)
        if schema is not None:
            body = Body(required=bool(raw_body.get("required")), json_schema=schema)
        else:
            other_types = sorted(content)

    security = operation.get("security", document.get("security"))
    return Endpoint(
        operation_id=operation_id,
        method=method.upper(),
        path=path,
        summary=_line(operation.get("summary") or operation.get("description")),
        # An empty requirement ({}) in the list makes signing in optional.
        secured=bool(security) and {} not in _list(security),
        parameters=list(parameters.values()),
        body=body,
        other_body_types=other_types,
        responses={
            str(status): Response(
                description=_line(response.get("description")),
                json_schema=_json_schema(_mapping(response.get("content"))),
            )
            for status, response in _mapping(operation.get("responses")).items()
            if isinstance(response, dict)
        },
    )


def _json_schema(content: dict[str, Any]) -> dict[str, Any] | None:
    for media_type, value in content.items():
        name = media_type.split(";")[0].strip().lower()
        if name == "application/json" or name.endswith("+json"):
            return _mapping(_mapping(value).get("schema"))
    return None


def _server_url(document: dict[str, Any], source: str | None) -> str | None:
    servers = _list(document.get("servers"))
    server = _mapping(servers[0]) if servers else {}
    url = str(server.get("url") or "/")
    for name, variable in _mapping(server.get("variables")).items():
        url = url.replace(f"{{{name}}}", str(_mapping(variable).get("default", "")))
    if source is not None and is_url(source):
        url = urljoin(source, url)
    return url.rstrip("/") if is_url(url) else None


def _identifier(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_") or "operation"


def _unique(name: str, taken: set[str]) -> str:
    candidate, number = name, 2
    while candidate in taken:
        candidate, number = f"{name}_{number}", number + 1
    taken.add(candidate)
    return candidate


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())[:300]


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []
