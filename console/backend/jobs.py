"""Background jobs: batch runs, resumes, merges, repository set-up and Claude drafts.

Each job runs in a thread, keeps its output lines, and can be polled by the
front end. Only one batch run per project runs at a time.

Every job says how long it usually takes (expect, expect_max in seconds), what
happens when it finishes (then), and when it gives up by itself (limit), so the
console can always tell the person what is going on (see console/README.md).
"""
from __future__ import annotations

import itertools
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import factory as fx
from . import previews
from .factory import BadRequest, FACTORY_ROOT, proj

EXIT_MEANING = {0: "completed", 1: "stopped: rejected by the gate or a ticket failed",
                2: "paused for your approval", 3: "error"}

RUN_THEN = ("You can leave this page: the run carries on. When it stops, the batch page says what to do next: "
            "review a ticket that asks for it, fix one that failed, or look at the finished work and merge it.")

_ids = itertools.count(1)
_lock = threading.Lock()
_jobs: dict = {}


@dataclass
class Job:
    id: str
    kind: str
    title: str
    project: str | None = None
    status: str = "running"            # running | succeeded | failed | paused
    lines: list = field(default_factory=list)
    started: float = field(default_factory=time.time)
    finished: float | None = None
    exit_code: int | None = None
    result: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    expect: str = ""          # "usually 2 to 6 minutes"
    expect_max: int = 0       # seconds; past this the console says it is taking longer than usual
    then: str = ""            # what happens when it finishes, and what the person does next
    limit: str = ""           # when it gives up by itself
    procs: list = field(default_factory=list)   # processes it is waiting on (so it can be stopped)
    stop_requested: str = ""  # why it was asked to stop, if it was

    def log(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            self.lines.append(line)

    def view(self, since: int = 0) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "project": self.project,
            "status": self.status, "started": self.started, "finished": self.finished,
            "exit_code": self.exit_code, "exit_meaning": EXIT_MEANING.get(self.exit_code) if self.kind in
            ("run", "resume") else None,
            "lines": self.lines[since:], "line_count": len(self.lines), "result": self.result, "meta": self.meta,
            "expect": self.expect, "expect_max": self.expect_max, "then": self.then, "limit": self.limit,
        }


def get(job_id: str) -> Job:
    job = _jobs.get(job_id)
    if job is None:
        raise fx.NotFound(f"no job {job_id}")
    return job


def running(draft_id: str | None = None, project: str | None = None) -> list:
    """Jobs still running, newest first: for one draft, or for one project (including
    drafts for it), or all."""
    out = []
    for j in sorted(_jobs.values(), key=lambda j: j.started, reverse=True):
        if j.status != "running":
            continue
        if draft_id is not None and j.meta.get("draft_id") != draft_id:
            continue
        if project is not None and project not in (j.project, j.meta.get("name")):
            continue
        out.append(j)
    return out


def last_failure(draft_id: str) -> str | None:
    """Why the latest job for a draft failed (its ERROR line), if it did."""
    for j in sorted(_jobs.values(), key=lambda j: j.started, reverse=True):
        if j.meta.get("draft_id") == draft_id:
            if j.status != "failed":
                return None
            errors = [line for line in j.lines if line.startswith("ERROR:")]
            return errors[-1][len("ERROR:"):].strip() if errors else "it stopped without saying why"
    return None


def recent(limit: int = 30) -> list:
    return [j.view(len(j.lines)) | {"lines": j.lines[-3:]} for j in
            sorted(_jobs.values(), key=lambda j: j.started, reverse=True)[:limit]]


