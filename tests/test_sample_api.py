"""The answer key has to be right, or every score built on it is wrong."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from qatestpilot.sample import ALL_BUG_IDS, PLANTED_BUGS, create_sample_app, load_sample_spec

NEW_USER = {"email": "grace@example.com", "name": "Grace"}


def _duplicate_email(api: TestClient) -> int:
    api.post("/users", json=NEW_USER)
    return api.post("/users", json=NEW_USER).status_code


def _bad_email(api: TestClient) -> int:
    return api.post("/users", json={"email": "nope", "name": "Grace"}).status_code


def _second_delete(api: TestClient) -> int:
    api.delete("/users/1")
    return api.delete("/users/1").status_code


def _bad_quantity(api: TestClient) -> int:
    return api.post("/orders", json={"user_id": 1, "quantity": 0}).status_code


def _order_for_nobody(api: TestClient) -> int:
    return api.post("/orders", json={"user_id": 999, "quantity": 1}).status_code


def _total_type(api: TestClient) -> str:
    order = api.post("/orders", json={"user_id": 1, "quantity": 2}).json()
    return type(api.get(f"/orders/{order['id']}").json()["total"]).__name__


# bug id: (how to see it, what the document says, what the bug does)
PROBES: dict[str, tuple[Callable[[TestClient], object], object, object]] = {
    "duplicate-email": (_duplicate_email, 409, 201),
    "email-not-validated": (_bad_email, 422, 201),
    "missing-user-is-200": (lambda api: api.get("/users/999").status_code, 404, 200),
    "second-delete-is-204": (_second_delete, 404, 204),
    "limit-not-checked": (lambda api: api.get("/users?limit=0").status_code, 422, 200),
    "quantity-not-checked": (_bad_quantity, 422, 201),
    "total-is-a-string": (_total_type, "float", "str"),
    "undocumented-400": (_order_for_nobody, 404, 400),
}


def test_every_bug_has_a_probe() -> None:
    assert set(PROBES) == ALL_BUG_IDS


@pytest.mark.parametrize("bug_id", sorted(PROBES))
def test_each_switch_turns_on_its_own_bug_and_no_other(bug_id: str) -> None:
    for other, (probe, correct, buggy) in PROBES.items():
        seen = probe(TestClient(create_sample_app({bug_id})))
        assert seen == (buggy if other == bug_id else correct), other


def test_without_bugs_the_api_follows_its_document() -> None:
    for probe, correct, _ in PROBES.values():
        assert probe(TestClient(create_sample_app(()))) == correct


def test_bugs_name_operations_the_document_has() -> None:
    operations = {
        operation["operationId"]
        for path in load_sample_spec()["paths"].values()
        for method, operation in path.items()
        if method != "parameters"
    }
    assert {bug.operation_id for bug in PLANTED_BUGS} <= operations


@pytest.mark.parametrize("body", [b"{", b"[]", b'{"email": 1, "name": "x"}'])
def test_a_malformed_user_is_refused(body: bytes) -> None:
    assert TestClient(create_sample_app()).post("/users", content=body).status_code == 422


def test_an_unknown_bug_is_an_error() -> None:
    with pytest.raises(ValueError, match="no-such-bug"):
        create_sample_app({"no-such-bug"})


def test_the_document_is_served() -> None:
    assert TestClient(create_sample_app()).get("/openapi.json").json() == load_sample_spec()
