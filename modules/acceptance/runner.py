"""The acceptance layer in a batch run.

At the start of a run the unit's features are written into the repository as
Gherkin (a factory commit; tickets cannot change them). For each ticket that
links the spec:

  tdd: strict     two phases per attempt. Phase "tests": the builder writes only
                  tests; every implemented scenario and rule must have a test
                  named with its id, and none of those tests may pass yet.
                  Phase "code": those test files are frozen; the builder writes
                  the code.
  tdd: red_check  one build; afterwards the code changes are taken out and the
                  new tests run against the old code: none may pass.
  tdd: off        no red step.

In every mode the unit's test command then runs once, with a JUnit report, and
every linked scenario and rule must have at least one test named with its id,
all passing. Constraints a ticket establishes are checked on it and on every
later ticket in the unit. Build budgets stop the run before an attempt that
would go over.
"""
from __future__ import annotations

import json
import re
import shlex
import xml.etree.ElementTree as ET
from pathlib import Path

from core import modules
from core import project as proj

from . import checks
from . import spec as sp

NAME = "acceptance"
SETUP_COMMANDS = ("install", "setup")   # ticket commands run before a red check, if present


def check(cid: str, kind: str, status: str, **extra) -> dict:
    return modules.check(NAME, cid, kind, status, **extra)


# --------------------------------------------------------------- test results

def id_pattern(item_id: str) -> re.Pattern:
    """Matches an id in a test name: F1-S2 also as F1_S2, f1s2 or 'F1-S2 ...'; never F1-S20."""
    m = re.match(r"^F(\d+)-S(\d+)$", item_id)
    if m:
        body = rf"F{m.group(1)}[-_ .]?S{m.group(2)}"
    else:
        body = re.escape(item_id)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![0-9])", re.IGNORECASE)


def read_junit(path: Path) -> list | None:
    """Test cases from a JUnit XML report: [{name, status, message}], or None if there is none."""
    if not path.is_file():
        return None
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    cases = []
    for case in root.iter("testcase"):
        name = " ".join(x for x in (case.get("classname"), case.get("name")) if x)
        status, message = "pass", ""
        for tag in ("failure", "error"):
            el = case.find(tag)
            if el is not None:
                status = "fail"
                message = (el.get("message") or el.text or "").strip().splitlines()[0][:300] if (
                    el.get("message") or el.text) else tag
                break
        else:
            if case.find("skipped") is not None:
                status = "skipped"
        cases.append({"name": name, "status": status, "message": message})
    return cases


def cases_for(cases: list, item_id: str) -> list:
    pattern = id_pattern(item_id)
    return [c for c in cases if pattern.search(c["name"])]


def mentions(worktree: Path, repo_paths: list, item_id: str) -> bool:
    """Does any of these files contain the id (as a test name, tag or comment)?"""
    pattern = id_pattern(item_id)
    for rel in repo_paths:
        path = worktree / rel
        try:
            if path.is_file() and pattern.search(path.read_text(errors="replace")):
                return True
        except OSError:
            continue
    return False


def run_tests(ctx: modules.CheckContext, settings: dict, label: str) -> tuple:
    """Run the unit's test command once. Returns (cases or None, command result)."""
    report = (ctx.log_dir / f"junit-{label}.xml").resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    if report.exists():
        report.unlink()
    command = str(settings["test_command"]).replace("{report}", shlex.quote(str(report)))
    result = ctx.run_command(f"tests-{label}", command)
    return read_junit(report), result


def run_setup(ctx: modules.CheckContext) -> None:
    """Ticket commands such as install, so a red check runs against a ready unit."""
    commands = (ctx.ticket.get("technical") or {}).get("commands") or {}
    for name in SETUP_COMMANDS:
        if name in commands:
            ctx.run_command(f"setup-{name}", str(commands[name]))


