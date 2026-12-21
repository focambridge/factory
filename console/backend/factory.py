"""Read model of the factory: projects, units, batches, tickets, runs, artifacts.

Everything here reads the factory's own files and reuses the gate (core.ticket_check)
and the project model (core.project), so the console shows exactly what the
command-line tools see.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import threading
from pathlib import Path

import yaml

FACTORY_ROOT = Path(__file__).resolve().parents[2]

import sys  # noqa: E402

if str(FACTORY_ROOT) not in sys.path:
    sys.path.insert(0, str(FACTORY_ROOT))

from core import modules  # noqa: E402
from core import project as proj  # noqa: E402
from core import unmerged  # noqa: E402
from core.ticket_check import dor_check  # noqa: E402

PROJECT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_config_lock = threading.Lock()
_config: dict | None = None


class NotFound(Exception):
    pass


class BadRequest(Exception):
    pass


# ------------------------------------------------------------------ config

def config() -> dict:
    """Load config/factory.yaml once and apply it to the gate."""
    global _config
    with _config_lock:
        if _config is None:
            path = FACTORY_ROOT / "config" / "factory.yaml"
            _config = dor_check.load_config(path)
            dor_check.apply_config(_config, FACTORY_ROOT)
        return _config


def projects_dir() -> Path:
    return proj.resolve(FACTORY_ROOT, config()["paths"].get("projects", "projects"))


def _code_mtime() -> float:
    """When the factory's code (console, core, modules, the built web app) last changed on disk."""
    newest = 0.0
    for part in ("console/backend", "core", "modules"):
        for f in (FACTORY_ROOT / part).rglob("*.py"):
            try:
                newest = max(newest, f.stat().st_mtime)
            except OSError:
                continue
    for f in (FACTORY_ROOT / "console/web/dist/index.html", FACTORY_ROOT / "config/factory.yaml"):
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            continue
    return newest


STARTED_CODE = _code_mtime()   # the code this console started with


def public_config() -> dict:
    c = config()
    builder = c.get("builder") or {}
    claude = builder.get("claude") or {}
    return {
        "factory_root": str(FACTORY_ROOT),
        "gate": c.get("gate", {}),
        "runner": {k: v for k, v in (c.get("runner") or {}).items()
                   if k in ("builder", "max_attempts", "command_timeout_seconds", "branch_prefix",
                            "forbidden_commands", "allowed_commands", "strip_env_prefixes")},
        "builder": {
            "auth": builder.get("auth", "subscription"),
            "model": claude.get("model"),
            "small_model": claude.get("small_model"),
            "small_sizes": [str(x) for x in claude.get("small_sizes") or []],
            "max_turns": claude.get("max_turns"),
            "timeout_seconds": claude.get("timeout_seconds"),
            "max_cost_usd_per_ticket": claude.get("max_cost_usd_per_ticket"),
            "allowed_tools": claude.get("allowed_tools", []),
            "disallowed_tools": claude.get("disallowed_tools", []),
        },
        "claude_installed": shutil.which(str(claude.get("command", "claude"))) is not None,
        "modules": modules.describe(),
        "demo_ready": {"default": True, "rules": __import__("core.demo_ready", fromlist=["SUMMARY"]).SUMMARY},
        "pid": os.getpid(),
        # The code on disk is newer than the code this console runs: it needs restarting to use it.
        "restart_needed": _code_mtime() > STARTED_CODE + 1,
    }


# ----------------------------------------------------------------- helpers

def _project_dir(name: str) -> Path:
    if not PROJECT_NAME.match(name or ""):
        raise NotFound(f"no project {name!r}")
    d = projects_dir() / name
    if not (d / "project.yaml").is_file():
        raise NotFound(f"no project {name!r}")
    return d


