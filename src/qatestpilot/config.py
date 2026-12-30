"""Settings that come from the environment."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from ``QATESTPILOT_*`` variables. Command-line options win over them."""

    model_config = SettingsConfigDict(env_prefix="QATESTPILOT_")

    model: str = "anthropic:claude-opus-5"
    database: Path = Path(".qatestpilot/runs.db")
    allowed_hosts: str = ""
    max_tokens: int = 300_000

    # These only matter to `qatestpilot serve`.
    api_token: SecretStr = SecretStr("")
    service_allow_destructive: bool = False
    service_max_requests: int = Field(default=200, ge=1)
    service_concurrency: int = Field(default=2, ge=1)

    @property
    def allowed_host_list(self) -> list[str]:
        """The approved hosts. The variable separates them with commas."""
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]
