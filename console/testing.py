"""Helpers for end-to-end tests of the console, for console/tests and modules' own tests.

    root = copy_factory(tmp_path / "factory", modules=["acceptance"])
    base, proc = start_console(root, fake_claude=Path(".../my_fake_claude.py"))
    status, data = call(base, "GET", "/api/projects")
    job = wait(base, data["id"])
    proc.terminate()

The copy lives in a temporary folder with its own projects/ and HOME, so the
real factory and its projects are never touched. `fake_claude` is a script that
stands in for `claude -p --output-format json`: it reads the prompt on stdin and
prints a result envelope (see console/tests/fake_claude.py).
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parents[1]
CORE_PARTS = ("config", "core", "schema", "templates", "console", "requirements.txt")
IGNORE = ("node_modules", "__pycache__", ".pytest_cache", ".DS_Store")


def copy_factory(dest: Path, modules: list | tuple = (), fixtures: bool = True) -> Path:
    """Copy the core factory to dest, with only the named modules. Returns dest."""
    dest = Path(dest)
    ignore = shutil.ignore_patterns(*IGNORE, *(() if fixtures else ("fixture_project",)))
    for name in CORE_PARTS:
        src = FACTORY_ROOT / name
        if src.is_dir():
            shutil.copytree(src, dest / name, ignore=ignore)
        elif src.is_file():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / name)
    for name in modules:
        shutil.copytree(FACTORY_ROOT / "modules" / name, dest / "modules" / name, ignore=ignore)
    (dest / "projects").mkdir(parents=True, exist_ok=True)
    return dest


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_console(root: Path, fake_claude: Path, home: Path | None = None, env: dict | None = None) -> tuple:
    """Start the console on a free port. Returns (base URL, process). `env` adds environment
    variables, e.g. FACTORY_REPORT_FAKE_CLAUDE for a stand-in that writes report narratives."""
    home = Path(home or Path(root) / "home")
    home.mkdir(parents=True, exist_ok=True)
    port = free_port()
    env = {**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(fake_claude), "HOME": str(home),
           "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    proc = subprocess.Popen([sys.executable, str(Path(root) / "console" / "server.py"), "--no-browser",
                             "--port", str(port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/config")
            break
        except OSError:
            if proc.poll() is not None:
                raise RuntimeError("the console did not start:\n" + proc.stdout.read().decode(errors="replace"))
            time.sleep(0.1)
    return base, proc


def call(base: str, method: str, path: str, body=None) -> tuple:
    """(HTTP status, parsed JSON) for one API call."""
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait(base: str, job_id: str, timeout: float = 90) -> dict:
    """Poll a background job until it finishes; returns it."""
    end = time.time() + timeout
    while time.time() < end:
        _, job = call(base, "GET", f"/api/jobs/{job_id}")
        if job["status"] != "running":
            return job
        time.sleep(0.3)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")
