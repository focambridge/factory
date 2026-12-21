"""Deleting a project, at any stage: with or without a repository, mid-build, paused, with drafts
waiting, or with settings so broken that the project no longer loads.

What goes: the project's folder in projects/ (tickets, settings, run records, evidence, report
cards, module files), its drafts in work/drafts, and the factory's working copies of its code
(work/worktrees/<project>). Anything running for the project is stopped first.

The code repository stays unless the person asks for it to go as well, and then only when it is
safe: a git repository of its own, not the home folder or the factory, and not shared with
another project.

Folders that hold work (the project's folder and the code repository) go to the macOS Trash, so a
mistake can be undone from Finder until the Trash is emptied. Where there is no Trash (or it
cannot be written to) they go to work/deleted in the factory folder instead. Drafts and working
copies are scratch and are removed outright.
"""
from __future__ import annotations

import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from . import drafts
from . import factory as fx
from . import jobs
from . import previews
from .factory import BadRequest, FACTORY_ROOT, NotFound, proj


def _folder(name: str) -> Path:
    """The project's folder, even if its project.yaml is missing or broken."""
    if not fx.PROJECT_NAME.match(name or ""):
        raise NotFound(f"no project {name!r}")
    d = fx.projects_dir() / name
    if not d.is_dir():
        raise NotFound(f"no project {name!r}")
    return d


def _settings(d: Path) -> dict:
    try:
        data = yaml.safe_load((d / "project.yaml").read_text())
    except Exception:  # noqa: BLE001 - a broken project can still be deleted
        return {}
    return data if isinstance(data, dict) else {}


def _workspace(d: Path) -> Path | None:
    """The project's code repository, read straight from project.yaml so a broken project works too."""
    ws = _settings(d).get("workspace")
    if not ws or not isinstance(ws, str):
        return None
    return proj.resolve(d, ws).resolve()


def _git(ws: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(ws), *args], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def _code_check(name: str, ws: Path | None) -> tuple:
    """(may it be deleted, why not)."""
    if ws is None:
        return False, "the project's settings do not say where its code is"
    if not ws.exists():
        return False, "it does not exist (the repository was never created, or has been moved)"
    home, root = Path.home().resolve(), FACTORY_ROOT.resolve()
    if ws == root or ws in root.parents:
        return False, "it is the factory folder, or contains it"
    if ws == Path(ws.anchor) or ws == home or ws in home.parents:
        return False, "it is your home folder, or contains it"
    projects = fx.projects_dir().resolve()
    if ws == projects or projects in ws.parents or ws in projects.parents:
        return False, "it is inside the factory's projects folder"
    for other in (fx.projects_dir().iterdir() if fx.projects_dir().is_dir() else []):
        if other.name == name or not other.is_dir():
            continue
        theirs = _workspace(other)
        if theirs and (theirs == ws or ws in theirs.parents or theirs in ws.parents):
            return False, f"another project, {other.name}, keeps its code there too"
    if not (ws / ".git").is_dir():
        return False, "it is not a git repository of its own, so the factory will not delete it"
    return True, ""


def _trash_folders() -> list:
    """Where deleted folders go, in order of preference."""
    out = []
    mac = Path.home() / ".Trash"
    if sys.platform == "darwin" and mac.is_dir():
        out.append(mac)
    out.append(FACTORY_ROOT / "work" / "deleted")
    return out


def _trash_name() -> str:
    return "the Trash" if sys.platform == "darwin" and (Path.home() / ".Trash").is_dir() else \
        str(FACTORY_ROOT / "work" / "deleted")


def _where(moved: Path) -> str:
    """Where a moved folder ended up, in words."""
    return "the Trash" if moved.parent == Path.home() / ".Trash" else str(moved.parent)


def _move_to_trash(path: Path, label: str) -> Path:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H.%M.%S")
    last = None
    for base in _trash_folders():
        try:
            base.mkdir(parents=True, exist_ok=True)
            target = base / f"{label} (deleted {stamp})"
            shutil.move(str(path), str(target))
            return target
        except OSError as exc:
            last = exc
    raise BadRequest(f"could not move {path} out of the way: {last}")


