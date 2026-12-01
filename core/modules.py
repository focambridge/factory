"""Optional factory modules: extra layers that can be added to the core factory.

The core factory works on its own: a description, tickets, the gate and the
runner. A module adds a layer on top of that, for the projects that ask for it.

    modules/<name>/module.yaml     name, title, description, version, requires_api
    modules/<name>/__init__.py     defines MODULE: an instance of a FactoryModule subclass

A module is *installed* when its folder is in modules/ (config paths.modules).
A project *uses* it by listing it in its project.yaml:

    modules: [acceptance]

A project that does not list a module never sees it, so the factory behaves
exactly as it does without modules. A project that lists a module that is not
installed is refused by the gate with a clear message.

Every hook below is optional: FactoryModule's defaults do nothing. A module
overrides the ones it needs.

Tickets and the gate
    ticket_properties()                 extra top-level ticket fields (JSON Schema). Allowed only
                                        in projects that use the module.
    check_project(project)              (errors, warnings) for the whole project
    adjust_ticket(ticket, project, unit)   the effective ticket, after unit defaults (e.g. add
                                        protected paths or constraints)
    check_ticket(ticket, project, unit) Findings for one ticket

The runner
    start_run(run)                      after the run's worktree exists; may commit files.
                                        Returns a dict kept in the run record.
    check_resume(run)                   why a run cannot resume, or None
    spend_limits(run)                   [SpendLimit]; no attempt starts once one is reached
    phases(ticket, run)                 [Phase] splitting each attempt (one module per ticket)
    prompt(ctx)                         lines added to the builder's prompt
    verify(check)                       [check dict] once commands and criteria have run

Report cards (API 1.1)
    report_blocks(project, run_state)   [block] for a section of the run's PDF report card

The console (see console/backend)
    console_tab(project)                {"label": ...} for a project tab, or None
    console_view(project)               {"blocks": [...]} for that tab
    console_ticket(project, unit, ticket)   [block] shown on a ticket's page
    console_routes()                    [(method, pattern, fn)] extra API routes
    console_guide()                     Markdown for the guide page
    new_project_option()                {"label", "help"} for the new-project page, or None
    draft_start(meta)                   called when a draft that uses the module is created
    draft_prompt(mode, meta, draft_dir) lines added to Claude's drafting prompt
    draft_files()                       regexes for extra files Claude may write in a draft
    check_draft(draft_dir, project, meta)   {"ready", "errors", "warnings"}
    draft_blocks(draft_dir, meta)       [block] shown on the draft page

Telling the person what to do next (API 1.2)
    next_step(project)                  a step for the project page's "next step" banner, or None
    draft_next_step(draft_dir, meta)    a step for the draft page's banner, or None

    Every console screen answers three questions in every state: what is happening now,
    how long it takes, and what the person does next and how (console/README.md). A
    module whose layer adds a step (approve a spec, say) says so through these hooks, and
    says how long its own background jobs take (module_api.start_job's expect, then, limit).

    A step is a dict: {"title", "text", "tone" (info | good | warn | bad), "expect" (how
    long, in words), "actions": [{"label", "link"} or {"label", "method", "path", "body",
    "confirm", "disabled", "help"}] (the shape of an action block), "chip" (a short label
    for the draft page)}. See console/backend/nextstep.py. next_step
    also sets "when": "before_build" (it blocks building, e.g. a spec to approve: shown
    before any build step) or "no_work" (more work to suggest: shown only when nothing is
    left to build or merge). draft_next_step may instead return {"prefix": "Step 2 of 2"}
    to keep the console's own step and only number it.

Blocks are plain dicts the console draws (see console/web/src/components/ModuleBlocks.tsx),
so a module needs no change to the web app. Report cards draw the same blocks in
the PDF (core/report/pdf.py), apart from file editors and action buttons.

API versions: 1.0 the first; 1.1 adds report_blocks; 1.2 adds next_step, draft_next_step and the
timing arguments of module_api.start_job.

The module API
    A module uses only the hooks above, the data classes in this file, the
    functions under "The core API for modules" below, the Project and Unit
    objects they return (core/project.py), and, in its console code,
    console/backend/module_api.py. Nothing else in the factory is promised to
    stay the same. API_VERSION names this promise: a module says which version
    it was written for in module.yaml (requires_api: "1.1"); it loads when the
    major number matches and its minor number is not newer than the factory's.
    Additions raise the minor number; changes that can break a module raise the
    major number.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from core.project import Project, ProjectError, Unit, escapes, path_matches  # noqa: F401  (part of the API)

API_VERSION = "1.2"
FACTORY_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "factory_modules"
PASSING = {"pass", "manual", "skipped", "indirect"}

_modules_dir: Path = FACTORY_ROOT / "modules"
_loaded: dict = {}


class ModuleError(Exception):
    pass


# ------------------------------------------------------------ data passed to hooks

@dataclass
class Findings:
    """What a module found about one ticket. Same meaning as the gate's lists."""
    needs_info: list = field(default_factory=list)
    decompose: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


