#!/usr/bin/env python3
"""Stand-in for `claude -p --output-format json` in the acceptance module's console tests.

Answers the three acceptance drafting steps: the spec of a new project, its
tickets once the spec is approved, and a spec for an existing project.
"""
import json
import sys

prompt = sys.stdin.read()
names = [line.split(": ", 1)[1] for line in prompt.splitlines() if line.startswith("Project name: ")]
name = names[0] if names else "X"

UNIT = """kind: service
description: A tiny Python tool.
packaging: none
defaults:
  stack:
    - {kind: language, name: python, version: ">=3.10"}
    - {kind: tool, name: pytest}
  target:
    environment: local
  commands:
    test: python -m pytest -q
"""
TICKET = """schema_version: "1.2"
id: GR-1
sequence: 1
title: Add a greet function to the tool
description: >
  Add greet(name) returning a greeting, with its tests.
type: feature
goal:
  problem: >
    The tool cannot greet anyone yet, so users get no welcome message at all.
  outcome: >
    greet("Ann") returns "Hello, Ann!".
scope:
  in:
    - A greet function in tool/greet.py, tests test_F1_S1_greet_ann and test_R1_exclamation
  out:
    - Translations
  affected_paths:
    - tool/
    - tests/
technical:
  interfaces:
    - kind: function
      name: tool.greet.greet
      action: create
acceptance_criteria:
  - id: AC-1
    given: the name Ann
    when: greet("Ann") is called
    then: it returns "Hello, Ann!"
    verification:
      method: new_test
      reference: python -m pytest -q tests/test_greet.py
size:
  estimate: XS
  rationale: One function and its tests.
  files_estimate: 2
risk:
  level: low
dependencies:
  blocked_by: []
open_questions: []
acceptance:
  implements: [F1-S1, R1]
"""
SETTINGS = """schema_version: "1.0"
status: draft
summary: A tiny tool that greets people politely by name, for anyone at a terminal.
tdd: strict
units:
  tool:
    test_command: "python -m pytest -q --junitxml={report}"
    test_paths: ["tests/"]
"""
DOMAIN = """glossary:
  - term: greeting
    meaning: "The sentence 'Hello, NAME!' for one person."
    not: A farewell.
contexts:
  - {name: greeting, unit: tool, responsibility: Builds greetings for names.}
rules:
  - id: R1
    context: greeting
    statement: A greeting always ends with an exclamation mark.
    examples:
      - {given: the name Ann, then: "Hello, Ann!"}
"""
FEATURE = """id: F1
title: Greet a person
unit: tool
context: greeting
story: {as_a: user, i_want: a greeting with my name, so_that: I feel welcome}
scenarios:
  - id: F1-S1
    title: Greet Ann
    given: [the name Ann]
    when: [greet is called]
    then: ["it returns Hello, Ann!"]
"""


def reply(files: dict, summary: str) -> None:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.05,
                      "result": json.dumps({"summary": summary, "files": files})}))
    sys.exit(0)


# A spec with the mistake real Claude makes: a text with commas inside { }, which YAML splits.
BROKEN_DOMAIN = DOMAIN.replace(
    "  - {name: greeting, unit: tool, responsibility: Builds greetings for names.}",
    "  - name: greeting\n    unit: tool\n    responsibility: Builds greetings for names.\n    model:\n"
    "      - {name: Greeting, kind: value_object, description: The words, a comma and the name.}")
asked_to_fix = "The factory's checks found these problems in the draft." in prompt
# "Broken" projects make the mistake; "Fixable" ones put it right when asked, "Stubborn" ones never do.
broken = "Broken" in name and not ("Fixable" in name and asked_to_fix)

project_yaml = f"name: {name}\ndescription: A greeter.\nworkspace: ~/Workspace/{name}\n"
if "This step: the acceptance spec only" in prompt:
    reply({"project.yaml": project_yaml, "README.md": f"# {name}\n\nFeatures: F1.\n",
           "services/tool/unit.yaml": UNIT,
           "services/tool/tickets/batch-1/001-greet.yaml": TICKET,   # not allowed yet: dropped
           "acceptance/acceptance.yaml": SETTINGS, "acceptance/domain.yaml": BROKEN_DOMAIN if broken else DOMAIN,
           "acceptance/features/F1-greet.yaml": FEATURE}, "An acceptance spec with one feature and one rule.")
if "This step: the tickets" in prompt:
    reply({"project.yaml": project_yaml, "README.md": f"# {name}\n\nTickets: GR-1.\n",
           "services/tool/unit.yaml": UNIT, "services/tool/tickets/batch-1/001-greet.yaml": TICKET,
           "acceptance/acceptance.yaml": SETTINGS.replace("tdd: strict", "tdd: off")},  # the approved spec is kept
          "One ticket implementing F1-S1 and R1.")
if "This step: add an acceptance spec to an existing project" in prompt:
    reply({"acceptance/acceptance.yaml": SETTINGS.replace("tool:", "calc:"),
           "acceptance/domain.yaml": DOMAIN.replace("unit: tool", "unit: calc"),
           "acceptance/features/F1-greet.yaml": FEATURE.replace("unit: tool", "unit: calc"),
           "services/calc/tickets/batch-1/001-subtract.yaml": "id: HIJACK-1\n"},   # not allowed: dropped
          "A spec for the calculator.")
print(json.dumps({"type": "result", "is_error": True, "result": "the stand-in got a prompt it does not know"}))
sys.exit(0)
