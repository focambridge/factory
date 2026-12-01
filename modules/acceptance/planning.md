## How to write an acceptance spec

The project uses the acceptance layer: an acceptance spec sits between the
person's description and the tickets. It states what is acceptable for the app
to pass. Tickets are written from it and link to it, and the factory builds
them test-first and proves every scenario and rule with tests named by id.

Translate the description into the spec in this order.

1. **Glossary (DDD ubiquitous language)** in `acceptance/domain.yaml`. List
   every term the person uses with a specific meaning, and every term you
   introduce. Give each a precise `meaning`, and a `not` whenever a similar term
   could be confused with it. Use the person's own words for terms. Where the
   description is ambiguous about a key term, choose the most likely meaning,
   state it plainly in `meaning`, and say in the summary that the person should
   check it. Every feature, rule, ticket and test then uses these terms in
   exactly this sense.
2. **Bounded contexts.** Usually one per service unit. Name the main domain
   objects (`model`): entities, value objects, aggregates, domain events. Code
   uses these names.
3. **Features (BDD)**, one file per use case in `acceptance/features/`:
   `F<n>-<short-name>.yaml`. Each use case is a user story (`as_a`, `i_want`,
   `so_that`) from the description, with 2 to 6 scenarios. Scenarios are
   Given/When/Then with concrete values that a test can check: names, numbers,
   texts, counts, files. No vague words (properly, fast, user-friendly, etc.).
   Cover the main path, the important variations, and what happens with bad or
   missing input. Use `examples` (a Scenario Outline) when the same behaviour
   is checked with several values. Scenario ids are the feature id, `-S` and a
   number: `F2-S3`.
4. **Domain rules** in `domain.yaml` `rules`: calculations, invariants and
   validations that can be tested without the user interface, each with worked
   `examples` (given -> then, concrete). They become unit tests. Rule ids:
   `R1`, `R2`...
5. **Constraints** in `acceptance/constraints.yaml`:
   - `architecture`: structural rules that matter here, e.g. the domain code
     never imports the web framework, tests never call the network or a model,
     no new runtime dependencies beyond a named list, services talk only
     through their contracts. Prefer `verification.method: command` with a
     short command that a ticket can make true and keep true (e.g. a small
     script in `tools/`, or a linter rule); use `review` when only a person can
     judge it.
   - `financial`: always one `build_budget` (what the factory may spend on
     Claude to build the project; USD; period project), sized at roughly
     1.5 USD per expected ticket unless the person says otherwise. Add a
     `running_cost` when the app costs money to run (cloud services, model or
     API calls), with the limit the person gave or a sensible one stated as an
     assumption, verified by `review` unless a command can check it.
6. **Settings** in `acceptance/acceptance.yaml`: `status: draft`, a `summary`
   in the glossary's terms, `tdd: strict` unless the person asks otherwise,
   and for every unit that has features or rules: a `test_command` that runs
   all of the unit's tests from the unit folder and writes a JUnit XML report
   to `{report}`, and the `test_paths` where its tests live.
   - Python + pytest: `.venv/bin/python -m pytest -q --junitxml={report}`,
     test_paths `["tests/"]`.
   - React/TypeScript + Vitest: `npx vitest run --reporter=default
     --reporter=junit --outputFile.junit={report}`, test_paths
     `["src/**/*.test.ts", "src/**/*.test.tsx", "tests/"]`.

Every scenario and rule must be testable by an automated test in its unit,
with no network, no model calls and no human. Things only a person can judge
(look and feel, tone of writing) belong in a constraint with `review`, not in a
scenario.

## Tickets in a project with an acceptance spec

- Each ticket that adds behaviour lists what it makes pass in
  `acceptance.implements` (scenario ids like `F1-S2` and rule ids like `R3`).
  Every scenario and rule is implemented by exactly one ticket, in the unit
  named by the feature (or by the rule's context).
- With `tdd: strict` the builder works in two phases: first it writes only the
  tests (only files in the unit's `test_paths` may change), and the factory
  checks each test exists, is named with its id and fails; then the tests are
  frozen and it writes the code. So a ticket that implements anything must
  have both its test paths and its code paths in `affected_paths`. Keep each
  ticket to a few scenarios and rules (at most 7 linked ids).
- Tests are named with the id they prove: Python `test_F1_S2_<words>` or
  `test_R3_<words>`; JavaScript `it("F1-S2 <words>", ...)`. Say so in
  `scope.in`, e.g. "Tests test_F1_S2_... and test_R3_... in tests/test_x.py".
- Tests for behaviour that already exists (for example when the spec is added
  to a built project) go in `acceptance.verifies`: no test-first phase, the
  tests must pass.
- The first ticket that makes a command constraint true (for example writes
  `tools/check_imports.py`) lists it in `acceptance.constraints`; from then on
  the factory runs that command on every later ticket in the unit.
- The scaffold ticket (project files, test set-up, one smoke test) usually
  implements nothing. It must make the unit's `test_command` work.
- The unit's feature files (`features/` in the unit folder) are written by the
  factory from the spec. Never put them in `affected_paths`.
- Each ticket's own `acceptance_criteria` still apply: a common pattern is one
  criterion per linked scenario, verified by running that test.

## Writing the spec's YAML

Use block style everywhere, one field per line, as in the example below. In
particular, write each `model` item of a context as several lines (`- name:`,
`kind:`, `description:`), never as `{ ... }` on one line: descriptions contain
commas, and inside `{ }` each comma starts a new field, which breaks the file.
Put any text with a colon or a comma in double quotes when in doubt.

## A small example

```yaml
# acceptance/domain.yaml
glossary:
  - term: rationale
    meaning: A statement of why a band is awarded on one criterion, on its own, without reference to any response.
    not: An applied rationale, which explains a band for one candidate's response with quoted evidence.
contexts:
  - name: generation
    unit: generator
    responsibility: Writes rationales for a task's criteria and bands.
    model:
      - name: Rationale
        kind: value_object
        description: "The text for one criterion and band, with its band."
rules:
  - id: R1
    context: generation
    statement: A request returns exactly three rationales for the requested criterion and band.
    examples:
      - {given: "criterion Organisation, band 4", then: "3 rationales, each for Organisation band 4"}
```

```yaml
# acceptance/features/F1-generate.yaml
id: F1
title: Generate rationales for a band
unit: generator
context: generation
story: {as_a: examiner, i_want: three rationales for a band on a criterion, so_that: I can choose wording for my guide}
scenarios:
  - id: F1-S1
    title: Three rationales as JSON
    given: ["the task file task.yaml with criterion Organisation and bands 1 to 5"]
    when: ["I run rationale-gen generate task.yaml --criterion Organisation --band 4 --engine mock"]
    then: ["it prints a JSON list of 3 rationales", "each has band 4 and a non-empty explanation"]
```

```yaml
# a ticket's link to the spec
acceptance:
  implements: [F1-S1, R1]
```
