# How it works

A run has seven stages. Two of them use a model.

```mermaid
flowchart LR
  L[1. Load] --> I[2. Index] --> P[3. Plan<br/>model] --> E[4. Execute] --> A[5. Analyse<br/>model] --> R[6. Report]
  A --> G[7. Generate]
```

## 1. Load

The specification comes from a file or a URL, as JSON or YAML. A URL's host has to be approved like any other. Documents over 10 MB, Swagger 2.0 documents and references to other files are refused with a reason.

## 2. Index

References are expanded, OpenAPI 3.0 schemas are turned into JSON Schema, and the document becomes a flat list of endpoints. `qatestpilot inspect` prints it the way the planner sees it:

```text
createUser: POST /users - Create a user
  body*: {email*: string<email>, name*: string(length>=1, length<=80)}
  201: The user was created -> {id*: integer, email*: string<email>, name*: string}
  409: Another user already has this email address -> {detail*: string}
```

## 3. Plan

The planner returns scenarios. Each has a reason and up to ten steps, and each step says which statuses it expects. A step can keep a value from its response for later ones.

The plan is checked before anything is sent. A scenario is sent back when it:

- uses an operation that does not exist, or leaves out a path parameter,
- expects a status that the specification does not declare for that operation,
- uses a value that no earlier step kept.

The model gets two more attempts. After that, the scenarios that fit are used, and the report says how many were dropped. Large specifications are planned in batches of up to 15 endpoints.

## 4. Execute

Scenarios run one at a time, because they share the API's data. A scenario stops at its first failed step.

| Verdict | Meaning |
| --- | --- |
| Passed | Every check in every step held |
| Failed | The API answered, and a check did not hold |
| Error | There was no usable answer: no connection, a timeout, or a response over 1 MB |
| Skipped | It was not started, because a method is not allowed or the request limit was reached |

A failure is repeated once. It counts as **reproduced** when the same step fails the same checks with the same status.

## 5. Analyse

The analyst gets each failed scenario with its records, and the endpoints involved. It returns one finding for each: a classification, a severity, a confidence, an explanation and a suggestion.

Confidence has three levels with fixed meanings. **High** means the response contradicts something the specification states outright. **Medium** means it contradicts something implied. **Low** means there is another reasonable explanation.

If the token limit runs out here, or the model fails, the failures stay in the report without an explanation.

## 6. Report

Markdown for people and JSON for programs, both from the stored run. The JSON has a `schema_version`. Both say what was not covered: endpoints never called, and declared responses never seen.

## 7. Generate

| Result of the scenario | In the suite |
| --- | --- |
| Passed | A test |
| Failed, reproduced, and classified as an implementation bug or a specification defect | A test with a strict `xfail` |
| Failed for any other reason, or an error | A plain test |
| Skipped, or classified as a scenario defect | Left out, and listed in a comment |

The suite carries a copy of [`runtime.py`](../src/qatestpilot/runtime.py), the same code that decided the verdicts during the run.
