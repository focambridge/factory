"""Running what a project built, on this computer: the console's Run it panel
(console/backend/previews.py).

The demo unit builds build/index.html and serves it with Python's http.server, standing in for
`vite preview`. Each test talks to a console running on a copy of the factory.

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_previews.py
"""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.backend import previews  # noqa: E402
from console.testing import call, copy_factory, start_console, wait  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
FAKE = Path(__file__).with_name("fake_claude.py")
BUILD = "mkdir -p build && printf '<h1>calc</h1>\\n' > build/index.html"
SERVE = f"{shlex.quote(sys.executable)} -m http.server {{port}} --bind 127.0.0.1 --directory build"
UNIT = "/api/projects/demo/previews"
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def page(url: str) -> str | None:
    try:
        with direct.open(url, timeout=2) as r:
            return r.read().decode()
    except (urllib.error.URLError, OSError):
        return None


def unit_yaml(root: Path) -> Path:
    return root / "projects" / "demo" / "services" / "calc" / "unit.yaml"


def set_unit(root: Path, **serve) -> None:
    """The demo unit, building build/index.html and serving it (serve: changed by the arguments)."""
    path = unit_yaml(root)
    unit = yaml.safe_load(path.read_text())
    unit["defaults"]["commands"]["build"] = BUILD
    unit["serve"] = {"command": SERVE, **serve}
    path.write_text(yaml.safe_dump(unit, sort_keys=False))


def until(base: str, pid: str, done=("running", "failed", "stopped"), timeout: float = 60) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        _, p = call(base, "GET", f"/api/previews/{pid}")
        if p["status"] in done:
            return p
        time.sleep(0.2)
    raise AssertionError(f"app {pid} still {p['status']}: {p}")


def gone(url: str, timeout: float = 10) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if page(url) is None:
            return True
        time.sleep(0.2)
    return False


@pytest.fixture(scope="module")
def console(tmp_path_factory):
    root = tmp_path_factory.mktemp("factory")
    copy_factory(root)
    shutil.copytree(DEMO, root / "projects" / "demo", ignore=shutil.ignore_patterns(".DS_Store"))
    gitignore = root / "projects" / "demo" / "seed" / ".gitignore"
    gitignore.write_text(gitignore.read_text() + "build/\n")
    set_unit(root)
    subprocess.run(["bash", str(root / "projects" / "demo" / "setup_workspace.sh")], check=True, capture_output=True)
    base, proc = start_console(root, fake_claude=FAKE)
    yield SimpleNamespace(base=base, root=root, proc=proc)
    proc.terminate()


# ------------------------------------------------------------- what can run

def fake_unit(serve=None, commands=None):
    return SimpleNamespace(label="services/web", serve=serve, defaults={"commands": commands or {}})


def package(d: Path, scripts: dict, node_modules: bool = False) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps({"scripts": scripts}))
    if node_modules:
        (d / "node_modules").mkdir()
    return d


def test_a_vite_app_runs_without_settings(tmp_path):
    d = package(tmp_path / "web", {"dev": "vite", "build": "tsc && vite build", "preview": "vite preview"})
    plan = previews.plan(fake_unit(commands={"install": "npm ci", "build": "npm run build"}), d)
    assert plan["can_run"] and "vite preview" in plan["how"]
    assert plan["steps"] == [{"name": "install", "command": "npm ci"}, {"name": "build", "command": "npm run build"}]
    assert plan["command"] == "npm run preview -- --port {port} --strictPort --host 127.0.0.1"
    assert plan["port"] == 4173 and "installs its packages" in plan["expect"]
    # Its packages are there: it only builds. An npm install stopped half way is done again.
    (d / "node_modules").mkdir()
    assert [s["name"] for s in previews.plan(fake_unit(), d)["steps"]] == ["build"]
    (d / "package-lock.json").write_text("{}")
    assert [s["name"] for s in previews.plan(fake_unit(), d)["steps"]] == ["install", "build"]
    (d / "node_modules" / ".package-lock.json").write_text("{}")
    assert [s["name"] for s in previews.plan(fake_unit(), d)["steps"]] == ["build"]
    # Only a dev script: its dev server, no build.
    dev = previews.plan(fake_unit(), package(tmp_path / "dev", {"dev": "vite"}, node_modules=True))
    assert dev["steps"] == [] and dev["command"].startswith("npm run dev -- --port {port}") and dev["port"] == 5173


def test_serve_in_unit_yaml_wins(tmp_path):
    d = package(tmp_path / "web", {"preview": "vite preview", "build": "vite build"}, node_modules=True)
    serve = {"command": "PORT={port} node server.js", "build": False, "port": 5000, "path": "/app/"}
    plan = previews.plan(fake_unit(serve=serve), d)
    assert plan["steps"] == [] and plan["command"] == "PORT={port} node server.js"
    assert (plan["port"], plan["path"], plan["how"]) == (5000, "/app/", "as its unit.yaml says (serve:)")
    other = previews.plan(fake_unit(serve={**serve, "build": "make site"}), d)
    assert other["steps"] == [{"name": "build", "command": "make site"}]


