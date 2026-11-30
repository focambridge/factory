#!/usr/bin/env python3
"""Stand-in for `claude -p --output-format json` when a report card asks for its narrative."""
import json
import sys

prompt = sys.stdin.read()
narrative = {
    "what_is_built": "A small Python arithmetic library with subtract, mean and value-range functions.",
    "how_to_use": {
        "audience": "Python developers who import the library.",
        "prerequisites": ["Python 3.10 or later"],
        "steps": [{"text": "Go to the library's folder.", "command": "cd services/calc"},
                  {"text": "Run its tests.", "command": "python -m pytest -q"}],
        "examples": [{"text": "Take one number from another.", "command": "python -c \"from calc.core import subtract; print(subtract(5, 3))\""}],
        "notes": ["There is no command-line tool; the functions are used from Python."],
    },
    "how_it_works": [{"heading": "Two modules", "text": "`calc/core.py` holds subtract and `calc/stats.py` the statistics."}],
    "code_map": [{"path": "services/calc/calc/core.py", "role": "Arithmetic"},
                 {"path": "services/calc/calc/stats.py", "role": "Statistics"}],
    "diagram": {"title": "Who calls what", "nodes": [
        {"id": "dev", "label": "Python program", "kind": "actor"},
        {"id": "core", "label": "calc.core", "kind": "component"},
        {"id": "stats", "label": "calc.stats", "kind": "component"},
        {"id": "result", "label": "Numbers back", "kind": "output"}],
        "edges": [{"from": "dev", "to": "core", "label": "subtract"}, {"from": "dev", "to": "stats", "label": "mean"},
                  {"from": "core", "to": "result"}, {"from": "stats", "to": "result"},
                  {"from": "stats", "to": "nowhere"}]},
    "limitations": ["No command-line tool"],
    "unexpected": "ignored",
}
ok = "## What to write" in prompt and "Files these tickets changed" in prompt
print(json.dumps({"type": "result", "subtype": "success", "is_error": not ok, "total_cost_usd": 0.31,
                  "result": "Here it is:\n```json\n" + json.dumps(narrative) + "\n```" if ok else "bad prompt"}))
