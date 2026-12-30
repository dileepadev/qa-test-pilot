# Glossary

| Term | Meaning |
| --- | --- |
| Agent | A model that returns a typed answer, can call tools, and is asked again when the answer does not fit |
| Analyst | The agent that explains failures |
| Capture | A value kept from one response for a later step, written `{{name}}` |
| Check | One thing that must be true of a response, besides its status |
| Classification | Whose problem a failure is: implementation, specification, scenario or environment |
| Coverage | Which endpoints were called, and which of their declared responses were seen |
| Destructive method | `PUT`, `PATCH` or `DELETE`. Off unless allowed |
| Endpoint | One method on one path |
| Endpoint index | The specification as a flat list of endpoints |
| False alarm | A scenario that fails even when the API follows its specification |
| Finding | The analyst's explanation of one failure |
| Loopback | An address that always means this machine, such as `localhost` |
| Operation id | The name a specification gives to an endpoint |
| Planner | The agent that decides what to test |
| Planted bug | A deliberate bug in the sample API, with a switch of its own |
| Reproduced | The same failure happened again when the scenario was repeated |
| Run | One trip through all seven stages |
| Scenario | One question about the API, as a list of steps |
| Step | One request, and what its response has to look like |
| `{{unique}}` | A short random word, new for every attempt |
| Verdict | Passed, failed, error or skipped. Always decided by code |
| `xfail` | pytest's mark for a test that is expected to fail |
