# Concepts

The ideas behind QATestPilot, for readers who are new to OpenAPI or to agents.

## A specification is a list of promises

An [OpenAPI](https://www.openapis.org/) document says which requests an API accepts and which responses it gives. Read as a tester, every line is a promise:

| The document says | The promise |
| --- | --- |
| `409: Another user already has this email address` | A duplicate is refused, with that status |
| `quantity: minimum: 1` | A quantity of 0 is refused |
| `total: number` | The total is never a string |

QATestPilot looks for places where the API breaks one of these. It never reads the API's code.

## Why a model

Turning promises into requests is mechanical. Choosing which promises are likely to be broken is not. It means noticing that an endpoint can create a duplicate, that a deleted thing can be deleted again, or that an order needs a user first. Models are good at that kind of reading.

## Why not a model for everything

Models give different answers to the same question. That is fine for ideas and useless for verdicts. A test has to fail for the same reason every time, or nobody will trust it.

So the model is kept to two jobs:

1. **Planning.** What is worth testing?
2. **Explaining.** Why did this fail, and whose problem is it?

Code does the rest: sending requests, checking responses, counting coverage and writing files.

## What an agent is here

An agent is a model that returns a typed answer, can call tools, and is told when its answer does not fit. The planner must return a [`TestPlan`](../src/qatestpilot/models.py). When a step uses an operation that does not exist, the plan goes back with that sentence and the model tries again.

The agents have [two read-only tools](agent-tools.md). Neither sends a request.

## A failure is not always a bug

A failed scenario means that the API and the expectation disagree. There are four explanations, and they need different people:

| Classification | Meaning | Who acts |
| --- | --- | --- |
| Implementation bug | The document makes a promise, and the API breaks it | The API's developers |
| Specification defect | The API is reasonable, and the document is wrong or silent | Whoever owns the document |
| Scenario defect | The test expected something nobody promised | Nobody, the test is dropped |
| Environment problem | The API was down, or old data got in the way | Whoever runs the environment |
