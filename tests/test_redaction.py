"""Secrets do not reach the store, the report or a model."""

from qatestpilot.redaction import REDACTED, Redactor


def test_secret_names_are_hidden_at_any_depth() -> None:
    value = {"user": {"password": "p", "name": "Ada"}, "tokens": ["a", "b"], "token_count": 3}
    assert Redactor().value(value) == {
        "user": {"password": REDACTED, "name": "Ada"},
        "tokens": [REDACTED, REDACTED],
        "token_count": 3,
    }


def test_the_runs_own_credentials_are_hidden_wherever_they_appear() -> None:
    redactor = Redactor({"Authorization": "Bearer abc/123456"})
    assert redactor.text("you sent abc/123456") == f"you sent {REDACTED}"
    assert redactor.value({"echo": "Bearer abc/123456"}) == {"echo": REDACTED}
    assert redactor.url("http://localhost/abc%2F123456") == f"http://localhost/{REDACTED}"


def test_headers() -> None:
    headers = {"Set-Cookie": "id=1", "X-Api-Key": "k", "Accept": "*/*"}
    assert Redactor().headers(headers) == {
        "Set-Cookie": REDACTED,
        "X-Api-Key": REDACTED,
        "Accept": "*/*",
    }


def test_query_parameters() -> None:
    url = Redactor().url("http://localhost/x?api_key=k&page=2&empty=")
    assert url == f"http://localhost/x?api_key={REDACTED}&page=2&empty="


def test_a_very_short_header_value_does_not_garble_everything() -> None:
    assert Redactor({"X-Version": "1"}).text("11 users") == "11 users"
