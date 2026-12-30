"""Nobody's server gets a request that its owner did not ask for."""

import pytest

from qatestpilot.safety import TargetNotAllowedError, TargetPolicy, is_loopback


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/x",
        "http://LOCALHOST./x",
        "http://api.localhost",
        "http://127.0.0.1:1",
        "http://127.8.8.8",
        "https://[::1]:8443/",
    ],
)
def test_this_machine_is_always_allowed(url: str) -> None:
    TargetPolicy().check(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com",
        "http://localhost.example.com",
        "http://127.0.0.1.example.com",
        "http://169.254.169.254/latest/meta-data",
        "http://0.0.0.0",
        "http://10.0.0.1",
        "http://2130706433",
    ],
)
def test_any_other_host_needs_approval(url: str) -> None:
    with pytest.raises(TargetNotAllowedError) as caught:
        TargetPolicy().check(url)
    assert caught.value.host is not None
    TargetPolicy([caught.value.host]).check(url)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://localhost",
        "localhost:80",
        "http://",
        "http://[::1",
        "http://a:b",
    ],
)
def test_other_kinds_of_url_are_refused_outright(url: str) -> None:
    with pytest.raises(TargetNotAllowedError) as caught:
        TargetPolicy(["localhost", "a"]).check(url)
    assert caught.value.host is None


def test_a_url_with_credentials_is_refused_without_repeating_them() -> None:
    with pytest.raises(TargetNotAllowedError) as caught:
        TargetPolicy().check("http://me:hunter2@localhost/")
    assert "hunter2" not in str(caught.value)


def test_approving_a_host_does_not_approve_its_subdomains() -> None:
    with pytest.raises(TargetNotAllowedError):
        TargetPolicy(["example.com"]).check("https://api.example.com")


def test_a_made_up_name_is_not_loopback() -> None:
    assert not is_loopback("notlocalhost")
