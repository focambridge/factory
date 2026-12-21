#!/usr/bin/env python3
"""Batch runner: validate a unit's ticket batch, then build its tickets in order.

Usage:
    python core/runner/run_batch.py projects/<project>/<services|integrations>/<unit>/tickets/<batch>
        [--builder claude|fixture|noop] [--auth subscription|api_key] [--small-tickets XS|XS,S|none]
        [--max-attempts N]
    python core/runner/run_batch.py <batch> --resume RUN_ID [--approve TICKET-ID ...]

A project is one git repository (project.yaml names it) made of units:
services and integrations. Each unit has its own folder in the repository and
its own ticket batches. Ticket paths are relative to the unit folder.

Workflow for one batch:
  1. Run the Definition-of-Ready gate (including the project checks). If the
     batch is not READY, nothing is processed.
  2. Create a git worktree on a new branch, <prefix>/<unit>/<batch>/<timestamp>,
     from the project's base branch. Each ticket builds on the commit the
     previous ticket left.
  3. For each ticket, in sequence order, up to runner.max_attempts times:
     reset the worktree to the last good commit, run the builder, check the
     changed files stay inside the unit folder and its affected_paths (and out
     of protected_paths), run technical.commands from the unit folder, and
     check each acceptance criterion through its verification reference.
  4. A passing ticket is committed (only the builder's changes), with
     Factory-Ticket / Factory-Unit / Factory-Run trailers. Its artifact is
     written to <project>/artifacts/<ticket-id>/. A ticket that fails every
     attempt stops the batch.
  5. A ticket with risk.human_approval_required pauses the batch after its
     commit. Review it, then resume with --approve.

Whenever a run stops (completed, paused for approval, or failed) it makes a PDF
report card, projects/<project>/reports/<run-id>.pdf (config reports; see
core/report/report_card.py). --no-report skips it.

When a run completes, one more commit on its branch adds the run's results to
the project's repository (config repository; see core/runner/publish.py): the
report card as report-cards/<run-id>.pdf, the unit's built output if its
unit.yaml has `publish:` (for example dist/ copied to docs/), and a highlighted
block at the top of README.md linking them. They reach the base branch with the
tickets when you merge. Paused and failed runs add nothing.

Optional modules the project uses (project.yaml `modules:`) can add to this:
files committed when the run starts, phases within an attempt (for example
tests first, then code), extra checks after the commands, and spend limits.
See core/modules.py.

The factory never merges. A ticket counts as done for other batches once you
merge its commit into the base branch.

A new run does not start while work built earlier in the project is not merged
(a finished run, one paused for review, or the built part of a failed one): the
new batch would be built without it, and the two branches clash when the second
is merged. Merge that work first, set its run aside in the console, or pass
--build-anyway (the run records what it was built without).

Exit codes: 0 completed, 1 rejected by the gate or a ticket failed,
2 paused for approval, 3 error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

FACTORY_ROOT = Path(__file__).resolve().parents[2]
if str(FACTORY_ROOT) not in sys.path:
    sys.path.insert(0, str(FACTORY_ROOT))

from core import demo_check  # noqa: E402
from core import modules  # noqa: E402
from core import project as proj  # noqa: E402
from core import unmerged  # noqa: E402
from core.report import report_card  # noqa: E402
from core.runner import publish as repo_publish  # noqa: E402
from core.runner.builders import BUILDERS, BuildContext, BuilderError, make_builder  # noqa: E402
from core.ticket_check import dor_check  # noqa: E402

PASSING_CRITERIA = {"pass", "indirect", "manual"}
LOG_TAIL_LINES = 40
SEGMENTS = re.compile(r"&&|\|\||[;|\n]")


class RunnerError(Exception):
    pass


# ------------------------------------------------------------------ helpers

def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def as_text(value) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def tail(text: str, lines: int = LOG_TAIL_LINES) -> str:
    return "\n".join(text.rstrip().splitlines()[-lines:])


def shown(path) -> str:
    """A path to print in a command: relative to the current directory when inside it."""
    p = Path(path)
    try:
        # abspath, not resolve: a venv's python is a symlink and must stay the venv's.
        rel = Path(os.path.abspath(p)).relative_to(os.path.abspath(os.getcwd()))
        return shlex.quote(str(rel) if str(rel) != "." else ".")
    except ValueError:
        return shlex.quote(str(p))


def git(repo: Path, *args: str, strip: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RunnerError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip() if strip else proc.stdout


# ----------------------------------------------------------------- settings

@dataclass
class Settings:
    worktrees: Path
    builder: str
    max_attempts: int
    command_timeout: int
    branch_prefix: str
    commit_name: str
    commit_email: str
    test_reference_command: str
    forbidden_commands: list
    allowed_commands: list
    strip_env_prefixes: list
    set_env: dict
    reports: object = None      # core.report.report_card.ReportSettings
    repository: object = None   # core.runner.publish.RepoSettings
    # A ticket may update tests that earlier tickets of the run wrote, where its required behaviour contradicts
    # them; those tickets' acceptance checks then run again (runner.update_earlier_tests).
    update_earlier_tests: bool = True
    demo_check: object = None   # core.demo_check.CheckSettings


def load_settings(config: dict, root: Path) -> Settings:
    try:
        runner = config["runner"]
        return Settings(
            worktrees=proj.resolve(root, config["paths"]["worktrees"]),
            builder=str(runner["builder"]),
            max_attempts=int(runner["max_attempts"]),
            command_timeout=int(runner["command_timeout_seconds"]),
            branch_prefix=str(runner["branch_prefix"]),
            commit_name=str(runner["commit_name"]),
            commit_email=str(runner["commit_email"]),
            test_reference_command=str(runner["test_reference_command"]),
            forbidden_commands=[re.compile(p) for p in runner.get("forbidden_commands") or []],
            allowed_commands=[re.compile(p) for p in runner.get("allowed_commands") or []],
            strip_env_prefixes=[str(p) for p in runner.get("strip_env_prefixes") or []],
            set_env={str(k): str(v) for k, v in (runner.get("set_env") or {}).items()},
            reports=report_card.settings_from(config),
            repository=repo_publish.settings_from(config),
            update_earlier_tests=bool(runner.get("update_earlier_tests", True)),
            demo_check=demo_check.settings_from(config),
        )
    except (KeyError, TypeError, ValueError, re.error) as exc:
        raise RunnerError(f"config: runner settings missing or malformed: {exc}") from exc


# ------------------------------------------------------------ verification

def command_env(settings: Settings) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not any(k.startswith(p) for p in settings.strip_env_prefixes)}
    env.update(settings.set_env)
    # Commands use the same Python environment as the runner.
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return env


def policy_block(command: str, settings: Settings) -> str | None:
    """The forbidden pattern a command breaks, checking each chained segment on its own."""
    for segment in SEGMENTS.split(command):
        segment = segment.strip()
        if not segment:
            continue
        for pattern in settings.forbidden_commands:
            if pattern.search(segment) and not any(a.search(segment) for a in settings.allowed_commands):
                return pattern.pattern
    return None


def run_command(name: str, command: str, cwd: Path, log: Path, log_root: Path,
                settings: Settings, cache: dict) -> dict:
    """Run one shell command. An identical command runs once per attempt."""
    if command in cache:
        return {**cache[command], "name": name}
    result = {"name": name, "command": command}
    blocked = policy_block(command, settings)
    if blocked:
        result.update(status="forbidden", exit_code=None, seconds=0, log=None,
                      detail=f"matches runner.forbidden_commands: {blocked}")
        cache[command] = result
        return result
    cwd.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    try:
        proc = subprocess.run(command, shell=True, cwd=cwd, env=command_env(settings),
                              capture_output=True, text=True, timeout=settings.command_timeout)
        code, out, err = proc.returncode, proc.stdout, proc.stderr
        status = "pass" if code == 0 else "fail"
    except subprocess.TimeoutExpired as exc:
        code, out, err, status = None, as_text(exc.stdout), as_text(exc.stderr), "timeout"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"$ {command}\n(cwd {cwd})\n\n--- stdout\n{out}\n--- stderr\n{err}\n--- exit {code}\n")
    result.update(status=status, exit_code=code, seconds=round(time.monotonic() - start, 2),
                  log=str(log.relative_to(log_root)))
    cache[command] = result
    return result


TEST_FILE = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)test_[^/]+\.py$|_test\.py$")


def earlier_tests(state: dict, entry: dict, worktree: Path, unit: proj.Unit) -> dict:
    """Test files in the unit that earlier tickets of this run added or changed: repository path -> their ids."""
    out: dict = {}
    for e in state["tickets"]:
        if e is entry or e["id"] == entry["id"]:
            break
        if not e.get("commit"):
            continue
        for p in git(worktree, "show", "--name-only", "--format=", e["commit"]).splitlines():
            if p and TEST_FILE.search(p) and unit.from_repo(p) is not None:
                out.setdefault(p, []).append(e["id"])
    return out


def earlier_tests_prompt(earlier: dict) -> list:
    lines = ["## Tests from earlier tickets in this run",
             "Earlier tickets of this run wrote these test files. If what this ticket must do contradicts one of "
             "them (for example it changes a state an old test pinned down), you may update that test, even though "
             "it is not in affected_paths: change only the expectation this ticket changes, keep the test names, "
             "and keep checking the earlier behaviour that still holds. The factory then runs those tickets' "
             "acceptance checks again. Do not change these files for any other reason."]
    lines += [f"- `{p}` (from {', '.join(ids)})" for p, ids in sorted(earlier.items())]
    return lines


def check_scope(ticket: dict, unit: proj.Unit, worktree: Path, earlier: dict | None = None,
                also: tuple = ()) -> dict:
    """Stage the builder's changes and check they stay inside the unit and its scope. `earlier`: test files
    earlier tickets of the run wrote, which the ticket may update too (reported as earlier_tests)."""
    git(worktree, "add", "-A")
    out = git(worktree, "diff", "--cached", "--name-only", "--no-renames", "-z", strip=False)
    changed = sorted(p for p in out.split("\0") if p)
    scope = ticket.get("scope") or {}
    affected = [str(p) for p in scope.get("affected_paths") or []]
    protected = [str(p) for p in scope.get("protected_paths") or []]
    problems = [] if changed else ["the builder changed no files"]
    updated = []
    for p in changed:
        rel = unit.from_repo(p)
        if rel is None:
            problems.append(f"{p} is outside the unit folder {unit.path}/")
        elif any(proj.path_matches(rel, x) for x in protected):
            problems.append(f"{p} is a protected path")
        elif not any(proj.path_matches(rel, a) for a in affected):
            if p in (earlier or {}):
                updated.append(p)
            elif rel in also:
                pass   # e.g. demo-steps.yaml in a DEMO READY project: any ticket keeps it true
            else:
                problems.append(f"{p} is outside affected_paths")
    result = {"status": "fail" if problems else "pass", "changed": changed, "problems": problems}
    if updated:
        result["earlier_tests"] = updated
    return result


def staged_changes(worktree: Path, since_tree: str) -> list:
    """Repository paths whose staged content differs from a tree (call check_scope first)."""
    out = git(worktree, "diff", "--cached", "--name-only", "--no-renames", "-z", since_tree, strip=False)
    return sorted(p for p in out.split("\0") if p)


def check_phase(phase: modules.Phase, unit: proj.Unit, changed_now: list, earlier: set) -> list:
    """Problems with what one phase changed: its own path limits, and frozen earlier files."""
    problems = [] if changed_now else [f"phase {phase.name}: the builder changed no files"]
    for p in changed_now:
        rel = unit.from_repo(p)
        if rel is None:
            continue  # check_scope reports it
        if phase.only_paths is not None and not any(proj.path_matches(rel, a) for a in phase.only_paths):
            problems.append(f"phase {phase.name}: {p} is not allowed in this phase "
                            f"(only {', '.join(phase.only_paths)})")
        if phase.frozen and p in earlier:
            problems.append(f"phase {phase.name}: {p} was written in an earlier phase and is frozen")
    return problems


def restore_index(worktree: Path, tree: str, parent: str) -> None:
    """Make the index and tracked files exactly `tree` again, after module checks that
    swap files around. Files the builder deleted are deleted again."""
    git(worktree, "read-tree", tree)
    git(worktree, "checkout-index", "-f", "-a")
    deleted = git(worktree, "diff", "--name-only", "--no-renames", "--diff-filter=D", "-z", parent, tree,
                  strip=False)
    for rel in (p for p in deleted.split("\0") if p):
        target = worktree / rel
        if target.is_file() or target.is_symlink():
            target.unlink()


def criterion_command(criterion: dict, settings: Settings) -> str | None:
    verification = criterion.get("verification") or {}
    method = verification.get("method")
    ref = str(verification.get("reference") or "").strip()
    if not ref:
        return None
    if method == "static_check" or re.search(r"\s", ref):
        return ref  # already a command
    return settings.test_reference_command.format(python=shlex.quote(sys.executable), ref=shlex.quote(ref))


def check_criteria(ticket: dict, cwd: Path, settings: Settings, log_dir: Path,
                   log_root: Path, cache: dict, commands: list) -> list:
    test_passed = any(c["name"] == "test" and c["status"] == "pass" for c in commands)
    results = []
    for c in ticket.get("acceptance_criteria") or []:
        cid = str(c.get("id", "?"))
        method = (c.get("verification") or {}).get("method")
        entry = {"id": cid, "method": method, "then": " ".join(str(c.get("then", "")).split())}
        if method == "manual":
            entry.update(status="manual", detail="checked by a human at approval")
        else:
            command = criterion_command(c, settings)
            if command is None:
                entry.update(status="indirect" if test_passed else "fail",
                             detail="no reference: relies on the 'test' command")
            else:
                r = run_command(cid, command, cwd, log_dir / f"{cid}.log", log_root, settings, cache)
                entry.update(status="pass" if r["status"] == "pass" else "fail", command=command,
                             exit_code=r.get("exit_code"), log=r.get("log"))
                if r["status"] in ("forbidden", "timeout"):
                    entry["detail"] = r.get("detail") or r["status"]
        results.append(entry)
    return results


def failure_feedback(problems: list, items: list, log_root: Path) -> list:
    """Plain-language reasons the attempt failed, for the builder's next attempt.

    problems: sentences (build failure, scope); items: commands, criteria and
    module checks, of which the failing ones are explained with a log tail.
    """
    notes = list(problems)
    seen = set()
    for item in items:
        if item["status"] in PASSING_CRITERIA or item["status"] in modules.PASSING:
            continue
        name = f"{item['kind']} {item['id']}" if item.get("kind") else (item.get("name") or item.get("id"))
        label = f"{name}: {item['status']}"
        if item.get("command"):
            label += f" ({item['command']})"
        if item.get("detail"):
            label += f": {item['detail']}"
        log = item.get("log")
        if log and log not in seen and (log_root / log).is_file():
            seen.add(log)
            label += "\n" + tail((log_root / log).read_text())
        notes.append(label)
    return notes


# ------------------------------------------------------------- one ticket

def reset_worktree(worktree: Path) -> None:
    git(worktree, "reset", "-q", "--hard", "HEAD")
    git(worktree, "clean", "-f", "-d", "-q")


def fresh_artifact_dir(artifacts: Path, ticket_id: str) -> Path:
    """artifacts/<ticket-id>/, created if needed. An earlier one moves to artifacts/.history/."""
    target = artifacts / ticket_id
    if target.exists():
        try:
            old_run = json.loads((target / "report.json").read_text()).get("run_id") or "unknown"
        except (OSError, ValueError):
            old_run = "unknown"
        dest = artifacts / ".history" / ticket_id / old_run
        n = 2
        while dest.exists():
            dest = dest.with_name(f"{old_run}-{n}")
            n += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(dest))
    target.mkdir(parents=True)
    return target


def commit_ticket(worktree: Path, ticket: dict, unit: proj.Unit, run_id: str, settings: Settings) -> str:
    """Commit the index: exactly the builder's changes that check_scope staged.

    Files that commands created or changed afterwards (caches, build output,
    formatter rewrites) are not committed; the next reset discards them.
    """
    description = " ".join(str(ticket.get("description", "")).split())
    message = (f"{ticket['id']}: {ticket['title']}\n\n{description}\n\n"
               f"Factory-Ticket: {ticket['id']}\nFactory-Unit: {unit.label}\nFactory-Run: {run_id}\n")
    git(worktree, "-c", f"user.name={settings.commit_name}", "-c", f"user.email={settings.commit_email}",
        "commit", "-q", "-m", message)
    return git(worktree, "rev-parse", "HEAD")


def run_context(state: dict, batch_dir: Path, project: proj.Project, unit: proj.Unit,
                settings: Settings) -> modules.RunContext:
    worktree = Path(state["worktree"])

    def commit(message: str) -> str:
        git(worktree, "-c", f"user.name={settings.commit_name}", "-c", f"user.email={settings.commit_email}",
            "commit", "-q", "-m", message)
        return git(worktree, "rev-parse", "HEAD")

    return modules.RunContext(project=project, unit=unit, batch_dir=batch_dir, worktree=worktree, state=state,
                              settings=settings, git=lambda *args: git(worktree, *args), commit=commit)


def ticket_phases(mods: list, ticket: dict, run: modules.RunContext) -> list:
    """The phases one module asks for, or [] for a single ordinary build."""
    found = [(m.name, m.phases(ticket, run) or []) for m in mods]
    found = [(name, phases) for name, phases in found if phases]
    if len(found) > 1:
        raise RunnerError(f"{ticket.get('id')}: modules {', '.join(n for n, _ in found)} all split the "
                          f"attempt into phases; only one module may")
    return found[0][1] if found else []


def spend_stop(limits: list, state: dict, entry: dict, report: dict) -> str | None:
    """Why no further attempt may start, if a module's spend limit is reached."""
    run_spent = sum(float(t.get("cost_usd") or 0) for t in state["tickets"] if t is not entry)
    run_spent += float(report["cost_usd"])
    for limit in limits:
        total = limit.spent_usd + run_spent
        if total >= limit.limit_usd:
            return f"{limit.label}: ${total:.2f} spent of ${limit.limit_usd:.2f}"
    return None


