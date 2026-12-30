"""No test may reach a real model."""

from pydantic_ai import models

import qatestpilot.agents  # noqa: F401 - sets PydanticAI's defaults first

models.ALLOW_MODEL_REQUESTS = False
