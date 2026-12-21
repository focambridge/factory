#!/usr/bin/env python3
"""Stand-in for `claude -p` drafting with file tools: writes the plan's files in its working folder, as
Claude's Write tool does, then replies with only a short JSON summary. The plan is far bigger than one reply
could hold. A revision edits the files already there and deletes one."""
import json
import sys
from pathlib import Path

prompt = sys.stdin.read()
here = Path.cwd()
if "What the person wants changed" in prompt:
    seen = sorted(str(p.relative_to(here)) for p in here.rglob("*") if p.is_file())
    (here / "README.md").write_text((here / "README.md").read_text() + "\nRevised.\n")
    reply = {"summary": "Revised: " + ", ".join(seen), "delete": ["seed/notes.md"]}
else:
    name = [l.split(": ", 1)[1] for l in prompt.splitlines() if l.startswith("Project name: ")][0]
    (here / "project.yaml").write_text(f"name: {name}\ndescription: A big plan.\nworkspace: ~/Workspace/{name}\n"
                                       "base_branch: main\n")
    (here / "README.md").write_text(f"# {name}\n\n" + "A long line of the plan, written to a file. " * 8000)
    (here / "seed").mkdir()
    (here / "seed" / ".gitignore").write_text("node_modules/\n")
    (here / "seed" / "notes.md").write_text("notes\n")
    reply = {"summary": "A big plan, written file by file."}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "All files are written.\n```json\n" + json.dumps(reply) + "\n```", "total_cost_usd": 0.5}))