@dataclass
class SpendLimit:
    label: str          # e.g. "C1: build budget for the project"
    limit_usd: float
    spent_usd: float    # spent before this run started


@dataclass
class Phase:
    """One part of an attempt. Phases run in order on the same worktree."""
    name: str                          # short id, e.g. "tests" or "code"; logs and fixtures use it
    title: str                         # shown to the builder, e.g. "Phase 1 of 2: write the tests"
    instructions: list = field(default_factory=list)   # lines for the builder's prompt
    only_paths: list | None = None     # files changed in this phase must match one (unit-relative)
    frozen: bool = False               # files changed in earlier phases must not change
    check: Callable | None = None      # (CheckContext) -> [check dict]; a failure fails the attempt


@dataclass
class RunContext:
    """A batch run, for start_run, check_resume, spend_limits and phases."""
    project: Any
    unit: Any
    batch_dir: Path
    worktree: Path
    state: dict
    settings: Any
    git: Callable          # git(*args) -> stdout, in the worktree
    commit: Callable       # commit(message) -> sha: commits the index as the factory


@dataclass
class CheckContext:
    """One attempt at one ticket, for Phase.check and verify."""
    ticket: dict
    project: Any
    unit: Any
    run: RunContext
    worktree: Path
    unit_dir: Path
    parent: str                 # the commit the attempt started from
    changed: list               # repository paths changed so far in this attempt (staged)
    phase_changed: list         # repository paths changed in the current phase
    phase: Phase | None
    attempt: int
    log_dir: Path
    art_dir: Path
    run_command: Callable       # run_command(name, command) -> {"status", "exit_code", "log", ...}


def check(module: str, cid: str, kind: str, status: str, **extra) -> dict:
    """A check result for a ticket's evidence.

    status: pass | fail | manual | skipped. Optional extras: label (how the console
    names the kind of check, e.g. "Test passes"), detail, command, log, phase.
    """
    return {"module": module, "id": cid, "kind": kind, "status": status, **extra}


# ------------------------------------------------------------------- base class

class FactoryModule:
    name = ""
    title = ""
    description = ""
    version = ""
    dir: Path = FACTORY_ROOT

    # tickets and the gate
    def ticket_properties(self) -> dict:
        return {}

    def check_project(self, project) -> tuple:
        return [], []

    def adjust_ticket(self, ticket: dict, project, unit) -> dict:
        return ticket

    def check_ticket(self, ticket: dict, project, unit) -> Findings:
        return Findings()

    # the runner
    def start_run(self, run: RunContext) -> dict:
        return {}

    def check_resume(self, run: RunContext) -> str | None:
        return None

    def spend_limits(self, run: RunContext) -> list:
        return []

    def phases(self, ticket: dict, run: RunContext) -> list:
        return []

    def prompt(self, ctx) -> list:
        return []

    def verify(self, ctx: CheckContext) -> list:
        return []

    # report cards (API 1.1)
    def report_blocks(self, project, run_state: dict) -> list:
        return []

    # the console
    def console_tab(self, project) -> dict | None:
        return None

    def console_view(self, project) -> dict:
        return {"blocks": []}

    def console_ticket(self, project, unit, ticket: dict) -> list:
        return []

    def console_routes(self) -> list:
        return []

    def console_guide(self) -> str:
        return ""

    def new_project_option(self) -> dict | None:
        return None

    def draft_start(self, meta: dict) -> None:
        return None

    def draft_prompt(self, mode: str, meta: dict, draft_dir: Path) -> list:
        return []

    def draft_files(self) -> list:
        return []

    def check_draft(self, draft_dir: Path, project, meta: dict) -> dict:
        return {"ready": True, "errors": [], "warnings": []}

    def draft_blocks(self, draft_dir: Path, meta: dict) -> list:
        return []

    # telling the person what to do next (API 1.2)
    def next_step(self, project) -> dict | None:
        return None

    def draft_next_step(self, draft_dir: Path, meta: dict) -> dict | None:
        return None


