"""Limits for an agent run, and the policy file that holds them."""

from __future__ import annotations

import difflib
import json
import math
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

DEFAULT_LOOP_WINDOW = 20

COUNT_KEYS = ("max_steps", "max_tokens", "max_repeats", "max_cycles", "loop_window")
NUMBER_KEYS = ("max_cost_usd", "max_seconds")
TOOL_COUNT_KEYS = ("max_calls", "max_tokens")
TOOL_NUMBER_KEYS = ("max_cost_usd",)


class PolicyError(ValueError):
    """The policy is not valid. The message says which key or value."""


@dataclass(frozen=True)
class Limits:
    """Limits for one run. None means the limit is not set."""

    max_steps: int | None = None
    max_tokens: int | None = None
    max_cost_usd: float | None = None
    max_seconds: float | None = None
    max_repeats: int | None = None  # most times one call may appear in the last loop_window steps
    loop_window: int | None = None  # how many recent steps repeat detection looks at
    max_cycles: int | None = None  # most times a 2 to 4 step pattern may repeat back to back

    def merged(self, override: "Limits") -> "Limits":
        """This limits object with every field that `override` sets replaced."""
        values = {}
        for f in fields(self):
            new = getattr(override, f.name)
            values[f.name] = new if new is not None else getattr(self, f.name)
        return Limits(**values)

    @property
    def window(self) -> int:
        return self.loop_window if self.loop_window is not None else DEFAULT_LOOP_WINDOW

    def as_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None}


@dataclass(frozen=True)
class ToolLimits:
    """Limits for one tool, counted across a single run."""

    max_calls: int | None = None
    max_tokens: int | None = None
    max_cost_usd: float | None = None

    def as_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None}


@dataclass(frozen=True)
class Policy:
    """Default limits, per-agent overrides, and per-tool limits."""

    default: Limits = field(default_factory=Limits)
    agents: dict = field(default_factory=dict)  # agent name -> Limits
    tools: dict = field(default_factory=dict)  # tool name -> ToolLimits

    @classmethod
    def simple(cls, **limits) -> "Policy":
        """A policy with only default limits: Policy.simple(max_steps=50, max_cost_usd=1.0)."""
        try:
            return cls(default=Limits(**limits))
        except TypeError as exc:
            raise PolicyError(_unknown_key_message(next(iter(limits)), [f.name for f in fields(Limits)], "limits")) from exc

    def for_agent(self, agent: str) -> Limits:
        """The default limits with this agent's own limits laid over them."""
        override = self.agents.get(agent)
        return self.default.merged(override) if override is not None else self.default

    def tool_limits(self, tool: str) -> ToolLimits | None:
        return self.tools.get(tool)

    @classmethod
    def from_dict(cls, data) -> "Policy":
        if not isinstance(data, dict):
            raise PolicyError("the policy must be an object with 'default', 'agents' and 'tools' keys")
        _reject_unknown(data, ("default", "agents", "tools"), "the policy")
        default = _limits_from(data.get("default", {}), "default")
        agents = {}
        raw_agents = data.get("agents", {})
        if not isinstance(raw_agents, dict):
            raise PolicyError("'agents' must be an object of agent name -> limits")
        for name, raw in raw_agents.items():
            _check_name(name, "agent")
            agents[name] = _limits_from(raw, f"agents.{name}")
        tools = {}
        raw_tools = data.get("tools", {})
        if not isinstance(raw_tools, dict):
            raise PolicyError("'tools' must be an object of tool name -> limits")
        for name, raw in raw_tools.items():
            _check_name(name, "tool")
            tools[name] = _tool_limits_from(raw, f"tools.{name}")
        return cls(default=default, agents=agents, tools=tools)

    def as_dict(self) -> dict:
        return {
            "default": self.default.as_dict(),
            "agents": {n: l.as_dict() for n, l in self.agents.items()},
            "tools": {n: l.as_dict() for n, l in self.tools.items()},
        }


def load_policy(path) -> Policy:
    """Read a policy from a .json or .toml file."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PolicyError(f"cannot read {path}: {exc.strerror or exc}") from exc
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            data = json.loads(text)
        elif suffix == ".toml":
            import tomllib

            data = tomllib.loads(text)
        else:
            raise PolicyError(f"{path.name}: the policy file must end in .json or .toml")
    except (json.JSONDecodeError, ValueError) as exc:
        if isinstance(exc, PolicyError):
            raise
        raise PolicyError(f"{path.name}: not valid {suffix[1:].upper()}: {exc}") from exc
    try:
        return Policy.from_dict(data)
    except PolicyError as exc:
        raise PolicyError(f"{path.name}: {exc}") from exc


# ---- validation -------------------------------------------------------------


def _unknown_key_message(key, allowed, where) -> str:
    close = difflib.get_close_matches(str(key), allowed, n=1)
    hint = f" (did you mean '{close[0]}'?)" if close else ""
    return f"unknown key '{key}' in {where}{hint}"


def _reject_unknown(data: dict, allowed, where: str) -> None:
    for key in data:
        if key not in allowed:
            raise PolicyError(_unknown_key_message(key, allowed, where))


def _check_name(name, kind: str) -> None:
    if not isinstance(name, str) or not name.strip():
        raise PolicyError(f"{kind} names must be non-empty text")


def _limits_from(raw, where: str) -> Limits:
    if not isinstance(raw, dict):
        raise PolicyError(f"'{where}' must be an object of limits")
    _reject_unknown(raw, COUNT_KEYS + NUMBER_KEYS, where)
    values = {}
    for key, value in raw.items():
        values[key] = _count(value, f"{where}.{key}") if key in COUNT_KEYS else _number(value, f"{where}.{key}")
    return Limits(**values)


def _tool_limits_from(raw, where: str) -> ToolLimits:
    if not isinstance(raw, dict):
        raise PolicyError(f"'{where}' must be an object of limits")
    _reject_unknown(raw, TOOL_COUNT_KEYS + TOOL_NUMBER_KEYS, where)
    values = {}
    for key, value in raw.items():
        values[key] = _count(value, f"{where}.{key}") if key in TOOL_COUNT_KEYS else _number(value, f"{where}.{key}")
    return ToolLimits(**values)


def _count(value, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PolicyError(f"{where} must be a whole number of 1 or more, got {value!r}")
    return value


def _number(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise PolicyError(f"{where} must be a number above 0, got {value!r}")
    return value
