"""A ticket may update tests that earlier tickets of the same run wrote, where its required behaviour
contradicts them; the factory then runs those earlier tickets' acceptance checks again, so a test that was
weakened or broken fails the ticket (core/runner/run_batch.py, runner.update_earlier_tests).

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_earlier_tests.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.testing import copy_factory  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
MEAN_TESTS = (DEMO / "fixtures" / "DEMO-2" / "tests" / "test_stats.py").read_text()


def demo(root: Path, demo3_rewrites_mean_tests: str | None) -> Path:
    """The demo project in a copied factory. DEMO-3's prepared change also rewrites tests/test_stats.py,
    which DEMO-2 wrote and which is not in DEMO-3's affected_paths."""
    copy_factory(root)
    project = root / "projects" / "demo"
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".DS_Store"))
    if demo3_rewrites_mean_tests is not None:
        (project / "fixtures" / "DEMO-3" / "tests" / "test_stats.py").write_text(demo3_rewrites_mean_tests)
    subprocess.run(["bash", str(project / "setup_workspace.sh")], check=True, capture_output=True)
    return project


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    batch = root / "projects" / "demo" / "services" / "calc" / "tickets" / "batch-1"
    return subprocess.run([sys.executable, str(root / "core" / "runner" / "run_batch.py"), str(batch),
                           "--builder", "fixture", *args], capture_output=True, text=True, cwd=root)


def build_all(root: Path, project: Path) -> tuple:
    paused = run(root)
    assert paused.returncode == 2, paused.stdout + paused.stderr
    run_id = json.loads(sorted((project / "runs").glob("*.json"))[-1].read_text())["run_id"]
    done = run(root, "--resume", run_id, "--approve", "DEMO-2")
    report = json.loads((project / "artifacts" / "DEMO-3" / "report.json").read_text())
    return done, report


def test_a_ticket_may_update_an_earlier_tickets_tests_when_they_still_pass(tmp_path):
    project = demo(tmp_path, MEAN_TESTS.replace("def test_mean():", "def test_mean():\n    # still the mean\n"))
    done, report = build_all(tmp_path, project)
    assert done.returncode == 0, done.stdout + done.stderr
    assert report["status"] == "done"
    assert report["earlier_tests_updated"] == ["services/calc/tests/test_stats.py"] or \
        report["earlier_tests_updated"][0].endswith("tests/test_stats.py")
    # The project has no app to open (a Python library), so the demo check records that and stays out of the way.
    state = json.loads(sorted((project / "runs").glob("*.json"))[-1].read_text())
    assert state["status"] == "completed" and state["demo_check"]["status"] == "not_an_app"
    rechecked = [c for c in report["attempts"][-1]["criteria"] if c["id"].startswith("DEMO-2 ")]
    assert {c["id"] for c in rechecked} == {"DEMO-2 AC-1", "DEMO-2 AC-2"} and all(c["status"] == "pass" for c in rechecked)
    prompt = (project / "artifacts" / "DEMO-3" / "logs" / "attempt-1" / "claude-prompt.md")
    assert not prompt.exists() or "Tests from earlier tickets" in prompt.read_text()


def test_weakening_an_earlier_tickets_tests_fails_the_ticket(tmp_path):
    # DEMO-3 renames DEMO-2's test away: the suite still passes, but DEMO-2's own check no longer does.
    project = demo(tmp_path, MEAN_TESTS.replace("def test_mean():", "def test_average():"))
    done, report = build_all(tmp_path, project)
    assert done.returncode != 0
    assert report["status"] == "failed"
    failed = [c for c in report["attempts"][0]["criteria"] if c["id"] == "DEMO-2 AC-1"]
    assert failed and failed[0]["status"] == "fail"


def test_without_the_setting_an_earlier_test_is_out_of_scope(tmp_path):
    project = demo(tmp_path, MEAN_TESTS.replace("def test_mean():", "def test_mean():\n    # still the mean\n"))
    config = tmp_path / "config" / "factory.yaml"
    config.write_text(config.read_text().replace("update_earlier_tests: true", "update_earlier_tests: false"))
    done, report = build_all(tmp_path, project)
    assert done.returncode != 0 and report["status"] == "failed"
    assert any("outside affected_paths" in p for p in report["attempts"][0]["scope"]["problems"])
