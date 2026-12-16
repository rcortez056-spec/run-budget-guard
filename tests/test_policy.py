import json
import tempfile
import unittest
from pathlib import Path

from budgetguard import Limits, Policy, PolicyError, load_policy


def write(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, encoding="utf-8")
    return path


class PolicyFile(unittest.TestCase):
    def test_json_policy_loads(self):
        data = {
            "default": {"max_steps": 50, "max_cost_usd": 1.5},
            "agents": {"researcher": {"max_steps": 200}},
            "tools": {"web_search": {"max_calls": 10}},
        }
        with tempfile.TemporaryDirectory() as d:
            policy = load_policy(write(d, "p.json", json.dumps(data)))
        self.assertEqual(policy.default.max_steps, 50)
        self.assertEqual(policy.for_agent("researcher").max_steps, 200)
        self.assertEqual(policy.for_agent("researcher").max_cost_usd, 1.5)
        self.assertEqual(policy.for_agent("nobody").max_steps, 50)
        self.assertEqual(policy.tool_limits("web_search").max_calls, 10)
        self.assertIsNone(policy.tool_limits("other"))

    def test_toml_policy_loads(self):
        text = '[default]\nmax_tokens = 1000\n[agents.writer]\nmax_seconds = 30\n[tools.shell]\nmax_calls = 5\n'
        with tempfile.TemporaryDirectory() as d:
            policy = load_policy(write(d, "p.toml", text))
        self.assertEqual(policy.for_agent("writer").max_seconds, 30)
        self.assertEqual(policy.for_agent("writer").max_tokens, 1000)
        self.assertEqual(policy.tool_limits("shell").max_calls, 5)

    def test_unknown_key_gets_a_did_you_mean(self):
        with self.assertRaises(PolicyError) as ctx:
            Policy.from_dict({"default": {"max_step": 5}})
        self.assertIn("did you mean 'max_steps'", str(ctx.exception))

    def test_unknown_top_level_key(self):
        with self.assertRaises(PolicyError):
            Policy.from_dict({"defaults": {}})

    def test_bad_values_are_rejected(self):
        bad = [
            {"default": {"max_steps": 0}},
            {"default": {"max_steps": 2.5}},
            {"default": {"max_steps": True}},
            {"default": {"max_steps": "10"}},
            {"default": {"max_cost_usd": -1}},
            {"default": {"max_cost_usd": float("nan")}},
            {"default": {"max_seconds": float("inf")}},
            {"default": {"max_seconds": 0}},
            {"agents": {"a": {"max_calls": 3}}},
            {"tools": {"t": {"max_steps": 3}}},
            {"tools": {"t": {"max_calls": 0}}},
            {"tools": {"": {"max_calls": 1}}},
            {"agents": []},
            [],
        ]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(PolicyError):
                    Policy.from_dict(data)

    def test_errors_name_the_file_and_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(d, "bad.json", json.dumps({"agents": {"x": {"max_steps": -1}}}))
            with self.assertRaises(PolicyError) as ctx:
                load_policy(path)
        message = str(ctx.exception)
        self.assertIn("bad.json", message)
        self.assertIn("agents.x.max_steps", message)

    def test_broken_files(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in [("a.json", "{nope"), ("b.toml", "x ="), ("c.yaml", "a: 1")]:
                with self.subTest(name=name):
                    with self.assertRaises(PolicyError):
                        load_policy(write(d, name, text))
            with self.assertRaises(PolicyError):
                load_policy(Path(d) / "missing.json")

    def test_simple_policy_helper(self):
        policy = Policy.simple(max_steps=3)
        self.assertEqual(policy.default.max_steps, 3)
        with self.assertRaises(PolicyError):
            Policy.simple(max_step=3)

    def test_round_trip(self):
        data = {"default": {"max_steps": 5}, "agents": {"a": {"max_tokens": 9}}, "tools": {"t": {"max_calls": 2}}}
        self.assertEqual(Policy.from_dict(data).as_dict(), data)

    def test_merged_keeps_unset_fields(self):
        merged = Limits(max_steps=10, max_tokens=5).merged(Limits(max_steps=3))
        self.assertEqual((merged.max_steps, merged.max_tokens), (3, 5))


if __name__ == "__main__":
    unittest.main()
