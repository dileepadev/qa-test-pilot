"""The sample API that QATestPilot is graded against.

``openapi.yaml`` is written by hand and says what should happen. The handlers
below do that, except where a planted bug is switched on.
"""

import re
from collections.abc import Collection
from importlib import resources
from typing import Any, TypeGuard

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from qatestpilot.sample.bugs import ALL_BUG_IDS

UNIT_PRICE = 9.99
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class _ProblemError(Exception):
    """Ends a request with an error response."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def load_sample_spec() -> dict[str, Any]:
    """Return the sample API's OpenAPI document."""
    text = resources.files("qatestpilot.sample").joinpath("openapi.yaml").read_text("utf-8")
    document: dict[str, Any] = yaml.safe_load(text)
    return document


def create_sample_app(bugs: Collection[str] = ALL_BUG_IDS) -> FastAPI:
    """Build the sample API with the given bugs switched on.

    Args:
        bugs: Ids from ``PLANTED_BUGS``. An empty collection gives an API that
            follows its document exactly.

    Raises:
        ValueError: If an id is not a planted bug.
    """
    active = frozenset(bugs)
    if unknown := active - ALL_BUG_IDS:
        raise ValueError(f"Unknown planted bugs: {', '.join(sorted(unknown))}")

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    users: dict[int, dict[str, Any]] = {
        1: {"id": 1, "email": "ada@example.com", "name": "Ada"},
        2: {"id": 2, "email": "alan@example.com", "name": "Alan"},
    }
    orders: dict[int, dict[str, Any]] = {}
    next_id = {"user": 3, "order": 1}

    def take_id(kind: str) -> int:
        value = next_id[kind]
        next_id[kind] += 1
        return value

    @app.exception_handler(_ProblemError)
    async def on_problem(_: Request, problem: _ProblemError) -> JSONResponse:
        return JSONResponse({"detail": problem.detail}, problem.status)

    @app.get("/openapi.json")
    async def openapi() -> dict[str, Any]:
        return load_sample_spec()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/users")
    async def list_users(request: Request) -> list[dict[str, Any]]:
        limit = _integer(request.query_params.get("limit", "20"), "limit")
        if not 1 <= limit <= 100 and "limit-not-checked" not in active:
            raise _ProblemError(422, "limit must be between 1 and 100")
        return list(users.values())[: max(limit, 0)]

    @app.post("/users", status_code=201)
    async def create_user(request: Request) -> dict[str, Any]:
        body = await _json_object(request)
        email, name = body.get("email"), body.get("name")
        if not isinstance(email, str):
            raise _ProblemError(422, "email must be a string")
        if not _EMAIL.fullmatch(email) and "email-not-validated" not in active:
            raise _ProblemError(422, "email is not an email address")
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            raise _ProblemError(422, "name must have 1 to 80 characters")
        taken = any(user["email"] == email for user in users.values())
        if taken and "duplicate-email" not in active:
            raise _ProblemError(409, "email is already in use")
        user_id = take_id("user")
        user = {"id": user_id, "email": email, "name": name}
        users[user_id] = user
        return user

    @app.get("/users/{user_id}")
    async def get_user(user_id: str) -> Any:
        user = users.get(_integer(user_id, "user_id"))
        if user is None and "missing-user-is-200" not in active:
            raise _ProblemError(404, "no such user")
        return user

    @app.delete("/users/{user_id}", status_code=204)
    async def delete_user(user_id: str) -> Response:
        user = users.pop(_integer(user_id, "user_id"), None)
        if user is None and "second-delete-is-204" not in active:
            raise _ProblemError(404, "no such user")
        return Response(status_code=204)

    @app.post("/orders", status_code=201)
    async def create_order(request: Request) -> dict[str, Any]:
        body = await _json_object(request)
        user_id, quantity = body.get("user_id"), body.get("quantity")
        if not _is_integer(user_id) or not _is_integer(quantity):
            raise _ProblemError(422, "user_id and quantity must be integers")
        if not 1 <= quantity <= 100 and "quantity-not-checked" not in active:
            raise _ProblemError(422, "quantity must be between 1 and 100")
        if user_id not in users:
            raise _ProblemError(400 if "undocumented-400" in active else 404, "no such user")
        order_id = take_id("order")
        order = {
            "id": order_id,
            "user_id": user_id,
            "quantity": quantity,
            "total": round(quantity * UNIT_PRICE, 2),
        }
        orders[order_id] = order
        return order

    @app.get("/orders/{order_id}")
    async def get_order(order_id: str) -> dict[str, Any]:
        order = orders.get(_integer(order_id, "order_id"))
        if order is None:
            raise _ProblemError(404, "no such order")
        if "total-is-a-string" in active:
            return {**order, "total": str(order["total"])}
        return order

    return app


def _integer(text: str, name: str) -> int:
    if not re.fullmatch(r"-?[0-9]{1,18}", text):
        raise _ProblemError(422, f"{name} must be an integer")
    return int(text)


def _is_integer(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


async def _json_object(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        raise _ProblemError(422, "the body must be JSON") from None
    if not isinstance(body, dict):
        raise _ProblemError(422, "the body must be a JSON object")
    return body
