"""Running what a project built, on this computer: the console's "Run it" panel.

A unit says how it runs in its unit.yaml:

    serve:
      command: npm run preview -- --port {port} --strictPort --host 127.0.0.1
      build: true          # the unit's build command first (the default); false: nothing; or a command
      port: 4173           # first port to try; the next free one is used
      path: /              # the page to open
      wait_seconds: 90     # how long it may take to answer once started

Without serve:, a Vite app (a package.json whose preview or dev script uses vite) runs anyway: its
build, then vite preview (or its dev server when it has no preview script). Anything else gets a
plain explanation of how to add serve:.

A preview runs one unit from one copy of its code: a run's worktree (what that run built, before
it is merged) or the project's repository (what is merged). Its steps: the unit's install command
when node_modules is missing, the build, then the command. The console waits until the page
answers, then shows its address. PORT is set to the chosen port, and the runner's rules apply:
cloud and Claude credentials are removed from the environment, and forbidden commands are refused.

When a run started from the console pauses for review or completes, the app it built starts by
itself (previews.auto_start in config/factory.yaml), so the review and merge steps can say where to
try it.

Previews are not jobs: they keep running until they are stopped and never hold up a build. They stop
when the console stops, when their run continues (resume), when the project is deleted, and when
another copy of the same unit starts. Any still running after the console was killed outright are
stopped the next time it starts (work/previews/running.json).
"""
from __future__ import annotations

import collections
import itertools
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

from . import factory as fx
from .factory import BadRequest, FACTORY_ROOT, NotFound, proj

OPEN_BROWSER = True       # server.py --no-browser turns this off
DEFAULT_PORT = 4173
PORT_TRIES = 40
# Each project's unit gets a port of its own from here up, kept for good and never given to another project,
# even after it is deleted. A browser keeps service workers, saved data and caches per address, so apps that
# shared one port leaked into each other (a deleted app's offline cache answering for a new project).
HOME_PORT_BASE = 4300
DEMO_PORT_BASE = 5400     # each demo gets a web address of its own from here up (see fresh_port)
KEEP = 30                 # finished apps remembered (so a failure stays visible)
VITE = {
    "preview": ("npm run preview -- --port {port} --strictPort --host 127.0.0.1", 4173, True,
                "a Vite app: the console builds it, then serves the build with vite preview"),
    "dev": ("npm run dev -- --port {port} --strictPort --host 127.0.0.1", 5173, False,
            "a Vite app with no preview script: the console starts its dev server"),
}
SERVE_EXAMPLE = "serve:\n  command: npm start\n  # build: true    # the unit's build command runs first (the default)\n  # port: 4173"
STEP_WORDS = {"install": "Installing its packages", "build": "Building it"}
STEP_ADVICE = {
    "install": "Its last lines are below. Often a package cannot be downloaded (check the internet connection) or "
               "the Node version is too old. Fix that, then press Try again.",
    "build": "Its last lines are below; they usually name the file and line that does not build. A run's own "
             "checks build it too, so this is most likely in code not yet checked (for example the merged work). "
             "Fix it, or run another copy (for example the latest run), then press Try again.",
}
LIVE = ("preparing", "starting", "running")

