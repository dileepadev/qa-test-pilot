"""Which hosts QATestPilot may send requests to.

Loopback addresses are always allowed. Every other host has to be named by the
person who started the run. Nothing a specification, a model or an HTTP caller
says can add a host.
"""

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit


class TargetNotAllowedError(Exception):
    """A URL points at a host nobody approved, or is not a plain HTTP URL."""

    def __init__(self, message: str, host: str | None = None) -> None:
        super().__init__(message)
        self.host = host


def is_loopback(host: str) -> bool:
    """Say whether a host name always means this machine."""
    name = _normalise(host)
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


class TargetPolicy:
    """The hosts one run may talk to."""

    def __init__(self, allowed_hosts: Iterable[str] = ()) -> None:
        self._allowed = frozenset(_normalise(host) for host in allowed_hosts if host.strip())

    def check(self, url: str) -> None:
        """Refuse a URL that this run may not call.

        Raises:
            TargetNotAllowedError: With ``host`` set when approving that host
                would be enough to continue.
        """
        try:
            parts = urlsplit(url)
            host, _ = parts.hostname, parts.port
        except ValueError as error:
            raise TargetNotAllowedError(f"{url!r} is not a valid URL: {error}") from error
        if parts.scheme not in {"http", "https"} or not host:
            raise TargetNotAllowedError(f"{url!r} is not an http or https URL")
        if parts.username is not None or parts.password is not None:
            raise TargetNotAllowedError("The URL contains credentials. Pass them as a header")
        if not is_loopback(host) and _normalise(host) not in self._allowed:
            raise TargetNotAllowedError(
                f"{host} is not this machine, and nobody has approved sending requests to it",
                host=_normalise(host),
            )


def _normalise(host: str) -> str:
    return host.strip().lower().strip("[]").rstrip(".")
