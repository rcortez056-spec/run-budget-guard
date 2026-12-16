"""Command line: python -m budgetguard check|replay ..."""

from __future__ import annotations

import argparse
import json
import sys

from .guard import RunGuard
from .policy import PolicyError, load_policy
from .report import BudgetExceeded


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="budgetguard", description="Check policies and replay recorded runs.")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="validate a policy file and print the limits it sets")
    check.add_argument("policy")
    check.add_argument("--agent", help="show the limits for this agent")

    replay = sub.add_parser("replay", help="replay a recorded run (JSON lines) and say where it would have stopped")
    replay.add_argument("policy")
    replay.add_argument("trace")
    replay.add_argument("--agent", default="default")
    replay.add_argument("--json", action="store_true", help="print the result as JSON")

    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy)
        if args.command == "check":
            return _check(policy, args.agent)
        return _replay(policy, args)
    except PolicyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except TraceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _check(policy, agent) -> int:
    print(f"policy OK: {len(policy.agents)} agent(s), {len(policy.tools)} tool(s)")
    print(f"default limits: {json.dumps(policy.default.as_dict(), sort_keys=True)}")
    if agent:
        print(f"limits for {agent}: {json.dumps(policy.for_agent(agent).as_dict(), sort_keys=True)}")
    for name, tool in sorted(policy.tools.items()):
        print(f"tool {name}: {json.dumps(tool.as_dict(), sort_keys=True)}")
    return 0


class TraceError(ValueError):
    pass


def read_trace(path):
    """Yield (line_number, step) for each line of a JSON-lines trace."""
    try:
        handle = open(path, encoding="utf-8")
    except OSError as exc:
        raise TraceError(f"cannot read {path}: {exc.strerror or exc}") from exc
    with handle:
        for number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                step = json.loads(line)
            except json.JSONDecodeError as exc:
                raise TraceError(f"{path} line {number}: not valid JSON ({exc.msg})") from exc
            if not isinstance(step, dict) or not isinstance(step.get("tool"), str):
                raise TraceError(f"{path} line {number}: each line needs a text 'tool' field")
            for name in ("tokens", "cost_usd", "t"):
                value = step.get(name, 0)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                    raise TraceError(f"{path} line {number}: '{name}' must be a number of 0 or more")
            yield number, step


def _replay(policy, args) -> int:
    now = [0.0]
    guard = RunGuard(policy, agent=args.agent, clock=lambda: now[0])
    total = 0
    result = {"stopped": False}
    for number, step in read_trace(args.trace):
        total += 1
        now[0] = float(step.get("t", now[0]))
        try:
            guard.check(step["tool"], step.get("args"))
            guard.record(tokens=int(step.get("tokens", 0)), cost_usd=float(step.get("cost_usd", 0.0)))
        except BudgetExceeded as exc:
            result = {"stopped": True, "line": number, "report": exc.report.as_dict()}
            break
    if args.json:
        result["steps_read"] = total
        print(json.dumps(result, indent=2, sort_keys=True))
    elif result["stopped"]:
        print(f"Stopped at trace line {result['line']} of {args.trace}")
        print(guard.stopped.format())
    else:
        print(f"Run stayed within its limits: {guard.steps} steps, {guard.tokens} tokens, ${guard.cost_usd:.4f}")
    return 1 if result["stopped"] else 0


if __name__ == "__main__":
    sys.exit(main())
