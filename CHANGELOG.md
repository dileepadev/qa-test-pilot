# Changelog

All notable changes to this project are documented in this file.

Changes are organized into the following categories:

- **Added:** New features or functionality introduced to the project.
- **Changed:** Modifications to existing functionality that do not add new features.
- **Fixed:** Bug fixes that resolve issues or correct unintended behavior.
- **Removed:** Features or components that have been removed from the project.

## [0.1.0] - 2026-12-31

### Added

- **Runs, end to end.** `qatestpilot run` goes from an OpenAPI specification to a QA report and a `pytest` suite.
- **Specifications.** OpenAPI 3.0 and 3.1, as JSON or YAML, from a file or a URL.
- **Planning agent.** Decides what is worth testing. Its plan is checked against the specification before anything is sent.
- **Execution.** Code sends the requests and decides every verdict. A failure is repeated once to see if it holds.
- **Analyst agent.** Sorts each failure into implementation bug, specification defect, scenario defect or environment problem.
- **Reports.** Markdown, and JSON with a schema version. Both say what was not covered.
- **Generated suite.** Written from templates, with confirmed defects as strict `xfail` tests.
- **Safety limits.** Approval for every host but this machine, a flag for `PUT`, `PATCH` and `DELETE`, a limit on requests and tokens, and redaction of secrets.
- **HTTP service.** `qatestpilot serve` runs in the background, with limits that callers cannot raise.
- **Sample API.** Eight planted bugs, each with its own switch, and `qatestpilot eval` to count how many a plan finds.
- **Demo.** `qatestpilot demo` needs no model and no API key.
- Other commands: `inspect`, `runs`, `export` and `sample-api`.