def load(name: str) -> proj.Project:
    config()
    try:
        return proj.load_project(_project_dir(name), dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
    except proj.ProjectError as exc:
        raise BadRequest(str(exc)) from exc


def _unit(project: proj.Project, unit_name: str) -> proj.Unit:
    unit = project.units.get(unit_name)
    if unit is None:
        raise NotFound(f"no unit {unit_name!r} in {project.name}")
    return unit


def batch_dir(project: proj.Project, unit_name: str, batch: str) -> Path:
    unit = _unit(project, unit_name)
    d = unit.dir / "tickets" / batch
    if not re.match(r"^[A-Za-z0-9._-]+$", batch) or not d.is_dir():
        raise NotFound(f"no batch {batch!r} in {unit.label}")
    return d


def safe_child(root: Path, rel: str) -> Path:
    """root/rel, refusing anything that leaves root."""
    target = (root / rel).resolve()
    root = root.resolve()
    if target != root and root not in target.parents:
        raise BadRequest("path leaves its folder")
    return target


def read_text(path: Path) -> str:
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def runs(project: proj.Project) -> list:
    out = []
    if project.runs.is_dir():
        for f in sorted(project.runs.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                state = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            out.append(state)
    return out


def _build_seconds(state: dict, ticket: dict):
    """A ticket's build time in a run: from the run record, or (runs from before it was recorded) from the
    ticket's report, when that report is of this run."""
    if isinstance(ticket.get("build_seconds"), (int, float)):
        return ticket["build_seconds"]
    if not ticket.get("attempts") or not state.get("project"):
        return None
    try:
        r = json.loads((projects_dir() / state["project"] / "artifacts" / ticket["id"] / "report.json").read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if r.get("run_id") != state.get("run_id"):
        return None
    total = 0.0
    for a in r.get("attempts") or []:
        try:
            total += (dt.datetime.fromisoformat(a["finished"]) - dt.datetime.fromisoformat(a["started"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
    return round(total) or None


def _run_summary(state: dict) -> dict:
    return {
        "run_id": state.get("run_id"),
        "unit": state.get("unit"),
        "batch": Path(state.get("batch", "")).name,
        "status": state.get("status"),
        "branch": state.get("branch"),
        "worktree": state.get("worktree"),
        "builder": state.get("builder"),
        "started": state.get("started"),
        "finished": state.get("finished"),
        "tickets": [{**{k: t.get(k) for k in ("id", "status", "attempts", "commit", "cost_usd", "sequence")},
                     "build_seconds": _build_seconds(state, t)}
                    for t in state.get("tickets", [])],
        "warnings": state.get("warnings") or [],
        "report": state.get("report"),
        "demo_check": state.get("demo_check"),
    }


def _merged_ids(project: proj.Project, ids: list) -> set:
    """Ticket ids whose Factory-Ticket trailer is on the base branch (one git call)."""
    if not ids or not proj.is_git_repo(project.workspace):
        return set()
    proc = subprocess.run(["git", "-C", str(project.workspace), "log", project.base_branch, "--format=%B"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return set()
    found = set(re.findall(r"^\s*Factory-Ticket:\s*(\S+)\s*$", proc.stdout, re.M))
    return {i for i in ids if i in found}


def ticket_status(tid: str, merged: set, run_states: list) -> dict:
    """Where a ticket stands: merged, built (unmerged), waiting for approval, failed, or not built."""
    if tid in merged:
        return {"status": "merged", "label": "Merged into main"}
    for state in run_states:  # newest first
        for t in state.get("tickets", []):
            if t.get("id") != tid:
                continue
            if state.get("set_aside"):   # you will not merge that run: its work does not count
                return {"status": "not_built", "label": "Not built (its last run was set aside)",
                        "run_id": state.get("run_id"), "set_aside": True}
            s = t.get("status")
            if s == "done":
                return {"status": "built", "label": "Built, not merged yet", "run_id": state.get("run_id")}
            if s == "awaiting_approval":
                return {"status": "awaiting_approval", "label": "Waiting for your approval",
                        "run_id": state.get("run_id")}
            if s == "failed":
                return {"status": "failed", "label": "Failed in the last run", "run_id": state.get("run_id")}
            if s == "merged":
                return {"status": "merged", "label": "Merged into main"}
    return {"status": "not_built", "label": "Not built yet"}


def _ticket_summary(path: Path) -> dict:
    try:
        t = dor_check.load_ticket(path)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return {"file": path.name, "id": None, "error": dor_check.describe_error(exc)}
    risk = t.get("risk") or {}
    size = t.get("size") or {}
    return {
        "file": path.name,
        "id": t.get("id"),
        "sequence": t.get("sequence"),
        "title": t.get("title"),
        "type": t.get("type"),
        "size": size.get("estimate"),
        "risk": risk.get("level"),
        "approval": bool(risk.get("human_approval_required")),
        "blocked_by": (t.get("dependencies") or {}).get("blocked_by") or [],
    }


# --------------------------------------------------------------- durations
# How long things take, so every screen can say so. Builds are timed from this
# computer's own earlier Claude runs; other steps have fixed, typical durations.

DEFAULT_TICKET_MINUTES = (2, 5)
DRAFT_EXPECT = "usually 4 to 10 minutes"
DRAFT_EXPECT_MAX = 10 * 60


RUN_FINISH_MINUTES = 2      # after the last ticket: the report card and the built output
TICKET_SAMPLES = 60         # the latest tickets an estimate looks at
OWN_SAMPLES = 5             # a project's own history is used once it has this many tickets
_times_cache: dict = {"at": 0.0, "rows": []}


def build_times_file() -> Path:
    """The runner's history of Claude-built tickets on this computer (core/runner/run_batch.record_build_time)."""
    return proj.resolve(FACTORY_ROOT, config()["paths"].get("worktrees", "work/worktrees")).parent / "build-times.json"


def _ticket_rows() -> list:
    """Claude-built tickets on this computer, oldest first: {"at", "project", "ticket", "run", "seconds"}.
    From the runner's history (work/build-times.json), plus earlier tickets read from their reports, so
    runs from before the history existed count too. Kept for 30 seconds: pages ask often."""
    import time as _time
    if _time.time() - _times_cache["at"] < 30:
        return _times_cache["rows"]
    rows = []
    try:
        data = json.loads(build_times_file().read_text())
        rows = [r for r in data if isinstance(r, dict) and isinstance(r.get("seconds"), (int, float))]
    except (OSError, ValueError):
        pass
    seen = {(r.get("run"), r.get("ticket")) for r in rows}
    folder = projects_dir()
    for f in folder.glob("*/artifacts/*/report.json") if folder.is_dir() else []:
        try:
            r = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if "claude" not in str(r.get("builder", "")) or (r.get("run_id"), r.get("ticket")) in seen:
            continue
        seconds = r.get("build_seconds")
        if not isinstance(seconds, (int, float)):
            seconds = 0.0
            for a in r.get("attempts") or []:
                try:
                    seconds += (dt.datetime.fromisoformat(a["finished"])
                                - dt.datetime.fromisoformat(a["started"])).total_seconds()
                except (KeyError, TypeError, ValueError):
                    continue
        if seconds > 0:
            rows.append({"at": r.get("finished") or "", "project": f.parents[2].name, "ticket": r.get("ticket"),
                         "run": r.get("run_id"), "seconds": seconds})
    rows.sort(key=lambda r: str(r.get("at") or ""))
    _times_cache.update(at=_time.time(), rows=rows)
    return rows


def ticket_seconds(project: proj.Project | None = None) -> tuple:
    """(seconds per ticket, whose): the latest Claude-built tickets on this computer, retries included;
    this project's once it has enough, else every project's. ([], "") when there are none yet."""
    rows = _ticket_rows()
    if project is not None:
        own = [r["seconds"] for r in rows if r.get("project") == project.name][-TICKET_SAMPLES:]
        if len(own) >= OWN_SAMPLES:
            return own, "this project"
    every = [r["seconds"] for r in rows][-TICKET_SAMPLES:]
    return every, "this computer"


def minutes_text(low: int, high: int) -> str:
    """'2 to 5 minutes', '1 to 2 hours'."""
    if high < 90:
        return f"{low} to {high} minutes"
    return f"{max(1, round(low / 60))} to {max(2, round(high / 60))} hours"


def _per_ticket_text(minutes: float, whose: str) -> str:
    each = "under a minute" if minutes < 0.75 else f"about {round(minutes)} minute{'' if round(minutes) == 1 else 's'}"
    return f"{each} a ticket on {whose}"


def build_estimate(project: proj.Project, tickets: int) -> dict:
    """How long building `tickets` tickets usually takes, in words, and an upper bound in seconds. From how
    long tickets really took to build here (time paused for review is not counted), plus the run's finish."""
    n = max(1, tickets)
    samples, whose = ticket_seconds(project)
    if samples:
        mean = statistics.mean(samples) / 60
        if n == 1:
            ordered = sorted(samples)
            p90 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))] / 60
            low, high = max(1, math.floor(mean)), math.ceil(max(p90, mean * 1.5)) + RUN_FINISH_MINUTES
        else:
            low, high = max(1, math.floor(mean * n * 0.8)), math.ceil(mean * n * 1.5) + RUN_FINISH_MINUTES
        each = _per_ticket_text(mean, whose)
    else:
        low = DEFAULT_TICKET_MINUTES[0] * n
        high = DEFAULT_TICKET_MINUTES[1] * n + RUN_FINISH_MINUTES
        each = f"{DEFAULT_TICKET_MINUTES[0]} to {DEFAULT_TICKET_MINUTES[1]} minutes a ticket"
    low, high = min(low, high - 1), max(high, low + 1)
    text = (f"usually {minutes_text(low, high)} for {n} tickets ({each})" if n > 1
            else f"usually {minutes_text(low, high)} ({each})")
    return {"tickets": n, "text": text, "max_seconds": high * 60}


def unbuilt_tickets(project: proj.Project, batch: Path) -> int:
    """Tickets in a batch that are not merged yet (the ones a run builds)."""
    ids = [s["id"] for s in map(_ticket_summary, proj.ticket_files(batch)) if s.get("id")]
    return len(ids) - len(_merged_ids(project, ids))


# ------------------------------------------------------------------ views

def list_projects() -> list:
    config()
    items = []
    folder = projects_dir()
    for d in sorted(folder.iterdir(), key=lambda p: p.name.lower()) if folder.is_dir() else []:
        if not (d / "project.yaml").is_file():
            continue
        try:
            items.append(project_summary(d.name))
        except (BadRequest, NotFound) as exc:
            items.append({"name": d.name, "error": str(exc)})
    return items


def project_summary(name: str) -> dict:
    project = load(name)
    run_states = runs(project)
    ids = [s["id"] for u in project.units.values() for b in u.batches()
           for s in map(_ticket_summary, proj.ticket_files(b)) if s.get("id")]
    merged = _merged_ids(project, ids)
    return {
        "name": project.name,
        "folder": project.dir.name,
        "description": proj.load_mapping(project.source).get("description", ""),
        "workspace": str(project.workspace),
        "workspace_ready": proj.is_git_repo(project.workspace),
        "units": [{"name": u.name, "kind": u.kind, "label": u.label} for u in project.units.values()],
        "ticket_count": len(ids),
        "merged_count": len(merged),
        "last_run": _run_summary(run_states[0]) if run_states else None,
        "modules": list(project.modules),
        "demo_ready": project.demo_ready,
    }


def set_demo_ready(name: str, on: bool) -> dict:
    """Switch DEMO READY on or off for a project (project.yaml demo_ready). It changes how Claude plans new
    batches and builds tickets from now on; what is already built stays as it is."""
    from core import demo_ready
    project = load(name)
    before = project.source.read_text()
    demo_ready.set_in_file(project.source, bool(on))
    try:
        load(name)
    except (BadRequest, NotFound) as exc:
        project.source.write_text(before)
        raise BadRequest(f"project.yaml would not load with this change, so nothing was changed: {exc}") from exc
    return project_summary(name)


def project_detail(name: str) -> dict:
    project = load(name)
    run_states = runs(project)
    all_ids = []
    units = []
    for u in project.units.values():
        batches = []
        for b in u.batches():
            tickets = [_ticket_summary(p) for p in proj.ticket_files(b)]
            tickets.sort(key=lambda t: (t.get("sequence") is None, t.get("sequence") or 0))
            all_ids += [t["id"] for t in tickets if t.get("id")]
            batches.append({"name": b.name, "path": str(b.relative_to(project.dir)), "tickets": tickets})
        units.append({
            "name": u.name, "kind": u.kind, "label": u.label,
            "repo_path": u.path or ".",
            "description": proj.load_mapping(u.source).get("description", ""),
            "packaging": u.packaging, "platform": u.platform,
            "defaults": u.defaults,
            "provides": [c.__dict__ for c in u.provides], "uses": u.uses, "services": u.services,
            "unit_yaml": read_text(u.source),
            "batches": batches,
        })
    merged = _merged_ids(project, all_ids)
    for u in units:
        for b in u["batches"]:
            for t in b["tickets"]:
                if t.get("id"):
                    t.update(ticket_status(t["id"], merged, run_states))
    errors, warnings = proj.check_project(project)
    return {
        **project_summary(name),
        "dir": str(project.dir),
        "base_branch": project.base_branch,
        "platform": project.platform,
        "stages": project.stages,
        "project_yaml": read_text(project.source),
        "readme": read_text(project.dir / "README.md"),
        "has_setup_script": (project.dir / "setup_workspace.sh").is_file(),
        "has_seed": (project.dir / "seed").is_dir(),
        "check": {"errors": errors, "warnings": warnings},
        "units": units,
        "runs": [_run_summary(s) for s in run_states],
        "module_tabs": module_tabs(project),
    }


def batch_detail(name: str, unit_name: str, batch: str) -> dict:
    project = load(name)
    unit = _unit(project, unit_name)
    d = batch_dir(project, unit_name, batch)
    gate = dor_check.check_directory(d, project.workspace if proj.is_git_repo(project.workspace) else None)
    run_states = [s for s in runs(project) if Path(s.get("batch", "")).resolve() == d.resolve()]
    merged = _merged_ids(project, [t["ticket"] for t in gate["tickets"] if t.get("ticket")])
    tickets = []
    for t in gate["tickets"]:
        summary = _ticket_summary(d / t["file"])
        summary.update(gate=t)
        if summary.get("id"):
            summary.update(ticket_status(summary["id"], merged, run_states))
        tickets.append(summary)
    return {
        "project": project.name, "unit": unit.name, "unit_label": unit.label, "batch": d.name,
        "demo_ready": project.demo_ready, "unit_repo_path": unit.path, "path": str(d), "gate": {k: gate[k] for k in ("verdict", "ticket_count", "verdict_counts",
                                                       "errors", "warnings", "skipped")},
        "tickets": tickets,
        "runs": [_run_summary(s) for s in run_states],
        "latest_run": run_states[0] if run_states else None,
        "workspace_ready": proj.is_git_repo(project.workspace),
        "unmerged_work": unmerged_work(project, d),
        "estimate": build_estimate(project, sum(1 for t in tickets if t.get("status") != "merged")),
        "command": f".venv/bin/python core/runner/run_batch.py {d.relative_to(FACTORY_ROOT)}",
    }


def unmerged_work(project: proj.Project, d: Path) -> list:
    """Work built earlier in the project, not merged: what a new run of batch d would be built without."""
    items = unmerged.unmerged_work(project, d)
    for x in items:
        unit_name = next((u.name for u in project.units.values() if u.label == x["unit"]), x["unit"])
        x["unit_name"] = unit_name
    return items


def set_aside(name: str, run_id: str, on: bool) -> dict:
    """Mark a run as one you will not merge, so it stops counting as unmerged work (or count it again)."""
    project = load(name)
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id or "") or not (project.runs / f"{run_id}.json").is_file():
        raise NotFound(f"no run {run_id!r} in {name}")
    try:
        state = unmerged.set_aside(project, run_id, on, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    return {"run_id": run_id, "set_aside": bool(state.get("set_aside"))}


def ticket_detail(name: str, unit_name: str, batch: str, file: str) -> dict:
    project = load(name)
    unit = _unit(project, unit_name)
    d = batch_dir(project, unit_name, batch)
    path = safe_child(d, file)
    if not path.is_file():
        raise NotFound(f"no ticket {file!r}")
    raw = path.read_text()
    parsed, effective, error, check = None, None, None, None
    module_blocks = []
    try:
        parsed = dor_check.load_ticket(path)
        effective = proj.effective_ticket(parsed, unit, project)
        root = unit.repo_dir(project.workspace) if proj.is_git_repo(project.workspace) else None
        report = dor_check.check_ticket(effective, root, project, unit)
        check = report.as_dict(effective)
        for m in modules.for_project(project):
            blocks = m.console_ticket(project, unit, effective) or []
            if blocks:
                module_blocks.append({"module": m.name, "title": m.title, "blocks": blocks})
    except Exception as exc:  # noqa: BLE001
        error = dor_check.describe_error(exc)
    artifact = artifact_summary(project, parsed.get("id")) if parsed and parsed.get("id") else None
    status = None
    if parsed and parsed.get("id"):
        status = ticket_status(parsed["id"], _merged_ids(project, [parsed["id"]]), runs(project))
    return {
        "project": project.name, "unit": unit.name, "unit_label": unit.label, "batch": d.name, "file": file,
        "path": str(path), "raw": raw, "ticket": parsed, "effective": effective, "error": error,
        "check": check, "artifact": artifact, "status": status,
        "unit_defaults": unit.defaults, "module_blocks": module_blocks,
    }


def save_ticket(name: str, unit_name: str, batch: str, file: str, raw: str) -> dict:
    project = load(name)
    d = batch_dir(project, unit_name, batch)
    if not re.match(r"^[A-Za-z0-9._-]+\.ya?ml$", file):
        raise BadRequest("ticket file names end in .yaml and use letters, digits, dots, dashes")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise BadRequest(dor_check.describe_error(exc)) from exc
    if not isinstance(data, dict):
        raise BadRequest("a ticket must be a YAML mapping")
    (d / file).write_text(raw if raw.endswith("\n") else raw + "\n")
    return ticket_detail(name, unit_name, batch, file)


def new_ticket(name: str, unit_name: str, batch: str) -> dict:
    """A new ticket file from the template, with the next sequence number."""
    project = load(name)
    d = batch_dir(project, unit_name, batch)
    existing = [_ticket_summary(p) for p in proj.ticket_files(d)]
    seqs = [t.get("sequence") for t in existing if isinstance(t.get("sequence"), int)]
    seq = (max(seqs) if seqs else 0) + 1
    template = (FACTORY_ROOT / "templates" / "project" / "services" / "app" / "tickets" / "batch-1"
                / "001-example.yaml")
    text = template.read_text() if template.is_file() else read_text(dor_check.resolve(
        FACTORY_ROOT, config()["paths"]["ticket_template"]))
    text = re.sub(r"^sequence: \d+", f"sequence: {seq}", text, count=1, flags=re.M)
    file = f"{seq:03d}-new-ticket.yaml"
    n = 2
    while (d / file).exists():
        file = f"{seq:03d}-new-ticket-{n}.yaml"
        n += 1
    (d / file).write_text(text)
    return {"file": file}


def new_batch(name: str, unit_name: str) -> dict:
    project = load(name)
    unit = _unit(project, unit_name)
    tickets = unit.dir / "tickets"
    tickets.mkdir(exist_ok=True)
    n = 1
    while (tickets / f"batch-{n}").exists():
        n += 1
    (tickets / f"batch-{n}").mkdir()
    return {"batch": f"batch-{n}"}


def save_config_file(name: str, which: str, raw: str, unit_name: str | None = None) -> dict:
    """Save project.yaml or a unit.yaml, refusing the save if the project no longer loads."""
    project = load(name)
    path = project.source if which == "project" else _unit(project, unit_name or "").source
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise BadRequest(dor_check.describe_error(exc)) from exc
    if not isinstance(data, dict):
        raise BadRequest("must be a YAML mapping")
    old = path.read_text()
    path.write_text(raw if raw.endswith("\n") else raw + "\n")
    try:
        load(name)
    except BadRequest as exc:
        path.write_text(old)
        raise BadRequest(f"not saved: {exc}") from exc
    return project_detail(name)


# ----------------------------------------------------------------- modules

def module_of(name: str) -> modules.FactoryModule:
    config()
    try:
        return modules.load(name)
    except modules.ModuleError as exc:
        raise NotFound(str(exc)) from exc


def module_tabs(project: proj.Project) -> list:
    """Project tabs offered by installed modules (also to projects that do not use them yet)."""
    tabs = []
    for name in modules.installed():
        try:
            m = modules.load(name)
            tab = m.console_tab(project)
        except Exception:  # noqa: BLE001 - a broken module must not break the project page
            continue
        if tab:
            tabs.append({"module": name, "label": tab.get("label", m.title), "used": name in project.modules})
    return tabs


def module_view(name: str, module_name: str) -> dict:
    project = load(name)
    m = module_of(module_name)
    return {"module": m.name, "title": m.title, "used": m.name in project.modules, **m.console_view(project)}


# --------------------------------------------------------------- artifacts

def artifact_summary(project: proj.Project, ticket_id: str) -> dict | None:
    d = project.artifacts / ticket_id
    if not d.is_dir():
        return None
    report = {}
    try:
        report = json.loads((d / "report.json").read_text())
    except (OSError, ValueError):
        pass
    attempts = []
    for a in report.get("attempts", []):
        build = a.get("build") or {}
        attempts.append({
            "attempt": a.get("attempt"), "result": a.get("result"),
            "message": build.get("message"), "cost_usd": build.get("cost_usd"), "turns": build.get("turns"),
            "summary": build.get("summary"),
            "scope": a.get("scope"),
            "commands": [{k: c.get(k) for k in ("name", "command", "status", "log")} for c in a.get("commands", [])],
            "criteria": [{k: c.get(k) for k in ("id", "method", "then", "status", "command", "log")}
                         for c in a.get("criteria", [])],
            "phases": [{"phase": ph.get("phase"), "title": ph.get("title"),
                        "message": (ph.get("build") or {}).get("message"),
                        "summary": (ph.get("build") or {}).get("summary"),
                        "changed": ph.get("changed", []), "problems": ph.get("problems", []),
                        "checks": ph.get("checks", [])} for ph in a.get("phases", [])],
            "checks": a.get("checks", []),
        })
    files = sorted(str(p.relative_to(project.dir)) for p in d.rglob("*") if p.is_file())
    return {
        "dir": str(d), "status": report.get("status"), "commit": report.get("commit"),
        "run_id": report.get("run_id"), "branch": report.get("branch"), "cost_usd": report.get("cost_usd"),
        "changed_files": report.get("changed_files", []), "attempts": attempts, "files": files,
        "stopped": report.get("stopped"),
    }


def report_file(name: str, file: str) -> Path:
    """A run's PDF report card, projects/<project>/reports/<run-id>.pdf."""
    project = load(name)
    if not re.match(r"^[A-Za-z0-9._-]+\.pdf$", file or ""):
        raise NotFound(f"no report {file!r}")
    folder = str((config().get("reports") or {}).get("folder", "reports"))
    path = safe_child(project.dir / folder, file)
    if not path.is_file():
        raise NotFound(f"no report {file!r}")
    return path


def project_file(name: str, rel: str) -> Path:
    project = load(name)
    path = safe_child(project.dir, rel)
    if not path.is_file():
        raise NotFound(f"no file {rel!r}")
    return path


# --------------------------------------------------------------- workspace

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".vite", "dist", "build",
             ".mypy_cache"}


def workspace_info(name: str) -> dict:
    project = load(name)
    ws = project.workspace
    info = {"path": str(ws), "ready": proj.is_git_repo(ws), "base_branch": project.base_branch,
            "units": [{"name": u.name, "path": str(u.repo_dir(ws))} for u in project.units.values()]}
    if not info["ready"]:
        return info

    def git(*args):
        p = subprocess.run(["git", "-C", str(ws), *args], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else ""

    log = git("log", project.base_branch, "-n", "30", "--format=%h%x1f%s%x1f%cr")
    info["log"] = [dict(zip(("commit", "subject", "when"), line.split("\x1f"))) for line in log.splitlines() if line]
    unmerged = git("branch", "--no-merged", project.base_branch, "--format=%(refname:short)")
    info["unmerged_branches"] = [b for b in unmerged.splitlines() if b.startswith(
        str(config()["runner"].get("branch_prefix", "factory")) + "/")]
    info["current_branch"] = git("branch", "--show-current")
    info["dirty"] = bool(git("status", "--porcelain"))
    return info


def workspace_list(name: str, rel: str = "") -> dict:
    project = load(name)
    ws = project.workspace
    if not ws.is_dir():
        raise NotFound("the project repository does not exist yet")
    d = safe_child(ws, rel or ".")
    if not d.is_dir():
        raise NotFound(f"no folder {rel!r}")
    entries = []
    for p in sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if p.name in SKIP_DIRS or p.name == ".DS_Store":
            continue
        entries.append({"name": p.name, "dir": p.is_dir(), "size": p.stat().st_size if p.is_file() else None,
                        "path": str(p.relative_to(ws))})
    return {"path": str(d.relative_to(ws)) if d != ws else "", "abs": str(d), "entries": entries}


def workspace_file(name: str, rel: str) -> Path:
    project = load(name)
    path = safe_child(project.workspace, rel)
    if not path.is_file():
        raise NotFound(f"no file {rel!r}")
    return path


def allowed_to_open(path: Path) -> bool:
    path = path.resolve()
    roots = [FACTORY_ROOT.resolve()]
    for item in list_projects():
        if item.get("workspace"):
            roots.append(Path(item["workspace"]).resolve())
    return any(path == r or r in path.parents for r in roots)
