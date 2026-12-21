"""Tidy up (console/backend/tidying.py): what the factory no longer needs goes to the Trash (work/deleted
where there is no Trash, as here); what still holds work, or is in use, stays.

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_tidy.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.testing import call, copy_factory, start_console, wait  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
FAKE = Path(__file__).with_name("fake_claude.py")


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    batch = root / "projects" / "demo" / "services" / "calc" / "tickets" / "batch-1"
    return subprocess.run([sys.executable, str(root / "core" / "runner" / "run_batch.py"), str(batch),
                           "--builder", "fixture", "--no-report", *args], capture_output=True, text=True, cwd=root)


def runs(project: Path) -> list:
    return sorted((json.loads(f.read_text()) for f in (project / "runs").glob("*.json")), key=lambda s: s["started"])


def draft(root: Path, ident: str, **meta) -> Path:
    d = root / "work" / "drafts" / ident
    d.mkdir(parents=True)
    (d / "draft.json").write_text(json.dumps({"id": ident, "mode": "batch", "name": "demo", "created": time.time(),
                                              "description": "Add a multiply function to calc", **meta}))
    return d


def test_tidy_up_moves_what_is_not_needed_and_keeps_the_rest(tmp_path):
    root = copy_factory(tmp_path / "factory")
    project = root / "projects" / "demo"
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".DS_Store"))
    subprocess.run(["bash", str(project / "setup_workspace.sh")], check=True, capture_output=True)
    ws = root / "work" / "demo-workspace"

    # Run A completes; run B (built anyway) replaces it. B holds work that is not merged.
    assert run(root).returncode == 2
    first = runs(project)[-1]["run_id"]
    assert run(root, "--resume", first, "--approve", "DEMO-2").returncode == 0
    assert run(root, "--build-anyway").returncode == 2
    second = runs(project)[-1]["run_id"]
    assert run(root, "--resume", second, "--approve", "DEMO-2").returncode == 0
    a, b = runs(project)[0], runs(project)[1]

    saved = draft(root, "demo-saved", status="ready", saved=time.time())
    waiting = draft(root, "demo-waiting", status="ready")
    unfinished = draft(root, "demo-unfinished", status="drafting")
    wrong = draft(root, "demo-wrong", status="wrong_project")
    gone = draft(root, "Gone-batch", name="Gone", status="ready")
    (root / "work" / "old-dist").mkdir(parents=True)
    (root / "work" / "old-dist" / "index-old.js").write_text("x" * 5000)
    (root / "work" / "transfer").mkdir()
    (root / "work" / "transfer" / "copy.tgz").write_text("x")
    (root / "work" / "snapshot.tgz").write_text("x")
    orphan = root / "work" / "worktrees" / "Gone" / "web-batch-1-x"
    orphan.mkdir(parents=True)

    base, proc = start_console(root, fake_claude=FAKE)
    try:
        status, plan = call(base, "GET", "/api/tidy")
        assert status == 200, plan
        items = {i["id"]: i for i in plan["items"]}
        assert items[f"copy:demo/{a['run_id']}"]["ticked"] and "later run" in items[f"copy:demo/{a['run_id']}"]["why"]
        assert f"copy:demo/{b['run_id']}" not in items
        assert any(b["run_id"] in k and "not merged" in k for k in plan["kept"])
        assert items["copy:Gone/web-batch-1-x"]["ticked"]
        assert items["draft:demo-unfinished"]["ticked"] and "did not finish" in items["draft:demo-unfinished"]["why"]
        assert items["draft:demo-wrong"]["ticked"] and items["draft:Gone-batch"]["ticked"]
        assert not items["draft:demo-saved"]["ticked"] and "already saved" in items["draft:demo-saved"]["why"]
        assert "draft:demo-waiting" not in items   # waiting for your review: left alone
        assert "multiply" in items["draft:demo-unfinished"]["detail"]
        assert {"files:old-dist", "files:transfer", "files:archives"} <= set(items)
        assert items["files:old-dist"]["bytes"] >= 4096
        assert not any("demo-workspace" in p for i in plan["items"] for p in i["paths"])   # a project's repository
        assert {g["id"] for g in plan["groups"]} == {"copies", "drafts", "files"}

        assert call(base, "POST", "/api/tidy", {"ids": []})[0] == 400
        ticked = [i["id"] for i in plan["items"] if i["ticked"]] + ["copy:demo/not-offered"]
        job = wait(base, call(base, "POST", "/api/tidy", {"ids": ticked})[1]["id"])
        assert job["status"] == "succeeded", job["lines"]
        assert len(job["result"]["moved"]) == len(ticked) - 1 and job["result"]["skipped"] == ["copy:demo/not-offered"]
        assert job["result"]["freed_bytes"] > 0

        # Gone from work/, now in work/deleted; git no longer lists the copy, but its branch is still there.
        assert not Path(a["worktree"]).exists() and Path(b["worktree"]).exists()
        listed = subprocess.run(["git", "-C", str(ws), "worktree", "list"], capture_output=True, text=True).stdout
        assert a["run_id"] not in listed and b["run_id"] in listed
        assert subprocess.run(["git", "-C", str(ws), "rev-parse", "--verify", a["branch"]], capture_output=True).returncode == 0
        for path in (unfinished, wrong, gone, orphan, root / "work" / "old-dist", root / "work" / "snapshot.tgz"):
            assert not path.exists(), path
        assert saved.exists() and waiting.exists() and ws.exists()
        trashed = [p.name for p in (root / "work" / "deleted").iterdir()]
        assert len(trashed) == len(ticked) - 1 and all("tidied" in n for n in trashed)
        assert any(n.startswith("New batch for demo (") and " - " not in n.split("(")[0] for n in trashed)
        assert not (root / "work" / "worktrees" / "Gone").exists()

        # Once B is merged, its copy can go too.
        subprocess.run(["git", "-C", str(ws), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-edit",
                        b["branch"]], check=True, capture_output=True)
        items = {i["id"]: i for i in call(base, "GET", "/api/tidy")[1]["items"]}
        assert items[f"copy:demo/{b['run_id']}"]["ticked"] and "merged" in items[f"copy:demo/{b['run_id']}"]["why"]
    finally:
        proc.terminate()
