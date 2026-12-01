"""The console API for modules (part of the module API, see core/modules.py).

A module's console code calls only these functions and core.modules; the rest
of console/backend may change without notice. Routes a module adds receive
(req, query, body, **path_params) and return a dict, which is sent as JSON.
Raise BadRequest (400) or NotFound (404) to refuse a request.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from . import drafts as _drafts
from . import factory as _fx
from . import jobs as _jobs
from .factory import BadRequest, NotFound  # noqa: F401  (part of the API)
from core import modules as _modules

# ------------------------------------------------------------------ projects


def load_project(name: str):
    """The project called `name` (a core.project.Project). NotFound if there is none."""
    return _fx.load(name)


def project_path(project, rel: str) -> Path:
    """A path inside the project's folder; BadRequest if `rel` would leave it."""
    return _fx.safe_child(project.dir, rel)


def module_view(project_name: str, module_name: str) -> dict:
    """The module's project tab as the console shows it (calls the module's console_view)."""
    return _fx.module_view(project_name, module_name)


def ticket_statuses(project, ticket_ids: list) -> dict:
    """ticket id -> {"status": merged | built | awaiting_approval | failed | not_built, "label": ...}."""
    ids = [str(i) for i in ticket_ids if i]
    merged = _fx._merged_ids(project, ids)
    run_states = _fx.runs(project)
    return {i: _fx.ticket_status(i, merged, run_states) for i in ids}


def set_project_modules(project, add: list = (), remove: list = ()) -> list:
    """Start or stop a project using modules (edits its project.yaml)."""
    return _modules.set_project_modules(project.source, add, remove)


# ---------------------------------------------------------------------- jobs

def start_job(title: str, project_name: str | None, work: Callable, meta: dict | None = None,
              expect: str = "", expect_max: int = 0, then: str = "", limit: str = "") -> dict:
    """Run work(job) in the background; job.log(text) adds to its output. Returns the job as
    the console shows it. work's return value becomes the job's result; a result with
    "navigate" (a console path) or "draft_id" sends the person there when it finishes.

    Say how long it usually takes (expect, e.g. "usually 2 to 6 minutes", and expect_max in
    seconds), what happens when it finishes and what the person does then (then), and when
    it gives up by itself (limit). The console shows all of them while it runs (API 1.2).
    For a Claude draft, DRAFT_TIMING has the console's own values."""
    return _jobs.start_callable("module", title, project_name, work, meta or {}, expect=expect,
                                expect_max=expect_max, then=then, limit=limit).view()


# How long a Claude draft usually takes, for start_job (API 1.2).
DRAFT_TIMING = {"expect": _fx.DRAFT_EXPECT, "expect_max": _fx.DRAFT_EXPECT_MAX, "limit": _drafts.DRAFT_LIMIT}


# -------------------------------------------------------------------- drafts

def open_draft(draft_id: str) -> tuple:
    """(draft folder, its metadata dict). NotFound if there is no such draft."""
    d = _drafts._draft_dir(draft_id)
    return d, _drafts._meta(d)


def save_draft_meta(draft_dir: Path, meta: dict) -> None:
    _drafts._save_meta(draft_dir, meta)


def recheck_draft(draft_dir: Path, meta: dict) -> dict:
    """Run the gate and the modules' draft checks again, store the result in the metadata."""
    meta["check"] = _drafts.check_draft(draft_dir)
    _drafts._save_meta(draft_dir, meta)
    return meta["check"]


def draft_detail(draft_id: str) -> dict:
    """The draft as the console shows it."""
    return _drafts.draft_detail(draft_id)


def redraft(draft_dir: Path, meta: dict, feedback: str, job, keep: tuple = ()) -> dict:
    """Ask Claude for the whole draft again with this feedback (inside a job). Files under a
    `keep` prefix stay exactly as they are. Returns the updated metadata."""
    return _drafts.redraft(draft_dir, meta, feedback, job, keep)


def start_layer_draft(project_name: str, module_name: str, notes: str, title: str, first: dict) -> dict:
    """Start a draft that adds the module's files to an existing project (Claude writes them
    from the module's draft_prompt). `first` is extra draft metadata, e.g. {"stage": ...}.
    Returns the job."""
    return _drafts.start_layer_draft(project_name, module_name, notes, title, first).view()
