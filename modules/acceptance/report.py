"""The acceptance layer's section in a run's PDF report card (module API 1.1: report_blocks)."""
from __future__ import annotations

from core import modules

from . import checks
from . import spec as sp
from .console import constraints_blocks, evidence_for, glossary_block


def blocks(project, run_state: dict) -> list:
    spec = sp.load(project.dir)
    if spec is None:
        return [{"type": "note", "tone": "bad", "text": "The project uses the acceptance layer but has no spec."}]
    if spec.errors:
        return [{"type": "note", "tone": "bad", "text": "The acceptance spec cannot be read:", "items": spec.errors}]
    in_run = {str(t.get("id")): t.get("status") for t in run_state.get("tickets") or []}
    label = {"done": "built", "awaiting_approval": "built, awaiting approval", "failed": "failed",
             "merged": "merged", "pending": "not reached"}
    out = [
        {"type": "text", "text": "What is acceptable for the app to pass, from the project's acceptance spec: the "
         "glossary, the scenarios and rules each ticket proves with tests, and the constraints. "
         + {"strict": "Tickets are built test-first in two phases: the tests are written and seen failing, then "
                      "frozen while the code is written.",
            "red_check": "After each build the new tests are run against the old code, where they must fail.",
            "off": "The linked tests must pass; there is no test-first check."}.get(spec.tdd, "")},
        {"type": "stats", "items": [
            {"label": "spec", "value": spec.status}, {"label": "test-first", "value": spec.tdd.replace("_", " ")},
            {"label": "scenarios", "value": len(spec.scenarios())}, {"label": "domain rules", "value": len(spec.rules())},
            {"label": "constraints", "value": len(spec.constraint_list())}]},
    ]
    if spec.settings.get("summary"):
        out += [{"type": "heading", "text": "What the app must do", "level": 3},
                {"type": "text", "text": " ".join(str(spec.settings["summary"]).split())}]
    out += [{"type": "heading", "text": "Glossary", "level": 3}] + glossary_block(spec)

    cov = checks.coverage(project, spec)
    scenarios, rules = spec.scenarios(), spec.rules()
    rows = []
    for i in spec.all_items():
        what = scenarios[i][1].get("title", "") if i in scenarios else rules[i].get("statement", "")
        linked = [x for x in cov.get(i, []) if x["link"] in checks.LINKS]
        tickets, proof = [], None
        for x in linked:
            tid = str(x["ticket"])
            status = in_run.get(tid) or ("merged" if modules.is_merged(project, tid) else "not built")
            tickets.append(f"{tid} ({label.get(status, status)}{', verifies' if x['link'] == 'verifies' else ''})")
            proof = proof or evidence_for(project, tid, i)
        evidence = proof or ({"text": "Not proven yet", "tone": "muted"} if linked else
                             {"text": "Not covered", "tone": "warn"})
        rows.append([{"code": i}, what, ", ".join(tickets) or "-", evidence])
    out += [{"type": "heading", "text": "Scenarios and rules", "level": 3},
            {"type": "table", "columns": ["Id", "Scenario or rule", "Ticket", "Evidence"], "rows": rows}]
    cons = constraints_blocks(project, spec)
    if cons:
        out += [{"type": "heading", "text": "Constraints", "level": 3}] + cons
    return out
