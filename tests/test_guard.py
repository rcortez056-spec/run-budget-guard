import unittest

from budgetguard import BudgetExceeded, Limits, Policy, RunGuard, ToolLimits


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def make(limits=None, agent="a", tools=None, agents=None):
    clock = Clock()
    policy = Policy(default=limits or Limits(), agents=agents or {}, tools=tools or {})
    return RunGuard(policy, agent=agent, clock=clock), clock


class StepLimit(unittest.TestCase):
    def test_allows_exactly_max_steps_then_stops(self):
        g, _ = make(Limits(max_steps=3))
        for i in range(3):
            g.check("t", {"i": i})
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("t", {"i": 3})
        self.assertEqual(ctx.exception.report.reason, "max_steps")
        self.assertEqual(ctx.exception.report.limit, 3)
        self.assertEqual(ctx.exception.report.observed, 4)

    def test_refused_step_is_not_counted(self):
        g, _ = make(Limits(max_steps=1))
        g.check("t", 1)
        with self.assertRaises(BudgetExceeded):
            g.check("t", 2)
        self.assertEqual(g.steps, 1)


class UsageLimits(unittest.TestCase):
    def test_tokens_stop_when_exceeded_not_when_reached(self):
        g, _ = make(Limits(max_tokens=100))
        g.check("t", 1)
        g.record(tokens=100)  # equal to the cap is fine
        g.check("t", 2)
        with self.assertRaises(BudgetExceeded) as ctx:
            g.record(tokens=1)
        self.assertEqual(ctx.exception.report.reason, "max_tokens")
        self.assertEqual(ctx.exception.report.observed, 101)

    def test_cost_accumulates_across_steps(self):
        g, _ = make(Limits(max_cost_usd=0.50))
        for i in range(5):
            g.check("t", i)
            g.record(cost_usd=0.10)
        g.check("t", 99)
        with self.assertRaises(BudgetExceeded) as ctx:
            g.record(cost_usd=0.01)
        self.assertEqual(ctx.exception.report.reason, "max_cost_usd")

    def test_negative_usage_is_rejected(self):
        g, _ = make()
        g.check("t")
        with self.assertRaises(ValueError):
            g.record(tokens=-5)
        with self.assertRaises(ValueError):
            g.record(cost_usd=-0.1)


class WallClock(unittest.TestCase):
    def test_stops_when_time_is_over_on_check(self):
        g, clock = make(Limits(max_seconds=10))
        g.check("t", 1)
        clock.now = 10
        g.check("t", 2)  # exactly at the limit is fine
        clock.now = 10.5
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("t", 3)
        self.assertEqual(ctx.exception.report.reason, "max_seconds")

    def test_stops_when_time_is_over_on_record(self):
        g, clock = make(Limits(max_seconds=5))
        g.check("t")
        clock.now = 6
        with self.assertRaises(BudgetExceeded) as ctx:
            g.record(tokens=1)
        self.assertEqual(ctx.exception.report.reason, "max_seconds")


class RepeatDetection(unittest.TestCase):
    def test_same_call_repeated_past_the_limit(self):
        g, _ = make(Limits(max_repeats=3))
        for _ in range(3):
            g.check("search", {"q": "x"})
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("search", {"q": "x"})
        self.assertEqual(ctx.exception.report.reason, "max_repeats")
        self.assertEqual(ctx.exception.report.observed, 4)

    def test_different_arguments_are_not_repeats(self):
        g, _ = make(Limits(max_repeats=2))
        for i in range(20):
            g.check("search", {"q": i})

    def test_argument_order_does_not_hide_a_repeat(self):
        g, _ = make(Limits(max_repeats=1))
        g.check("t", {"a": 1, "b": 2})
        with self.assertRaises(BudgetExceeded):
            g.check("t", {"b": 2, "a": 1})

    def test_same_args_different_tool_is_not_a_repeat(self):
        g, _ = make(Limits(max_repeats=1))
        g.check("read", {"p": 1})
        g.check("write", {"p": 1})

    def test_repeats_outside_the_window_are_forgotten(self):
        g, _ = make(Limits(max_repeats=2, loop_window=5))
        g.check("t", "same")
        g.check("t", "same")
        for i in range(5):
            g.check("t", f"other{i}")
        g.check("t", "same")  # the earlier two are 6+ steps back
        g.check("t", "same")

    def test_repeats_inside_the_window_count(self):
        g, _ = make(Limits(max_repeats=2, loop_window=5))
        g.check("t", "same")
        g.check("t", "o1")
        g.check("t", "same")
        g.check("t", "o2")
        with self.assertRaises(BudgetExceeded):
            g.check("t", "same")

    def test_window_holds_even_when_cycle_detection_keeps_longer_history(self):
        g, _ = make(Limits(max_repeats=2, loop_window=3, max_cycles=10))
        g.check("t", "same")
        g.check("t", "o1")
        g.check("t", "o2")
        g.check("t", "o3")
        g.check("t", "same")  # the first "same" is now outside the 3 step window
        g.check("t", "o4")
        g.check("t", "same")

    def test_unserializable_args_still_work(self):
        g, _ = make(Limits(max_repeats=1))
        g.check("t", {"obj": object})
        with self.assertRaises(BudgetExceeded):
            g.check("t", {"obj": object})


