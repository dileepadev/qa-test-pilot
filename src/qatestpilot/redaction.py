"""Take secrets out of anything that is stored, printed or sent to a model."""

import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

REDACTED = "[redacted]"

_SECRET_NAME = re.compile(
    r"authorization|cookie|passw(or)?d|passphrase|secret|token|api[-_]?key|credential|session",
    re.IGNORECASE,
)


def is_secret_name(name: str) -> bool:
    """Say whether a header or field with this name probably holds a secret."""
    return _SECRET_NAME.search(name) is not None


class Redactor:
    """Hides values with secret-sounding names, and the run's own credentials."""

    def __init__(self, headers: Mapping[str, str] | None = None) -> None:
        self._secrets = sorted(_secret_values((headers or {}).values()), key=len, reverse=True)

    def text(self, text: str) -> str:
        """Hide the run's own credentials wherever they appear in some text."""
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return text

    def headers(self, headers: Mapping[str, str]) -> dict[str, str]:
        """Hide secret headers, and credentials inside the others."""
        return {
            name: REDACTED if is_secret_name(name) else self.text(value)
            for name, value in headers.items()
        }

    def value(self, value: Any, name: str = "") -> Any:
        """Hide secrets in a JSON value.

        Only text is hidden because of its name: a ``token_count`` of 12 is not
        a secret.
        """
        if isinstance(value, dict):
            return {self.text(str(key)): self.value(item, str(key)) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item, name) for item in value]
        if isinstance(value, str):
            return REDACTED if value and is_secret_name(name) else self.text(value)
        return value

    def url(self, url: str) -> str:
        """Hide secrets in a URL's query and path."""
        parts = urlsplit(url)
        query = [
            (name, REDACTED if is_secret_name(name) else value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
        ]
        return self.text(urlunsplit(parts._replace(query=urlencode(query, safe="[]"))))


def _secret_values(values: Iterable[str]) -> set[str]:
    """Collect credentials, with and without a scheme such as ``Bearer``."""
    found = set()
    for value in values:
        for candidate in (value, value.partition(" ")[2]):
            # Hiding something as short as "1" would garble every response.
            if len(candidate) >= 6:
                found |= {candidate, quote(candidate, safe="")}
    return found
