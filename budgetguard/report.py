"""The report a stopped run leaves behind."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

REASONS = {
    "max_steps": "too many steps",
    "max_tokens": "token budget used up",
    "max_cost_usd": "cost budget used up",
    "max_seconds": "wall-clock time ran out",
    "max_repeats": "the same call kept repeating",
    "max_cycles": "a short pattern of calls kept repeating",
    "tool_max_calls": "a tool was called too many times",
    "tool_max_tokens": "a tool used too many tokens",
    "tool_max_cost_usd": "a tool cost too much",
}


@dataclass(frozen=True)
class StopReport:
    reason: str  # one of the keys in REASONS
    limit: float  # the limit that was hit
    observed: float  # what the run had reached
    agent: str
    tool: str | None  # the tool involved, when the limit is about one
    steps: int
    tokens: int
    cost_usd: float
    elapsed_seconds: float
    recent_calls: tuple = field(default_factory=tuple)  # last few "tool(args)" strings, oldest first

    @property
    def summary(self) -> str:
        return REASONS.get(self.reason, self.reason)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["recent_calls"] = list(self.recent_calls)
        data["summary"] = self.summary
        return data

    def format(self) -> str:
        lines = [
            f"Run stopped: {self.summary}",
            f"  agent:     {self.agent}",
            f"  limit:     {self.reason} = {_num(self.limit)}",
            f"  reached:   {_num(self.observed)}",
        ]
        if self.tool:
            lines.append(f"  tool:      {self.tool}")
        lines.append(
            f"  totals:    {self.steps} steps, {self.tokens} tokens, "
            f"${self.cost_usd:.4f}, {self.elapsed_seconds:.1f}s"
        )
        if self.recent_calls:
            lines.append("  last calls:")
            for call in self.recent_calls:
                lines.append(f"    {call}")
        return "\n".join(lines)


class BudgetExceeded(Exception):
    """Raised when a run hits a limit. The details are in `.report`."""

    def __init__(self, report: StopReport):
        super().__init__(report.format())
        self.report = report


def _num(value) -> str:
    if isinstance(value, float) and not value.is_integer():
        return f"{value:g}"
    return str(int(value))
