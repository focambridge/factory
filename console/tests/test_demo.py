"""One-click demo (console/backend/demo.py): the merged work in a fresh copy, rebuilt, on a web address no
app has used, with the demo steps from demo-steps.yaml; starting again resets the copy and the address.

The demo unit builds build/index.html and serves it with Python's http.server (as in test_previews.py).

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_demo.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.backend import previews  # noqa: E402
from console.testing import call, copy_factory, start_console  # noqa: E402
from test_previews import fake_unit, gone, package, page, set_unit, until  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
FAKE = Path(__file__).with_name("fake_claude.py")
STEPS = {"steps": [
    {"say": "Show the home page", "open": "/"},
    {"say": "Sign in as Maria", "click": "Continue as Maria", "expect": ["Hello Maria", "Today"]},
    {"fill": {"label": "Name", "text": "Ann"}},
]}


def test_a_demo_runs_the_merged_work_fresh_each_time(tmp_path):
    root = copy_factory(tmp_path / "factory")
    project = root / "projects" / "demo"
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".DS_Store"))
    gitignore = project / "seed" / ".gitignore"
    gitignore.write_text(gitignore.read_text() + "build/\n")
    (project / "seed" / "services" / "calc" / "demo-steps.yaml").write_text(yaml.safe_dump(STEPS, sort_keys=False))
    set_unit(root)
    base, proc = start_console(root, fake_claude=FAKE)
    api = "/api/projects/demo/demo"
    try:
        info = call(base, "GET", api)[1]
        assert not info["can_demo"] and "repository does not exist" in info["why_not"]
        subprocess.run(["bash", str(project / "setup_workspace.sh")], check=True, capture_output=True)

        info = call(base, "GET", api)[1]
        assert info["can_demo"] and info["unit"] == "calc" and info["preview"] is None, info
        steps = info["steps"]
        assert steps["source"] == "services/calc/demo-steps.yaml" and steps["problems"] == []
        assert [s["say"] for s in steps["steps"]] == ["Show the home page", "Sign in as Maria", ""]
        assert steps["steps"][1]["do"] == "Click \u201cContinue as Maria\u201d"
        assert steps["steps"][1]["expect"] == ["Hello Maria", "Today"]
        assert steps["steps"][2]["do"] == "Type \u201cAnn\u201d into \u201cName\u201d"
        assert "under a minute" in info["expect"]

        # Run it from the merged work is running: the demo replaces it.
        run_it = call(base, "POST", "/api/projects/demo/previews", {"unit": "calc", "source": "main"})[1]
        until(base, run_it["id"])
        first = call(base, "POST", api, {})[1]
        assert first["source"] == "demo" and first["full_screen"], first
        assert call(base, "GET", f"/api/previews/{run_it['id']}")[1]["status"] == "stopped"
        first = until(base, first["id"])
        assert first["status"] == "running", first
        copy = root / "work" / "demos" / "demo"
        assert first["cwd"] == str(copy / "services" / "calc") and first["port"] >= previews.DEMO_PORT_BASE
        assert "<h1>calc</h1>" in page(first["url"])
        assert call(base, "GET", api)[1]["preview"]["id"] == first["id"]
        assert call(base, "POST", f"{api}/open")[1]["url"] == first["url"]

        # Data the app saved, and a changed file, are gone when the demo starts again, on a new address.
        (copy / "services" / "calc" / "saved-data.json").write_text("{}")
        (copy / "services" / "calc" / "calc" / "core.py").write_text("changed\n")
        (copy / "services" / "calc" / "node_modules").mkdir()
        second = until(base, call(base, "POST", f"/api/previews/{first['id']}/restart")[1]["id"])
        assert second["status"] == "running" and second["port"] != first["port"]
        assert gone(first["url"])
        assert not (copy / "services" / "calc" / "saved-data.json").exists()
        assert (copy / "services" / "calc" / "calc" / "core.py").read_text() != "changed\n"
        assert (copy / "services" / "calc" / "node_modules").is_dir()   # installed packages are kept

        # While it runs, Tidy up leaves the demo copy alone; once stopped, it is offered, unticked.
        assert not any(i["id"] == "demo:demo" for i in call(base, "GET", "/api/tidy")[1]["items"])
        call(base, "POST", f"/api/previews/{second['id']}/stop")
        item = next(i for i in call(base, "GET", "/api/tidy")[1]["items"] if i["id"] == "demo:demo")
        assert not item["ticked"] and "next demo" in item["why"]
        status, err = call(base, "POST", f"{api}/open")
        assert status == 404 and "Start the demo" in err["error"]
    finally:
        proc.terminate()


def test_packages_are_installed_again_after_the_lock_file_changes(tmp_path):
    d = package(tmp_path / "web", {"preview": "vite preview", "build": "vite build"}, node_modules=True)
    (d / "node_modules" / ".package-lock.json").write_text("{}")
    time.sleep(0.05)
    (d / "package-lock.json").write_text("{}")   # changed after the last install
    assert [s["name"] for s in previews.plan(fake_unit(), d)["steps"]] == ["install", "build"]
    (d / "node_modules" / ".package-lock.json").write_text("{}")
    assert [s["name"] for s in previews.plan(fake_unit(), d)["steps"]] == ["build"]
