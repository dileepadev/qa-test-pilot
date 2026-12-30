# Agent tools

Every tool the agents can call. All of them read what the run already knows. None sends a request, writes a file or changes a verdict.

| Tool | Agent | Takes | Returns |
| --- | --- | --- | --- |
| `get_endpoint` | Planner, analyst | `operation_id` | The endpoint's parameters, body and declared responses. For an unknown id, a list of the ones that exist |
| `get_other_results` | Analyst | `operation_id` | How every scenario that called this operation ended, with the statuses it got |

The planner is given its batch of endpoints in the prompt. It needs `get_endpoint` only for operations outside the batch, for example to create a user before testing orders. The analyst uses `get_other_results` to tell a broken operation from a broken scenario.

## Output

| Agent | Returns | Sent back when |
| --- | --- | --- |
| Planner | `TestPlan` | A scenario [does not fit the specification](how-it-works.md#3-plan), or there are none |
| Analyst | A list of `Finding` | A failed scenario has no finding, or a finding names a scenario that did not fail |

Each agent may correct its answer twice. All calls in a run share one token limit, `QATESTPILOT_MAX_TOKENS`.

## Adding a tool

Keep to the rule above: a tool may read, and may not act. A tool that sent requests would go around the host, method and volume limits, which live in the executor.