def red(item_id: str, cases: list | None, present: bool, result: dict, phase: str) -> dict:
    """A test that must exist and must not pass yet."""
    extra = {"command": result.get("command"), "log": result.get("log"), "phase": phase}
    if not present:
        return check(item_id, "red", "fail", detail=f"no test is named with {item_id}: put the id in the "
                     f"test's name (e.g. test_{item_id.replace('-', '_')}_...)", **extra)
    passing = [c for c in cases_for(cases or [], item_id) if c["status"] == "pass"]
    if passing:
        return check(item_id, "red", "fail", detail=f"{passing[0]['name']} passes before the code is written, so "
                     f"it does not test the new behaviour", **extra)
    return check(item_id, "red", "pass", detail="fails before the code is written, as it should", **extra)


def green(item_id: str, cases: list | None, result: dict) -> dict:
    """A test that must exist and pass."""
    extra = {"command": result.get("command"), "log": result.get("log")}
    if cases is None:
        return check(item_id, "test", "fail", detail="the test command wrote no JUnit report; check that "
                     "test_command writes one to {report}", **extra)
    matching = cases_for(cases, item_id)
    if not matching:
        return check(item_id, "test", "fail", detail=f"no test named with {item_id} ran", **extra)
    failing = [c for c in matching if c["status"] == "fail"]
    if failing:
        return check(item_id, "test", "fail", detail=f"{failing[0]['name']}: {failing[0]['message']}", **extra)
    if all(c["status"] == "skipped" for c in matching):
        return check(item_id, "test", "fail", detail=f"every test named with {item_id} was skipped", **extra)
    return check(item_id, "test", "pass", detail=f"{len(matching)} test(s) passed", **extra)


# ------------------------------------------------------------------------ run

def spend_limits(spec: sp.Spec, run: modules.RunContext) -> list:
    out = []
    for c in spec.build_budgets():
        if c.get("units") and run.unit.name not in c["units"]:
            continue
        period = (c.get("limit") or {}).get("period", "project")
        spent = 0.0
        if run.project.runs.is_dir():
            for f in run.project.runs.glob("*.json"):
                try:
                    state = json.loads(f.read_text())
                except (OSError, ValueError):
                    continue
                if state.get("run_id") == run.state.get("run_id"):
                    continue
                if period == "batch" and Path(state.get("batch", "")).resolve() != run.batch_dir.resolve():
                    continue
                if c.get("units") and str(state.get("unit", "")).split("/")[-1] not in c["units"]:
                    continue
                spent += sum(float(t.get("cost_usd") or 0) for t in state.get("tickets") or [])
        out.append(modules.SpendLimit(label=f"{c['id']}: build budget per {period}",
                                      limit_usd=float(c["limit"]["amount"]), spent_usd=round(spent, 4)))
    return out


def sync_features(spec: sp.Spec, run: modules.RunContext) -> dict:
    """Write the unit's features into the repository as Gherkin, as a factory commit."""
    unit = run.unit
    info = {"spec_digest": spec.digest(), "features": 0, "commit": None}
    if spec.unit_settings(unit.name) is None:
        return info
    features = [(rel, f) for rel, f in spec.features if f.get("unit") == unit.name]
    fdir = spec.features_dir(unit.name)
    target = unit.repo_dir(run.worktree) / fdir
    if not features and not target.is_dir():
        return info
    target.mkdir(parents=True, exist_ok=True)
    expected = {}
    for rel, f in features:
        expected[sp.feature_file_name(f)] = sp.gherkin(f, f"{sp.SPEC_DIR}/{rel}")
    for old in target.glob("*.feature"):
        if old.name not in expected:
            old.unlink()
    for name, text in expected.items():
        (target / name).write_text(text)
    rel_dir = unit.to_repo(fdir)
    run.git("add", "-A", "--", rel_dir)
    if run.git("diff", "--cached", "--name-only", "--", rel_dir):
        info["commit"] = run.commit(
            f"Acceptance spec: {len(expected)} feature file(s) for {unit.label}\n\n"
            f"Written by the factory from {sp.SPEC_DIR}/ (spec {info['spec_digest'][:12]}).\n\n"
            f"Factory-Spec: {NAME} {info['spec_digest']}\n")
    info["features"] = len(expected)
    print(f"Acceptance: {len(expected)} feature file(s) in {rel_dir}/"
          + (f", committed {info['commit'][:8]}" if info["commit"] else ", unchanged"))
    return info


