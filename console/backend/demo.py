"""One-click demo: the project's merged work, rebuilt, with fresh demo data, open full screen in Safari,
and the demo steps beside it in the console.

Start the demo does this:
  1. stops anything running from the unit (Run it, or an earlier demo);
  2. makes the demo copy, work/demos/<project>: a git worktree of the base branch, reset to exactly what is
     merged (files the app wrote, such as saved data or an old build, are removed; installed packages in
     node_modules are kept, so a second demo starts quickly);
  3. starts the unit from that copy the way Run it does (install if needed, build, start), on a web address
     no app has used before, so the browser has no saved data, offline cache or service worker for it: the
     app starts from its own demo data;
  4. when it answers, opens it in a new Safari window, full screen (previews.open_full_screen).
The demo steps come from the unit's demo-steps.yaml in the merged work (the same file the demo check walks
through), or else the README's "Demo in 2 minutes" section.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import yaml

from core import demo_check

from . import deleting
from . import factory as fx
from . import previews
from .factory import BadRequest, NotFound, proj


def _git(repo: Path, *args: str) -> tuple:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return p.returncode, (p.stdout if p.returncode == 0 else p.stderr).strip()


def _at_base(project: proj.Project, rel: str) -> str | None:
    """A file's text as merged into the base branch, or None."""
    code, out = _git(project.workspace, "show", f"{project.base_branch}:{rel}")
    return out if code == 0 else None


def _quote(text) -> str:
    return f"\u201c{text}\u201d"


def action_words(step: dict) -> str:
    """What to do in a step, in words (the step's say: is shown above it)."""
    if "open" in step:
        return f"Go to {step['open']}"
    if "click" in step:
        return f"Click {_quote(step['click'])}"
    if "fill" in step:
        return f"Type {_quote(step['fill'].get('text'))} into {_quote(step['fill'].get('label'))}"
    if "choose" in step:
        return f"Choose {_quote(step['choose'].get('option'))} in {_quote(step['choose'].get('label'))}"
    if "press" in step:
        return f"Press the {step['press']} key"
    return ""


def steps_view(project: proj.Project, unit: proj.Unit) -> dict:
    """The demo steps as merged: from demo-steps.yaml, or the README's "Demo in 2 minutes" section."""
    rel = unit.to_repo(demo_check.STEPS_FILE)
    text = _at_base(project, rel)
    if text is not None:
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(text)
        try:
            steps, problems = demo_check.load_steps(Path(f.name))
        finally:
            Path(f.name).unlink(missing_ok=True)
        out = []
        for n, s in enumerate(steps if isinstance(steps, list) else [], 1):
            if not isinstance(s, dict):
                continue
            expect = s.get("expect")
            out.append({"n": n, "say": str(s.get("say") or ""), "do": action_words(s),
                        "expect": [expect] if isinstance(expect, str) else [str(x) for x in expect or []]})
        return {"source": rel, "steps": out, "problems": problems, "readme": None}
    for readme in dict.fromkeys([unit.to_repo("README.md"), "README.md"]):
        body = _at_base(project, readme)
        section = _section(body or "", "demo in 2 minutes")
        if section:
            return {"source": readme, "steps": [], "problems": [], "readme": section}
    return {"source": None, "steps": [], "problems": [], "readme": None}


def _section(markdown: str, title: str) -> str | None:
    lines = markdown.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*)$", line)
        if m and title in m.group(2).lower():
            level, body = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                h = re.match(r"^(#+)\s", nxt)
                if h and len(h.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body).strip() or None
    return None


def _units(project: proj.Project) -> list:
    """Units the console can start, judged from the merged work, those with demo steps first."""
    out = []
    for unit in project.units.values():
        pl = previews.plan(unit, unit.repo_dir(project.workspace))
        has_steps = _at_base(project, unit.to_repo(demo_check.STEPS_FILE)) is not None
        out.append({"unit": unit, "plan": pl, "has_steps": has_steps})
    out.sort(key=lambda x: (not x["plan"]["can_run"], not x["has_steps"]))
    return out


def _live_demo(name: str):
    return next((p for p in previews.all_previews() if p.project == name and p.source == "demo" and p.live), None)


