"""What a report card says about one run, gathered from the factory's own records.

Everything here is read from files the factory already keeps: project.yaml,
the README, unit.yaml, the ticket files, the run record (runs/<run-id>.json)
and each ticket's evidence (artifacts/<ticket-id>/). Nothing is invented: the
plain-English parts that need the code (how to use, how it works, the
diagram) come from narrative.py.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core import modules
from core import project as proj

RUN_STATUS = {
    "completed": ("Completed", "good", "Every ticket in the batch was built and passed its checks."),
    "paused": ("Paused for approval", "warn", "The run stopped after a ticket that asks for a person's review."),
    "failed": ("Stopped: a ticket failed", "bad", "A ticket could not pass its checks within the allowed attempts."),
    "running": ("Running", "info", "The run had not finished when this report was made."),
    "error": ("Error", "bad", "The run stopped with an error."),
}
TICKET_STATUS = {
    "done": ("Built and checked", "good"),
    "awaiting_approval": ("Built, waiting for approval", "warn"),
    "failed": ("Failed", "bad"),
    "pending": ("Not reached in this run", "muted"),
    "merged": ("Already merged (built in an earlier run)", "info"),
}
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|[._-](test|spec)\.[A-Za-z]+$|(^|/)test_[^/]+$|_test\.[A-Za-z]+$")


def text(value) -> str:
    """One tidy string from YAML text (folded or not)."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def local_time(iso: str | None) -> dt.datetime | None:
    if not iso:
        return None
    try:
        return dt.datetime.fromisoformat(str(iso)).astimezone()
    except ValueError:
        return None


def when(moment: dt.datetime | None) -> str:
    """e.g. 'Monday 30 November 2026, 17:24 GMT'."""
    if moment is None:
        return "-"
    return f"{moment:%A} {moment.day} {moment:%B %Y, %H:%M} {moment.tzname() or ''}".strip()