# --------------------------------------------------------------------- phases

def strict_phases(spec: sp.Spec, ticket: dict, unit) -> list:
    implements = checks.links(ticket)["implements"]
    settings = spec.unit_settings(unit.name)
    if spec.tdd != "strict" or not implements or settings is None:
        return []
    tests = spec.test_paths(unit.name)
    ids = ", ".join(implements)
    tests_phase = modules.Phase(
        name="tests",
        title="Phase 1 of 2: write the tests (test-first)",
        instructions=[
            f"Write tests for {ids} only, as described in the acceptance spec section below. Do not write "
            f"the code that makes them pass.",
            "Put each id in the name of the test that proves it, e.g. test_F1_S2_... or \"F1-S2 ...\".",
            "The factory runs the tests after this phase: each one must exist and fail, because the behaviour "
            "is not built yet. A test that already passes is rejected.",
            "Tests may import modules, functions or components that do not exist yet; that is expected.",
        ],
        only_paths=tests,
        check=lambda ctx: red_phase_check(spec, ctx))
    code_phase = modules.Phase(
        name="code",
        title="Phase 2 of 2: write the code",
        instructions=[
            f"Make the tests from phase 1 pass by writing the code for {ids}.",
            "The test files written in phase 1 are frozen: do not change them, even if you think they are wrong. "
            "If a test cannot be satisfied, change nothing and explain why.",
            "Keep every other test passing too.",
        ],
        frozen=True)
    return [tests_phase, code_phase]


def red_phase_check(spec: sp.Spec, ctx: modules.CheckContext) -> list:
    settings = spec.unit_settings(ctx.unit.name) or {}
    implements = checks.links(ctx.ticket)["implements"]
    run_setup(ctx)
    cases, result = run_tests(ctx, settings, "red")
    return [red(i, cases, mentions(ctx.worktree, ctx.phase_changed, i), result, "tests") for i in implements]


# --------------------------------------------------------------------- verify

def verify(spec: sp.Spec, ctx: modules.CheckContext) -> list:
    unit, ticket = ctx.unit, ctx.ticket
    linked = checks.links(ticket)
    settings = spec.unit_settings(unit.name)
    results = []
    items = linked["implements"] + linked["verifies"]
    if items and settings is not None:
        cases, result = run_tests(ctx, settings, "green")
        results += [green(i, cases, result) for i in items]
        if spec.tdd == "red_check" and linked["implements"]:
            results += red_check(spec, ctx, settings, linked["implements"])
    results += constraint_checks(spec, ctx, linked["constraints"])
    return results


def red_check(spec: sp.Spec, ctx: modules.CheckContext, settings: dict, implements: list) -> list:
    """Take the code changes out, keep the new tests, and run them: none may pass.

    The runner restores the builder's changes afterwards, whatever happens here.
    """
    tests = spec.test_paths(ctx.unit.name)
    test_files, code_files = [], []
    for p in ctx.changed:
        rel = ctx.unit.from_repo(p)
        (test_files if rel is not None and checks.is_test_path(rel, tests) else code_files).append(p)
    if not code_files:
        return [check(i, "red", "fail", detail="the ticket changed only tests, so there is no new code to check "
                      "them against; use verifies for tests of behaviour that already exists") for i in implements]
    git = ctx.run.git
    for p in code_files:
        in_parent = True
        try:
            git("cat-file", "-e", f"{ctx.parent}:{p}")
        except Exception:  # noqa: BLE001 - git reports a missing path as an error
            in_parent = False
        if in_parent:
            git("checkout", ctx.parent, "--", p)
        else:
            git("rm", "-q", "-f", "--cached", "--", p)
            target = ctx.worktree / p
            if target.is_file():
                target.unlink()
    run_setup(ctx)
    cases, result = run_tests(ctx, settings, "red")
    return [red(i, cases, mentions(ctx.worktree, test_files, i), result, "red_check") for i in implements]