def build_record(outcome) -> dict:
    return {"ok": outcome.ok, "message": outcome.message, **outcome.details}


def run_attempt(n: int, ticket: dict, path: Path, project: proj.Project, unit: proj.Unit, run: modules.RunContext,
                parent: str, art: Path, log_dir: Path, settings: Settings, builder, mods: list, phases: list,
                feedback: list, commands_spec: dict, earlier_test_files: dict | None = None,
                earlier_tickets: dict | None = None) -> dict:
    """One attempt: the builder (once, or once per phase), then every check.

    Returns build, scope, phases, commands, criteria, checks, phase_checks
    (failing checks of a phase, also recorded in that phase), problems,
    nothing_changed and cost_usd. The worktree's index holds the builder's
    changes afterwards (check_scope staged them).
    """
    worktree, unit_dir = run.worktree, unit.repo_dir(run.worktree)
    result = {"build": None, "scope": {"status": "skipped", "changed": [], "problems": []}, "phases": [],
              "commands": [], "criteria": [], "checks": [], "phase_checks": [], "problems": [],
              "nothing_changed": False, "cost_usd": 0.0}
    steps = phases or [None]
    before = git(worktree, "rev-parse", "HEAD^{tree}")
    earlier: set = set()

    def runner_for(logs: Path):
        def run_one(name: str, command: str) -> dict:
            safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
            return run_command(name, command, unit_dir, logs / f"{safe}.log", art, settings, {})
        return run_one

    for i, phase in enumerate(steps):
        logs = log_dir / f"phase-{phase.name}" if phase else log_dir
        logs.mkdir(parents=True, exist_ok=True)
        ctx = BuildContext(
            ticket=ticket, ticket_path=path, worktree=worktree, unit_dir=unit_dir, project_dir=project.dir,
            fixtures_dir=project.fixtures, attempt=n, log_dir=logs, feedback=feedback, unit=unit, project=project,
            commands={k: str(v) for k, v in commands_spec.items()},
            phase=phase, phase_number=i + 1, phase_count=len(steps), frozen_files=sorted(earlier))
        ctx.prompt_sections = [line for m in mods for line in (m.prompt(ctx) or [])]
        if earlier_test_files:
            ctx.prompt_sections += earlier_tests_prompt(earlier_test_files)
        outcome = builder.build(ctx)
        cost = outcome.details.get("cost_usd")
        if isinstance(cost, (int, float)):
            result["cost_usd"] = round(result["cost_usd"] + cost, 4)
        result["build"] = build_record(outcome)
        record = {"phase": phase.name, "title": phase.title, "build": build_record(outcome),
                  "problems": [], "checks": []} if phase else None
        if record:
            result["phases"].append(record)
        if not outcome.ok:
            result["problems"].append(f"build failed{f' in phase {phase.name}' if phase else ''}: {outcome.message}")
            return result
        scope = check_scope(ticket, unit, worktree, earlier_test_files,
                            (demo_check.STEPS_FILE,) if getattr(project, "demo_ready", False) else ())
        result["scope"] = scope
        problems = [x for x in scope["problems"] if not (phase and x == "the builder changed no files")]
        changed_now = staged_changes(worktree, before)
        if phase:
            problems += check_phase(phase, unit, changed_now, earlier)
            record["problems"] = problems
            record["changed"] = changed_now
        if problems:
            result["problems"] += problems
            result["nothing_changed"] = not changed_now
            return result
        if phase and phase.check:
            checks = phase.check(modules.CheckContext(
                ticket=ticket, project=project, unit=unit, run=run, worktree=worktree, unit_dir=unit_dir,
                parent=parent, changed=scope["changed"], phase_changed=changed_now, phase=phase, attempt=n,
                log_dir=logs, art_dir=art, run_command=runner_for(logs))) or []
            record["checks"] = checks
            if any(c["status"] not in modules.PASSING for c in checks):
                result["phase_checks"] += checks
                return result
        earlier |= set(changed_now)
        before = git(worktree, "write-tree")

    cache: dict = {}
    result["commands"] = [run_command(name, str(cmd), unit_dir, log_dir / f"{name}.log", art, settings, cache)
                          for name, cmd in commands_spec.items()]
    result["criteria"] = check_criteria(ticket, unit_dir, settings, log_dir, art, cache, result["commands"])
    # Tests of earlier tickets that this ticket updated: their acceptance checks must still pass.
    touched = sorted({tid for p in result["scope"].get("earlier_tests") or []
                      for tid in (earlier_test_files or {}).get(p, [])})
    for tid in touched:
        other = (earlier_tickets or {}).get(tid)
        if other is None:
            continue
        sub = log_dir / f"earlier-{tid}"
        sub.mkdir(parents=True, exist_ok=True)
        for c in check_criteria(other, unit_dir, settings, sub, art, cache, result["commands"]):
            c["id"] = f"{tid} {c['id']}"
            c["detail"] = c.get("detail") or f"{tid}'s check, run again because this ticket updated its tests"
            result["criteria"].append(c)
    if mods:
        staged = git(worktree, "write-tree")
        ctx = modules.CheckContext(
            ticket=ticket, project=project, unit=unit, run=run, worktree=worktree, unit_dir=unit_dir,
            parent=parent, changed=result["scope"]["changed"], phase_changed=[], phase=None, attempt=n,
            log_dir=log_dir, art_dir=art, run_command=runner_for(log_dir / "checks"))
        try:
            for m in mods:
                result["checks"] += m.verify(ctx) or []
        finally:
            restore_index(worktree, staged, parent)
    return result


