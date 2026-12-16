import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from budgetguard.__main__ import main


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.policy = self.dir / "policy.json"
        self.policy.write_text(json.dumps({
            "default": {"max_steps": 100, "max_cost_usd": 1.0, "max_repeats": 3},
            "agents": {"strict": {"max_steps": 2}},
        }))

    def tearDown(self):
        self._tmp.cleanup()

    def trace(self, steps):
        path = self.dir / "trace.jsonl"
        path.write_text("\n".join(json.dumps(s) for s in steps) + "\n")
        return str(path)

    def test_check_prints_limits(self):
        code, out, _ = run("check", str(self.policy), "--agent", "strict")
        self.assertEqual(code, 0)
        self.assertIn('"max_steps": 2', out)
        self.assertIn("1 agent(s)", out)

    def test_check_rejects_a_bad_policy(self):
        self.policy.write_text(json.dumps({"default": {"max_step": 1}}))
        code, _, err = run("check", str(self.policy))
        self.assertEqual(code, 2)
        self.assertIn("did you mean", err)

    def test_replay_within_limits_exits_zero(self):
        trace = self.trace([{"tool": "a", "args": i, "tokens": 10, "cost_usd": 0.1} for i in range(3)])
        code, out, _ = run("replay", str(self.policy), trace)
        self.assertEqual(code, 0)
        self.assertIn("3 steps, 30 tokens", out)

    def test_replay_reports_where_it_stopped(self):
        trace = self.trace([{"tool": "a", "args": i, "cost_usd": 0.4} for i in range(10)])
        code, out, _ = run("replay", str(self.policy), trace)
        self.assertEqual(code, 1)
        self.assertIn("Stopped at trace line 3", out)
        self.assertIn("cost budget used up", out)

    def test_replay_uses_the_agent_limits(self):
        trace = self.trace([{"tool": "a", "args": i} for i in range(5)])
        code, out, _ = run("replay", str(self.policy), trace, "--agent", "strict")
        self.assertEqual(code, 1)
        self.assertIn("Stopped at trace line 3", out)

    def test_replay_finds_loops(self):
        trace = self.trace([{"tool": "search", "args": {"q": "x"}} for _ in range(6)])
        code, out, _ = run("replay", str(self.policy), trace)
        self.assertEqual(code, 1)
        self.assertIn("the same call kept repeating", out)

    def test_replay_uses_the_t_field_for_wall_time(self):
        self.policy.write_text(json.dumps({"default": {"max_seconds": 5}}))
        trace = self.trace([{"tool": "a", "args": 1, "t": 1}, {"tool": "a", "args": 2, "t": 9}])
        code, out, _ = run("replay", str(self.policy), trace)
        self.assertEqual(code, 1)
        self.assertIn("wall-clock time ran out", out)

    def test_replay_json_output(self):
        trace = self.trace([{"tool": "a", "args": i} for i in range(5)])
        code, out, _ = run("replay", str(self.policy), trace, "--agent", "strict", "--json")
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertTrue(data["stopped"])
        self.assertEqual(data["report"]["reason"], "max_steps")

    def test_bad_trace_lines_exit_two_with_the_line_number(self):
        path = self.dir / "bad.jsonl"
        path.write_text('{"tool": "a"}\nnot json\n')
        code, _, err = run("replay", str(self.policy), str(path))
        self.assertEqual(code, 2)
        self.assertIn("line 2", err)

    def test_trace_needs_a_tool_name_and_sane_numbers(self):
        for line in ['{"args": 1}', '{"tool": "a", "tokens": -1}', '{"tool": "a", "cost_usd": "x"}']:
            with self.subTest(line=line):
                path = self.dir / "t.jsonl"
                path.write_text(line + "\n")
                code, _, _ = run("replay", str(self.policy), str(path))
                self.assertEqual(code, 2)

    def test_missing_trace_file(self):
        code, _, err = run("replay", str(self.policy), str(self.dir / "nope.jsonl"))
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)


if __name__ == "__main__":
    unittest.main()
