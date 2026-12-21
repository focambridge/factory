"""A new batch is not built on top of unmerged work without a warning (core/unmerged.py).

A new run starts from the base branch, so tickets an earlier run built but nobody merged are not in it: the
new batch is built without them, and the two branches clash when the second is merged (the D122 mix-up, Dec
2026). The runner refuses to start unless --build-anyway; the console says why on the batch page and offers
to merge first, to set the earlier run aside, or to build anyway.

The demo project is split in two: batch-1 (DEMO-1, DEMO-2, which pauses for review) and batch-2 (DEMO-3,
with its blocked_by emptied and no mention of them, so only the warning stands between it and building
without batch-1).

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_unmerged.py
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

from console.testing import call, copy_factory, start_console, wait  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
FAKE = Path(__file__).with_name("fake_claude.py")


def two_batches(root: Path, workspace: bool = True) -> tuple:
    copy_factory(root)
    project = root / "projects" / "demo"
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".DS_Store"))
    b1 = project / "services" / "calc" / "tickets" / "batch-1"
    b2 = b1.with_name("batch-2")
    b2.mkdir()
    t3 = b1 / "003-value-range.yaml"
    text = t3.read_text().replace("blocked_by: [DEMO-1, DEMO-2]", "blocked_by: []")
    (b2 / t3.name).write_text(text.replace("DEMO-1", "the subtract ticket").replace("DEMO-2", "the mean ticket"))
    t3.unlink()
    if workspace:
        subprocess.run(["bash", str(project / "setup_workspace.sh")], check=True, capture_output=True)
    return project, b1, b2


def run(root: Path, batch: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "core" / "runner" / "run_batch.py"), str(batch),
                           "--builder", "fixture", *args], capture_output=True, text=True, cwd=root)


def runs_of(project: Path, batch: Path) -> list:
    states = [json.loads(f.read_text()) for f in (project / "runs").glob("*.json")]
    return sorted([s for s in states if Path(s["batch"]).name == batch.name], key=lambda s: s["started"])


def check(root: Path, batch: Path, set_aside: str = "") -> list:
    """core.unmerged.unmerged_work for batch, in the copied factory (its own config and schemas)."""
    code = ("import json, sys; from pathlib import Path; sys.path.insert(0, '.');"
            "from core.ticket_check import dor_check; from core import unmerged;"
            "c = dor_check.load_config(Path('config/factory.yaml')); dor_check.apply_config(c, Path('.').resolve());"
            f"p, u = dor_check.find_context(Path({str(batch)!r}));"
            f"rid = {set_aside!r};"
            "rid and unmerged.set_aside(p, rid, True, 'now');"
            f"print(json.dumps(unmerged.unmerged_work(p, Path({str(batch)!r}))))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_runner_will_not_build_on_unmerged_work(tmp_path):
    project, b1, b2 = two_batches(tmp_path)
    assert check(tmp_path, b2) == []
    paused = run(tmp_path, b1)
    assert paused.returncode == 2, paused.stdout + paused.stderr

    # batch-1 is paused for review: DEMO-1 and DEMO-2 are built on its branch, not merged.
    refused = run(tmp_path, b2)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "calc/batch-1" in refused.stdout and "paused for your review" in refused.stdout
    assert "DEMO-1, DEMO-2" in refused.stdout and "Not started" in refused.stdout and "--build-anyway" in refused.stdout
    assert runs_of(project, b2) == []   # nothing started, no branch made

    run_id = runs_of(project, b1)[-1]["run_id"]
    done = run(tmp_path, b1, "--resume", run_id, "--approve", "DEMO-2")
    assert done.returncode == 0, done.stdout + done.stderr
    refused = run(tmp_path, b2)
    assert refused.returncode == 1 and "finished, not merged" in refused.stdout
    branch = runs_of(project, b1)[-1]["branch"]
    assert f"merge {branch}" in refused.stdout

    [item] = check(tmp_path, b2)
    assert item["batch"] == "batch-1" and item["status"] == "completed" and item["tickets"] == ["DEMO-1", "DEMO-2"]
    assert not item["same_batch"]
    [own] = check(tmp_path, b1)   # building batch-1 again would make a second copy of its unmerged work
    assert own["same_batch"]

    anyway = run(tmp_path, b2, "--build-anyway")
    assert "Building anyway" in anyway.stdout, anyway.stdout + anyway.stderr
    state = runs_of(project, b2)[-1]
    assert state["built_without"][0]["run_id"] == run_id and state["built_without"][0]["tickets"] == ["DEMO-1", "DEMO-2"]
    assert any("Built without unmerged work from" in w and "calc/batch-1" in w for w in state["warnings"]), state["warnings"]

    # Once batch-1 is merged it no longer counts.
    ws = Path(json.loads(json.dumps(state))["workspace"])
    subprocess.run(["git", "-C", str(ws), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-edit", branch],
                   check=True, capture_output=True)
    assert all(x["batch"] != "batch-1" for x in check(tmp_path, b2))


def test_a_run_set_aside_no_longer_counts_and_continuing_it_counts_it_again(tmp_path):
    project, b1, b2 = two_batches(tmp_path)
    assert run(tmp_path, b1).returncode == 2
    run_id = runs_of(project, b1)[-1]["run_id"]
    assert check(tmp_path, b2, set_aside=run_id) == []
    assert runs_of(project, b1)[-1]["set_aside"] == {"at": "now"}
    assert run(tmp_path, b1, "--resume", run_id, "--approve", "DEMO-2").returncode == 0
    assert "set_aside" not in runs_of(project, b1)[-1]
    assert [x["run_id"] for x in check(tmp_path, b2)] == [run_id]
    # A run recorded on another computer (or before the factory moved) is matched by unit and batch name.
    record = project / "runs" / f"{run_id}.json"
    state = json.loads(record.read_text())
    state["batch"] = "/elsewhere/factory/projects/demo/services/calc/tickets/batch-1"
    record.write_text(json.dumps(state))
    assert [x["same_batch"] for x in check(tmp_path, b1)] == [True]
    # A deleted branch means the work is gone: nothing to warn about.
    ws = Path(runs_of(project, b1)[-1]["workspace"])
    wt = runs_of(project, b1)[-1]["worktree"]
    subprocess.run(["git", "-C", str(ws), "worktree", "remove", "--force", wt], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "branch", "-D", runs_of(project, b1)[-1]["branch"]], check=True,
                   capture_output=True)
    assert check(tmp_path, b2) == []


def test_the_console_warns_and_offers_merge_set_aside_or_build_anyway(tmp_path):
    root = tmp_path / "factory"
    project, b1, b2 = two_batches(root, workspace=False)
    base, proc = start_console(root, fake_claude=FAKE)
    api = "/api/projects/demo/units/calc/batches"
    try:
        assert wait(base, call(base, "POST", "/api/projects/demo/setup")[1]["id"])["status"] == "succeeded"
        assert call(base, "GET", f"{api}/batch-2")[1]["unmerged_work"] == []
        assert wait(base, call(base, "POST", f"{api}/batch-1/run", {"builder": "fixture"})[1]["id"])["status"] == "paused"
        run_id = call(base, "GET", f"{api}/batch-1")[1]["latest_run"]["run_id"]
        job = wait(base, call(base, "POST", f"{api}/batch-1/resume",
                              {"run_id": run_id, "approve": ["DEMO-2"], "builder": "fixture"})[1]["id"])
        assert job["status"] == "succeeded"

        [item] = call(base, "GET", f"{api}/batch-2")[1]["unmerged_work"]
        assert item["unit_name"] == "calc" and item["batch"] == "batch-1" and item["status"] == "completed"
        status, refused = call(base, "POST", f"{api}/batch-2/run", {"builder": "fixture"})
        assert status == 400 and "Not started" in refused["error"] and "calc/batch-1" in refused["error"]
        assert call(base, "GET", "/api/projects/demo/next")[1]["title"] == \
            "Look at the built work in calc/batch-1, then merge it"

        # Won't merge it: batch-1's run stops counting, and batch-1 reads as not built.
        status, r = call(base, "POST", f"/api/projects/demo/runs/{run_id}/set-aside", {"on": True})
        assert status == 200 and r["set_aside"] is True
        assert call(base, "GET", f"{api}/batch-2")[1]["unmerged_work"] == []
        b = call(base, "GET", f"{api}/batch-1")[1]
        assert b["latest_run"]["set_aside"] and {t["status"] for t in b["tickets"]} == {"not_built"}
        assert call(base, "GET", "/api/projects/demo/next")[1]["title"] == "Build calc/batch-1"
        # ... and undone.
        assert call(base, "POST", f"/api/projects/demo/runs/{run_id}/set-aside", {"on": False})[1]["set_aside"] is False
        assert len(call(base, "GET", f"{api}/batch-2")[1]["unmerged_work"]) == 1
        assert call(base, "POST", "/api/projects/demo/runs/../../x/set-aside", {"on": True})[0] == 404
        assert call(base, "POST", "/api/projects/demo/runs/no-such-run/set-aside", {"on": True})[0] == 404

        # Build anyway: the run starts, and records what it was built without.
        job = wait(base, call(base, "POST", f"{api}/batch-2/run", {"builder": "fixture", "build_anyway": True})[1]["id"])
        assert "Building anyway" in "\n".join(job["lines"])
        state = runs_of(project, b2)[-1]
        assert state["built_without"][0]["run_id"] == run_id
    finally:
        proc.terminate()