def _start(kind: str, title: str, project: str | None, work: Callable[[Job], None], meta: dict | None = None,
           expect: str = "", expect_max: int = 0, then: str = "", limit: str = "") -> Job:
    with _lock:
        if kind in ("run", "resume") and project:
            busy = [j for j in _jobs.values() if j.project == project and j.kind in ("run", "resume")
                    and j.status == "running"]
            if busy:
                raise BadRequest(f"a batch is already running for {project} (job {busy[0].id})")
        job = Job(id=str(next(_ids)), kind=kind, title=title, project=project, meta=meta or {},
                  expect=expect, expect_max=expect_max, then=then, limit=limit)
        _jobs[job.id] = job

    def target():
        try:
            work(job)
            if job.status == "running":
                job.status = "succeeded"
        except Exception as exc:  # noqa: BLE001 - reported to the user
            job.log(f"ERROR: {exc}")
            job.status = "failed"
        finally:
            if job.stop_requested:
                job.status = "failed"
                job.log(f"Stopped: {job.stop_requested}")
            job.finished = time.time()

    threading.Thread(target=target, daemon=True).start()
    return job


def _stream(job: Job, cmd: list, cwd: Path, env: dict | None = None) -> int:
    job.log("$ " + " ".join(str(c) for c in cmd))
    if job.stop_requested:
        return 3
    # Its own process group, so stopping the job also stops what it started (e.g. Claude).
    proc = subprocess.Popen([str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})},
                            start_new_session=True)
    job.procs.append(proc)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            job.lines.append(line.rstrip("\n"))
        return proc.wait()
    finally:
        job.procs.remove(proc)


def stop(job: Job, reason: str) -> None:
    """Ask a running job to stop: its processes (and theirs) are ended, and it finishes as stopped."""
    if job.status != "running":
        return
    job.stop_requested = reason
    for proc in list(job.procs):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (OSError, AttributeError):
            try:
                proc.terminate()
            except OSError:
                pass


def stop_and_wait(running_jobs: list, reason: str, timeout: float = 15) -> list:
    """Stop these jobs and wait until they have finished. Returns the ones still running."""
    for job in running_jobs:
        stop(job, reason)
    end = time.time() + timeout
    while time.time() < end and any(j.status == "running" for j in running_jobs):
        time.sleep(0.2)
    left = [j for j in running_jobs if j.status == "running"]
    for job in left:   # still going: end it for good
        for proc in list(job.procs):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, AttributeError):
                pass
    return left


# ------------------------------------------------------------------- runs

def start_run(name: str, unit: str, batch: str, builder: str | None, auth: str | None,
              small: str | None = None, anyway: bool = False) -> Job:
    project = fx.load(name)
    d = fx.batch_dir(project, unit, batch)
    if not proj.is_git_repo(project.workspace):
        raise BadRequest("the project's repository does not exist yet: create it first")
    waiting = fx.unmerged_work(project, d)
    if waiting and not anyway:
        first = waiting[0]
        raise BadRequest(f"Not started: {first['unit_name']}/{first['batch']} is built but not merged into "
                         f"{project.base_branch} ({first['what']}), so this batch would be built without it. "
                         "Reload the page: it shows what to do (merge it first, set it aside, or build anyway).")
    cmd = [sys.executable, FACTORY_ROOT / "core" / "runner" / "run_batch.py", d]
    if waiting:
        cmd += ["--build-anyway"]
    if builder:
        cmd += ["--builder", builder]
    if auth:
        cmd += ["--auth", auth]
    if small:
        cmd += ["--small-tickets", small]
    return _start("run", f"Build {unit}/{batch}", name,
                  lambda job: _finish_run(job, _stream(job, cmd, FACTORY_ROOT)),
                  {"unit": unit, "batch": batch, "builder": builder, "auth": auth,
                   "total": fx.unbuilt_tickets(project, d)}, **_run_timing(project, d, builder))


