"""Tidy up: move what the factory no longer needs to the Trash, so it can be put back from Finder.

Offered, each with why it can go:
  - working copies of finished runs (work/worktrees/<project>/<run>): merged into the base branch, set
    aside, replaced by a later run of the same batch, without a run record, or of a project that no
    longer exists. The code stays in git, on the run's branch.
  - drafts that did not finish (Claude stopped, or the description was about another project), drafts
    for a project that no longer exists, and (unticked) drafts already saved into their project.
  - demo copies (work/demos/<project>): unticked, as they make the next demo quick (ticked when the
    project is gone).
  - old builds of the console's page (work/old-dist), files copied between this computer and Claude's
    workspace (work/transfer and archives left in work/), tickets taken out of projects
    (work/removed-tickets).

Never offered: anything building or running (a run, a draft Claude is writing, an app from Run it or a
demo), a working copy that holds work not merged yet (unless its run was set aside), drafts waiting for
your review, any folder a project uses as its repository (work/demo-workspace), and the factory's own
records (work/previews, work/build-times.json, work/deleted).
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from core import unmerged

from . import deleting
from . import drafts
from . import factory as fx
from . import jobs
from . import previews
from .factory import BadRequest, FACTORY_ROOT, proj

ARCHIVES = (".tgz", ".tar", ".gz", ".zip", ".bundle")
GROUPS = [
    ("copies", "Working copies of finished runs",
     "The factory builds each run in a copy of the project's code. Once a run is merged, set aside or "
     "replaced, its copy is not needed: the code stays in git, on the run's branch."),
    ("drafts", "Old drafts", "Drafts Claude did not finish, drafts for projects that no longer exist, and drafts "
     "already saved (their tickets are in the project). Each shows what you asked for."),
    ("demos", "Demo copies", "A fresh copy of the merged work, made for each demo. Kept so the next demo starts "
     "quickly, with its packages already installed."),
    ("files", "Leftover files", "Old builds of the console's page and files used to copy work between this "
     "computer and Claude's workspace."),
]


def _work() -> Path:
    return FACTORY_ROOT / "work"


def _worktrees_root() -> Path:
    return proj.resolve(FACTORY_ROOT, fx.config()["paths"].get("worktrees", "work/worktrees"))


def demos_root() -> Path:
    return _work() / "demos"


def _size(paths: list) -> int | None:
    total = 0
    for p in paths:
        try:
            out = subprocess.run(["du", "-sk", str(p)], capture_output=True, text=True, timeout=60)
            total += int(out.stdout.split()[0]) * 1024
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            try:
                total += sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file()) if Path(p).is_dir() \
                    else Path(p).stat().st_size
            except OSError:
                return None
    return total


def _projects() -> dict:
    """{name: project} for every project that loads (a broken one counts as present, never as gone)."""
    out = {}
    folder = fx.projects_dir()
    for d in sorted(folder.iterdir()) if folder.is_dir() else []:
        if d.is_dir() and (d / "project.yaml").is_file():
            try:
                out[d.name] = fx.load(d.name)
            except Exception:  # noqa: BLE001 - a project that does not load is still there
                out[d.name] = None
    return out


def _repos(projects: dict) -> set:
    return {str(p.workspace.resolve()) for p in projects.values() if p is not None}


def _item(group: str, ident: str, label: str, why: str, paths: list, ticked: bool, repo: Path | None = None,
          detail: str = "") -> dict:
    return {"id": ident, "group": group, "label": label, "why": why, "detail": detail, "ticked": ticked,
            "paths": [str(p) for p in paths], "repo": str(repo) if repo else None}


def _copy_items(projects: dict, live_apps: set, kept: list) -> list:
    items = []
    root = _worktrees_root()
    for pdir in sorted(root.iterdir()) if root.is_dir() else []:
        if not pdir.is_dir():
            continue
        project = projects.get(pdir.name)
        name = pdir.name
        building = bool(jobs.running(project=name))
        latest = unmerged.latest_runs(project) if project else {}
        merged = unmerged.merged_ids(project.workspace, project.base_branch) \
            if project and proj.is_git_repo(project.workspace) else set()
        for wt in sorted(pdir.iterdir()):
            if not wt.is_dir():
                continue
            ident, run_id = f"copy:{name}/{wt.name}", wt.name
            label = f"{name}: run {run_id}"
            if name not in projects:
                items.append(_item("copies", ident, label, f"{name} no longer exists", [wt], True))
                continue
            if project is None:
                kept.append(f"{label}: {name}'s settings do not load, so the factory cannot tell whether it is needed")
                continue
            if (name, run_id) in live_apps:
                kept.append(f"{label}: Run it is running from it (stop the app first)")
                continue
            try:
                state = json.loads((project.runs / f"{run_id}.json").read_text())
            except (OSError, ValueError):
                state = None
            if state is None:
                if building:
                    kept.append(f"{label}: a build of {name} is running")
                else:
                    items.append(_item("copies", ident, label, "no run record goes with it", [wt], True,
                                       project.workspace))
                continue
            if state.get("status") == "running" and building:
                kept.append(f"{label}: it is being built now")
                continue
            batch = f"{(state.get('unit') or '').split('/')[-1]}/{Path(state.get('batch', '')).name}"
            built = [t["id"] for t in state.get("tickets", []) if t.get("status") in unmerged.BUILT and t.get("commit")]
            is_merged = (built and all(t in merged for t in built)) or (not built and state.get("status") == "completed")
            newest = latest.get(unmerged.batch_key(state.get("unit") or "", Path(state.get("batch", "")).name))
            replaced = newest is not None and newest.get("run_id") != run_id
            detail = f"{batch}, {state.get('status')}"
            if state.get("set_aside"):
                items.append(_item("copies", ident, label, "you set this run aside (you will not merge it)", [wt], True,
                                   project.workspace, detail))
            elif is_merged:
                items.append(_item("copies", ident, label, f"its work is merged into {project.base_branch}", [wt], True,
                                   project.workspace, detail))
            elif replaced:
                items.append(_item("copies", ident, label, f"a later run of {batch} replaced it ({newest.get('run_id')})",
                                   [wt], True, project.workspace, detail))
            else:
                kept.append(f"{label} ({batch}): it holds work not merged into {project.base_branch} yet")
    return items


def _when(stamp) -> str:
    try:
        return time.strftime("%d %b %Y, %H:%M", time.localtime(float(stamp)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _draft_items(projects: dict) -> list:
    items = []
    for x in drafts.list_drafts():
        if jobs.running(draft_id=x["id"]):
            continue
        d = drafts.drafts_dir() / x["id"]
        try:
            meta = json.loads((d / "draft.json").read_text())
        except (OSError, ValueError):
            meta = {}
        asked = " ".join(str(meta.get("description") or "").split())
        detail = f"What you asked for: {asked[:140]}{'...' if len(asked) > 140 else ''}" if asked else ""
        name, status, mode = x.get("name") or "?", x.get("status"), x.get("mode")
        exists = name in projects
        when = _when(x.get("created"))
        label = f"{'New project' if mode == 'project' else 'New batch for' if mode == 'batch' else 'Draft for'} {name}" \
                + f" ({when or x['id']})"
        if status == "drafting":
            items.append(_item("drafts", f"draft:{x['id']}", label, "Claude did not finish it", [d], True, detail=detail))
        elif status == "wrong_project":
            items.append(_item("drafts", f"draft:{x['id']}", label, f"its description was not about {name}", [d], True,
                               detail=detail))
        elif x.get("saved"):
            why = f"already saved into {name}" if exists else f"saved into {name}, which no longer exists"
            items.append(_item("drafts", f"draft:{x['id']}", label, why, [d], not exists, detail=detail))
        elif mode != "project" and not exists:
            items.append(_item("drafts", f"draft:{x['id']}", label, f"{name} no longer exists", [d], True,
                               detail=detail))
    return items


def _demo_items(projects: dict, live_apps: set) -> list:
    items = []
    root = demos_root()
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if not d.is_dir() or (d.name, "demo") in live_apps:
            continue
        project = projects.get(d.name)
        gone = d.name not in projects
        items.append(_item("demos", f"demo:{d.name}", f"{d.name}: demo copy",
                           f"{d.name} no longer exists" if gone else "kept so the next demo starts quickly",
                           [d], gone, project.workspace if project else None))
    return items


def _file_items(projects: dict) -> list:
    work, items = _work(), []
    repos = _repos(projects)
    if (work / "old-dist").is_dir() and any((work / "old-dist").iterdir()):
        items.append(_item("files", "files:old-dist", "Old builds of the console's page (work/old-dist)",
                           "the console uses only its current build", [work / "old-dist"], True))
    if (work / "transfer").is_dir() and any((work / "transfer").iterdir()):
        items.append(_item("files", "files:transfer", "Files copied to and from Claude's workspace (work/transfer)",
                           "they were only needed while copying", [work / "transfer"], True))
    loose = sorted(p for p in work.iterdir() if p.is_file() and p.name.endswith(ARCHIVES)) if work.is_dir() else []
    if loose:
        items.append(_item("files", "files:archives", f"Archive files in work/ ({', '.join(p.name for p in loose[:4])}"
                           f"{' and more' if len(loose) > 4 else ''})", "they were only needed while copying", loose,
                           True))
    removed = work / "removed-tickets"
    if removed.is_dir() and any(removed.iterdir()) and str(removed.resolve()) not in repos:
        items.append(_item("files", "files:removed-tickets", "Tickets taken out of projects (work/removed-tickets)",
                           "they are not part of any project", [removed], True))
    return items


def plan() -> dict:
    """What Tidy up would move to the Trash, and what it keeps and why."""
    projects = _projects()
    live_apps = {(p.project, p.source) for p in previews.all_previews() if p.live}
    kept: list = []
    items = _copy_items(projects, live_apps, kept) + _draft_items(projects) + _demo_items(projects, live_apps) + \
        _file_items(projects)
    repos = _repos(projects)
    items = [i for i in items if not any(str(Path(p).resolve()) in repos for p in i["paths"])]
    for i in items:
        i["bytes"] = _size(i["paths"])
    return {
        "items": items,
        "groups": [{"id": g, "title": t, "text": s} for g, t, s in GROUPS if any(i["group"] == g for i in items)],
        "kept": kept,
        "trash": deleting._trash_name(),
        "expect": "a few seconds",
    }


def run(ids: list, job) -> dict:
    """Move the chosen items to the Trash. Each is checked again first: only what is still offered goes."""
    if not ids:
        raise BadRequest("Nothing was ticked, so nothing was moved.")
    offered = {i["id"]: i for i in plan()["items"]}
    moved, freed, skipped = [], 0, [i for i in ids if i not in offered]
    for ident in ids:
        it = offered.get(ident)
        if it is None:
            continue
        for path in it["paths"]:
            p = Path(path)
            if not p.exists():
                continue
            name = " ".join(it["label"].replace("/", " ").replace(": ", " - ").replace(":", ".").split())
            target = deleting._move_to_trash(p, f"{name} ({p.name}, tidied)")
            job.log(f"Moved {it['label']} to {deleting._where(target)}.")
        if it.get("repo") and proj.is_git_repo(Path(it["repo"])):
            subprocess.run(["git", "-C", it["repo"], "worktree", "prune"], capture_output=True)
        for path in it["paths"]:
            parent = Path(path).parent
            if parent.parent == _worktrees_root():
                try:
                    os.rmdir(parent)   # the project's folder of copies, once it is empty
                except OSError:
                    pass
        moved.append(it["label"])
        freed += it.get("bytes") or 0
    for ident in skipped:
        job.log(f"Left alone: {ident} (it is no longer offered, for example because it is in use now).")
    job.log(f"Done: {len(moved)} item{'s' if len(moved) != 1 else ''} moved, about {fx_size(freed)} freed."
            if moved else "Nothing was moved.")
    return {"moved": moved, "freed_bytes": freed, "where": deleting._trash_name(), "skipped": skipped}


def fx_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
