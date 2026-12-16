"""run-budget-guard: hard caps and loop detection for AI agent runs."""

from .guard import RunGuard
from .policy import Limits, Policy, PolicyError, ToolLimits, load_policy
from .report import BudgetExceeded, StopReport

__all__ = [
    "RunGuard",
    "Limits",
    "Policy",
    "PolicyError",
    "ToolLimits",
    "load_policy",
    "BudgetExceeded",
    "StopReport",
]
__version__ = "0.1.0"