def start_resume(name: str, unit: str, batch: str, run_id: str, approve: list, builder: str | None,
                 auth: str | None, small: str | None = None) -> Job:
    project = fx.load(name)
    d = fx.batch_dir(project, unit, batch)
    cmd = [sys.executable, FACTORY_ROOT / "core" / "runner" / "run_batch.py", d, "--resume", run_id]
    for tid in approve:
        cmd += ["--approve", tid]
    if builder:
        cmd += ["--builder", builder]
    if auth:
        cmd += ["--auth", auth]
    if small:
        cmd += ["--small-tickets", small]
    title = f"Continue {unit}/{batch}" + (f", approving {', '.join(approve)}" if approve else "")

    def work(job: Job):
        # The run's code is about to change, so the app started from it stops (it starts again when the run stops).
        for what in previews.stop_for(name, "the run is continuing, so its code is changing", run_id=run_id):
            job.log(f"Stopped the app from this run ({what}) while the run continues.")
        _finish_run(job, _stream(job, cmd, FACTORY_ROOT))

    return _start("resume", title, name, work,
                  {"unit": unit, "batch": batch, "run_id": run_id, "approve": approve,
                   "total": fx.unbuilt_tickets(project, d)}, **_run_timing(project, d, builder))


def _run_timing(project, batch: Path, builder: str | None) -> dict:
    """expect/then/limit for a run of a batch."""
    if builder in ("fixture", "noop"):
        return {"expect": "a few seconds (test builder)", "expect_max": 60, "then": RUN_THEN}
    est = fx.build_estimate(project, fx.unbuilt_tickets(project, batch))
    claude = fx.config().get("builder", {}).get("claude", {})
    per_attempt = int(claude.get("timeout_seconds") or 1200) // 60
    attempts = int(fx.config().get("runner", {}).get("max_attempts") or 3)
    return {"expect": est["text"] + ". A ticket that fails its checks is tried again, which adds time",
            "expect_max": est["max_seconds"], "then": RUN_THEN,
            "limit": f"Each attempt gives up after {per_attempt} minutes, and a ticket after {attempts} attempts; "
                     "the run then stops and says why."}


def _finish_run(job: Job, code: int) -> None:
    job.exit_code = code
    if code in (0, 2):
        _start_app(job)
    job.status = {0: "succeeded", 2: "paused"}.get(code, "failed")
    job.log(f"[{EXIT_MEANING.get(code, 'finished')}]")


def _start_app(job: Job) -> None:
    """The run paused for review or completed: start the app it built, if the unit is one the console can
    run (console/backend/previews.py). Never fails the run."""
    unit, batch = job.meta.get("unit"), job.meta.get("batch")
    if not (job.project and unit and batch):
        return
    try:
        p = previews.after_run(job.project, unit, batch)
    except Exception as exc:  # noqa: BLE001 - the run itself is fine
        job.log(f"The app this run built could not be started: {exc}. Use Run it on the batch page to try again.")
        return
    if p is not None:
        job.log(f"Starting the app this run built, so you can try it: {p.url} ({p.expect}). The batch page shows "
                "when it answers.")


def start_report(name: str, run_id: str, claude: bool = True) -> Job:
    """Make a run's PDF report card again (core/report/report_card.py)."""
    project = fx.load(name)
    if not any(r.get("run_id") == run_id for r in fx.runs(project)):
        raise fx.NotFound(f"no run {run_id} in {name}")
    cmd = [sys.executable, FACTORY_ROOT / "core" / "report" / "report_card.py", project.dir, "--run", run_id]
    if not claude:
        cmd.append("--no-claude")

    def work(job: Job):
        code = _stream(job, cmd, FACTORY_ROOT)
        job.exit_code = code
        if code != 0:
            job.status = "failed"

    return _start("report", f"Report card for {run_id}", name, work, {"run_id": run_id},
                  expect="usually 1 to 3 minutes" if claude else "a few seconds", expect_max=180 if claude else 30,
                  then="When it finishes, the button to open the report card (PDF) appears here.")


def start_demo_check(name: str, run_id: str) -> Job:
    """Check a finished run's app again in Safari's engine (core/demo_check.py), then remake its report card."""
    project = fx.load(name)
    state = next((r for r in fx.runs(project) if r.get("run_id") == run_id), None)
    if state is None:
        raise fx.NotFound(f"no run {run_id} in {name}")
    if not Path(state.get("worktree") or "").is_dir():
        raise BadRequest("This run's copy of the code is not there any more, so its app cannot be started.")
    cmd = [sys.executable, FACTORY_ROOT / "core" / "demo_check.py", project.dir, "--run", run_id]

    def work(job: Job):
        job.exit_code = _stream(job, cmd, FACTORY_ROOT)

    return _start("demo-check", f"Demo check for {run_id}", name, work, {"run_id": run_id},
                  expect="usually under a minute: it builds the app, starts it and goes through the demo steps",
                  expect_max=240, then="When it finishes, the result and the screenshots appear here, and the "
                  "report card is made again with them.")


