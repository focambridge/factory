"""Build estimates come from how long tickets really took to build on this computer, never from the time a
run spent paused for review (console/backend/factory.py build_estimate; core/runner/run_batch.py)."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from console.backend import factory as fx  # noqa: E402
from core.runner import run_batch  # noqa: E402


def rows(project, seconds):
    return [{"at": f"2026-12-16T00:{i:02d}:00+00:00", "project": project, "ticket": f"T-{i}", "run": "r",
             "seconds": s} for i, s in enumerate(seconds)]


def test_a_batch_is_estimated_from_real_ticket_times(monkeypatch):
    # Garden's real tickets: about 48 seconds each; 20 of them took 18.6 minutes with the report card.
    monkeypatch.setattr(fx, "_ticket_rows", lambda: rows("Garden", [48] * 20))
    est = fx.build_estimate(SimpleNamespace(name="Garden"), 20)
    assert est["text"] == "usually 12 to 26 minutes for 20 tickets (about 1 minute a ticket on this project)"
    assert est["max_seconds"] == 26 * 60


def test_a_new_project_uses_every_projects_history(monkeypatch):
    monkeypatch.setattr(fx, "_ticket_rows", lambda: rows("Detective", [60] * 30) + rows("New", [60] * 2))
    est = fx.build_estimate(SimpleNamespace(name="New"), 10)
    assert "on this computer" in est["text"] and est["text"].startswith("usually 8 to 17 minutes")


def test_without_any_history_the_default_is_used(monkeypatch):
    monkeypatch.setattr(fx, "_ticket_rows", lambda: [])
    assert fx.build_estimate(None, 3)["text"] == "usually 6 to 17 minutes for 3 tickets (2 to 5 minutes a ticket)"


def test_reports_count_build_time_not_time_paused(tmp_path, monkeypatch):
    """A ticket's time is its attempts' time: a run that waited an hour for review does not count the hour."""
    report = tmp_path / "projects" / "Sticks" / "artifacts" / "SM-5" / "report.json"
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps({
        "ticket": "SM-5", "run_id": "run-1", "builder": "claude (subscription, model sonnet)",
        "started": "2026-12-04T16:00:00+00:00", "finished": "2026-12-04T17:00:00+00:00",
        "attempts": [{"started": "2026-12-04T16:00:00+00:00", "finished": "2026-12-04T16:01:10+00:00"},
                     {"started": "2026-12-04T16:01:20+00:00", "finished": "2026-12-04T16:02:00+00:00"}]}))
    monkeypatch.setattr(fx, "projects_dir", lambda: tmp_path / "projects")
    monkeypatch.setattr(fx, "build_times_file", lambda: tmp_path / "work" / "build-times.json")
    monkeypatch.setattr(fx, "_times_cache", {"at": 0.0, "rows": []})
    found = fx._ticket_rows()
    assert [(r["ticket"], r["seconds"]) for r in found] == [("SM-5", 110.0)]


def test_the_runner_keeps_each_tickets_build_time(tmp_path):
    attempts = [{"started": "2026-12-16T00:10:00+00:00", "finished": "2026-12-16T00:10:50+00:00"},
                {"started": "2026-12-16T00:11:00+00:00", "finished": "2026-12-16T00:11:30+00:00"}]
    assert run_batch.attempts_seconds(attempts) == 80
    settings = SimpleNamespace(worktrees=tmp_path / "work" / "worktrees")
    for i in range(run_batch.BUILD_TIMES_KEPT + 3):
        run_batch.record_build_time(settings, {"ticket": f"T-{i}", "seconds": 80})
    kept = json.loads((tmp_path / "work" / "build-times.json").read_text())
    assert len(kept) == run_batch.BUILD_TIMES_KEPT and kept[-1]["ticket"] == f"T-{run_batch.BUILD_TIMES_KEPT + 2}"
