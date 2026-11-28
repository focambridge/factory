"""Optional factory modules: extra layers that can be added to the core factory.

The core factory works on its own: a description, tickets, the gate and the
runner. A module adds a layer on top of that, for the projects that ask for it.

    modules/<name>/module.yaml     name, title, description, version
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

Blocks are plain dicts the console draws (see console/web/src/components/ModuleBlocks.tsx),
so a module needs no change to the web app.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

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
    """A check result. status: pass | fail | manual | skipped."""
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