def process_ticket(state: dict, entry: dict, batch_dir: Path, project: proj.Project, unit: proj.Unit,
                   settings: Settings, builder, mods: list | None = None) -> str:
    mods = mods or []
    path = batch_dir / entry["file"]
    if not path.is_file() or sha256(path) != entry["sha256"]:
        raise RunnerError(f"{entry['file']} has changed since validation: start a new run")
    original = dor_check.load_ticket(path)
    ticket = proj.effective_ticket(original, unit, project)
    worktree = Path(state["worktree"])
    run = run_context(state, batch_dir, project, unit, settings)
    art = fresh_artifact_dir(project.artifacts, entry["id"])
    shutil.copy2(path, art / "ticket.yaml")
    if ticket != original:
        (art / "ticket.effective.yaml").write_text(
            "# The ticket as run: unit defaults merged in.\n" + yaml.safe_dump(ticket, sort_keys=False))
    parent = git(worktree, "rev-parse", "HEAD")
    commands_spec = (ticket.get("technical") or {}).get("commands") or {}
    phases = ticket_phases(mods, ticket, run)
    limits = [limit for m in mods for limit in (m.spend_limits(run) or [])]
    report = {
        "ticket": entry["id"], "title": ticket.get("title"), "unit": unit.label, "sequence": entry["sequence"],
        "run_id": state["run_id"], "branch": state["branch"], "parent_commit": parent,
        "builder": builder.describe(), "cost_usd": 0.0, "status": None, "commit": None,
        "changed_files": [], "not_committed": [],
        "started": now(), "finished": None, "attempts": [],
    }
    if phases:
        report["phases"] = [{"name": p.name, "title": p.title} for p in phases]
    print(f"\n{entry['id']} (sequence {entry['sequence']}): {ticket.get('title')}")
    if phases:
        print("  phases: " + ", ".join(p.name for p in phases))
    earlier: dict = {}
    earlier_tickets: dict = {}
    if settings.update_earlier_tests:
        earlier = earlier_tests(state, entry, worktree, unit)
        for e in state["tickets"]:
            if any(e["id"] in ids for ids in earlier.values()) and (batch_dir / e["file"]).is_file():
                earlier_tickets[e["id"]] = proj.effective_ticket(dor_check.load_ticket(batch_dir / e["file"]),
                                                                 unit, project)
    feedback: list = []
    status = "failed"
    for n in range(1, settings.max_attempts + 1):
        stop = spend_stop(limits, state, entry, report)
        if stop:
            report["stopped"] = stop
            print(f"  stopping: {stop}")
            break
        reset_worktree(worktree)
        log_dir = art / "logs" / f"attempt-{n}"
        log_dir.mkdir(parents=True, exist_ok=True)
        attempt = {"attempt": n, "started": now()}
        r = run_attempt(n, ticket, path, project, unit, run, parent, art, log_dir, settings, builder, mods, phases,
                        feedback, commands_spec, earlier, earlier_tickets)
        report["cost_usd"] = round(report["cost_usd"] + r["cost_usd"], 4)
        passed = (not r["problems"] and r["build"] is not None and r["build"]["ok"]
                  and all(c["status"] == "pass" for c in r["commands"])
                  and all(c["status"] in PASSING_CRITERIA for c in r["criteria"])
                  and all(c["status"] in modules.PASSING for c in r["checks"] + r["phase_checks"]))
        attempt.update(build=r["build"], scope=r["scope"], commands=r["commands"], criteria=r["criteria"],
                       result="pass" if passed else "fail", finished=now())
        if r["phases"]:
            attempt["phases"] = r["phases"]
        if r["checks"]:
            attempt["checks"] = r["checks"]
        report["attempts"].append(attempt)
        entry["attempts"] = n
        if passed:
            commit = commit_ticket(worktree, ticket, unit, state["run_id"], settings)
            (art / "changes.patch").write_text(git(worktree, "diff", "--binary", parent, commit, strip=False))
            entry["commit"] = commit
            status = "awaiting_approval" if entry["approval_required"] else "done"
            leftovers = [line[3:] for line in git(worktree, "status", "--porcelain", "-uall").splitlines()]
            report.update(commit=commit, changed_files=r["scope"]["changed"], not_committed=leftovers)
            print(f"  attempt {n}: pass, committed {commit[:8]} ({r['build']['message']})")
            if r["scope"].get("earlier_tests"):
                report["earlier_tests_updated"] = r["scope"]["earlier_tests"]
                print("  updated earlier tests (their tickets' checks passed again): "
                      + ", ".join(r["scope"]["earlier_tests"]))
            break
        feedback = failure_feedback(r["problems"], r["phase_checks"] + r["commands"] + r["criteria"] + r["checks"],
                                    art)
        print(f"  attempt {n}: fail: {feedback[0].splitlines()[0] if feedback else 'unknown'}")
        if r["nothing_changed"]:
            # A builder that changes nothing is saying the ticket cannot be done as written.
            # Retrying costs money and gets the same answer: stop and hand it back.
            report["stopped"] = "the builder changed no files: the ticket probably needs changing"
            print("  stopping: the builder changed no files, so the ticket probably needs changing")
            break
        cap = builder.max_cost_per_ticket
        if cap is not None and report["cost_usd"] >= cap:
            print(f"  stopping: ${report['cost_usd']:.2f} spent, cap is ${cap:.2f} per ticket")
            report["stopped"] = f"cost cap ${cap:.2f} reached"
            break
    if status == "failed":
        reset_worktree(worktree)
        last = report["attempts"][-1] if report["attempts"] else {}
        summary = str((last.get("build") or {}).get("summary") or "").strip()
        if summary:
            short = summary if len(summary) <= 1200 else summary[:1200] + " ..."
            print("\n  The builder's explanation (last attempt):")
            print("\n".join("    " + line for line in short.splitlines()))
    report.update(status=status, finished=now())
    report["build_seconds"] = attempts_seconds(report["attempts"])
    write_json(art / "report.json", report)
    entry["cost_usd"] = report["cost_usd"]
    entry["build_seconds"] = report["build_seconds"]
    if getattr(builder, "name", "") == "claude" and report["attempts"]:
        record_build_time(settings, {"at": report["finished"], "project": project.name, "unit": unit.name,
                                     "ticket": entry["id"], "run": state["run_id"], "status": status,
                                     "attempts": len(report["attempts"]), "seconds": report["build_seconds"],
                                     "size": str((ticket.get("size") or {}).get("estimate") or ""),
                                     "models": [(a.get("build") or {}).get("model") for a in report["attempts"]],
                                     "cost_usd": report["cost_usd"]})
    return status