def test_a_unit_that_cannot_run_says_how_to_make_it_run(tmp_path):
    (tmp_path / "tool").mkdir()
    plan = previews.plan(fake_unit(), tmp_path / "tool")
    assert not plan["can_run"] and plan["reason"] == "not_an_app"
    assert "serve:" in plan["why_not"] and "Settings tab" in plan["why_not"] and "{port}" in plan["why_not"]
    missing = previews.plan(fake_unit(), tmp_path / "missing")
    assert not missing["can_run"] and missing["reason"] == "no_code" and "Build a batch first" in missing["why_not"]


def test_a_unit_yaml_with_a_bad_serve_setting_does_not_load(tmp_path):
    from core import project as proj
    schema = FACTORY / "schema" / "unit.schema.json"
    unit = tmp_path / "services" / "web"
    unit.mkdir(parents=True)
    (unit / "unit.yaml").write_text("kind: service\ndescription: x\nserve:\n  port: 80\n")
    with pytest.raises(proj.ProjectError):
        proj.load_unit(unit, "none", schema)
    (unit / "unit.yaml").write_text("kind: service\ndescription: x\nserve:\n  command: npm start\n  path: /x\n")
    assert proj.load_unit(unit, "none", schema).serve == {
        "command": "npm start", "build": True, "port": None, "path": "/x", "wait_seconds": None}


# --------------------------------------------------------------- the console

def test_run_the_merged_work_then_stop_it(console):
    status, view = call(console.base, "GET", UNIT)
    assert status == 200
    unit = view["units"][0]
    assert unit["unit"] == "calc" and unit["has_serve"] and unit["preview"] is None
    main = unit["sources"][0]
    assert main["source"] == "main" and main["can_run"] and main["label"] == "the merged work (main)"
    assert main["steps"] == [{"name": "build", "command": BUILD}]

    status, p = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
    assert status == 200, p
    assert p["status"] in ("preparing", "starting", "running") and p["expect"] and p["then"]
    p = until(console.base, p["id"])
    assert p["status"] == "running", p
    assert p["url"] == f"http://localhost:{p['port']}/" and p["port"] >= 4173
    assert page(p["url"]) == "<h1>calc</h1>\n"
    assert "$ " + BUILD in p["lines"]
    _, view = call(console.base, "GET", UNIT)
    assert view["units"][0]["preview"]["id"] == p["id"]

    status, stopped = call(console.base, "POST", f"/api/previews/{p['id']}/stop")
    assert status == 200 and stopped["status"] == "stopped" and stopped["stop_reason"] == "you stopped it"
    assert gone(p["url"])


def test_starting_it_again_replaces_the_one_running(console):
    _, first = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
    first = until(console.base, first["id"])
    _, second = call(console.base, "POST", f"/api/previews/{first['id']}/restart")
    _, first = call(console.base, "GET", f"/api/previews/{first['id']}")
    assert first["status"] == "stopped" and "another copy" in first["stop_reason"]
    second = until(console.base, second["id"])
    assert second["status"] == "running" and page(second["url"]) == "<h1>calc</h1>\n"
    call(console.base, "POST", f"/api/previews/{second['id']}/stop")
    assert gone(second["url"])


def test_problems_say_what_happened_and_what_to_do(console):
    try:
        set_unit(console.root, build="echo 'cannot build calc' >&2; exit 4")
        _, p = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
        p = until(console.base, p["id"])
        assert p["status"] == "failed"
        assert p["problem"].startswith("Building it failed (exit code 4)") and p["advice"] == p["then"]
        assert "cannot build calc" in p["lines"]

        set_unit(console.root, command="echo 'port in use'; exit 3", build=False)
        _, p = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
        p = until(console.base, p["id"])
        assert p["status"] == "failed" and "stopped before it answered (exit code 3)" in p["problem"]
        assert "port in use" in p["lines"]

        set_unit(console.root, command="terraform apply -auto-approve")
        status, refused = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
        assert status == 400 and "not allowed" in refused["error"]
    finally:
        set_unit(console.root)


