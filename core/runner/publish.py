"""What a completed run adds to the project's repository.

When every ticket in a batch has passed, the runner adds one more commit to the
run's branch, so it reaches the base branch with the tickets when the person
merges:

  report-cards/<run-id>.pdf   the run's report card (config repository.report_card)
  <publish.to>/               the unit's built output, if its unit.yaml has `publish:`
                              (for example a web app's dist/ copied to docs/)
  README.md                   a highlighted block at the top linking the report card
                              and the built output, replaced on every completed run

Paused and failed runs add nothing: their branch must end at the last ticket's
commit so they can be resumed. Nothing here stops a run: a problem is printed
and recorded as a warning, and the tickets' work stays as it is.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

START = "<!-- factory:report-card -->"
END = "<!-- /factory:report-card -->"
BLOCK = re.compile(re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.S)
DEFAULTS = {"report_card": True, "report_folder": "report-cards", "readme": True}


@dataclass
class RepoSettings:
    report_card: bool = True          # commit the report card PDF
    report_folder: str = "report-cards"
    readme: bool = True               # keep the highlighted block at the top of README.md


def settings_from(config: dict) -> RepoSettings:
    r = {**DEFAULTS, **(config.get("repository") or {})}
    folder = str(r["report_folder"]).strip().strip("/") or DEFAULTS["report_folder"]
    return RepoSettings(report_card=bool(r["report_card"]), report_folder=folder, readme=bool(r["readme"]))


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _completed_on(state: dict) -> str:
    try:
        when = dt.datetime.fromisoformat(state.get("finished") or "")
    except ValueError:
        when = dt.datetime.now(dt.timezone.utc)
    return f"{when.day} {when:%b %Y}"


def readme_block(state: dict, unit_label: str, card: str | None, sites: list, earlier: bool) -> str:
    """The highlighted block: the report card first, then where the built output is."""
    batch = Path(state.get("batch") or "batch").name
    lines = [START, "> [!NOTE]"]
    if card:
        lines.append(f"> **Report card: [{card}]({card})**  ")
        lines.append(f"> What was built, how to use it, every ticket with its checks, and how the code works. "
                     f"From factory run {state['run_id']} ({unit_label}, {batch}), completed {_completed_on(state)}.")
        if earlier:
            folder = card.rsplit("/", 1)[0]
            lines.append(f"> Earlier report cards are in [{folder}/]({folder}/).")
    for label, to in sites:
        if len(lines) > 2:
            lines.append(">")
        if label == "site":
            lines.append(f"> **Built site: [{to}/]({to}/)**, ready to host as it is "
                         f"(open [{to}/index.html]({to}/index.html)).")
        else:
            lines.append(f"> **Built output: [{to}/]({to}/)**")
    lines.append(END)
    return "\n".join(lines) + "\n"


def place_block(text: str, block: str) -> str:
    """Replace the block if README.md has one; otherwise put it under the first heading (or at the top)."""
    if BLOCK.search(text):
        return BLOCK.sub(lambda _m: block, text, count=1)
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("# "):
            head = "".join(lines[: i + 1])
            rest = "".join(lines[i + 1:]).lstrip("\n")
            return f"{head}\n{block}\n{rest}" if rest else f"{head}\n{block}"
    return f"{block}\n{text}" if text.strip() else block


def _new_readme(project) -> str:
    """A README for a repository that has none: the project's name and description."""
    description = ""
    try:
        import yaml
        description = str((yaml.safe_load(Path(project.source).read_text()) or {}).get("description") or "")
    except Exception:  # noqa: BLE001  (a README without a description is still a README)
        pass
    return f"# {project.name}\n\n{description}\n" if description else f"# {project.name}\n"


