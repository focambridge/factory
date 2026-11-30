# Acceptance criteria and tests (module)

An optional layer for the factory. Without it, a project goes from a
description straight to tickets, and that still works exactly as before. With
it, an **acceptance spec** sits between the two and says what is acceptable for
the app to pass:

```
description  ->  acceptance spec  ->  tickets  ->  build (test-first)
```

The spec is written in three standard forms:

- **Domain model (DDD)**: a glossary of the project's terms (what each means,
  and what it must not be confused with), the bounded contexts and their domain
  objects, and domain **rules** with worked examples. Rules are proven by
  **unit tests**.
- **Features (BDD)**: one per use case, as a user story with Given/When/Then
  **scenarios**. The factory writes them into the repository as Gherkin
  `.feature` files. Scenarios are proven by **acceptance tests**.
- **Constraints**: **architectural** (e.g. the domain never imports the web
  framework) and **financial**: a build budget the factory enforces itself, and
  running-cost limits for the finished app, checked by a command or by a person.

Tickets link to the spec (`acceptance.implements: [F1-S2, R3]`), and every
linked scenario and rule is proven by tests named with its id.

## Use it in a project

New project: in the console, tick **Add acceptance criteria and tests** on the
new-project page. Claude drafts the spec first. You read it, edit it or ask for
changes, then **approve** it, and only then does Claude draft the tickets that
build it.

Existing project: open its **Acceptance** tab and choose **Draft an acceptance
spec with Claude** (it reads the README, units and tickets), or **Start from the
blank template**. Approve the spec, then **Draft tickets for the uncovered
items**.

By hand: copy `modules/acceptance/templates/acceptance` into
`projects/<project>/acceptance`, fill it in, and add this line to the project's
`project.yaml`:

```
modules: [acceptance]
```

Nothing is built until the spec has `status: approved`.

## The files

```
projects/<project>/acceptance/
  acceptance.yaml        status, summary, tdd mode, how each unit runs its tests
  domain.yaml            glossary, bounded contexts, domain rules
  constraints.yaml       architectural and financial constraints
  features/F1-....yaml   one feature per file, with its scenarios
```

Ids: features `F1`, scenarios `F1-S1`, rules `R1`, architectural constraints
`A1`, financial constraints `C1`. A test proves a scenario or rule by having the
id in its name: `test_F1_S1_three_rationales`, `it("F1-S1 shows three
rationales")`, `test_R3_empty_list`.

Each unit with features or rules says how to run its tests. The command must
write a JUnit XML report to `{report}`; the factory reads the report to find
each id's tests:

```yaml
units:
  generator:
    test_command: ".venv/bin/python -m pytest -q --junitxml={report}"
    test_paths: ["tests/"]
```

## Test-first (TDD)

`tdd` in `acceptance.yaml` chooses how strictly tickets that **implement**
scenarios or rules are built:

| tdd | What the factory does for each attempt |
| --- | --- |
| `strict` | Two phases. **Tests**: Claude may change only the unit's `test_paths`; every implemented id must have a test, and none of those tests may pass yet. **Code**: the test files from phase 1 are frozen; Claude writes the code. Two Claude calls per attempt. |
| `red_check` | One build. Afterwards the code changes are taken out, the new tests run against the old code (none may pass), and the code is put back. |
| `off` | No red step. |

In every mode the unit's test command then runs once and every linked id must
have at least one test, all passing. Tickets that **verify** existing behaviour
(e.g. after adding a spec to a built project) skip the red step.

## Constraints

- A constraint checked by a **command** runs from the unit folder on the
  ticket that establishes it (`acceptance.constraints: [A1]`) and on every
  later ticket in that unit. Exit 0 passes.
- A **review** constraint is listed on the tickets that link it, for a person
  to check at an approval pause.
- A **build budget** (`kind: build_budget`, USD, per project or batch) is
  enforced on every run: no attempt starts once the Claude spend recorded in
  the project's runs reaches it.
- A **running cost** (`kind: running_cost`) is what the finished app may cost
  to run (per month, per request...). Check it with a command (for example
  infracost on Terraform, or a cost-estimate script a ticket writes) or by
  review.

## What the gate checks

- Every spec file against its schema; ids unique; references between features,
  contexts, rules, units and constraints; no placeholders; the spec approved.
- Every ticket link exists and belongs to the ticket's unit; with strict TDD,
  the ticket's `affected_paths` include test paths; nobody touches the feature
  files.
- Coverage (warnings): scenarios and rules no ticket covers yet, and command
  constraints no ticket establishes.

## What gets recorded

In each ticket's evidence: the phases (with what each changed and its red
checks), and checks for every linked id (`test`, `red`) and constraint. Each
run's PDF report card has an "Acceptance criteria and tests" section: the
glossary, every scenario and rule with the ticket that proves it, and the
constraints. The
project's **Acceptance** tab shows every scenario and rule with the tickets that
cover it and whether a build has proven it ("Proven, red first").

## How it plugs in

This folder is a factory module (see "Writing a module" in the factory's
README). The core loads it only for projects that list it in `modules:`.
Remove the folder and the factory still runs; a project that still lists it is
refused with a clear message.

It is written for module API 1.1 (`requires_api` in `module.yaml`) and uses
only that API: the hooks, `core.modules` and, in `console.py`,
`console.backend.module_api`. Its console screens are blocks drawn by the
console's generic renderer, so no web build is needed. Its tests, including
its console tests and their stand-in for Claude, live here too, so it could be
kept in its own repository and cloned into `modules/acceptance`.

```
modules/acceptance/
  module.yaml          name, title, version, requires_api
  __init__.py          MODULE: the hooks (module.py)
  spec.py              loading, validation, Gherkin
  checks.py            gate checks and coverage
  runner.py            spec sync, TDD phases, test results by id, constraints, budgets
  console.py           Acceptance tab, ticket section, drafting, API routes
  report.py            its section in each run's PDF report card
  planning.md          the rules Claude follows when drafting a spec and tickets
  schema/              JSON Schemas for each file and the ticket field
  templates/           a blank spec to copy
  tests/               gate, runner and console tests:
                       .venv/bin/python -m pytest -q modules/acceptance/tests
```