_ids = itertools.count(1)
_lock = threading.RLock()
_previews: dict = {}
_no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class Preview:
    id: str
    project: str
    unit: str                 # the unit's name
    unit_label: str           # services/<name>
    source: str               # "main" or a run id
    source_label: str
    cwd: Path
    steps: list               # [{"name", "command"}] before the app starts
    command: str              # the app's command, with the port filled in
    port: int
    url: str
    auto: bool = False        # started by the console after a run, not by the person
    open_browser: bool = False
    wait_seconds: int = 90
    step_timeout: int = 600
    status: str = "preparing"  # preparing | starting | running | stopped | failed
    phase: str = ""            # what it is doing now, in words
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=400))
    started: float = field(default_factory=time.time)
    ready: float | None = None
    finished: float | None = None
    problem: str = ""          # why it failed, in plain words
    advice: str = ""           # what to do about it
    stop_reason: str = ""
    expect: str = ""
    expect_max: int = 0
    proc: subprocess.Popen | None = None
    proc_started: str = ""     # the process's start time (ps lstart), to recognise it later
    full_screen: bool = False  # a demo: open it in a new Safari window, full screen
    note: str = ""             # something to tell the person, e.g. how to go full screen by hand

    @property
    def live(self) -> bool:
        return self.status in LIVE

    def then(self) -> str:
        if self.status in ("preparing", "starting"):
            opens = " and it opens in your browser" if self.open_browser else ""
            return (f"When it answers, its address appears here{opens}. It keeps running until you press Stop or "
                    "the console stops.")
        if self.status == "running" and self.full_screen:
            return ("It keeps running until you press Stop or the console stops. Start again makes a fresh copy of "
                    "the merged work, with fresh demo data, on a new address.")
        if self.status == "running":
            return ("It keeps running until you press Stop, start another copy of this unit, or stop the console. "
                    "To see later changes to the code, press Restart: it builds again.")
        if self.status == "failed":
            return self.advice
        return "Press Run it to start it again."

    def view(self, lines: int = 60) -> dict:
        return {
            "id": self.id, "project": self.project, "unit": self.unit, "unit_label": self.unit_label,
            "source": self.source, "source_label": self.source_label, "cwd": str(self.cwd),
            "steps": self.steps, "command": self.command, "port": self.port, "url": self.url, "auto": self.auto,
            "status": self.status, "phase": self.phase, "started": self.started, "ready": self.ready,
            "finished": self.finished, "problem": self.problem, "advice": self.advice,
            "stop_reason": self.stop_reason, "expect": self.expect, "expect_max": self.expect_max,
            "wait_seconds": self.wait_seconds, "then": self.then(), "lines": list(self.lines)[-lines:] if lines else [],
            "full_screen": self.full_screen, "note": self.note,
        }


