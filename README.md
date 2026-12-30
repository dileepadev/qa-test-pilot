# QATestPilot

**Give it an API. Let the agent test it.**

QATestPilot reads an OpenAPI specification, decides what is worth testing, sends the requests, looks into what failed, and leaves you with a QA report and a `pytest` suite you can run again.

> [!NOTE]
> **Status: early development.** Everything described here works and is tested. It has been run with one small local model, not yet with the default model, and not on a third-party API. [TODO.md](TODO.md) lists what is next.

[How it works](docs/how-it-works.md) · [Concepts](docs/concepts.md) · [Architecture](docs/architecture.md) · [Agent tools](docs/agent-tools.md) · [Glossary](docs/glossary.md)

## Why

Writing API tests is not hard, it is tedious. The tedious part is deciding what to test. A template can send one request to each endpoint and expect a `200`. It does not ask whether `format: email` is enforced, whether the declared `409` ever happens, or what the second `DELETE` returns.

QATestPilot gives that decision to a model, and nothing else:

> **The model decides what is worth testing. Code decides whether it passed.**

A verdict that changed from run to run would make the tests worthless, so no model is ever asked for one.

## Try it

You need [uv](https://docs.astral.sh/uv/). The demo tests a small built-in API that has eight bugs planted in it. It needs no API key, because its plan was written by hand.

```bash
uvx --from git+https://github.com/dileepadev/qa-test-pilot qatestpilot demo
```

```text
Running 10 scenarios against http://127.0.0.1:8900
  S01 passed: A new user can be read back
  S02 failed: Two users cannot share an email address
  S03 failed: An invalid email address is refused
  ...
2 passed, 8 failed, 0 errors, 0 skipped
Report: qatestpilot-out/e2bbb72427d4/report.md
Tests:  qatestpilot-out/e2bbb72427d4/tests
```

## Test your own API

Install it, and give it a key for the model:

```bash
uv tool install git+https://github.com/dileepadev/qa-test-pilot
export ANTHROPIC_API_KEY=...
```

See what the planner will see. This calls no model:

```bash
qatestpilot inspect http://localhost:8000/openapi.json
```

Then start a run:

```bash
qatestpilot run http://localhost:8000/openapi.json
```

It writes `report.md`, `report.json` and a `tests` folder. It exits with `0` when everything passed, `1` when it found problems, and `2` when it could not run.

| Option | What it does |
| --- | --- |
| `--base-url URL` | Where the API is, if the specification does not say |
| `--allow-host HOST` | Approve a host that is not this machine |
| `--allow-destructive` | Also send `PUT`, `PATCH` and `DELETE` |
| `--header "Name: value"` | Send credentials with every request. They are never stored |
| `--model NAME` | Use another model |
| `--max-scenarios`, `--max-requests` | Limit the size of the run |

### Models

The default is `anthropic:claude-opus-5`. Set `QATESTPILOT_MODEL` or pass `--model` to change it, using [PydanticAI's model names](https://ai.pydantic.dev/models/). Anthropic, OpenAI and Ollama work without installing anything else.

For a local model, give Ollama enough context for the specification:

```bash
OLLAMA_CONTEXT_LENGTH=16384 ollama serve
```

```bash
OLLAMA_BASE_URL=http://localhost:11434/v1 qatestpilot run openapi.json --model ollama:MODEL
```

### The generated tests

The `tests` folder needs only `pytest`, `httpx` and `jsonschema`:

```bash
QA_BASE_URL=http://localhost:8000 pytest qatestpilot-out/RUN_ID/tests
```

A confirmed defect is marked as a strict `xfail`. The suite stays green while the defect is known, and fails once it is fixed, which tells you to remove the mark. Set `QA_HEADERS` to a JSON object to send credentials.

## Safety

QATestPilot sends real requests that create real data. Point it at a test environment.

- **Hosts.** This machine is always allowed. Any other host needs your approval, for the specification as well as the API. Redirects are not followed.
- **Methods.** `PUT`, `PATCH` and `DELETE` are off unless you allow them. `POST` is on.
- **Volume.** At most 200 requests in a run, one at a time.
- **Secrets.** Credentials are sent but never stored, reported or shown to a model. Fields and headers with secret-sounding names are hidden.
- **What the model sees.** The specification, and the requests and responses of failed scenarios. Do not use a hosted model if those may not leave your machine.
- **What the model can do.** Return a plan and explanations. It has no tool that sends a request.

## Measuring it

A test tool that finds nothing looks the same as an API with no bugs. So the sample API comes with an answer key, and each of its bugs can be switched on alone. A scenario that passes with every bug off and fails with one bug on has found that bug.

Run the sample API:

```bash
qatestpilot sample-api
```

In another terminal, let a model test it, and grade its plan:

```bash
qatestpilot run http://127.0.0.1:8900/openapi.json --allow-destructive
```

```bash
qatestpilot eval RUN_ID
```

| Plan | Bugs found | False alarms |
| --- | --- | --- |
| Written by hand, used in the demo | 8 of 8 | 0 in 10 scenarios |
| `qwen3:1.7b` on a laptop, asked for 2 scenarios on 4 of the 7 endpoints | 0 | 2 in 2 scenarios |

The first row shows that the tool finds what a good plan asks about. The second shows that a very small model does not write a good plan. The default model has not been graded yet.

## Run it as a service

```bash
qatestpilot serve
```

```bash
curl -X POST http://127.0.0.1:8800/runs -H "Content-Type: application/json" -d '{"spec_url": "http://localhost:8000/openapi.json"}'
```

It answers `202` with a run id. `/runs/ID`, `/runs/ID/report`, `/runs/ID/report.md` and `/runs/ID/tests` give the status and the results, and `/docs` describes the rest. The person who runs the service sets its limits:

| Variable | Default | Meaning |
| --- | --- | --- |
| `QATESTPILOT_MODEL` | `anthropic:claude-opus-5` | Model for every run |
| `QATESTPILOT_MAX_TOKENS` | `300000` | Token limit for one run |
| `QATESTPILOT_ALLOWED_HOSTS` | none | Approved hosts, separated by commas |
| `QATESTPILOT_DATABASE` | `.qatestpilot/runs.db` | Where runs are kept |
| `QATESTPILOT_API_TOKEN` | none | Token callers must send. Required to listen beyond this machine |
| `QATESTPILOT_SERVICE_ALLOW_DESTRUCTIVE` | `false` | Whether callers may ask for `PUT`, `PATCH` and `DELETE` |
| `QATESTPILOT_SERVICE_MAX_REQUESTS` | `200` | Most requests in one run |
| `QATESTPILOT_SERVICE_CONCURRENCY` | `2` | Runs at the same time |

The first four apply to the command line too.

## Limits

- OpenAPI 3.0 and 3.1 only, in one file. Bodies must be JSON.
- API keys that belong in the query string cannot be passed yet.
- Schema checks do not cover `format`, and a recursive schema is only checked down to where it repeats.
- It does not test load, performance or security.
- A model wrote the plan and the explanations. Read a finding before you file it.

## Development

```bash
git clone https://github.com/dileepadev/qa-test-pilot.git
cd qa-test-pilot
uv sync
uv run pytest
```

The tests need no API key and no network. CI also runs `ruff check`, `ruff format --check` and `mypy`.

## Contributing and license

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to help, and [SECURITY.md](SECURITY.md) how to report a vulnerability. Built by [Dileepa Bandara](https://dileepa.dev), and released under the [MIT License](LICENSE).