# --------------------------------------------------------------- git work

def start_merge(name: str, branch: str) -> Job:
    project = fx.load(name)
    if not branch.startswith(str(fx.config()["runner"].get("branch_prefix", "factory")) + "/"):
        raise BadRequest("only factory branches can be merged from the console")

    def work(job: Job):
        code = _stream(job, ["git", "-C", project.workspace, "-c", "user.name=Factory console",
                             "-c", "user.email=factory@localhost", "merge", "--no-edit", branch], FACTORY_ROOT)
        job.exit_code = code
        if code != 0:
            job.status = "failed"
            job.log("The merge did not complete. Resolve it in the repository, or ask for help.")
        else:
            job.log("Merged. The tickets on this branch now count as done.")

    return _start("merge", f"Merge {branch}", name, work, {"branch": branch}, expect="a few seconds",
                  expect_max=30, then="When it finishes, the tickets on this branch count as done, and the page "
                  "shows the next step.")


def start_setup(name: str) -> Job:
    project = fx.load(name)

    def work(job: Job):
        ws = project.workspace
        if proj.is_git_repo(ws):
            job.log(f"The repository already exists at {ws}")
            return
        script = project.dir / "setup_workspace.sh"
        if script.is_file() and os.access(script, os.X_OK):
            code = _stream(job, [script], project.dir)
            job.exit_code = code
            if code != 0:
                job.status = "failed"
            return
        create_workspace(project, job)

    return _start("setup", f"Create the repository for {name}", name, work, expect="a few seconds",
                  expect_max=30, then="When it finishes, the page shows the next step: building the first batch.")


def create_workspace(project: proj.Project, job: Job) -> None:
    """Make the project's git repo: copy seed/ if present, one commit on the base branch."""
    ws = project.workspace
    if ws.exists() and any(ws.iterdir()):
        raise BadRequest(f"{ws} already exists and is not empty")
    ws.mkdir(parents=True, exist_ok=True)
    seed = project.dir / "seed"
    if seed.is_dir():
        shutil.copytree(seed, ws, dirs_exist_ok=True)
    if not (ws / "README.md").exists():
        (ws / "README.md").write_text(f"# {project.name}\n\nBuilt ticket by ticket by the factory.\n")
    for args in (["init", "-q"], ["checkout", "-q", "-b", project.base_branch], ["add", "-A"],
                 ["-c", "user.name=Factory", "-c", "user.email=factory@localhost", "commit", "-q", "-m",
                  f"Start {project.name}"]):
        code = _stream(job, ["git", "-C", ws, *args], FACTORY_ROOT)
        if code != 0:
            raise BadRequest(f"git {' '.join(args)} failed")
    job.log(f"Repository created at {ws}")


def start_callable(kind: str, title: str, project: str | None, fn: Callable[[Job], dict], meta=None,
                   expect: str = "", expect_max: int = 0, then: str = "", limit: str = "") -> Job:
    def work(job: Job):
        job.result = fn(job) or {}
    return _start(kind, title, project, work, meta, expect=expect, expect_max=expect_max, then=then, limit=limit)


def open_path(path: str) -> dict:
    p = Path(path).expanduser()
    if not p.exists():
        raise fx.NotFound(f"{p} does not exist")
    if not fx.allowed_to_open(p):
        raise BadRequest("only folders inside the factory or a project repository can be opened")
    opener = "open" if sys.platform == "darwin" else ("xdg-open" if shutil.which("xdg-open") else None)
    if opener is None:
        return {"opened": False, "path": str(p)}
    subprocess.Popen([opener, str(p)])
    return {"opened": True, "path": str(p)}
