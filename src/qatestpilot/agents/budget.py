"""What a run's model calls may use, and what they have used."""

from dataclasses import dataclass, field

from pydantic_ai import RunUsage, UsageLimits

from qatestpilot.models import TokenUsage


@dataclass
class Budget:
    """One token limit shared by every model call in a run."""

    max_tokens: int = 300_000
    spent: RunUsage = field(default_factory=RunUsage)

    @property
    def limits(self) -> UsageLimits:
        """The limit in the form an agent takes. ``spent`` counts towards it."""
        return UsageLimits(total_tokens_limit=self.max_tokens, request_limit=100)

    def used(self) -> TokenUsage:
        """Return what has been used, for the run's record."""
        return TokenUsage(
            requests=self.spent.requests,
            input_tokens=self.spent.input_tokens,
            output_tokens=self.spent.output_tokens,
        )