# ---------------------------------------------------------------------- loading

def configure(modules_dir: Path) -> None:
    """Set where modules live (config paths.modules). Called when the config is applied."""
    global _modules_dir
    modules_dir = Path(modules_dir)
    if modules_dir.resolve() != _modules_dir.resolve():
        _loaded.clear()
    _modules_dir = modules_dir


def modules_dir() -> Path:
    return _modules_dir


def installed() -> list:
    """Names of the modules in the modules folder, sorted."""
    d = _modules_dir
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir()
                  if p.is_dir() and not p.name.startswith(("_", "."))
                  and (p / "module.yaml").is_file() and (p / "__init__.py").is_file())


def is_installed(name: str) -> bool:
    return name in installed()


def load(name: str) -> FactoryModule:
    """Import modules/<name> and return its MODULE. Raises ModuleError."""
    if name in _loaded:
        return _loaded[name]
    folder = _modules_dir / name
    if not is_installed(name):
        raise ModuleError(f"module {name!r} is not installed: no {folder}/module.yaml")
    try:
        info = yaml.safe_load((folder / "module.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ModuleError(f"{folder}/module.yaml: {exc}") from exc
    if not isinstance(info, dict):
        raise ModuleError(f"{folder}/module.yaml must be a YAML mapping")
    problem = api_problem(info.get("requires_api"))
    if problem:
        raise ModuleError(f"module {name!r} {problem}")
    if PACKAGE not in sys.modules:
        pkg = types.ModuleType(PACKAGE)
        pkg.__path__ = [str(_modules_dir)]
        sys.modules[PACKAGE] = pkg
    qualified = f"{PACKAGE}.{name}"
    spec = importlib.util.spec_from_file_location(qualified, folder / "__init__.py",
                                                  submodule_search_locations=[str(folder)])
    if spec is None or spec.loader is None:
        raise ModuleError(f"module {name!r} cannot be imported")
    code = importlib.util.module_from_spec(spec)
    sys.modules[qualified] = code
    try:
        spec.loader.exec_module(code)
    except Exception as exc:
        sys.modules.pop(qualified, None)
        raise ModuleError(f"module {name!r} failed to load: {type(exc).__name__}: {exc}") from exc
    module = getattr(code, "MODULE", None)
    if not isinstance(module, FactoryModule):
        raise ModuleError(f"module {name!r} does not define MODULE (a FactoryModule)")
    module.name = name
    module.title = str(info.get("title") or module.title or name)
    module.description = str(info.get("description") or module.description or "")
    module.version = str(info.get("version") or module.version or "")
    module.dir = folder
    _loaded[name] = module
    return module


def api_problem(required) -> str | None:
    """Why a module written for API version `required` cannot load here, or None."""
    if required is None:
        return f'does not say which module API it needs: add requires_api: "{API_VERSION}" to its module.yaml'
    try:
        major, minor = (int(x) for x in str(required).strip().split(".")[:2])
        have_major, have_minor = (int(x) for x in API_VERSION.split(".")[:2])
    except ValueError:
        return f"has requires_api {required!r}; expected a version such as \"{API_VERSION}\""
    if major != have_major or minor > have_minor:
        return f"needs module API {required}, but this factory provides {API_VERSION}"
    return None


def describe() -> list:
    """Installed modules for display: name, title, description, version, error."""
    out = []
    for name in installed():
        try:
            m = load(name)
            out.append({"name": name, "title": m.title, "description": m.description, "version": m.version,
                        "new_project": m.new_project_option()})
        except ModuleError as exc:
            out.append({"name": name, "title": name, "description": "", "version": "", "error": str(exc)})
    return out


def for_project(project) -> list:
    """The loaded modules a project uses, in the order it lists them. Missing ones are skipped
    here; check_project reports them."""
    out = []
    for name in getattr(project, "modules", None) or []:
        try:
            out.append(load(name))
        except ModuleError:
            continue
    return out


def problems(project) -> list:
    """Errors for modules the project lists but that cannot be used."""
    errors = []
    for name in getattr(project, "modules", None) or []:
        try:
            load(name)
        except ModuleError as exc:
            errors.append(str(exc))
    return errors


def ticket_properties(project) -> dict:
    """Extra ticket fields allowed in this project, from the modules it uses."""
    props: dict = {}
    for m in for_project(project):
        props.update(m.ticket_properties() or {})
    return props


def owner_of_property(key: str) -> str | None:
    """An installed module that defines this ticket field, for a helpful error message."""
    for name in installed():
        try:
            if key in (load(name).ticket_properties() or {}):
                return name
        except ModuleError:
            continue
    return None


# ------------------------------------------------------- the core API for modules
#
# Functions a module may call. They need the factory's config to have been
# applied (the gate, the runner and the console do that before using modules).

@dataclass
class TicketFile:
    unit: Any            # core.project.Unit
    batch: Path          # the batch folder
    path: Path           # the ticket file
    data: dict | None    # the parsed YAML, or None when it cannot be read


def load_project(project_dir: Path) -> Project:
    """Load the project in a folder (a real project or a draft). Raises ProjectError."""
    from core import project as proj
    from core.ticket_check import dor_check
    return proj.load_project(Path(project_dir), dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)


def gate_limits() -> dict:
    """The gate's limits from the config, e.g. max_acceptance_criteria."""
    from core.ticket_check import dor_check
    names = {"max_size": "MAX_SIZE", "max_acceptance_criteria": "MAX_CRITERIA",
             "max_affected_paths": "MAX_AFFECTED_PATHS", "max_files_estimate": "MAX_FILES_ESTIMATE",
             "max_components": "MAX_COMPONENTS", "max_interfaces": "MAX_INTERFACES"}
    return {key: getattr(dor_check, attr) for key, attr in names.items() if hasattr(dor_check, attr)}


def project_tickets(project: Project) -> list:
    """Every ticket file in the project, in unit, batch and file order."""
    from core import project as proj
    out = []
    for unit in project.units.values():
        for batch in unit.batches():
            for path in proj.ticket_files(batch):
                try:
                    data = yaml.safe_load(path.read_text())
                except (OSError, yaml.YAMLError):
                    data = None
                out.append(TicketFile(unit=unit, batch=batch, path=path, data=data if isinstance(data, dict) else None))
    return out


def run_records(project: Project) -> list:
    """The project's run records (runs/<run-id>.json), newest first."""
    out = []
    if project.runs.is_dir():
        for f in sorted(project.runs.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                out.append(json.loads(f.read_text()))
            except (OSError, ValueError):
                continue
    return out


def ticket_report(project: Project, ticket_id: str) -> dict | None:
    """The runner's report for a ticket's latest build (artifacts/<id>/report.json), if any."""
    try:
        return json.loads((project.artifacts / str(ticket_id) / "report.json").read_text())
    except (OSError, ValueError):
        return None


def is_merged(project: Project, ticket_id: str) -> bool:
    """Is the ticket's commit in the project's base branch (so it counts as done)?"""
    from core import project as proj
    return proj.is_git_repo(project.workspace) and bool(
        proj.merged_commit(project.workspace, project.base_branch, str(ticket_id)))


def set_project_modules(project_yaml: Path, add: list = (), remove: list = ()) -> list:
    """Add modules to, or remove them from, a project.yaml's modules list, keeping its
    comments. Returns the new list."""
    import re
    path = Path(project_yaml)
    text = path.read_text()
    current = list((yaml.safe_load(text) or {}).get("modules") or [])
    wanted = [m for m in current if m not in remove] + [m for m in add if m not in current and m not in remove]
    if wanted == current:
        return current
    block = re.compile(r"^modules:.*(\n[ \t]+-.*)*\n?", re.M)
    line = f"modules: [{', '.join(wanted)}]\n" if wanted else ""
    if block.search(text):
        text = block.sub(line, text, count=1)
    elif line:
        text = text.rstrip("\n") + "\n" + line
    path.write_text(text)
    return wanted
