# run-budget-guard

![tests](https://github.com/rcortez056-spec/run-budget-guard/actions/workflows/tests.yml/badge.svg)

Hard limits for an AI agent run. Cap the tokens, cost, steps and wall-clock time of one run, stop an agent that keeps repeating itself, and get a plain report of why it was stopped.

Python 3.11+, standard library only. It makes no network calls and does not talk to any model provider.

## Use it

Call the guard before each tool call and again with what the step used:

```python
from budgetguard import BudgetExceeded, RunGuard, load_policy

policy = load_policy("examples/policy.json")
guard = RunGuard(policy, agent="researcher")

try:
    while True:
        tool, args = agent.next_call()      # your agent loop
        guard.check(tool, args)             # counts the step, enforces limits
        result = run_tool(tool, args)
        guard.record(tokens=result.tokens, cost_usd=result.cost)
except BudgetExceeded as stop:
    print(stop.report.format())             # or stop.report.as_dict() for logs
```

`check` and `record` raise `BudgetExceeded` the moment a limit is hit. After that, every later call raises the same report, so a loop that forgets to exit still can't go on.

## What it limits

| Limit | Meaning |
|-------|---------|
| `max_steps` | Tool calls in the run. The call after the last allowed one is refused. |
| `max_tokens` | Total tokens reported through `record`. |
| `max_cost_usd` | Total cost reported through `record`. |
| `max_seconds` | Wall-clock time since the guard was created. |
| `max_repeats` | Most times one identical call (same tool, same arguments) may appear in the last `loop_window` steps (default 20). |
| `max_cycles` | Most times a 2 to 4 call pattern may repeat back to back, such as read, write, read, write. |

Per tool, in the policy's `tools` section: `max_calls`, `max_tokens`, `max_cost_usd`, counted across one run.

## Policy file

JSON or TOML. `default` applies to every agent, an entry under `agents` overrides only the keys it sets, and `tools` limits apply whichever agent calls them. See [examples/policy.json](examples/policy.json).

Mistakes fail loudly: an unknown key gets a "did you mean" hint, and zero, negative, `NaN` or non-numeric values are rejected with the key's full path.

```bash
python -m budgetguard check examples/policy.json --agent summarizer
```

## The stop report

```
Run stopped: the same call kept repeating
  agent:     researcher
  limit:     max_repeats = 3
  reached:   4
  tool:      web_search
  totals:    7 steps, 7200 tokens, $0.0900, 0.0s
  last calls:
    web_search({"q": "pricing page"})
    open_page({"url": "https://example.com/a"})
    ...
```

That is the output of `python examples/demo.py`, a simulated agent with a scripted loop. No model is called.

## Replay a recorded run

Log each step as a JSON line (`tool`, and optionally `args`, `tokens`, `cost_usd`, `t` for seconds since the start), then ask where a policy would have stopped it:

```bash
python -m budgetguard replay examples/policy.json examples/trace.jsonl --agent researcher
```

The exit code is 0 if the run stays inside its limits, 1 if it would have been stopped, 2 for a bad policy or trace. `--json` prints the result as JSON. This is a way to try a policy on past runs before putting it in front of a live agent.

## Tests

```bash
python -m unittest discover -s tests -t .
```

50 tests cover the limits, the edge of each limit (at the limit passes, one past stops), loop windows, per-agent and per-tool limits, policy validation and the replay command. I also broke the guard on purpose in 12 ways (off-by-one on each limit, repeat window ignored, argument order, per-tool counts reading the wrong total, the stop not sticking) and checked that a test fails for each one.

## Honest limits

- **Usage limits stop a run after the step that crosses them.** Tokens and cost are only known once a step reports them, so one expensive step can go over the cap before the guard sees it. Step, tool-call and loop limits are checked before the call runs.
- **It trusts the numbers you report.** If you pass the wrong token count or cost, the limits are wrong. It does not read provider bills or price tokens for you.
- **It cannot interrupt a call that is already running.** The wall-clock limit is checked when you call `check` or `record`, so a tool that hangs for ten minutes is not cut off. Put a timeout on the tool itself.
- **Loop detection is exact matching.** A call repeated with a changed argument (a timestamp, a counter, a reworded query) is a different call, so slow-drifting loops are only caught by the step, token, cost and time caps.
- **One run, one process.** State is in memory. There is no shared budget across runs or machines, and a restarted run starts from zero.
- **It stops the run by raising an exception.** Your agent code has to catch it and exit cleanly. If code swallows every exception, the guard can be bypassed.
- **Early version.** The API may change before 1.0.

## License

MIT
