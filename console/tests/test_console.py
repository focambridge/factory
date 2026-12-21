"""End-to-end tests for the console API.

Each test session copies the factory into a temporary folder, starts the console
there on a free port with a stand-in for Claude (fake_claude.py), and talks to
it over HTTP. Your real projects are never touched.

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests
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

import pytest

FACTORY = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture(scope="session")
def console(tmp_path_factory):
    root = tmp_path_factory.mktemp("factory")
    for name in ("config", "core", "schema", "templates", "console", "requirements.txt"):
        src = FACTORY / name
        if src.is_dir():
            shutil.copytree(src, root / name, ignore=shutil.ignore_patterns("node_modules", "__pycache__"))
        else:
            shutil.copy2(src, root / name)
    (root / "projects").mkdir()
    shutil.copytree(Path(__file__).with_name("fixture_project") / "demo", root / "projects" / "demo")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(FAKE), "HOME": str(root / "home")}
    (root / "home").mkdir()
    proc = subprocess.Popen([sys.executable, str(root / "console" / "server.py"), "--no-browser", "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/api/config")
            break
        except OSError:
            time.sleep(0.1)
    yield base, root
    proc.terminate()


def call(base, method, path, body=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait(base, job_id, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        _, job = call(base, "GET", f"/api/jobs/{job_id}")
        if job["status"] != "running":
            return job
        time.sleep(0.3)
    raise AssertionError("job did not finish")


def test_lists_projects(console):
    base, _ = console
    status, projects = call(base, "GET", "/api/projects")
    assert status == 200
    assert [p["name"] for p in projects] == ["demo"]
    assert projects[0]["ticket_count"] == 3


def test_ticket_detail_and_gate(console):
    base, _ = console
    status, t = call(base, "GET", "/api/projects/demo/units/calc/batches/batch-1/tickets/001-subtract.yaml")
    assert status == 200 and t["check"]["verdict"] == "READY"
    assert t["effective"]["technical"]["commands"]["test"] == "python -m pytest -q"


def test_edit_ticket_reruns_gate(console):
    base, root = console
    path = "/api/projects/demo/units/calc/batches/batch-1/tickets/003-value-range.yaml"
    _, t = call(base, "GET", path)
    status, saved = call(base, "PUT", path, {"raw": t["raw"].replace("estimate: XS", "estimate: XL")})
    assert status == 200 and saved["check"]["verdict"] == "DECOMPOSE"
    call(base, "PUT", path, {"raw": t["raw"]})
    status, bad = call(base, "PUT", path, {"raw": "id: [unclosed"})
    assert status == 400


def test_path_traversal_refused(console):
    base, _ = console
    status, _ = call(base, "GET", "/api/projects/demo/file?path=../../config/factory.yaml")
    assert status == 400


def next_step(base, project="demo"):
    status, step = call(base, "GET", f"/api/projects/{project}/next")
    assert status == 200, step
    assert set(step) >= {"title", "text", "tone", "actions", "expect", "job"}
    return step


def test_build_approve_merge(console):
    """The whole build, with the next-step banner at every stage: it always names the next thing to
    do, the button that does it, and how long it takes."""
    base, _ = console
    step = next_step(base)
    assert step["title"] == "Create the project's repository" and step["expect"] == "a few seconds"
    assert step["actions"][0]["path"] == "/api/projects/demo/setup"
    _, project = call(base, "GET", "/api/projects/demo")
    assert project["next_step"]["title"] == step["title"]
    started = call(base, "POST", "/api/projects/demo/setup")[1]
    assert started["expect"] == "a few seconds" and "next step" in started["then"]
    job = wait(base, started["id"])
    assert job["status"] == "succeeded"

    step = next_step(base)
    assert step["title"] == "Build calc/batch-1" and "3 tickets" in step["text"]
    assert "minutes" in step["expect"] and step["actions"][0]["link"] == "/p/demo/u/calc/b/batch-1"
    _, batch = call(base, "GET", "/api/projects/demo/units/calc/batches/batch-1")
    assert batch["estimate"]["tickets"] == 3 and "minutes" in batch["estimate"]["text"]
    started = call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/run", {"builder": "fixture"})[1]
    assert started["meta"]["total"] == 3 and started["expect"] and "merge" in started["then"]
    job = wait(base, started["id"])
    assert job["status"] == "paused" and job["exit_code"] == 2
    _, batch = call(base, "GET", "/api/projects/demo/units/calc/batches/batch-1")
    assert [t["status"] for t in batch["tickets"]] == ["built", "awaiting_approval", "not_built"]
    assert next_step(base)["title"] == "Your review is needed: DEMO-2 in calc/batch-1"

    run_id = batch["latest_run"]["run_id"]
    job = wait(base, call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/resume",
                          {"run_id": run_id, "approve": ["DEMO-2"], "builder": "fixture"})[1]["id"])
    assert job["status"] == "succeeded"
    step = next_step(base)
    assert step["title"] == "Look at the built work in calc/batch-1, then merge it" and step["tone"] == "good"
    _, ws = call(base, "GET", "/api/projects/demo/workspace")
    assert len(ws["unmerged_branches"]) == 1
    job = wait(base, call(base, "POST", "/api/projects/demo/merge", {"branch": ws["unmerged_branches"][0]})[1]["id"])
    assert job["status"] == "succeeded"
    _, project = call(base, "GET", "/api/projects/demo")
    assert project["merged_count"] == 3
    step = next_step(base)
    assert step["title"] == "Everything is built and merged"
    assert [a["label"] for a in step["actions"]] == ["See the outputs", "Demo it", "Add more work"]
    _, projects = call(base, "GET", "/api/projects")
    assert next(p for p in projects if p["name"] == "demo")["next_step"]["title"] == step["title"]


def test_draft_review_save(console):
    base, root = console
    status, err = call(base, "POST", "/api/drafts", {"name": "9bad", "description": "x" * 40})
    assert status == 400
    job = wait(base, call(base, "POST", "/api/drafts", {"name": "D900_Quiz",
                                                        "description": "A tiny quiz tool that greets people politely."})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    draft_id = job["result"]["draft_id"]
    _, d = call(base, "GET", f"/api/drafts/{draft_id}")
    assert d["check"]["ready"] is True and d["has_tickets"] is True
    assert "../escape.txt" in d["rejected"]
    step = d["next_step"]
    assert step["title"] == "Review the tickets below, then save" and step["chip"] == "Ready to save"
    assert step["actions"][0] == {"label": "Save the project", "method": "POST",
                                  "path": f"/api/drafts/{draft_id}/save", "primary": True}
    assert "create its repository" in step["text"]
    _, drafts = call(base, "GET", "/api/drafts")
    assert next(x for x in drafts if x["id"] == draft_id)["label"] == "ready to save"
    status, saved = call(base, "POST", f"/api/drafts/{draft_id}/save")
    assert status == 200 and saved["project"] == "D900_Quiz" and saved["navigate"] == "/p/D900_Quiz"
    _, d = call(base, "GET", f"/api/drafts/{draft_id}")
    assert d["next_step"]["title"] == "Saved" and d["next_step"]["actions"][0]["link"] == "/p/D900_Quiz"
    assert next_step(base, "D900_Quiz")["title"] == "Create the project's repository"
    assert (root / "projects" / "D900_Quiz" / "services" / "tool" / "unit.yaml").is_file()
    status, _ = call(base, "POST", f"/api/drafts/{draft_id}/save")
    assert status == 400


def _project_files(root, name):
    d = root / "projects" / name
    return sorted((str(f.relative_to(d)), f.read_bytes()) for f in d.rglob("*") if f.is_file())


def test_a_new_batch_goes_to_its_own_project_and_no_other(console):
    base, root = console
    before = _project_files(root, "demo")
    # The form names the project it was filled in for; a request that reaches another project drafts nothing.
    status, err = call(base, "POST", "/api/projects/demo/draft-batch",
                       {"description": "Add a median function to the stats module, with tests.", "project": "Other"})
    assert status == 400 and "filled in for Other" in err["error"] and "Nothing was drafted" in err["error"]
    # The prompt names the project and asks Claude to check the description is about it.
    from console.backend import drafts as d
    assert any("is this request about this project?" in line for line in d.wrong_project_check("demo"))
    # Claude says the description is about another app: nothing is written to the project, the draft says why.
    job = wait(base, call(base, "POST", "/api/projects/demo/draft-batch",
                          {"description": "Run timed mock interview panels for three teachers, with AI feedback.",
                           "project": "demo"})[1]["id"])
    assert job["status"] == "failed"
    assert any(line.startswith("Project: demo.") for line in job["lines"]), job["lines"]
    assert any("Nothing was drafted for demo" in line and "mock interview panels" in line for line in job["lines"])
    _, draft = call(base, "GET", f"/api/drafts/{job['meta']['draft_id']}")
    assert draft["status"] == "wrong_project" and draft["files"] == {}
    assert draft["next_step"]["title"] == "This description is not about demo"
    assert draft["next_step"]["chip"] == "Wrong project"
    _, menu = call(base, "GET", "/api/drafts")
    assert next(x for x in menu if x["id"] == draft["id"])["label"] == "wrong project"
    assert call(base, "POST", f"/api/drafts/{draft['id']}/save")[0] == 400
    assert _project_files(root, "demo") == before
    assert call(base, "DELETE", f"/api/drafts/{draft['id']}")[0] == 200


def test_demo_ready_on_by_default_and_switchable(console):
    base, root = console
    # A new project is DEMO READY unless the form switches it off; its project.yaml says which.
    job = wait(base, call(base, "POST", "/api/drafts", {"name": "D903_Demo",
                                                        "description": "A tiny quiz tool that greets people politely."})[1]["id"])
    assert job["status"] == "succeeded" and any("DEMO READY is on" in line for line in job["lines"]), job["lines"]
    assert "demo_ready: true" in (root / "work" / "drafts" / job["result"]["draft_id"] / "project.yaml").read_text()
    job = wait(base, call(base, "POST", "/api/drafts", {"name": "D904_Full", "demo_ready": False,
                                                        "description": "A tiny quiz tool that greets people politely."})[1]["id"])
    assert any("DEMO READY is off" in line for line in job["lines"])
    assert "demo_ready: false" in (root / "work" / "drafts" / job["result"]["draft_id"] / "project.yaml").read_text()
    # An existing project without the setting is on; the switch writes it, and back.
    assert next(p for p in call(base, "GET", "/api/projects")[1] if p["name"] == "demo")["demo_ready"] is True
    status, summary = call(base, "POST", "/api/projects/demo/demo-ready", {"on": False})
    assert status == 200 and summary["demo_ready"] is False
    assert "demo_ready: false" in (root / "projects" / "demo" / "project.yaml").read_text()
    assert call(base, "POST", "/api/projects/demo/demo-ready", {"on": True})[1]["demo_ready"] is True
    assert call(base, "GET", "/api/config")[1]["demo_ready"]["rules"][0] == "No passwords, PINs or codes"


def test_open_refuses_outside(console):
    base, _ = console
    status, _ = call(base, "POST", "/api/open", {"path": "/etc"})
    assert status == 400


def test_empty_factory_starts(tmp_path):
    """With no projects folder at all, the console still starts and lists nothing."""
    root = tmp_path / "factory"
    for name in ("config", "core", "schema", "templates", "console"):
        shutil.copytree(FACTORY / name, root / name, ignore=shutil.ignore_patterns("node_modules", "__pycache__",
                                                                                    "fixture_project"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(root / "console" / "server.py"), "--no-browser", "--port", str(port)],
                            env={**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(FAKE), "HOME": str(tmp_path)},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/api/config")
                break
            except OSError:
                time.sleep(0.1)
        assert call(base, "GET", "/api/projects") == (200, [])
        assert call(base, "GET", "/api/drafts")[0] == 200
        job = wait(base, call(base, "POST", "/api/drafts", {"name": "First_Project",
                                                            "description": "A tiny quiz tool that greets people politely."})[1]["id"])
        assert job["status"] == "succeeded", job["lines"]
        status, saved = call(base, "POST", f"/api/drafts/{job['result']['draft_id']}/save")
        assert status == 200 and (root / "projects" / "First_Project" / "project.yaml").is_file()
        assert [p["name"] for p in call(base, "GET", "/api/projects")[1]] == ["First_Project"]
    finally:
        proc.terminate()


# ------------------------------------------------------------------ deleting projects

def make_project(root, name, workspace=None):
    """A copy of the demo project under another name (and its own workspace)."""
    d = root / "projects" / name
    shutil.copytree(Path(__file__).with_name("fixture_project") / "demo", d)
    text = (d / "project.yaml").read_text().replace("name: demo", f"name: {name}")
    text = text.replace("../../work/demo-workspace", workspace or f"../../work/{name}-workspace")
    (d / "project.yaml").write_text(text)
    (d / "setup_workspace.sh").unlink(missing_ok=True)   # the console creates the repository itself
    return d


def test_delete_project_and_its_code(console):
    base, root = console
    d = make_project(root, "doomed")
    assert wait(base, call(base, "POST", "/api/projects/doomed/setup")[1]["id"])["status"] == "succeeded"
    ws = root / "work" / "doomed-workspace"
    assert (ws / ".git").is_dir()
    _, info = call(base, "GET", "/api/projects/doomed/delete-info")
    assert info["code"]["deletable"] is True and info["code"]["commits"] == 1 and info["records"] == str(d)
    # The wrong name deletes nothing.
    status, refused = call(base, "POST", "/api/projects/doomed/delete", {"confirm": "Doomed", "delete_code": True})
    assert status == 400 and "Nothing was deleted" in refused["error"] and d.is_dir() and ws.is_dir()
    status, done = call(base, "POST", "/api/projects/doomed/delete", {"confirm": "doomed", "delete_code": True})
    assert status == 200 and done["navigate"] == "/", done
    assert not d.exists() and not ws.exists()
    trashed = sorted(p.name for p in (root / "work" / "deleted").iterdir())
    assert any(n.startswith("doomed (factory project) (deleted ") for n in trashed)
    assert any(n.startswith("doomed (code) (deleted ") for n in trashed)
    assert call(base, "GET", "/api/projects/doomed")[0] == 404
    assert "doomed" not in [p["name"] for p in call(base, "GET", "/api/projects")[1]]


def test_delete_keeps_code_and_refuses_unsafe_code_paths(console):
    base, root = console
    # A project whose workspace is (wrongly) the factory folder itself: its code can never be deleted.
    d = make_project(root, "risky", workspace="../..")
    _, info = call(base, "GET", "/api/projects/risky/delete-info")
    assert info["code"]["deletable"] is False and "factory folder" in info["code"]["why_not"]
    status, refused = call(base, "POST", "/api/projects/risky/delete", {"confirm": "risky", "delete_code": True})
    assert status == 400 and "cannot be deleted" in refused["error"] and d.is_dir()
    status, done = call(base, "POST", "/api/projects/risky/delete", {"confirm": "risky"})
    assert status == 200 and not d.exists() and (root / "config").is_dir()


def test_delete_a_project_that_does_not_load(console):
    base, root = console
    d = root / "projects" / "broken"
    d.mkdir()
    (d / "project.yaml").write_text("name: [unclosed\n")
    assert call(base, "GET", "/api/projects/broken")[0] >= 400
    _, info = call(base, "GET", "/api/projects/broken/delete-info")
    assert info["code"]["deletable"] is False
    status, done = call(base, "POST", "/api/projects/broken/delete", {"confirm": "broken"})
    assert status == 200 and not d.exists()


def test_delete_while_claude_is_drafting(tmp_path):
    """Discarding a draft, or deleting its project, stops Claude first: at any stage."""
    from console.testing import copy_factory, start_console
    root = copy_factory(tmp_path / "factory")
    shutil.copytree(Path(__file__).with_name("fixture_project") / "demo", root / "projects" / "demo")
    slow = tmp_path / "slow_claude.sh"
    slow.write_text(f"#!/bin/sh\nsleep 60\nexec {sys.executable} {FAKE}\n")
    slow.chmod(0o755)
    base, proc = start_console(root, slow)
    try:
        started = call(base, "POST", "/api/drafts", {"name": "D902_Slow", "description": "A tool that takes a while to draft."})[1]
        draft_id = started["meta"]["draft_id"]
        time.sleep(1)
        assert call(base, "GET", f"/api/jobs/{started['id']}")[1]["status"] == "running"
        assert call(base, "POST", f"/api/drafts/{draft_id}/save")[0] == 400   # still being written
        t0 = time.time()
        assert call(base, "DELETE", f"/api/drafts/{draft_id}")[0] == 200
        assert time.time() - t0 < 10
        job = call(base, "GET", f"/api/jobs/{started['id']}")[1]
        assert job["status"] == "failed" and any("Stopped" in line for line in job["lines"])
        assert call(base, "GET", f"/api/drafts/{draft_id}")[0] == 404

        started = call(base, "POST", "/api/projects/demo/draft-batch",
                       {"description": "Add a median function to the stats module."})[1]
        time.sleep(1)
        _, info = call(base, "GET", "/api/projects/demo/delete-info")
        assert info["running"] == ["Draft a new batch for demo"] and info["drafts"] == 1
        status, done = call(base, "POST", "/api/projects/demo/delete", {"confirm": "demo"})
        assert status == 200 and any(line.startswith("Stopped what was running") for line in done["done"]), done
        assert call(base, "GET", f"/api/jobs/{started['id']}")[1]["status"] == "failed"
        assert not (root / "projects" / "demo").exists()
        assert not any((root / "work" / "drafts").iterdir())
    finally:
        proc.terminate()


# ------------------------------------------------------------------ starting the console twice

def _start_again(root, port, *extra, timeout=30):
    return subprocess.run([sys.executable, str(root / "console" / "server.py"), "--no-browser", "--port", str(port),
                           *extra], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(FAKE), "HOME": str(root / "home")})


def _wait_for_new_console(base, old_pid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            pid = json.loads(urllib.request.urlopen(base + "/api/config", timeout=2).read())["pid"]
            if pid != old_pid:
                return pid
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.2)
    raise AssertionError("the new console did not start")


def test_a_second_start_says_what_to_do_and_restart_replaces_it(tmp_path):
    from console.testing import copy_factory, start_console
    root = copy_factory(tmp_path / "factory")
    base, first = start_console(root, FAKE)
    port = int(base.rsplit(":", 1)[1])
    old_pid = call(base, "GET", "/api/config")[1]["pid"]
    assert old_pid == first.pid
    again = _start_again(root, port)
    assert again.returncode == 1 and "already running" in again.stdout and "--restart" in again.stdout
    second = subprocess.Popen([sys.executable, str(root / "console" / "server.py"), "--no-browser", "--port", str(port),
                               "--restart"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env={**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(FAKE), "HOME": str(root / "home")})
    try:
        new_pid = _wait_for_new_console(base, old_pid)
        assert new_pid == second.pid and first.wait(timeout=10) is not None
    finally:
        second.terminate()
        first.kill()


@pytest.mark.skipif(not shutil.which("lsof"), reason="finding a paused console needs lsof")
def test_restart_stops_a_paused_console(tmp_path):
    import signal
    from console.testing import copy_factory, start_console
    root = copy_factory(tmp_path / "factory")
    base, first = start_console(root, FAKE)
    port = int(base.rsplit(":", 1)[1])
    first.send_signal(signal.SIGSTOP)   # what Ctrl+Z does
    again = _start_again(root, port)
    assert again.returncode == 1 and "Ctrl+Z" in again.stdout and "--restart" in again.stdout
    second = subprocess.Popen([sys.executable, str(root / "console" / "server.py"), "--no-browser", "--port", str(port),
                               "--restart"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env={**os.environ, "FACTORY_CONSOLE_FAKE_CLAUDE": str(FAKE), "HOME": str(root / "home")})
    try:
        assert _wait_for_new_console(base, first.pid, timeout=25) == second.pid
        assert first.wait(timeout=10) is not None
    finally:
        second.terminate()
        first.kill()


def test_says_when_its_code_has_changed(console):
    base, root = console
    assert call(base, "GET", "/api/config")[1]["restart_needed"] is False
    later = time.time() + 60
    os.utime(root / "console" / "backend" / "nextstep.py", (later, later))
    assert call(base, "GET", "/api/config")[1]["restart_needed"] is True