def publish(state: dict, project, unit, rs: RepoSettings, report_pdf: Path | None,
            build=None, commit_identity: tuple = ("Factory", "factory@localhost")) -> dict | None:
    """Add the report card, the unit's built output and the README block to the run's worktree, and
    commit them. `build(command, cwd)` runs the unit's build first and returns True when it passed.
    Returns {"commit", "files", "warnings"}, or None when there is nothing to add."""
    worktree = Path(state["worktree"])
    warnings: list = []
    added: list = []

    card = None
    if rs.report_card and report_pdf and report_pdf.is_file():
        card = f"{rs.report_folder}/{report_pdf.name}"
        dest = worktree / card
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(report_pdf, dest)
        added.append(card)
    elif rs.report_card:
        warnings.append("no report card was made for this run, so none was added to the repository")

    sites = []
    pub = unit.publish
    if pub:
        unit_dir = unit.repo_dir(worktree)
        command = pub.get("command") or (unit.defaults.get("commands") or {}).get("build")
        built = True
        if command and build is not None:
            built = build(command, unit_dir)
            if not built:
                warnings.append(f"{unit.label}: the build ({command}) failed, so {pub['to']}/ was not updated")
        source = unit_dir / pub["output"]
        if built and source.is_dir() and any(source.iterdir()):
            target = worktree / pub["to"]
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
            label = "site" if (target / "index.html").is_file() else "output"
            sites.append((label, pub["to"]))
            added.append(pub["to"] + "/")
        elif built:
            warnings.append(f"{unit.label}: {unit.path + '/' if unit.path else ''}{pub['output']}/ is missing or "
                            f"empty after the build, so {pub['to']}/ was not updated")

    if rs.readme and (card or sites):
        # Other units' published copies stay listed too.
        for other in project.units.values():
            if other is unit or not other.publish or not (worktree / other.publish["to"]).is_dir():
                continue
            other_to = other.publish["to"]
            sites.append(("site" if (worktree / other_to / "index.html").is_file() else "output", other_to))
        earlier = bool(card) and any(p.name != report_pdf.name for p in (worktree / rs.report_folder).glob("*.pdf"))
        readme = worktree / "README.md"
        text = readme.read_text() if readme.is_file() else _new_readme(project)
        new = place_block(text, readme_block(state, unit.label, card, sites, earlier))
        if new != (readme.read_text() if readme.is_file() else None):
            readme.write_text(new)
            added.append("README.md")

    if not added:
        return {"commit": None, "files": [], "warnings": warnings} if warnings else None

    paths = [a.rstrip("/") for a in added]
    add = _git(worktree, "add", "-A", "--", *paths)
    if add.returncode != 0:
        warnings.append(f"could not stage {', '.join(paths)}: {add.stderr.strip()}")
        return {"commit": None, "files": [], "warnings": warnings}
    staged = _git(worktree, "diff", "--cached", "--name-only").stdout.split()
    if not staged:
        return {"commit": None, "files": added, "warnings": warnings + ["nothing changed in the repository"]}
    for p in paths:
        if p not in ("README.md",) and not any(s == p or s.startswith(p + "/") for s in staged):
            ignored = _git(worktree, "check-ignore", "-q", p).returncode == 0
            if ignored:
                warnings.append(f"{p} is ignored by .gitignore, so it was not committed")
    name, email = commit_identity
    what = " and ".join(x for x in ("report card" if card else "", "built output" if sites else "") if x) or "README"
    message = (f"Factory: {what} for run {state['run_id']}\n\n"
               f"Added when the run completed: {', '.join(added)}.\n\n"
               f"Factory-Run: {state['run_id']}\nFactory-Unit: {unit.label}\n")
    done = _git(worktree, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", message)
    if done.returncode != 0:
        warnings.append(f"could not commit {', '.join(added)}: {done.stderr.strip() or done.stdout.strip()}")
        return {"commit": None, "files": [], "warnings": warnings}
    commit = _git(worktree, "rev-parse", "HEAD").stdout.strip()
    return {"commit": commit, "files": added, "warnings": warnings}