def _worktrees_dir(name: str, d: Path) -> list:
    root = proj.resolve(FACTORY_ROOT, fx.config()["paths"].get("worktrees", "work/worktrees"))
    names = {name, str(_settings(d).get("name") or name)}
    return [root / n for n in sorted(names) if (root / n).is_dir()]


def _project_drafts(name: str) -> list:
    return [x for x in drafts.list_drafts() if x.get("name") == name]


# --------------------------------------------------------------------------- API

def delete_info(name: str) -> dict:
    """What deleting the project would do, for the console's confirmation."""
    d = _folder(name)
    ws = _workspace(d)
    ok, why = _code_check(name, ws)
    code = {"path": str(ws) if ws else None, "exists": bool(ws and ws.exists()), "deletable": ok, "why_not": why}
    if ok:
        code["commits"] = int(_git(ws, "rev-list", "--count", "--all") or 0)
        prefix = str(fx.config()["runner"].get("branch_prefix", "factory")) + "/"
        base = str(_settings(d).get("base_branch") or "main")
        unmerged = _git(ws, "branch", "--no-merged", base, "--format=%(refname:short)").splitlines()
        code["unmerged_branches"] = [b for b in unmerged if b.startswith(prefix)]
        code["uncommitted_changes"] = bool(_git(ws, "status", "--porcelain"))
    running = jobs.running(project=name)
    return {
        "name": name,
        "records": str(d),
        "code": code,
        "running": [j.title for j in running],
        "drafts": len(_project_drafts(name)),
        "worktrees": [str(w) for w in _worktrees_dir(name, d)],
        "trash": _trash_name(),
        "expect": "a few seconds" + (", after stopping what is running" if running else ""),
    }


def delete_project(name: str, confirm: str, delete_code: bool = False) -> dict:
    """Delete the project (see the module docstring). Nothing is deleted if a check fails."""
    d = _folder(name)
    if (confirm or "").strip() != name:
        raise BadRequest(f"Type the project's name, {name}, to confirm. Nothing was deleted.")
    ws = _workspace(d)
    if delete_code:
        ok, why = _code_check(name, ws)
        if not ok:
            raise BadRequest(f"The code repository cannot be deleted: {why}. Nothing was deleted; untick "
                             "'Also delete the code repository' to delete the rest.")

    reason = f"the project {name} is being deleted"
    to_stop = jobs.running(project=name) + [j for x in _project_drafts(name) for j in jobs.running(draft_id=x["id"])]
    left = jobs.stop_and_wait(list({j.id: j for j in to_stop}.values()), reason)
    if left:
        raise BadRequest(f"{left[0].title} did not stop. Nothing was deleted; try again in a moment.")
    done = []
    if to_stop:
        done.append("Stopped what was running: " + ", ".join(sorted({j.title for j in to_stop})) + ".")
    apps = previews.stop_for(name, reason)
    previews.retire_ports(name)
    if apps:
        done.append("Stopped the app" + ("s" if len(apps) > 1 else "") + " running from it: " + ", ".join(apps) + ".")

    for wt in _worktrees_dir(name, d):
        if ws and (ws / ".git").is_dir() and not delete_code:
            for sub in wt.iterdir():
                _git(ws, "worktree", "remove", "--force", str(sub))
            _git(ws, "worktree", "prune")
        shutil.rmtree(wt, ignore_errors=True)
        done.append(f"Removed the factory's working copies of its code ({wt}).")

    found = _project_drafts(name)
    for x in found:
        shutil.rmtree(drafts.drafts_dir() / x["id"], ignore_errors=True)
    if found:
        done.append(f"Removed {len(found)} draft{'s' if len(found) != 1 else ''}.")

    moved = _move_to_trash(d, f"{name} (factory project)")
    done.append(f"Moved its tickets, settings, runs and evidence to {_where(moved)}: {moved.name}.")
    if delete_code:
        moved_code = _move_to_trash(ws, f"{name} (code)")
        done.append(f"Moved its code repository to {_where(moved_code)}: {moved_code.name}.")
    elif ws and ws.exists():
        done.append(f"Kept its code repository at {ws}.")
    return {"deleted": name, "done": done, "navigate": "/"}