def info(name: str, unit_name: str | None = None) -> dict:
    """What a demo of the project would run, its steps, and the demo running now (if any)."""
    project = fx.load(name)
    out = {"project": name, "base_branch": project.base_branch, "demo_ready": project.demo_ready,
           "browser": previews.settings()["browser"] or "your browser", "can_demo": False, "why_not": "",
           "units": [], "unit": None, "steps": None, "preview": None, "expect": ""}
    if not proj.is_git_repo(project.workspace):
        out["why_not"] = ("The project's repository does not exist yet, so there is nothing to demo. Create it on the "
                          "project page, then build and merge a batch.")
        return out
    if not _git(project.workspace, "rev-parse", "--verify", f"{project.base_branch}^{{commit}}")[0] == 0:
        out["why_not"] = f"The repository has no {project.base_branch} branch yet, so there is nothing to demo."
        return out
    units = _units(project)
    out["units"] = [{"unit": u["unit"].name, "label": u["unit"].label, "can_run": u["plan"]["can_run"],
                     "why_not": u["plan"]["why_not"], "has_steps": u["has_steps"]} for u in units]
    chosen = next((u for u in units if u["unit"].name == unit_name), None) if unit_name else None
    chosen = chosen or (units[0] if units else None)
    if chosen is None:
        out["why_not"] = "The project has no units, so there is nothing to demo."
        return out
    unit = chosen["unit"]
    out["unit"] = unit.name
    if not chosen["plan"]["can_run"]:
        out["why_not"] = chosen["plan"]["why_not"]
        if chosen["plan"].get("reason") == "no_code":
            out["why_not"] = (f"Nothing of {unit.label} is merged into {project.base_branch} yet. Build a batch and merge "
                              "it, then demo it here. (To try a run before you merge it, use Run it on the batch page.)")
        return out
    out["can_demo"] = True
    out["steps"] = steps_view(project, unit)
    copy = previews.demo_copy(name)
    fresh_install = not (unit.repo_dir(copy) / "node_modules").is_dir() and \
        (unit.repo_dir(project.workspace) / "package.json").is_file()
    out["expect"] = ("usually 1 to 3 minutes the first time: it installs the app's packages, then builds it"
                     if fresh_install else "usually under a minute: it builds the app, then starts it")
    live = _live_demo(name)
    out["preview"] = live.view() if live else None
    last = next((p for p in previews.all_previews() if p.project == name and p.source == "demo"), None)
    if not live and last and last.status == "failed":
        out["preview"] = last.view()
    return out


def fresh_copy(project: proj.Project) -> Path:
    """work/demos/<project>: exactly the merged work, with installed packages kept."""
    copy = previews.demo_copy(project.name)
    ws = project.workspace
    code, commit = _git(ws, "rev-parse", "--verify", f"{project.base_branch}^{{commit}}")
    if code != 0:
        raise BadRequest(f"The repository has no {project.base_branch} branch yet, so there is nothing to demo.")
    if copy.is_dir() and (copy / ".git").is_file() and _git(copy, "rev-parse", "--git-dir")[0] == 0:
        for args in (("checkout", "-q", "--detach", "-f", commit), ("reset", "-q", "--hard", commit),
                     ("clean", "-q", "-fdx", "-e", "node_modules")):
            code, out = _git(copy, *args)
            if code != 0:
                raise BadRequest(f"Could not reset the demo copy ({copy}) to {project.base_branch}: {out}. Move it "
                                 "to the Trash with Tidy up (or by hand), then start the demo again.")
        return copy
    if copy.exists():
        deleting._move_to_trash(copy, f"{project.name} demo copy (could not be reused)")
    _git(ws, "worktree", "prune")
    copy.parent.mkdir(parents=True, exist_ok=True)
    code, out = _git(ws, "worktree", "add", "-q", "--detach", str(copy), commit)
    if code != 0:
        raise BadRequest(f"Could not make the demo copy of {project.base_branch} at {copy}: {out}")
    return copy


def start(name: str, unit_name: str | None = None) -> previews.Preview:
    """Start the demo: fresh copy, build, fresh web address, full screen in Safari."""
    data = info(name, unit_name)
    if not data["can_demo"]:
        raise BadRequest(data["why_not"])
    project = fx.load(name)
    unit = project.units[data["unit"]]
    previews.stop_for(name, "a demo is starting", unit_name=unit.name)
    fresh_copy(project)
    return previews.start(name, unit.name, "demo")


def open_again(name: str) -> dict:
    """Open the running demo in Safari again, full screen."""
    live = _live_demo(name)
    if live is None or live.status != "running":
        raise NotFound("No demo of this project is running. Press Start the demo.")
    note = previews.open_full_screen(live.url) if previews.OPEN_BROWSER else ""
    live.note = note
    return {"url": live.url, "note": note}