def test_a_run_starts_its_app_for_review_and_after_it_completes(console):
    """The demo batch pauses at DEMO-2 for review: the app it built starts by itself, the banner says
    where it is, continuing the run stops it, and it starts again when the run completes."""
    base = console.base
    _, job = call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/run", {"builder": "fixture"})
    job = wait(base, job["id"])
    assert job["status"] == "paused", job["lines"][-20:]
    assert any(line.startswith("Starting the app this run built") for line in job["lines"])
    _, runs = call(base, "GET", "/api/projects/demo")
    run_id = runs["runs"][0]["run_id"]

    _, view = call(base, "GET", UNIT)
    p = view["units"][0]["preview"]
    assert p["source"] == run_id and p["auto"] and "paused for your review" in p["source_label"]
    assert [s["source"] for s in view["units"][0]["sources"]] == [run_id, "main"]
    p = until(base, p["id"])
    assert p["status"] == "running" and page(p["url"]) == "<h1>calc</h1>\n"
    _, step = call(base, "GET", "/api/projects/demo/next")
    assert step["title"].startswith("Your review is needed: DEMO-2")
    assert f"running at {p['url']}" in step["text"]
    assert {"label": "Open the app", "href": p["url"], "primary": False} in step["actions"]

    _, job = call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/resume",
                  {"run_id": run_id, "approve": ["DEMO-2"], "builder": "fixture"})
    job = wait(base, job["id"])
    assert job["status"] == "succeeded", job["lines"][-20:]
    assert any(line.startswith("Stopped the app from this run") for line in job["lines"])
    _, old = call(base, "GET", f"/api/previews/{p['id']}")
    assert old["status"] == "stopped" and "continuing" in old["stop_reason"]

    _, view = call(base, "GET", UNIT)
    again = view["units"][0]["preview"]
    assert again["id"] != p["id"] and again["source"] == run_id and "finished, not merged" in again["source_label"]
    again = until(base, again["id"])
    assert again["status"] == "running"
    _, step = call(base, "GET", "/api/projects/demo/next")
    assert step["title"].startswith("Look at the built work") and f"running at {again['url']}" in step["text"]
    call(base, "POST", f"/api/previews/{again['id']}/stop")
    _, step = call(base, "GET", "/api/projects/demo/next")
    assert {"label": "Run the app", "method": "POST", "path": UNIT, "primary": False,
            "body": {"unit": "calc", "source": run_id}} in step["actions"]


def test_stopping_the_console_stops_its_apps(console):
    _, p = call(console.base, "POST", UNIT, {"unit": "calc", "source": "main"})
    p = until(console.base, p["id"])
    assert p["status"] == "running"
    running = json.loads((console.root / "work" / "previews" / "running.json").read_text())
    assert [r["port"] for r in running] == [p["port"]]
    console.proc.terminate()                       # what --restart and kill send
    out = console.proc.communicate(timeout=20)[0].decode()
    assert "Stopped 1 app it had started." in out
    assert gone(p["url"])
    assert json.loads((console.root / "work" / "previews" / "running.json").read_text()) == []


def test_apps_left_by_a_console_killed_outright_are_stopped_next_time(console, tmp_path):
    """Only processes the console started (same process and start time) are stopped."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("left\n")
    ours = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=site,
                            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        rows = [{"pid": ours.pid, "started": previews._ps_started(ours.pid), "port": 1, "project": "demo",
                 "unit": "calc", "command": "http.server"},
                {"pid": other.pid, "started": "Mon Jan  1 00:00:00 2001", "port": 2, "project": "demo",
                 "unit": "calc", "command": "not ours any more"}]
        (console.root / "work" / "previews" / "running.json").write_text(json.dumps(rows))
        base, proc = start_console(console.root, fake_claude=FAKE)
        try:
            assert ours.wait(timeout=10) is not None
            assert other.poll() is None                # a different process with that number: left alone

            # Deleting a project stops its app too.
            _, p = call(base, "POST", UNIT, {"unit": "calc", "source": "main"})
            p = until(base, p["id"])
            assert p["status"] == "running"
            status, done = call(base, "POST", "/api/projects/demo/delete", {"confirm": "demo"})
            assert status == 200, done
            assert any(d.startswith("Stopped the app running from it: services/calc") for d in done["done"])
            assert gone(p["url"])
        finally:
            proc.terminate()
            out = proc.communicate(timeout=20)[0].decode()
        assert "Stopped apps an earlier console left running: demo/calc on port 1" in out
    finally:
        for x in (ours, other):
            if x.poll() is None:
                x.kill()


def test_each_project_has_its_own_port_for_good(tmp_path, monkeypatch):
    """One web address per project: a browser keeps service workers, saved data and caches per address, so a
    deleted project's offline cache must never answer for another project."""
    monkeypatch.setattr(previews, "_ports_file", lambda: tmp_path / "ports.json")
    a, b = previews.home_port("Garden", "web"), previews.home_port("Cards", "web")
    assert a == previews.HOME_PORT_BASE and b == a + 1
    assert previews.home_port("Garden", "web") == a and previews.home_port("Garden", "api") == b + 1
    previews.retire_ports("Cards")
    # A new project, even with the same name, never gets the deleted one's address.
    assert previews.home_port("Cards", "web") not in (a, b, b + 1)
    assert b in previews._others_ports("Garden", "web")
    monkeypatch.setattr(previews, "_port_taken", lambda port: False)
    assert previews.pick_port(a, previews._others_ports("Garden", "web")) == a
    assert previews.pick_port(b, {b}) == b + 1
