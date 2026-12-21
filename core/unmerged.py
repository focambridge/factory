"""Work the factory built that is not merged into the base branch yet.

A new run starts from the base branch. Tickets that an earlier run built, but that nobody has merged, are
not in it, so the new batch is built without them: its tickets may fail for want of that code, and its
branch and the earlier one change the same files, so whichever is merged second clashes (D122, Dec 2026).
`unmerged_work` lists that work, so the runner and the console can warn before building.

Only the latest run of each batch counts (a later run of a batch replaces the earlier ones). A run can be
set aside (`set_aside` in its run record): you will not merge it, so it no longer counts. Its branch stays
in the repository, and setting it aside can be undone.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from core import project as proj

BUILT = ("done", "awaiting_approval")   # a ticket with a commit on the run's branch

WHAT = {
    "completed": "finished, not merged",
    "paused": "paused for your review, not merged",
    "failed": "stopped at a failed ticket; the tickets before it are built, not merged",
    "running": "being built (or its build stopped before it finished)",
}


def _git(workspace: Path, *args) -> str | None:
    p = subprocess.run(["git", "-C", str(workspace), *args], capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else None


def merged_ids(workspace: Path, base_branch: str) -> set:
    """Every ticket id with a Factory-Ticket trailer on the base branch (one git call; squash merges count)."""
    out = _git(workspace, "log", base_branch, "--format=%B")
    return set(re.findall(r"^\s*Factory-Ticket:\s*(\S+)\s*$", out or "", re.M))


def run_records(project: proj.Project) -> list:
    """The project's run records, newest first."""
    states = []
    if project.runs.is_dir():
        for f in project.runs.glob("*.json"):
            try:
                states.append(json.loads(f.read_text()))
            except (OSError, ValueError):
                continue
    states.sort(key=lambda s: str(s.get("started") or ""), reverse=True)
    return states


def batch_key(unit_label: str, batch_name: str) -> str:
    """A batch's name within its project, e.g. services/web/batch-2. Run records keep the batch's full path,
    which changes when the factory moves (or ran on another computer), so they are matched by this instead."""
    return f"{unit_label}/{batch_name}"


def key_of_dir(batch_dir: Path) -> str:
    """.../<services|integrations>/<unit>/tickets/<batch> -> <services|integrations>/<unit>/<batch>"""
    return batch_key(f"{batch_dir.parents[2].name}/{batch_dir.parents[1].name}", batch_dir.name)


def latest_runs(project: proj.Project) -> dict:
    """{batch key: its latest run record}."""
    latest = {}
    for s in run_records(project):
        if s.get("unit") and s.get("batch"):
            latest.setdefault(batch_key(s["unit"], Path(s["batch"]).name), s)
    return latest


def unmerged_work(project: proj.Project, batch_dir: Path | None = None) -> list:
    """Runs whose built tickets are not in the base branch: what a new run of batch_dir would be built without.

    For batch_dir itself only a finished or paused run counts (building a failed batch again replaces its run).
    Each item: unit (label, e.g. services/web), batch, run_id, branch, status, what (in words), tickets (built,
    not merged), same_batch.
    """
    ws = project.workspace
    if not proj.is_git_repo(ws):
        return []
    merged = merged_ids(ws, project.base_branch)
    branches = set((_git(ws, "for-each-ref", "refs/heads", "--format=%(refname:short)") or "").split())
    here = key_of_dir(Path(batch_dir).resolve()) if batch_dir else None
    found = []
    for key, s in latest_runs(project).items():
        if s.get("set_aside"):
            continue
        same = key == here
        status = s.get("status")
        if same and status not in ("completed", "paused"):
            continue
        if s.get("branch") not in branches:
            continue   # the branch was deleted: its work is gone
        tickets = [t["id"] for t in s.get("tickets", [])
                   if t.get("status") in BUILT and t.get("commit") and t.get("id") not in merged]
        if not tickets:
            continue
        found.append({
            "unit": s.get("unit"), "batch": Path(s["batch"]).name, "run_id": s.get("run_id"),
            "branch": s.get("branch"), "status": status, "what": WHAT.get(status, f"{status}, not merged"),
            "tickets": tickets, "same_batch": same, "started": s.get("started"),
        })
    found.sort(key=lambda x: str(x.get("started") or ""))
    return found


def describe(project: proj.Project, items: list) -> str:
    """The warning in words, for the terminal."""
    lines = [f"Work built earlier is not merged into {project.base_branch} yet, and a new run starts from "
             f"{project.base_branch}, so this batch would be built without it:"]
    for x in items:
        name = "this batch" if x["same_batch"] else f"{x['unit']}/{x['batch']}"
        shown = ", ".join(x["tickets"][:8]) + (f" and {len(x['tickets']) - 8} more" if len(x["tickets"]) > 8 else "")
        lines.append(f"  - {name}, run {x['run_id']}: {x['what']} ({shown})")
    lines.append("Its tickets and this batch's would change the same code apart, and whichever is merged second "
                 "can clash. Merge that work first:")
    for x in items:
        if x["status"] == "completed":
            lines.append(f"  git -C {project.workspace} merge {x['branch']}")
        elif x["status"] == "paused":
            lines.append(f"  review {x['unit']}/{x['batch']} and continue run {x['run_id']} with --resume, then merge it")
        else:
            lines.append(f"  finish {x['unit']}/{x['batch']} (fix it and build it again), then merge it")
    lines.append("If you will not merge it, set that run aside in the console (the batch page), or build anyway "
                 "with --build-anyway.")
    return "\n".join(lines)


def set_aside(project: proj.Project, run_id: str, on: bool, when: str) -> dict:
    """Mark a run as one you will not merge (on), or count it again (off). Returns the run record."""
    path = project.runs / f"{run_id}.json"
    state = json.loads(path.read_text())
    if on:
        if state.get("status") == "running":
            raise ValueError("this run is still building: wait for it to stop first")
        state["set_aside"] = {"at": when}
    else:
        state.pop("set_aside", None)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(path)
    return state