BUILD_TIMES_KEPT = 500


def attempts_seconds(attempts: list) -> int:
    """How long a ticket's attempts took to build and check, together (pauses between tickets not counted)."""
    total = 0.0
    for a in attempts:
        try:
            total += (dt.datetime.fromisoformat(a["finished"]) - dt.datetime.fromisoformat(a["started"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
    return round(total)


def record_build_time(settings: Settings, row: dict) -> None:
    """Add one Claude-built ticket's time to this computer's history (work/build-times.json), which build
    estimates use. Kept apart from the projects, so it outlives a deleted project."""
    path = Path(settings.worktrees).parent / "build-times.json"
    try:
        rows = json.loads(path.read_text()) if path.is_file() else []
        rows = rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        rows = []
    rows = (rows + [row])[-BUILD_TIMES_KEPT:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rows, indent=0) + "\n")
        tmp.replace(path)
    except OSError:
        pass


def unit_warnings(unit: proj.Unit, worktree: Path) -> list:
    """Conventions checked once the batch is complete."""
    unit_dir = unit.repo_dir(worktree)
    notes = []
    if unit.packaging == "docker" and not (unit_dir / "Dockerfile").is_file():
        notes.append(f"{unit.label} has packaging: docker but no Dockerfile in {unit.path or '.'}/")
    for c in unit.provides:
        if not (unit_dir / c.path).is_file():
            notes.append(f"{unit.label} provides contract {c.name}, but {c.path} does not exist yet")
    return notes


# --------------------------------------------------------------- the batch

def save_state(project: proj.Project, state: dict) -> None:
    write_json(project.runs / f"{state['run_id']}.json", state)


def start_run(batch_dir: Path, project: proj.Project, unit: proj.Unit, settings: Settings, builder,
              mods: list | None = None) -> dict | None:
    mods = mods or []
    if not proj.is_git_repo(project.workspace):
        raise RunnerError(f"workspace {project.workspace} is not the top of a git repository")
    base_commit = git(project.workspace, "rev-parse", "--verify", f"{project.base_branch}^{{commit}}")

    hashes = {p.name: sha256(p) for p in proj.ticket_files(batch_dir)}
    gate = dor_check.check_directory(batch_dir, project.workspace)
    dor_check.print_directory(gate)
    if gate["verdict"] != "READY":
        print("\nBatch rejected by the gate: nothing processed.")
        return None

    base_stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stamp, n = base_stamp, 1
    while True:  # two runs in the same second must not share a branch
        run_id = f"{unit.name}-{batch_dir.name}-{stamp}"
        branch = f"{settings.branch_prefix}/{unit.name}/{batch_dir.name}/{stamp}"
        taken = subprocess.run(["git", "-C", str(project.workspace), "rev-parse", "--verify", "-q", branch],
                               capture_output=True).returncode == 0
        if not taken and not (project.runs / f"{run_id}.json").exists():
            break
        n += 1
        stamp = f"{base_stamp}-{n}"
    worktree = settings.worktrees / project.name / run_id
    worktree.parent.mkdir(parents=True, exist_ok=True)
    git(project.workspace, "worktree", "add", "-q", "-b", branch, str(worktree), base_commit)

    tickets = []
    for t in gate["tickets"]:
        ticket = dor_check.load_ticket(batch_dir / t["file"])
        tickets.append({
            "id": t["ticket"], "file": t["file"], "sequence": t["sequence"], "sha256": hashes[t["file"]],
            "approval_required": bool((ticket.get("risk") or {}).get("human_approval_required")),
            "status": "pending", "attempts": 0, "commit": None,
        })
        merged = proj.merged_commit(project.workspace, project.base_branch, t["ticket"])
        if merged:
            # Already in the base branch (an earlier run, merged): nothing to build.
            tickets[-1].update(status="merged", merged_commit=merged)
    state = {
        "run_id": run_id, "project": project.name, "unit": unit.label, "unit_path": unit.path,
        "unit_yaml_sha256": sha256(unit.source), "batch": str(batch_dir),
        "workspace": str(project.workspace), "base_branch": project.base_branch,
        "base_commit": base_commit, "branch": branch, "worktree": str(worktree),
        "builder": builder.describe(), "status": "running", "started": now(), "finished": None,
        "gate": {k: gate[k] for k in ("verdict", "ticket_count", "warnings", "skipped")},
        "warnings": [], "tickets": tickets,
    }
    save_state(project, state)
    if mods:
        state["modules"] = {}
        run = run_context(state, batch_dir, project, unit, settings)
        for m in mods:
            state["modules"][m.name] = m.start_run(run) or {}
        # Modules may commit files (e.g. a spec) before the first ticket.
        state["start_commit"] = git(worktree, "rev-parse", "HEAD")
        save_state(project, state)
    skipped = [t["id"] for t in tickets if t["status"] == "merged"]
    if skipped:
        print(f"\nAlready merged into {project.base_branch}, skipped: {', '.join(skipped)}")
    print(f"\nRun {run_id}\n  branch   {branch}\n  worktree {worktree}")
    return state


def resume_run(run_id: str, batch_dir: Path, project: proj.Project, unit: proj.Unit,
               settings: Settings | None = None, mods: list | None = None) -> dict:
    path = project.runs / f"{run_id}.json"
    if not path.is_file():
        raise RunnerError(f"run record {path} not found")
    state = json.loads(path.read_text())
    state.pop("set_aside", None)   # continuing a run you had set aside counts it again
    if Path(state["batch"]) != batch_dir:
        raise RunnerError(f"run {run_id} belongs to {state['batch']}, not {batch_dir}")
    if sorted(p.name for p in proj.ticket_files(batch_dir)) != sorted(t["file"] for t in state["tickets"]):
        raise RunnerError("ticket files were added or removed since validation: start a new run")
    for t in state["tickets"]:
        if sha256(batch_dir / t["file"]) != t["sha256"]:
            raise RunnerError(f"{t['file']} has changed since validation: start a new run")
    if sha256(unit.source) != state["unit_yaml_sha256"]:
        raise RunnerError(f"{unit.source} has changed since validation: start a new run")
    worktree = Path(state["worktree"])
    if not worktree.is_dir():
        raise RunnerError(f"worktree {worktree} no longer exists: start a new run")
    start = state.get("start_commit") or state["base_commit"]
    checkpoint = next((t["commit"] for t in reversed(state["tickets"]) if t["commit"]), start)
    head = git(worktree, "rev-parse", "HEAD")
    if head != checkpoint:
        raise RunnerError(f"worktree HEAD {head[:8]} is not the last checkpoint {checkpoint[:8]}: start a new run")
    if mods and settings is not None:
        run = run_context(state, batch_dir, project, unit, settings)
        for m in mods:
            reason = m.check_resume(run)
            if reason:
                raise RunnerError(f"{m.name}: {reason}: start a new run")
    print(f"Resuming run {run_id}")
    return state


def print_summary(state: dict) -> None:
    print(f"\nRun {state['run_id']} ({state['unit']}): {state['status']}")
    for t in state["tickets"]:
        commit = (t["commit"] or t.get("merged_commit") or "")[:8]
        cost = f"  ${t['cost_usd']:.2f}" if t.get("cost_usd") else ""
        print(f"  {t['sequence']:>4}  {t['id']:<10} {t['status']:<18} attempts {t['attempts']}  {commit}{cost}")
    for w in state.get("warnings") or []:
        print(f"  [warning] {w}")
    added = state.get("repository") or {}
    if added.get("commit"):
        print(f"  added    {', '.join(added['files'])} (commit {added['commit'][:8]})")
    print(f"  branch   {state['branch']}")
    print(f"  worktree {state['worktree']}")
    print(f"  commits  git -C {shown(state['workspace'])} log --oneline "
          f"{state['base_branch']}..{state['branch']}")
    print(f"  changes  git -C {shown(state['workspace'])} diff {state['base_branch']}...{state['branch']}")


def run_demo_check(state: dict, project: proj.Project, unit: proj.Unit, settings: Settings) -> None:
    """For a completed run of a DEMO READY project: open the app it built in Safari's engine and go through its
    demo steps (core/demo_check.py). The result goes in the run record for the report card and the console.
    Never stops the run."""
    cs = settings.demo_check
    if cs is None or not cs.enabled or not getattr(project, "demo_ready", False):
        return
    code_dir = unit.repo_dir(Path(state["worktree"]))
    folder = getattr(settings.reports, "folder", None) or "reports"
    out = project.dir / folder / f"{state['run_id']}-demo"
    plan = demo_check.start_plan(unit, code_dir)
    if plan.get("not_an_app"):
        state["demo_check"] = {"status": "not_an_app", "reason": plan["why_not"]}
        save_state(project, state)
        return
    steps_path = code_dir / demo_check.STEPS_FILE
    steps, bad = demo_check.load_steps(steps_path) if steps_path.is_file() else (None, [])
    print(f"\nDemo check: opening the app in {demo_check.engine_name(cs.browser)}"
          + (f" and going through {demo_check.STEPS_FILE} ({len(steps)} steps)" if steps and not bad else "") + " ...",
          flush=True)
    try:
        result = demo_check.run(code_dir, plan, None if bad else steps, cs, command_env(settings), out,
                                settings.command_timeout)
    except Exception as exc:  # noqa: BLE001 - a check must never break the run
        result = {"status": "skipped", "reason": f"the check could not run: {type(exc).__name__}: {exc}",
                  "problems": [], "steps": []}
    if bad:
        result["problems"] = [f"{demo_check.STEPS_FILE} is not usable, so only the first screen was checked: {b}"
                              for b in bad] + list(result.get("problems") or [])
        if result.get("status") == "pass":
            result["status"] = "fail"
    result["folder"] = str(out.relative_to(project.dir))
    state["demo_check"] = result
    save_state(project, state)
    if result["status"] == "pass":
        print(f"  passed: {len(result['steps'])} steps, screenshots in {shown(out)}")
    elif result["status"] == "fail":
        print("  found problems:")
        for line in [s["error"] for s in result["steps"] if s.get("error")][:3] + result["problems"][:5]:
            print(f"   - {line}")
    else:
        print(f"  not done: {result.get('reason')}")


def report(state: dict, project: proj.Project, settings: Settings, builder) -> None:
    """Make the run's PDF report card, if reports are on. Never stops the run."""
    rs = settings.reports
    if rs is None or not rs.auto:
        return
    info = report_card.make_safely(project, state, rs, report_card.claude_settings(builder, rs),
                                   log=lambda line: print(line, flush=True))
    if info:
        state["report"] = info
        save_state(project, state)
        print(f"\nReport card: {shown(project.dir / info['pdf'])}")


def add_to_repository(state: dict, project: proj.Project, unit: proj.Unit, settings: Settings) -> None:
    """For a completed run: commit its report card, the unit's built output (unit.yaml publish) and the
    README block on the run's branch, so they arrive with the tickets on merge. Never stops the run."""
    if settings.repository is None:
        return
    report_info = state.get("report") or {}
    pdf = project.dir / report_info["pdf"] if report_info.get("pdf") else None
    logs = project.dir / getattr(settings.reports, "folder", "reports") / ".logs"

    def build(command: str, cwd: Path) -> bool:
        print(f"\nBuilding {unit.label} for the repository copy: {command}", flush=True)
        result = run_command("publish build", command, cwd, logs / f"{state['run_id']}.publish-build.log",
                             project.dir, settings, {})
        return result["status"] == "pass"

    try:
        result = repo_publish.publish(state, project, unit, settings.repository, pdf, build=build,
                                      commit_identity=(settings.commit_name, settings.commit_email))
    except Exception as exc:  # noqa: BLE001  (the tickets' work is done; this must not lose it)
        result = {"commit": None, "files": [], "warnings": [f"could not add the run's results to the repository: {exc}"]}
    if not result:
        return
    state["repository"] = result
    if result["warnings"]:
        state["warnings"] = list(state.get("warnings") or []) + result["warnings"]
    save_state(project, state)
    if result["commit"]:
        print(f"\nAdded to the repository on {state['branch']}: {', '.join(result['files'])} "
              f"(commit {result['commit'][:8]})")


def pause(state: dict, project: proj.Project, entry: dict, settings: Settings | None = None, builder=None) -> int:
    state["status"] = "paused"
    save_state(project, state)
    if settings is not None:
        report(state, project, settings, builder)
    print_summary(state)
    art = project.artifacts / entry["id"]
    print(f"\n{entry['id']} needs human approval. Review what it changed:\n"
          f"  git -C {shown(state['workspace'])} show {(entry['commit'] or '')[:7]}\n"
          f"  (the same diff is in {shown(art / 'changes.patch')}; checks are in {shown(art / 'report.json')})\n"
          f"Then approve and continue:\n"
          f"  {shown(sys.executable)} {shown(Path(__file__).resolve())} "
          f"{shown(state['batch'])} --resume {state['run_id']} --approve {entry['id']}")
    return 2


def process_batch(state: dict, batch_dir: Path, project: proj.Project, unit: proj.Unit,
                  settings: Settings, builder, approvals: set, mods: list | None = None) -> int:
    state["status"] = "running"
    try:
        for entry in state["tickets"]:
            if entry["status"] in ("done", "merged"):
                continue
            if entry["status"] == "awaiting_approval":
                if entry["id"] not in approvals:
                    return pause(state, project, entry, settings, builder)
                entry.update(status="done", approved=now())
                save_state(project, state)
                print(f"{entry['id']}: approved")
                continue
            entry["status"] = process_ticket(state, entry, batch_dir, project, unit, settings, builder, mods)
            save_state(project, state)
            if entry["status"] == "failed":
                state.update(status="failed", finished=now())
                save_state(project, state)
                report(state, project, settings, builder)
                print_summary(state)
                print(f"\n{entry['id']} failed {entry['attempts']} attempts; see "
                      f"{shown(project.artifacts / entry['id'] / 'report.json')}")
                return 1
            if entry["status"] == "awaiting_approval":
                return pause(state, project, entry, settings, builder)
    except Exception:
        state["status"] = "error"
        save_state(project, state)
        raise
    state.update(status="completed", finished=now(),
                 warnings=list(state.get("warnings") or []) + unit_warnings(unit, Path(state["worktree"])))
    save_state(project, state)
    run_demo_check(state, project, unit, settings)
    report(state, project, settings, builder)
    add_to_repository(state, project, unit, settings)
    print_summary(state)
    print(f"\nReview, then merge to mark these tickets done for other batches:\n"
          f"  git -C {shown(state['workspace'])} merge {state['branch']}")
    return 0


# -------------------------------------------------------------------- main

def run(args) -> int:
    config_path = (args.config or Path(os.environ.get("FACTORY_CONFIG", dor_check.DEFAULT_CONFIG))).resolve()
    root = config_path.parent.parent
    try:
        config = dor_check.load_config(config_path)
        dor_check.apply_config(config, root)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise RunnerError(f"config {config_path}: {dor_check.describe_error(exc)}") from exc
    settings = load_settings(config, root)
    if args.max_attempts:
        settings.max_attempts = args.max_attempts
    if args.no_report:
        settings.reports.auto = False

    batch_dir = args.batch.resolve()
    if not batch_dir.is_dir():
        raise RunnerError(f"{batch_dir} is not a directory")
    try:
        context = dor_check.find_context(batch_dir)
    except proj.ProjectError as exc:
        raise RunnerError(str(exc)) from exc
    if context is None:
        raise RunnerError(f"{batch_dir} is not inside a project: expected "
                          f"projects/<project>/<services|integrations>/<unit>/tickets/<batch>")
    project, unit = context
    problems = modules.problems(project)
    if problems:
        raise RunnerError("; ".join(problems))
    mods = modules.for_project(project)
    if mods:
        print("Modules: " + ", ".join(f"{m.name} ({m.title})" for m in mods))
    waiting = [] if args.resume else unmerged.unmerged_work(project, batch_dir)
    if waiting and not args.build_anyway:
        print(unmerged.describe(project, waiting))
        print("\nNot started: nothing was built.")
        return 1
    options = dict(config.get("builder") or {})
    if args.auth:
        options["auth"] = args.auth
    if args.small_tickets is not None:
        sizes = [] if args.small_tickets.lower() in ("", "none") else [x.strip().upper() for x in
                                                                        args.small_tickets.split(",") if x.strip()]
        options["claude"] = {**(options.get("claude") or {}), "small_sizes": sizes}
    try:
        builder = make_builder(args.builder or settings.builder, options, settings.strip_env_prefixes)
        builder.preflight()
    except BuilderError as exc:
        raise RunnerError(str(exc)) from exc
    print(f"Builder: {builder.describe()}")

    try:
        if args.resume:
            state = resume_run(args.resume, batch_dir, project, unit, settings, mods)
        else:
            state = start_run(batch_dir, project, unit, settings, builder, mods)
            if state is None:
                return 1
            if waiting:
                state["built_without"] = [{k: x[k] for k in ("unit", "batch", "run_id", "branch", "tickets")}
                                          for x in waiting]
                for x in waiting:
                    state["warnings"].append(
                        f"Built without unmerged work from {x['unit']}/{x['batch']} (run {x['run_id']}: "
                        f"{', '.join(x['tickets'])}): merging both branches may clash")
                save_state(project, state)
                print("\nBuilding anyway, without the unmerged work listed above.")
        return process_batch(state, batch_dir, project, unit, settings, builder, set(args.approve), mods)
    except modules.ModuleError as exc:
        raise RunnerError(str(exc)) from exc


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("batch", type=Path, help="projects/<project>/<services|integrations>/<unit>/tickets/<batch>")
    parser.add_argument("--resume", metavar="RUN_ID", help="continue a paused or failed run")
    parser.add_argument("--approve", action="append", default=[], metavar="TICKET_ID",
                        help="approve a ticket awaiting approval (with --resume; repeatable)")
    parser.add_argument("--builder", help=f"override runner.builder ({', '.join(sorted(BUILDERS))})")
    parser.add_argument("--auth", choices=["subscription", "api_key"],
                        help="how the claude builder signs in (overrides builder.auth)")
    parser.add_argument("--small-tickets", metavar="SIZES",
                        help="claude builder: build the first attempt of tickets of these sizes (XS or XS,S) with "
                             "builder.claude.small_model; none: every ticket with the usual model")
    parser.add_argument("--build-anyway", action="store_true",
                        help="start even though work built earlier in the project is not merged yet")
    parser.add_argument("--max-attempts", type=int, help="override runner.max_attempts")
    parser.add_argument("--no-report", action="store_true", help="do not make the PDF report card")
    parser.add_argument("--config", type=Path, help="factory config file (default: config/factory.yaml)")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except RunnerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
