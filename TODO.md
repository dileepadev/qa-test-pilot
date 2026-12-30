# TODO

This file tracks what is done, what is decided, and what may come next.

>[!Note]
> This list is **not exhaustive** and may change over time. Items are not necessarily in priority order.

## v0.1.0

- [x] 0.1 Project scaffolding
- [x] 0.2 Sample API with planted bugs
- [x] 0.3 OpenAPI loading and the endpoint index
- [x] 0.4 Domain model and the run store
- [x] 0.5 Request execution and recording
- [x] 0.6 The planning agent
- [x] 0.7 First run, end to end
- [x] 0.8 Failure analysis
- [x] 0.9 The QA report
- [x] 0.10 pytest generation
- [x] 0.11 The HTTP service
- [x] 0.12 Release v0.1.0

## Next

- [ ] Grade the default model against the planted bugs, and publish the numbers
- [ ] Grade the analyst's classifications, not only the plans
- [ ] Try it on APIs that were not built for testing it
- [ ] Credentials in the query string, and scenarios with more than one user
- [ ] Compare two runs, and report what changed
- [ ] A GitHub Action
- [ ] Specifications split over several files

## Not planned

Swagger 2.0 and other formats, fuzzing, a web interface, load and performance testing, and filing bugs automatically.

## Decisions

| Decision | Why |
| --- | --- |
| Code decides verdicts, and a model never does | A verdict that varies between runs is worthless |
| PydanticAI | Typed output, and scripted models that make the agents testable with no key and no network |
| `anthropic:claude-opus-5` by default | Planning needs careful reading. It is a default, and `QATESTPILOT_MODEL` changes it |
| Two agents | The planner reads a specification and the analyst reads records. They need different context |
| SQLite from the start, behind a protocol | Reports and suites can be written again, and the storage can be replaced |
| Templates for the suite | The same run gives the same files, so changes can be reviewed |
| One `runtime.py` for runs and suites | Two versions of the same checks would drift apart |
| A plan may only expect declared statuses | An expectation nobody promised leads to a false alarm |
| Bugs with a switch each | Detection can be measured without anybody judging it |

## Open questions

Issue #1 raised five. These are the answers for v0.1.0, and what is still open.

- **What does confidence mean?** Three levels with fixed meanings, described in [How it works](docs/how-it-works.md#5-analyse). Nobody has measured yet whether a model uses them well.
- **How is a large specification planned?** In batches, with the scenario limit shared between them. A flow that crosses batches can be missed.
- **Where is the line between an API bug and a specification bug?** The analyst decides, and says how sure it is. An undeclared status that makes sense is a specification defect.
- **How much state?** Values carry over within a scenario, and never between scenarios.
- **Is token use capped?** Yes, for each run.