def established(spec: sp.Spec, ctx: modules.CheckContext, cid: str) -> bool:
    """Has a ticket in this unit that links the constraint been done already?"""
    state_done = {t["id"] for t in ctx.run.state.get("tickets") or []
                  if t.get("status") in ("done", "awaiting_approval", "merged")}
    for t in checks.ticket_index(ctx.project):
        if t["unit"] != ctx.unit.name or cid not in t["links"]["constraints"] or t["id"] == ctx.ticket.get("id"):
            continue
        if t["id"] in state_done:
            return True
        if proj.is_git_repo(ctx.project.workspace) and proj.merged_commit(
                ctx.project.workspace, ctx.project.base_branch, str(t["id"])):
            return True
    return False


def constraint_checks(spec: sp.Spec, ctx: modules.CheckContext, linked: list) -> list:
    out = []
    for c in spec.constraints_for(ctx.unit.name):
        if c.get("kind") == "build_budget":
            continue
        cid = c["id"]
        own = cid in linked
        method = (c.get("verification") or {}).get("method")
        if method == "review":
            if own:
                out.append(check(cid, "constraint", "manual", detail=f"review at approval: {c['statement']}"))
            continue
        if method == "command" and (own or established(spec, ctx, cid)):
            r = ctx.run_command(f"constraint-{cid}", str(c["verification"]["command"]))
            status = "pass" if r["status"] == "pass" else "fail"
            out.append(check(cid, "constraint", status, command=r.get("command"), log=r.get("log"),
                             detail=c["statement"] if status == "pass" else
                             f"{c['statement']} ({r.get('detail') or r['status']})"))
    return out


# --------------------------------------------------------------------- prompt

def prompt(spec: sp.Spec, ctx) -> list:
    """The part of the spec the builder needs for this ticket."""
    unit, ticket = ctx.unit, ctx.ticket
    if unit is None or spec.unit_settings(unit.name) is None:
        return []
    linked = checks.links(ticket)
    lines = ["## Acceptance spec (the project's acceptance layer)"]
    glossary = spec.glossary()
    if glossary:
        lines.append("Use these terms exactly as defined, in names, code, text and tests:")
        for g in glossary:
            extra = f" Not: {g['not']}" if g.get("not") else ""
            lines.append(f"- **{g.get('term')}**: {g.get('meaning')}{extra}")
    items = linked["implements"] + linked["verifies"]
    if items:
        settings = spec.unit_settings(unit.name) or {}
        lines += ["", "This ticket is proven by these scenarios and rules. Write a test for each, named with its id "
                  "(e.g. test_F1_S2_... in Python, or \"F1-S2 ...\" as a test title), at the tests' usual place "
                  f"({', '.join(spec.test_paths(unit.name))}).",
                  f"The factory finds the tests by id in the JUnit report of: `{settings.get('test_command')}`"]
        for i in items:
            how = "implements (new behaviour)" if i in linked["implements"] else "verifies (behaviour that exists)"
            lines += ["", f"### {i}: {how}", "```", sp.item_text(spec, i), "```"]
    if spec.items_for_unit(unit.name) and any(f.get("unit") == unit.name for f in spec.feature_list()):
        lines += ["", f"The unit's features are in `{spec.features_dir(unit.name)}/` as Gherkin, written by the "
                  "factory. Read them; never change them."]
    constraint_ids = [c["id"] for c in spec.constraints_for(unit.name) if c.get("kind") != "build_budget"]
    if constraint_ids:
        lines.append(f"Constraints {', '.join(constraint_ids)} from the spec are in technical.constraints "
                     f"(marked with their ids).")
    for cid in linked["constraints"]:
        c = spec.constraint(cid)
        if c and (c.get("verification") or {}).get("method") == "command":
            lines.append(f"This ticket establishes constraint {cid}: after it, `{c['verification']['command']}` "
                         f"must pass from the unit folder on every ticket.")
    return lines
