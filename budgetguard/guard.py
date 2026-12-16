"""RunGuard: counts what an agent run uses and stops it at the limits."""

from __future__ import annotations

import json
import time
from collections import Counter, deque

from .policy import Limits, Policy, ToolLimits
from .report import BudgetExceeded, StopReport

CYCLE_LENGTHS = (2, 3, 4)
RECENT_SHOWN = 8
ARG_PREVIEW = 60


class RunGuard:
    """Guards one run of one agent.

    Call `check(tool, args)` before each tool call and `record(tokens=, cost_usd=)`
    after it. Either raises BudgetExceeded when a limit is hit. Once a run has been
    stopped, every later call raises the same report again.
    """

    def __init__(self, policy: Policy | Limits | None = None, agent: str = "default", clock=time.monotonic):
        if policy is None:
            policy = Policy()
        elif isinstance(policy, Limits):
            policy = Policy(default=policy)
        self.policy = policy
        self.agent = agent
        self.limits = policy.for_agent(agent)
        self._clock = clock
        self._started = clock()
        self.steps = 0
        self.tokens = 0
        self.cost_usd = 0.0
        self.stopped: StopReport | None = None
        self._tool_calls: Counter = Counter()
        self._tool_tokens: Counter = Counter()
        self._tool_cost: Counter = Counter()
        self._keys: deque = deque(maxlen=self._history_size())
        self._labels: deque = deque(maxlen=RECENT_SHOWN)
        self._last_tool: str | None = None

    # ---- public API ---------------------------------------------------------

    @property
    def elapsed(self) -> float:
        return self._clock() - self._started

    def check(self, tool: str, args=None) -> None:
        """Call before running a tool. Counts the step and enforces the limits."""
        self._raise_if_stopped()
        self._check_time()
        lim = self.limits
        if lim.max_steps is not None and self.steps + 1 > lim.max_steps:
            self._stop("max_steps", lim.max_steps, self.steps + 1)
        tool_lim = self.policy.tool_limits(tool)
        calls = self._tool_calls[tool] + 1
        if tool_lim and tool_lim.max_calls is not None and calls > tool_lim.max_calls:
            self._stop("tool_max_calls", tool_lim.max_calls, calls, tool=tool)

        key = _call_key(tool, args)
        self._keys.append(key)
        self._labels.append(_label(tool, args))
        self.steps += 1
        self._tool_calls[tool] = calls
        self._last_tool = tool

        if lim.max_repeats is not None:
            window = list(self._keys)[-lim.window :]
            seen = window.count(key)
            if seen > lim.max_repeats:
                self._stop("max_repeats", lim.max_repeats, seen, tool=tool)
        if lim.max_cycles is not None:
            cycles = self._tail_cycles()
            if cycles > lim.max_cycles:
                self._stop("max_cycles", lim.max_cycles, cycles)

    def record(self, tokens: int = 0, cost_usd: float = 0.0, tool: str | None = None) -> None:
        """Call after a step with what it used. `tool` defaults to the last checked tool."""
        self._raise_if_stopped()
        if tokens < 0 or cost_usd < 0:
            raise ValueError("tokens and cost_usd cannot be negative")
        tool = tool or self._last_tool
        self.tokens += tokens
        self.cost_usd += cost_usd
        if tool is not None:
            self._tool_tokens[tool] += tokens
            self._tool_cost[tool] += cost_usd
        lim = self.limits
        if lim.max_tokens is not None and self.tokens > lim.max_tokens:
            self._stop("max_tokens", lim.max_tokens, self.tokens)
        if lim.max_cost_usd is not None and self.cost_usd > lim.max_cost_usd:
            self._stop("max_cost_usd", lim.max_cost_usd, round(self.cost_usd, 6))
        tool_lim = self.policy.tool_limits(tool) if tool else None
        if tool_lim:
            if tool_lim.max_tokens is not None and self._tool_tokens[tool] > tool_lim.max_tokens:
                self._stop("tool_max_tokens", tool_lim.max_tokens, self._tool_tokens[tool], tool=tool)
            if tool_lim.max_cost_usd is not None and self._tool_cost[tool] > tool_lim.max_cost_usd:
                self._stop("tool_max_cost_usd", tool_lim.max_cost_usd, round(self._tool_cost[tool], 6), tool=tool)
        self._check_time()

    # ---- internals ----------------------------------------------------------

    def _history_size(self) -> int:
        lim = self.limits
        need = lim.window
        if lim.max_cycles is not None:
            need = max(need, max(CYCLE_LENGTHS) * (lim.max_cycles + 1))
        return max(need, 1)

    def _raise_if_stopped(self) -> None:
        if self.stopped is not None:
            raise BudgetExceeded(self.stopped)

    def _check_time(self) -> None:
        limit = self.limits.max_seconds
        if limit is not None and self.elapsed > limit:
            self._stop("max_seconds", limit, round(self.elapsed, 3))

    def _tail_cycles(self) -> int:
        """The most times any 2 to 4 call pattern repeats back to back at the end of the run."""
        keys = list(self._keys)
        best = 0
        for length in CYCLE_LENGTHS:
            if len(keys) < length * 2:
                continue
            block = keys[-length:]
            if len(set(block)) == 1:
                continue  # one call repeated; max_repeats covers that
            count = 1
            end = len(keys) - length
            while end - length >= 0 and keys[end - length : end] == block:
                count += 1
                end -= length
            best = max(best, count)
        return best

    def _stop(self, reason: str, limit, observed, tool: str | None = None):
        self.stopped = StopReport(
            reason=reason,
            limit=limit,
            observed=observed,
            agent=self.agent,
            tool=tool,
            steps=self.steps,
            tokens=self.tokens,
            cost_usd=round(self.cost_usd, 6),
            elapsed_seconds=round(self.elapsed, 3),
            recent_calls=tuple(self._labels),
        )
        raise BudgetExceeded(self.stopped)


def _call_key(tool: str, args) -> str:
    try:
        text = json.dumps(args, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        text = repr(args)
    return f"{tool}\x00{text}"


def _label(tool: str, args) -> str:
    if args is None:
        return f"{tool}()"
    try:
        text = json.dumps(args, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        text = repr(args)
    if len(text) > ARG_PREVIEW:
        text = text[: ARG_PREVIEW - 3] + "..."
    return f"{tool}({text})"
