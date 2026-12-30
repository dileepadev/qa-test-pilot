# Architecture

```text
src/qatestpilot/
├── cli.py            # the command line
├── service.py        # the HTTP service
├── pipeline.py       # one run, from start to finish
├── safety.py         # which hosts may get requests
├── redaction.py      # takes secrets out of records
├── runtime.py        # builds requests and judges responses, copied into suites
├── models.py         # what the stages hand to each other
├── openapi/          # load, expand, index and describe a specification
├── agents/           # the planner, the analyst and their token budget
├── execution/        # sends requests and checks responses
├── store/            # SQLite, behind a protocol
├── report/           # Markdown and JSON
├── generate/         # the pytest suite
├── evals.py          # grades a plan against the planted bugs
└── sample/           # the sample API, its bugs and the demo's recording
```

## Boundaries

**The model never touches the network.** `agents/` returns data. `execution/` sends requests and does not import `agents/`.

**The command line and the service share one path.** Both build a `RunRequest` and call `execute_run`, so a limit cannot exist in one and be missing in the other.

**The planner and analyst sit behind a protocol.** `Thinker` has two methods. `ModelThinker` asks a model, and `RecordedThinker` reads a file for the demo and the tests.

**Storage sits behind a protocol.** `RunStore` lists what the rest needs. Nothing outside `store/` knows that it is SQLite.

**Reports and suites are built from the stored run.** They can be written again at any time with `qatestpilot export`.

## Data

| Model | What it holds |
| --- | --- |
| `EndpointIndex` | Every endpoint, with its schemas written out |
| `TestPlan` | What the planner returns |
| `Scenario` | A planned scenario with an id |
| `ScenarioResult` | The verdict, and a record of each request and response |
| `Finding` | The analyst's explanation of one failure |
| `Run` | All of the above, with the run's status and token use |

There are four tables: `runs`, `scenarios`, `results` and `findings`. Columns exist for what is searched on, and the rest of each record is JSON that the Pydantic models check on the way in and out.

## Trust

Three kinds of text come from outside: the specification, the API's responses and the model's answers. Each is treated as data.

| Risk | What stops it |
| --- | --- |
| A specification names an internal host as its server | Every host but this machine needs approval, and the service only takes approvals from its settings |
| A redirect leads to another host | Redirects are reported, not followed |
| A specification is built to use up memory | Limits on its size and on its size once expanded |
| Text in a specification or response gives the model instructions | The model has no tool that acts. The worst result is a bad plan, which the limits still apply to, or a wrong explanation |
| A title contains code, Markdown or terminal codes | It is written as a literal, escaped, or stripped |
| An API echoes the credentials it was sent | They are hidden wherever they appear |