def _osascript(*lines: str) -> bool:
    try:
        args = ["osascript"]
        for line in lines:
            args += ["-e", line]
        return subprocess.run(args, capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


FULL_SCREEN_BY_HAND = ("Safari is open on the demo. To make it full screen, press Control-Command-F in Safari. "
                       "(For the console to do it for you, allow Terminal under System Settings > Privacy & "
                       "Security > Accessibility, then press Open in Safari again.)")


def open_full_screen(url: str) -> str:
    """Open url in a new Safari window and make that window full screen (for demos). Returns what the
    person needs to do by hand when that is not possible, or "" when it worked."""
    name = settings()["browser"]
    if sys.platform != "darwin" or (name or "").lower() != "safari":
        open_in_browser(url)
        return "" if sys.platform != "darwin" else f"The demo opened in {name or 'your browser'}. Full screen is " \
            "done for you in Safari only (previews.browser in config/factory.yaml)."
    # A new window, so the demo does not share one with other tabs (Safari asks once whether Terminal may
    # control it). Then full screen, through System Events (needs Accessibility for Terminal).
    if not _osascript('tell application "Safari"', "activate", f'make new document with properties {{URL:"{url}"}}',
                      "end tell"):
        open_in_browser(url)
    time.sleep(1.5)
    if _osascript('tell application "System Events" to tell process "Safari"',
                  'set value of attribute "AXFullScreen" of front window to true', "end tell"):
        return ""
    return FULL_SCREEN_BY_HAND


def open_in_browser(url: str) -> None:
    """Open the app in the browser previews.browser names (Safari by default, for demos on this Mac), or in the
    computer's default browser when that one cannot be opened."""
    name = settings()["browser"]
    try:
        if name and sys.platform == "darwin":
            if subprocess.run(["open", "-a", name, url], capture_output=True, timeout=15).returncode == 0:
                return
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - opening a browser is a convenience
        pass


# ------------------------------------------------------------------ settings

def settings() -> dict:
    c = fx.config().get("previews") or {}
    return {"auto_start": bool(c.get("auto_start", True)), "open_browser": bool(c.get("open_browser", True)),
            "browser": str(c.get("browser", "Safari") or ""),
            "wait_seconds": int(c.get("wait_seconds") or 90)}


def _runner():
    """The runner's settings (environment rules, forbidden commands, step timeout)."""
    from core.runner import run_batch   # imported here: the console starts without loading the runner
    return run_batch, run_batch.load_settings(fx.config(), FACTORY_ROOT)


def _env(port: int) -> dict:
    run_batch, rs = _runner()
    env = run_batch.command_env(rs)
    env.update(PORT=str(port), BROWSER="none", FORCE_COLOR="0", NO_COLOR="1")
    return env


def _state_file() -> Path:
    work = proj.resolve(FACTORY_ROOT, fx.config()["paths"].get("worktrees", "work/worktrees")).parent
    return work / "previews" / "running.json"


# ------------------------------------------------------------ what can run

def _package(code_dir: Path) -> dict:
    try:
        data = json.loads((code_dir / "package.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _installed(code_dir: Path) -> bool:
    """Its packages are installed: node_modules is there and, for npm, its install finished (npm writes
    node_modules/.package-lock.json last, so an install that was stopped half way is done again) after the
    last change to package-lock.json (so packages added since are installed)."""
    modules = code_dir / "node_modules"
    if not modules.is_dir():
        return False
    lock = code_dir / "package-lock.json"
    if lock.is_file():
        done = modules / ".package-lock.json"
        return done.is_file() and done.stat().st_mtime >= lock.stat().st_mtime
    return True


def not_runnable(unit: proj.Unit) -> str:
    return (f"The console does not know how to start {unit.label}: its unit.yaml has no serve: setting, and it is "
            "not a Vite app. If it is something you open in a browser, add serve: to its unit.yaml (on the "
            "Settings tab) with the command that starts it. The console sets PORT, and puts the port it chose "
            "wherever the command says {port}.")


def plan(unit: proj.Unit, code_dir: Path) -> dict:
    """What Run it does for this unit from this copy of its code, or why it cannot."""
    out = {"can_run": False, "why_not": "", "reason": "", "how": "", "steps": [], "command": "", "port": DEFAULT_PORT,
           "path": "/", "wait_seconds": None, "expect": ""}
    if not code_dir.is_dir():
        out["why_not"] = (f"There is no code for {unit.label} in this copy yet. Build a batch first: then you can run "
                          "it from the run's copy, or from the merged work once you merge it.")
        out["reason"] = "no_code"
        return out
    commands = unit.defaults.get("commands") or {}
    scripts = _package(code_dir).get("scripts") or {}
    scripts = scripts if isinstance(scripts, dict) else {}
    if unit.serve:
        serve = unit.serve
        command, build = serve["command"], serve.get("build", True)
        port, path = int(serve.get("port") or DEFAULT_PORT), serve.get("path") or "/"
        out["port_fixed"] = bool(serve.get("port"))
        out["how"] = "as its unit.yaml says (serve:)"
        out["wait_seconds"] = serve.get("wait_seconds")
    else:
        kind = next((k for k in ("preview", "dev") if "vite" in str(scripts.get(k, ""))), None)
        if kind is None:
            out["why_not"], out["reason"] = not_runnable(unit), "not_an_app"
            return out
        command, port, build, out["how"] = VITE[kind]
        path = "/"
    steps = []
    if (code_dir / "package.json").is_file() and not _installed(code_dir):
        steps.append({"name": "install", "command": str(commands.get("install") or "npm install --no-audit --no-fund")})
    if build:
        b = build if isinstance(build, str) else commands.get("build") or ("npm run build" if "build" in scripts else None)
        if b:
            steps.append({"name": "build", "command": str(b)})
    names = [s["name"] for s in steps]
    out.update(can_run=True, steps=steps, command=command, port=port, path=path,
               expect=("usually 1 to 3 minutes: it installs its packages first" if "install" in names else
                       "usually under a minute: it builds first" if "build" in names else "a few seconds"))
    return out


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


RUN_WORDS = {"paused": "paused for your review", "completed": "finished", "failed": "stopped at a failed ticket"}


def demo_copy(name: str) -> Path:
    """The fresh copy of the merged work that demos run from (console/backend/demo.py makes it)."""
    return FACTORY_ROOT / "work" / "demos" / name


def sources(project: proj.Project, unit: proj.Unit, include_demo: bool = False) -> list:
    """Copies of the unit's code that can be run: each unmerged run whose worktree is still there (newest
    first), then the project's repository (and, for a demo, the demo copy)."""
    out = []
    ws = project.workspace
    ready = proj.is_git_repo(ws)
    unmerged = set()
    if ready:
        unmerged = set(_git(ws, "branch", "--no-merged", project.base_branch, "--format=%(refname:short)").split())
    for state in fx.runs(project):
        if state.get("unit") != unit.label or state.get("status") not in RUN_WORDS:
            continue
        wt = state.get("worktree")
        if not wt or not Path(wt).is_dir() or state.get("branch") not in unmerged:
            continue
        out.append({"source": state["run_id"], "run": state["run_id"], "status": state["status"],
                    "label": f"run {state['run_id']} ({RUN_WORDS[state['status']]}, not merged)",
                    "dir": Path(wt) / (state.get("unit_path") or unit.path)})
    if ready:
        branch = _git(ws, "branch", "--show-current") or project.base_branch
        label = (f"the merged work ({branch})" if branch == project.base_branch
                 else f"your repository (on branch {branch})")
        out.append({"source": "main", "run": None, "status": None, "label": label, "dir": unit.repo_dir(ws)})
    if include_demo and demo_copy(project.name).is_dir():
        out.append({"source": "demo", "run": None, "status": None,
                    "label": f"a fresh copy of the merged work ({project.base_branch}), made for this demo",
                    "dir": unit.repo_dir(demo_copy(project.name))})
    return out


# ------------------------------------------------------------------- ports

def _ports_file() -> Path:
    return _state_file().with_name("ports.json")


def _port_book() -> dict:
    try:
        data = json.loads(_ports_file().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def home_port(project: str, unit: str) -> int:
    """The port this project's unit always runs on (its own web address). Given once, kept for good."""
    key = f"{project}/{unit}"
    with _lock:
        book = _port_book()
        if isinstance(book.get(key), int):
            return book[key]
        used = {v for v in book.values() if isinstance(v, int)}
        port = HOME_PORT_BASE
        while port in used:
            port += 1
        book[key] = port
        try:
            _ports_file().parent.mkdir(parents=True, exist_ok=True)
            _ports_file().write_text(json.dumps(book, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass
        return port


def fresh_port(project: str, unit: str) -> int:
    """A web address no app has used before, for one demo: the browser has no saved data, offline cache
    or service worker there, so the demo starts from the app's own demo data. Booked for good."""
    with _lock:
        book = _port_book()
        used = {v for v in book.values() if isinstance(v, int)}
        port = max([DEMO_PORT_BASE - 1] + [v for v in used if v >= DEMO_PORT_BASE]) + 1
    port = pick_port(port, used)
    with _lock:
        book = _port_book()
        book[f"{project}/{unit} demo {time.strftime('%Y%m%d-%H%M%S')}-{port}"] = port
        try:
            _ports_file().parent.mkdir(parents=True, exist_ok=True)
            _ports_file().write_text(json.dumps(book, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass
    return port


def retire_ports(project: str) -> None:
    """A deleted project's ports stay taken, under a retired name, so a new project (even one with the same
    name) never gets the address where the old one's pages, saved data or offline cache may linger."""
    with _lock:
        book = _port_book()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        changed = False
        for key in [k for k in book if k.startswith(f"{project}/")]:
            book[f"{key} (deleted {stamp})"] = book.pop(key)
            changed = True
        if changed:
            try:
                _ports_file().write_text(json.dumps(book, indent=1, sort_keys=True) + "\n")
            except OSError:
                pass


def _others_ports(project: str, unit: str) -> set:
    return {v for k, v in _port_book().items() if isinstance(v, int) and k != f"{project}/{unit}"}


def _port_taken(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            pass
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
    except OSError:
        return True
    return False


def pick_port(first: int, reserved: set | frozenset = frozenset()) -> int:
    """The first free port from `first`, skipping ports given to other projects (`reserved`)."""
    with _lock:
        ours = {p.port for p in _previews.values() if p.live}
    for port in range(first, min(first + PORT_TRIES, 65536)):
        if port not in ours and port not in reserved and not _port_taken(port):
            return port
    raise BadRequest(f"No free port between {first} and {first + PORT_TRIES - 1}. Stop some of the apps running on "
                     "this computer, or set serve.port to another number in the unit's unit.yaml.")


def _answers(url: str) -> bool:
    try:
        with _no_proxy.open(url, timeout=2):
            return True
    except urllib.error.HTTPError:
        return True          # it answered, even if not with 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


# --------------------------------------------------------------- processes

def _ps_started(pid: int) -> str:
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _popen(p: Preview, command: str, env: dict) -> subprocess.Popen:
    p.lines.append(f"$ {command}")
    # Its own process group, so stopping it also stops what it started (npm starts node, and so on).
    proc = subprocess.Popen(command, shell=True, cwd=p.cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", bufsize=1, start_new_session=True)
    p.proc = proc
    if p.stop_reason:       # stopped while this was starting
        _end(proc)
        return proc
    p.proc_started = _ps_started(proc.pid)
    _save_running()
    return proc


def _read(p: Preview, proc: subprocess.Popen) -> None:
    assert proc.stdout is not None
    for line in proc.stdout:
        p.lines.append(line.rstrip("\n"))


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (OSError, AttributeError):
        try:
            proc.send_signal(sig)
        except OSError:
            pass


def _end(proc: subprocess.Popen | None, wait: float = 5) -> None:
    """Stop a process and everything it started."""
    if proc is None or proc.poll() is not None:
        if proc is not None:
            _signal_group(proc, signal.SIGTERM)   # children may outlive the shell
        return
    _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGKILL)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _save_running() -> None:
    with _lock:
        rows = [{"pid": p.proc.pid, "started": p.proc_started, "port": p.port, "project": p.project,
                 "unit": p.unit, "command": p.command} for p in _previews.values()
                if p.live and p.proc is not None and p.proc.poll() is None and p.proc_started]
    try:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(rows, indent=1) + "\n")
    except (OSError, KeyError):
        pass


def clean_leftovers() -> list:
    """Stop apps an earlier console started and left running (it was killed outright). Each is checked
    by its process's start time, so a process that merely reuses the number is left alone."""
    try:
        rows = json.loads(_state_file().read_text())
    except (OSError, ValueError, KeyError):
        return []
    stopped = []
    for row in rows if isinstance(rows, list) else []:
        try:
            pid = int(row["pid"])
        except (KeyError, TypeError, ValueError):
            continue
        if row.get("started") and _ps_started(pid) == row["started"]:
            try:
                os.killpg(pid, signal.SIGTERM)
                stopped.append(f"{row.get('project')}/{row.get('unit')} on port {row.get('port')}")
            except OSError:
                pass
    try:
        _state_file().write_text("[]\n")
    except OSError:
        pass
    return stopped


# -------------------------------------------------------------------- work

def _set(p: Preview, **changes) -> bool:
    """Change a preview unless it has been stopped. True if changed."""
    with _lock:
        if p.stop_reason:
            return False
        for k, v in changes.items():
            setattr(p, k, v)
        return True


def _fail(p: Preview, problem: str, advice: str) -> None:
    if _set(p, status="failed", phase="", problem=problem, advice=advice, finished=time.time()):
        _end(p.proc)
    _save_running()


def _work(p: Preview, env: dict) -> None:
    try:
        for s in p.steps:
            if not _set(p, phase=f"{STEP_WORDS.get(s['name'], s['name'])} ({s['command']})"):
                return
            proc = _popen(p, s["command"], env)
            timer = threading.Timer(p.step_timeout, lambda pr=proc: _end(pr))
            timer.start()
            try:
                _read(p, proc)
                code = proc.wait()
            finally:
                timer.cancel()
            if p.stop_reason:
                return
            if code != 0:
                took = "it took longer than the runner allows" if code < 0 else f"exit code {code}"
                return _fail(p, f"{STEP_WORDS.get(s['name'], s['name'])} failed ({took}): {s['command']}",
                             STEP_ADVICE.get(s["name"], "Its last lines are below. Fix the cause, then press Try again."))
        if not _set(p, status="starting", phase=f"Starting it ({p.command}) and waiting for it to answer"):
            return
        proc = _popen(p, p.command, env)
        threading.Thread(target=_read, args=(p, proc), daemon=True).start()
        end = time.time() + p.wait_seconds
        while True:
            if p.stop_reason:
                return
            code = proc.poll()
            if code is not None:
                return _fail(p, f"The app stopped before it answered (exit code {code}).",
                             "Its last lines are below and usually say why: a port already in use, a missing "
                             "build, or an error in the code. Fix it, then press Try again.")
            if _answers(p.url):
                break
            if time.time() > end:
                return _fail(p, f"It did not answer at {p.url} within {p.wait_seconds} seconds, so it was stopped.",
                             "Check its last lines below. If it is just slow to start, set serve.wait_seconds in "
                             "the unit's unit.yaml; if it listens on another port, make its command use {port}.")
            time.sleep(0.4)
        if not _set(p, status="running", phase="", ready=time.time()):
            return
        p.lines.append(f"Running at {p.url}")
        if p.open_browser and OPEN_BROWSER:
            if p.full_screen:
                told = open_full_screen(p.url)
                if told:
                    p.note = (p.note + " " + told).strip()
            else:
                open_in_browser(p.url)
        code = proc.wait()
        if not p.stop_reason:
            _fail(p, f"The app stopped by itself (exit code {code}).",
                  "Its last lines below say why. Press Try again to start it again.")
    except Exception as exc:  # noqa: BLE001 - shown to the person
        _fail(p, f"It could not be started: {type(exc).__name__}: {exc}",
              "Check the serve: setting in the unit's unit.yaml, then press Try again.")


# --------------------------------------------------------------------- API

def get(preview_id: str) -> Preview:
    p = _previews.get(preview_id)
    if p is None:
        raise NotFound(f"no app {preview_id}")
    return p


def all_previews() -> list:
    with _lock:
        return sorted(_previews.values(), key=lambda p: p.started, reverse=True)


def current(name: str, unit_name: str) -> Preview | None:
    """The unit's preview that is running, or else the latest one (so a failure stays visible)."""
    mine = [p for p in all_previews() if p.project == name and p.unit == unit_name]
    return next((p for p in mine if p.live), mine[0] if mine else None)


def start(name: str, unit_name: str, source: str, auto: bool = False) -> Preview:
    """Start the unit's app from this copy of its code. Another copy of the same unit is stopped first.
    source "demo" runs the demo copy on a fresh web address and opens it full screen (see demo.py)."""
    project = fx.load(name)
    unit = project.units.get(unit_name)
    if unit is None:
        raise NotFound(f"no unit {unit_name!r} in {name}")
    src = next((s for s in sources(project, unit, include_demo=source == "demo") if s["source"] == source), None)
    if src is None:
        raise NotFound(f"There is no copy of {unit.label} to run from {source}: it may have been merged, or its "
                       "working copy removed. Reload the page to see what can run.")
    pl = plan(unit, src["dir"])
    if not pl["can_run"]:
        raise BadRequest(pl["why_not"])
    run_batch, rs = _runner()
    for command in [s["command"] for s in pl["steps"]] + [pl["command"]]:
        blocked = run_batch.policy_block(command, rs)
        if blocked:
            raise BadRequest(f"{command} is not allowed: it matches runner.forbidden_commands in config/factory.yaml "
                             f"({blocked}). Change the serve: setting in the unit's unit.yaml.")
    for old in [p for p in all_previews() if p.project == name and p.unit == unit.name and p.live]:
        stop(old, "another copy of this unit was started")
    if pl.get("port_fixed"):
        port = pick_port(pl["port"])
    elif source == "demo":
        port = fresh_port(name, unit.name)
    else:
        port = pick_port(home_port(name, unit.name), _others_ports(name, unit.name))
    cfg = settings()
    names = [s["name"] for s in pl["steps"]]
    wait = int(pl.get("wait_seconds") or cfg["wait_seconds"])
    p = Preview(id=str(next(_ids)), project=name, unit=unit.name, unit_label=unit.label, source=source,
                source_label=src["label"], cwd=src["dir"], steps=pl["steps"],
                command=pl["command"].replace("{port}", str(port)), port=port,
                url=f"http://localhost:{port}{pl['path']}", auto=auto, open_browser=cfg["open_browser"] and not auto,
                wait_seconds=wait, step_timeout=rs.command_timeout, expect=pl["expect"],
                expect_max=(240 if "install" in names else 90 if "build" in names else 30) + wait,
                full_screen=source == "demo")
    if source == "demo" and pl.get("port_fixed"):
        p.note = (f"This app always runs on port {port} (serve.port in its unit.yaml), so anything the browser saved "
                  "in an earlier demo is still there: use the app's own Reset demo before you start.")
    with _lock:
        _previews[p.id] = p
        done = sorted((x for x in _previews.values() if not x.live), key=lambda x: x.started)
        for x in done[:-KEEP]:          # forget the oldest finished ones
            _previews.pop(x.id, None)
    env = _env(port)
    threading.Thread(target=_work, args=(p, env), daemon=True).start()
    return p


def restart(preview_id: str) -> Preview:
    p = get(preview_id)
    if p.source == "demo":   # a demo starts again from a fresh copy, on a fresh address
        from . import demo
        return demo.start(p.project, p.unit)
    return start(p.project, p.unit, p.source, auto=False)


def stop(p: Preview, reason: str = "you stopped it") -> Preview:
    with _lock:
        if not p.live:
            return p
        p.stop_reason = reason
        p.status, p.phase, p.finished = "stopped", "", time.time()
    _end(p.proc)
    p.lines.append(f"Stopped: {reason}")
    _save_running()
    return p


def stop_for(name: str, reason: str, run_id: str | None = None, unit_name: str | None = None) -> list:
    """Stop a project's running apps (only those from one run, or of one unit). Returns what was stopped."""
    hit = [p for p in all_previews() if p.live and p.project == name
           and (run_id is None or p.source == run_id) and (unit_name is None or p.unit == unit_name)]
    for p in hit:
        stop(p, reason)
    return [f"{p.unit_label} from {p.source_label}" for p in hit]


def stop_all(reason: str = "the console stopped") -> int:
    """Stop every running app (when the console stops): all at once, then wait for them."""
    live = [p for p in all_previews() if p.live]
    with _lock:
        for p in live:
            p.stop_reason = reason
            p.status, p.phase, p.finished = "stopped", "", time.time()
    for p in live:
        if p.proc is not None:
            _signal_group(p.proc, signal.SIGTERM)
    end = time.time() + 5
    for p in live:
        if p.proc is not None:
            try:
                p.proc.wait(timeout=max(0.1, end - time.time()))
            except subprocess.TimeoutExpired:
                _signal_group(p.proc, signal.SIGKILL)
    _save_running()
    return len(live)


def after_run(name: str, unit_name: str, batch: str) -> Preview | None:
    """A run started from the console has stopped: if it paused for review or completed, start the app it
    built so the person can try it (previews.auto_start). None when there is nothing to start."""
    if not settings()["auto_start"]:
        return None
    project = fx.load(name)
    unit = project.units.get(unit_name)
    if unit is None:
        return None
    d = fx.batch_dir(project, unit_name, batch).resolve()
    state = next((s for s in fx.runs(project) if Path(s.get("batch", "")).resolve() == d), None)
    if not state or state.get("status") not in ("paused", "completed"):
        return None
    src = next((s for s in sources(project, unit) if s["source"] == state.get("run_id")), None)
    if src is None or not plan(unit, src["dir"])["can_run"]:
        return None
    return start(name, unit_name, state["run_id"], auto=True)


def project_view(name: str) -> dict:
    """What can run in this project, from which copies of the code, and what is running now."""
    project = fx.load(name)
    units = []
    for unit in project.units.values():
        found = []
        for s in sources(project, unit):
            pl = plan(unit, s["dir"])
            found.append({"source": s["source"], "run": s["run"], "status": s["status"], "label": s["label"],
                          "dir": str(s["dir"]), **pl})
        cur = current(name, unit.name)
        units.append({"unit": unit.name, "label": unit.label, "has_serve": bool(unit.serve), "sources": found,
                      "preview": cur.view() if cur else None})
    return {"project": name, "units": units, "settings": settings(), "example": SERVE_EXAMPLE}


def for_run(name: str, unit_name: str, run_id: str) -> dict | None:
    """For the next-step banner: this run's app (its preview, if any) and whether it can run. None when the
    run's copy of the unit is not something the console can start."""
    project = fx.load(name)
    unit = project.units.get(unit_name)
    if unit is None:
        return None
    src = next((s for s in sources(project, unit) if s["source"] == run_id), None)
    if src is None or not plan(unit, src["dir"])["can_run"]:
        return None
    cur = current(name, unit_name)
    return {"preview": cur.view(0) if cur and cur.source == run_id and cur.live else None, "can_run": True}