class CycleDetection(unittest.TestCase):
    def test_two_call_pattern(self):
        g, _ = make(Limits(max_cycles=3))
        with self.assertRaises(BudgetExceeded) as ctx:
            for _ in range(10):
                g.check("read", "f")
                g.check("write", "f")
        report = ctx.exception.report
        self.assertEqual(report.reason, "max_cycles")
        self.assertEqual(report.observed, 4)

    def test_three_call_pattern(self):
        g, _ = make(Limits(max_cycles=2))
        with self.assertRaises(BudgetExceeded):
            for _ in range(10):
                for name in ("a", "b", "c"):
                    g.check(name)

    def test_pattern_at_the_limit_is_allowed(self):
        g, _ = make(Limits(max_cycles=3))
        for _ in range(3):
            g.check("read", "f")
            g.check("write", "f")

    def test_progress_breaks_the_cycle(self):
        g, _ = make(Limits(max_cycles=2))
        for i in range(30):
            g.check("read", i)
            g.check("write", i)

    def test_single_call_repeated_is_left_to_max_repeats(self):
        g, _ = make(Limits(max_cycles=1))
        for _ in range(10):
            g.check("same")


class ToolLimitsTests(unittest.TestCase):
    def test_tool_call_cap(self):
        g, _ = make(tools={"web": ToolLimits(max_calls=2)})
        g.check("web", 1)
        g.check("other", 1)
        g.check("web", 2)
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("web", 3)
        self.assertEqual(ctx.exception.report.reason, "tool_max_calls")
        self.assertEqual(ctx.exception.report.tool, "web")

    def test_tool_token_and_cost_caps_are_per_tool(self):
        g, _ = make(tools={"llm": ToolLimits(max_tokens=100, max_cost_usd=1.0)})
        g.check("other", 1)
        g.record(tokens=10_000, cost_usd=50)  # not the guarded tool
        g.check("llm", 1)
        g.record(tokens=100, cost_usd=1.0)
        g.check("llm", 2)
        with self.assertRaises(BudgetExceeded) as ctx:
            g.record(tokens=1)
        self.assertEqual(ctx.exception.report.reason, "tool_max_tokens")

    def test_record_can_name_the_tool(self):
        g, _ = make(tools={"llm": ToolLimits(max_cost_usd=0.5)})
        g.check("planner")
        with self.assertRaises(BudgetExceeded) as ctx:
            g.record(cost_usd=0.6, tool="llm")
        self.assertEqual(ctx.exception.report.reason, "tool_max_cost_usd")


class PerAgent(unittest.TestCase):
    def test_agent_override_wins_and_rest_inherits(self):
        agents = {"cheap": Limits(max_steps=2)}
        g, _ = make(Limits(max_steps=100, max_tokens=50), agent="cheap", agents=agents)
        self.assertEqual(g.limits.max_steps, 2)
        self.assertEqual(g.limits.max_tokens, 50)
        g2, _ = make(Limits(max_steps=100), agent="other", agents=agents)
        self.assertEqual(g2.limits.max_steps, 100)


class StickyStop(unittest.TestCase):
    def test_after_a_stop_every_call_raises_the_same_report(self):
        g, _ = make(Limits(max_steps=1))
        g.check("t", 1)
        with self.assertRaises(BudgetExceeded) as first:
            g.check("t", 2)
        with self.assertRaises(BudgetExceeded) as again:
            g.check("t", 3)
        with self.assertRaises(BudgetExceeded):
            g.record(tokens=1)
        self.assertIs(first.exception.report, again.exception.report)


class ReportTests(unittest.TestCase):
    def test_report_text_names_the_cause_and_recent_calls(self):
        g, clock = make(Limits(max_repeats=2), agent="researcher")
        clock.now = 3.5
        g.check("search", {"q": "x"})
        g.record(tokens=40, cost_usd=0.02)
        g.check("search", {"q": "x"})
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("search", {"q": "x"})
        text = ctx.exception.report.format()
        self.assertIn("the same call kept repeating", text)
        self.assertIn("researcher", text)
        self.assertIn('search({"q": "x"})', text)
        self.assertIn("3 steps, 40 tokens, $0.0200, 3.5s", text)

    def test_report_as_dict_is_json_ready(self):
        import json

        g, _ = make(Limits(max_steps=1))
        g.check("t")
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("t")
        data = ctx.exception.report.as_dict()
        json.dumps(data)
        self.assertEqual(data["reason"], "max_steps")
        self.assertEqual(data["summary"], "too many steps")

    def test_long_arguments_are_cut_in_the_report(self):
        g, _ = make(Limits(max_steps=1))
        g.check("t", {"text": "x" * 500})
        with self.assertRaises(BudgetExceeded) as ctx:
            g.check("t", {"text": "y"})
        self.assertTrue(all(len(c) < 90 for c in ctx.exception.report.recent_calls))


class NoLimits(unittest.TestCase):
    def test_a_guard_with_no_limits_never_stops(self):
        g = RunGuard()
        for i in range(500):
            g.check("t", i % 3)
            g.record(tokens=1000, cost_usd=1)


if __name__ == "__main__":
    unittest.main()