def duration(start: dt.datetime | None, end: dt.datetime | None) -> str:
    if not start or not end:
        return "-"
    seconds = max(0, int((end - start).total_seconds()))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def readme_intro(readme: str) -> str:
    """The README's first paragraph after its title."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", readme or "") if p.strip()]
    for p in paragraphs:
        if not p.startswith(("#", "```", "|", "-", "*", "1.")):
            return text(p)
    return ""


def readme_section(readme: str, *names: str) -> str:
    """The text of the first README section whose heading contains one of the names."""
    lines = (readme or "").splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and any(n.lower() in m.group(2).lower() for n in names):
            level, out = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                n2 = re.match(r"^(#{1,6})\s+", nxt)
                if n2 and len(n2.group(1)) <= level:
                    break
                out.append(nxt)
            return "\n".join(out).strip()
    return ""


# ----------------------------------------------------------------------- model

@dataclass
class Criterion:
    id: str
    given: str
    when: str
    then: str
    method: str
    reference: str
    result: str = "-"            # pass | fail | manual | indirect | - (not run)


@dataclass
class TicketCard:
    id: str
    sequence: int | None
    file: str
    title: str
    type: str
    status: str
    status_label: str
    status_tone: str
    description: str
    why: str                     # goal.problem
    what: str                    # goal.outcome
    includes: list = field(default_factory=list)       # scope.in
    excludes: list = field(default_factory=list)       # scope.out
    notes: str = ""                                    # context.notes
    criteria: list = field(default_factory=list)       # [Criterion]
    commands: list = field(default_factory=list)       # [(name, command, status)]
    checks: list = field(default_factory=list)         # module checks: [{label, id, status, detail}]
    tests_written: list = field(default_factory=list)  # changed test files, repository paths
    changed: list = field(default_factory=list)        # changed files, repository paths
    constraints: list = field(default_factory=list)    # [(category, statement)]
    stack: list = field(default_factory=list)          # ["python >=3.11", ...]
    interfaces: list = field(default_factory=list)     # ["function rationale_gen.cli.main (create)"]
    affected: list = field(default_factory=list)
    protected: list = field(default_factory=list)
    blocked_by: list = field(default_factory=list)
    risk: str = "low"
    approval: bool = False
    size: str = ""
    attempts: int = 0
    cost_usd: float | None = None
    commit: str | None = None
    built_in_run: str | None = None    # the run whose evidence is shown, when not this one
    builder_summary: str = ""
    stopped: str = ""
    links: dict = field(default_factory=dict)          # module fields, e.g. {"acceptance": {...}}


@dataclass
class ReportData:
    generated: dt.datetime
    project_name: str
    project_description: str
    readme: str
    readme_intro: str
    workspace: str
    base_branch: str
    modules: list
    run_id: str
    unit_label: str
    unit_path: str
    batch: str
    status: str
    status_label: str
    status_tone: str
    status_help: str
    branch: str
    worktree: str
    builder: str
    started: dt.datetime | None
    finished: dt.datetime | None
    cost_usd: float
    warnings: list
    gate_warnings: list
    units: list                       # [{name, kind, path, description, stack, commands, provides, uses, services}]
    tickets: list                     # [TicketCard]
    narrative: dict | None = None
    narrative_note: str = ""
    module_sections: list = field(default_factory=list)   # [{"title", "blocks"}]
    demo_check: dict | None = None    # core/demo_check.py result, for DEMO READY projects
    demo_dir: str = ""                # where its screenshots are

    @property
    def counts(self) -> dict:
        out: dict = {}
        for t in self.tickets:
            out[t.status] = out.get(t.status, 0) + 1
        return out

    @property
    def criteria_totals(self) -> tuple:
        results = [c.result for t in self.tickets for c in t.criteria]
        return sum(r in ("pass", "indirect") for r in results), len(results)


# --------------------------------------------------------------------- gather

def stack_names(stack) -> list:
    out = []
    for s in stack or []:
        if isinstance(s, dict) and s.get("name"):
            out.append(f"{s['name']} {s.get('version', '')}".strip())
    return out


def unit_info(unit) -> dict:
    data = proj.load_mapping(unit.source)
    d = unit.defaults or {}
    return {"name": unit.name, "kind": unit.kind, "label": unit.label, "path": unit.path or ".",
            "description": text(data.get("description")), "stack": stack_names(d.get("stack")),
            "commands": {k: str(v) for k, v in (d.get("commands") or {}).items()},
            "provides": [c.name for c in unit.provides], "uses": list(unit.uses), "services": list(unit.services)}


def load_yaml(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def ticket_card(entry: dict, batch_dir: Path, project, unit, run_id: str) -> TicketCard:
    tid = entry.get("id")
    art = project.artifacts / str(tid)
    report = modules.ticket_report(project, tid) or {}
    own_run = report.get("run_id") == run_id
    raw = (load_yaml(art / "ticket.yaml") if own_run else None) or load_yaml(batch_dir / entry["file"]) or {}
    ticket = proj.effective_ticket(raw, unit, project)
    goal = ticket.get("goal") or {}
    scope = ticket.get("scope") or {}
    tech = ticket.get("technical") or {}
    risk = ticket.get("risk") or {}
    status = entry.get("status", "pending")
    label, tone = TICKET_STATUS.get(status, (status, "muted"))
    attempt = (report.get("attempts") or [{}])[-1] if report else {}
    results = {c.get("id"): c.get("status") for c in attempt.get("criteria") or []}
    criteria = []
    for c in ticket.get("acceptance_criteria") or []:
        if not isinstance(c, dict):
            continue
        v = c.get("verification") or {}
        criteria.append(Criterion(id=str(c.get("id", "")), given=text(c.get("given")), when=text(c.get("when")),
                                  then=text(c.get("then")), method=str(v.get("method", "")),
                                  reference=str(v.get("reference") or ""),
                                  result=results.get(c.get("id"), "-") if report else "-"))
    checks = []
    for ph in attempt.get("phases") or []:
        for c in ph.get("checks") or []:
            checks.append({**c, "phase": ph.get("title") or ph.get("phase")})
    checks += list(attempt.get("checks") or [])
    changed = list(report.get("changed_files") or [])
    known = {"schema_version", "id", "sequence", "title", "description", "type", "goal", "context", "scope",
             "technical", "acceptance_criteria", "size", "risk", "dependencies", "reproduction",
             "open_questions", "provenance"}
    return TicketCard(
        id=str(tid), sequence=entry.get("sequence"), file=entry.get("file", ""), title=text(ticket.get("title")),
        type=str(ticket.get("type", "")), status=status, status_label=label, status_tone=tone,
        description=text(ticket.get("description")), why=text(goal.get("problem")), what=text(goal.get("outcome")),
        includes=[text(x) for x in scope.get("in") or []], excludes=[text(x) for x in scope.get("out") or []],
        notes=text((ticket.get("context") or {}).get("notes")), criteria=criteria,
        commands=[(c.get("name"), c.get("command"), c.get("status")) for c in attempt.get("commands") or []],
        checks=checks, tests_written=[p for p in changed if TEST_FILE.search(p)], changed=changed,
        constraints=[(str(c.get("category", "")), text(c.get("statement")))
                     for c in tech.get("constraints") or [] if isinstance(c, dict)],
        stack=stack_names(tech.get("stack")),
        interfaces=[f"{i.get('kind', '')} {i.get('name', '')}" + (f" {i['signature']}" if i.get("signature") else "")
                    + f" ({i.get('action', '')})" for i in tech.get("interfaces") or [] if isinstance(i, dict)],
        affected=[str(p) for p in scope.get("affected_paths") or []],
        protected=[str(p) for p in scope.get("protected_paths") or []],
        blocked_by=[str(x) for x in (ticket.get("dependencies") or {}).get("blocked_by") or []],
        risk=str(risk.get("level", "low")), approval=bool(risk.get("human_approval_required")),
        size=str((ticket.get("size") or {}).get("estimate", "")),
        attempts=len(report.get("attempts") or []) if report else int(entry.get("attempts") or 0),
        cost_usd=report.get("cost_usd") if report else entry.get("cost_usd"),
        commit=report.get("commit") or entry.get("commit") or entry.get("merged_commit"),
        built_in_run=None if own_run or not report else report.get("run_id"),
        builder_summary=str((attempt.get("build") or {}).get("summary") or "").strip(),
        stopped=str(report.get("stopped") or ""),
        links={k: v for k, v in ticket.items() if k not in known},
    )


def gather(project, state: dict, now: dt.datetime | None = None) -> ReportData:
    """The report's content for one run record."""
    unit_name = str(state.get("unit", "")).split("/")[-1]
    unit = project.units.get(unit_name)
    if unit is None:
        raise ValueError(f"run {state.get('run_id')}: unit {unit_name} is not in project {project.name}")
    batch_dir = Path(state.get("batch", ""))
    readme = (project.dir / "README.md").read_text() if (project.dir / "README.md").is_file() else ""
    label, tone, help_text = RUN_STATUS.get(state.get("status", ""), (state.get("status", ""), "muted", ""))
    tickets = [ticket_card(e, batch_dir, project, unit, state.get("run_id", "")) for e in state.get("tickets") or []]
    cost = sum(float(e.get("cost_usd") or 0) for e in state.get("tickets") or [])
    description = text(proj.load_mapping(project.source).get("description"))
    return ReportData(
        generated=now or dt.datetime.now().astimezone(), project_name=project.name,
        project_description=description, readme=readme, readme_intro=readme_intro(readme),
        workspace=str(project.workspace), base_branch=project.base_branch, modules=list(project.modules),
        run_id=str(state.get("run_id", "")), unit_label=str(state.get("unit", "")), unit_path=unit.path or ".",
        batch=batch_dir.name, status=str(state.get("status", "")), status_label=label, status_tone=tone,
        status_help=help_text, branch=str(state.get("branch", "")), worktree=str(state.get("worktree", "")),
        builder=str(state.get("builder", "")), started=local_time(state.get("started")),
        finished=local_time(state.get("finished")), cost_usd=round(cost, 4),
        warnings=list(state.get("warnings") or []), gate_warnings=list((state.get("gate") or {}).get("warnings") or []),
        units=[unit_info(u) for u in project.units.values()], tickets=tickets,
        demo_check=state.get("demo_check") if isinstance(state.get("demo_check"), dict) else None,
        demo_dir=str(project.dir / (state.get("demo_check") or {}).get("folder", "")) if isinstance(
            state.get("demo_check"), dict) and (state.get("demo_check") or {}).get("folder") else "",
    )


def module_sections(project, state: dict) -> list:
    """Sections the project's modules add to the report: [{"title", "blocks"}]."""
    out = []
    for m in modules.for_project(project):
        try:
            blocks = m.report_blocks(project, state) or []
        except Exception as exc:  # noqa: BLE001 - a module must not stop the report
            blocks = [{"type": "note", "tone": "bad", "text": f"This section could not be made: {exc}"}]
        if blocks:
            out.append({"title": m.title, "blocks": blocks})
    return out


def load_run(project, run_id: str | None = None) -> dict:
    """A run record by id, or the newest one."""
    records = modules.run_records(project)
    if run_id:
        for r in records:
            if r.get("run_id") == run_id:
                return r
        path = project.runs / f"{run_id}.json"
        if path.is_file():
            return json.loads(path.read_text())
        raise ValueError(f"no run {run_id} in {project.name}")
    if not records:
        raise ValueError(f"project {project.name} has no runs yet")
    return records[0]
