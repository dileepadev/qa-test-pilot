"""The two stages that use a model: planning, and explaining failures.

Neither agent can send a request to the API. Their tools only read what the run
already knows.
"""

import os

# PydanticAI prints a banner and looks for updates online unless told not to.
# QATestPilot only contacts the API under test and the chosen model.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

from qatestpilot.agents.analyst import analyse_failures
from qatestpilot.agents.budget import Budget
from qatestpilot.agents.models import resolve_model
from qatestpilot.agents.planner import plan_problems, plan_scenarios

__all__ = ["Budget", "analyse_failures", "plan_problems", "plan_scenarios", "resolve_model"]
