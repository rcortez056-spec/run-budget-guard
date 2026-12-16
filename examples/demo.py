"""A simulated agent that gets stuck, and the guard stopping it.

Nothing here calls a model or the network. The "agent" is a loop that picks a
tool call from a fixed script, so the output is the same every run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from budgetguard import BudgetExceeded, RunGuard, load_policy  # noqa: E402


def stuck_agent():
    """Searches, opens a page, finds nothing new, and does it all again."""
    while True:
        yield "web_search", {"q": "pricing page"}, 900, 0.01
        yield "open_page", {"url": "https://example.com/a"}, 1500, 0.02


def main() -> int:
    policy = load_policy(Path(__file__).with_name("policy.json"))
    guard = RunGuard(policy, agent="researcher")
    try:
        for tool, args, tokens, cost in stuck_agent():
            guard.check(tool, args)
            guard.record(tokens=tokens, cost_usd=cost)
    except BudgetExceeded as stop:
        print(stop.report.format())
        assert stop.report.reason == "max_repeats", stop.report.reason
        return 0
    print("the guard did not stop the run")
    return 1


if __name__ == "__main__":
    sys.exit(main())
