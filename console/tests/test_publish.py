"""What a completed run adds to the project's repository: the report card, the unit's built
output and a highlighted block at the top of README.md (core/runner/publish.py).

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests/test_publish.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.testing import copy_factory  # noqa: E402
from core import project as proj  # noqa: E402
from core.runner import publish  # noqa: E402

DEMO = Path(__file__).with_name("fixture_project") / "demo"
BUILD = "mkdir -p build && printf '<h1>calc</h1>\\n' > build/index.html"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def demo_factory(root: Path, publish_unit: bool = True) -> Path:
    """The demo project in a copied factory, its unit building build/index.html and publishing it to docs/."""
    copy_factory(root)
    project = root / "projects" / "demo"
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".DS_Store"))
    gitignore = project / "seed" / ".gitignore"
    gitignore.write_text(gitignore.read_text() + "build/\n")
    unit_yaml = project / "services" / "calc" / "unit.yaml"
    unit = yaml.safe_load(unit_yaml.read_text())
    unit["defaults"]["commands"]["build"] = BUILD
    if publish_unit:
        unit["publish"] = {"output": "build", "to": "docs"}
    unit_yaml.write_text(yaml.safe_dump(unit, sort_keys=False))
    subprocess.run(["bash", str(project / "setup_workspace.sh")], check=True, capture_output=True)
    return project


def run_batch(root: Path, *args: str) -> subprocess.CompletedProcess:
    batch = root / "projects" / "demo" / "services" / "calc" / "tickets" / "batch-1"
    return subprocess.run([sys.executable, str(root / "core" / "runner" / "run_batch.py"), str(batch),
                           "--builder", "fixture", *args], capture_output=True, text=True, cwd=root)


def latest_state(project: Path) -> dict:
    runs = sorted((project / "runs").glob("*.json"))
    return json.loads(runs[-1].read_text())


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    """The demo batch run to its approval pause, checked there, then approved and completed."""
    root = tmp_path_factory.mktemp("factory")
    project = demo_factory(root)
    paused = run_batch(root)
    assert paused.returncode == 2, paused.stdout + paused.stderr
    at_pause = latest_state(project)
    worktree = Path(at_pause["worktree"])
    pause_head = git(worktree, "rev-parse", "HEAD")
    pause_files = git(worktree, "ls-files")
    done = run_batch(root, "--resume", at_pause["run_id"], "--approve", "DEMO-2")
    assert done.returncode == 0, done.stdout + done.stderr
    return SimpleNamespace(root=root, project=project, at_pause=at_pause, pause_head=pause_head,
                           pause_files=pause_files, state=latest_state(project), out=done.stdout)


def test_a_paused_run_adds_nothing_to_the_repository(completed):
    assert "repository" not in completed.at_pause
    approved = next(t for t in completed.at_pause["tickets"] if t["id"] == "DEMO-2")
    assert completed.pause_head == approved["commit"]          # resumable: the branch ends at the last ticket
    assert "report-cards/" not in completed.pause_files and "docs/" not in completed.pause_files


def test_a_completed_run_commits_its_report_card_built_site_and_readme(completed):
    state, worktree = completed.state, Path(completed.state["worktree"])
    added = state["repository"]
    run_id = state["run_id"]
    card = f"report-cards/{run_id}.pdf"
    assert added["commit"] == git(worktree, "rev-parse", "HEAD") == git(worktree, "rev-parse", state["branch"])
    assert added["files"] == [card, "docs/", "README.md"] and added["warnings"] == []
    # One commit after the last ticket, holding only these files.
    last_ticket = next(t for t in state["tickets"] if t["id"] == "DEMO-3")["commit"]
    assert git(worktree, "rev-parse", "HEAD~1") == last_ticket
    assert sorted(git(worktree, "show", "--name-only", "--format=", "HEAD").split()) == \
        sorted([card, "docs/index.html", "README.md"])
    message = git(worktree, "log", "-1", "--format=%B")
    assert message.startswith(f"Factory: report card and built output for run {run_id}")
    assert f"Factory-Run: {run_id}" in message and "Factory-Unit: services/calc" in message
    assert "Factory-Ticket" not in message                     # it is not a ticket
    # The files themselves.
    assert (worktree / card).read_bytes() == (completed.project / "reports" / f"{run_id}.pdf").read_bytes()
    assert (worktree / card).read_bytes().startswith(b"%PDF")
    assert (worktree / "docs" / "index.html").read_text() == "<h1>calc</h1>\n"
    readme = (worktree / "README.md").read_text()
    assert readme.startswith("# demo\n\n" + publish.START)              # the repo had no README: one is made,
    assert readme.endswith(publish.END + "\n\nA single Python library, to show the smallest project and the "
                           "retry and approval flow.\n")             # with the project's description
    assert readme.count(publish.START) == 1 and readme.count(publish.END) == 1
    assert "> [!NOTE]" in readme and f"**Report card: [{card}]({card})**" in readme
    assert "**Built site: [docs/](docs/)**" in readme and "Earlier report cards" not in readme
    assert "Added to the repository on" in completed.out and "added    " in completed.out


def test_the_publish_copy_is_rebuilt_from_the_last_commit(completed):
    worktree = Path(completed.state["worktree"])
    log = completed.project / "reports" / ".logs" / f"{completed.state['run_id']}.publish-build.log"
    assert log.is_file() and "build/index.html" in log.read_text()
    assert git(worktree, "status", "--porcelain") == ""        # build/ stays ignored, nothing left over


def test_merging_brings_the_results_into_the_base_branch(completed):
    state = completed.state
    workspace = Path(state["workspace"])
    git(workspace, "merge", "--no-edit", state["branch"])
    assert (workspace / "report-cards" / f"{state['run_id']}.pdf").is_file()
    assert (workspace / "docs" / "index.html").is_file()
    assert publish.START in (workspace / "README.md").read_text()


# ------------------------------------------------------------- the pieces

def test_the_readme_block_goes_under_the_title_and_is_replaced_not_repeated():
    state = {"run_id": "web-batch-1-1", "batch": "/x/tickets/batch-1", "finished": "2026-12-04T16:53:00+00:00"}
    text = "# My app\n\nWhat it does.\n\n## Using it\n"
    once = publish.place_block(text, publish.readme_block(state, "services/web", "report-cards/web-batch-1-1.pdf",
                                                          [("site", "docs")], False))
    assert once.startswith("# My app\n\n" + publish.START)
    assert once.endswith(publish.END + "\n\nWhat it does.\n\n## Using it\n")
    assert "completed 4 Dec 2026" in once and "(services/web, batch-1)" in once
    state2 = {**state, "run_id": "web-batch-2-2", "batch": "/x/tickets/batch-2"}
    twice = publish.place_block(once, publish.readme_block(state2, "services/web", "report-cards/web-batch-2-2.pdf",
                                                           [("site", "docs")], True))
    assert twice.count(publish.START) == 1 and "web-batch-1-1" not in twice and "web-batch-2-2.pdf" in twice
    assert "Earlier report cards are in [report-cards/](report-cards/)." in twice
    assert twice.endswith("What it does.\n\n## Using it\n")
    # No title: the block goes first.
    assert publish.place_block("Notes.\n", "B\n") == "B\n\nNotes.\n"


def test_settings_come_from_config():
    assert publish.settings_from({}) == publish.RepoSettings()
    off = publish.settings_from({"repository": {"report_card": False, "readme": False, "report_folder": "/cards/"}})
    assert (off.report_card, off.readme, off.report_folder) == (False, False, "cards")


def test_with_everything_off_a_run_adds_nothing(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    unit = SimpleNamespace(publish=None, label="services/x", path="services/x", defaults={},
                           repo_dir=lambda root: root / "services" / "x")
    project = SimpleNamespace(name="p", units={"x": unit}, source=tmp_path / "project.yaml")
    state = {"run_id": "x-batch-1-1", "worktree": str(repo), "batch": "batch-1"}
    rs = publish.RepoSettings(report_card=False)
    assert publish.publish(state, project, unit, rs, None) is None
    assert git(repo, "rev-list", "--count", "HEAD") == "1"


def test_publish_settings_are_checked(tmp_path):
    def unit_dir(name: str, data: dict) -> Path:
        d = tmp_path / "services" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "unit.yaml").write_text(yaml.safe_dump({"kind": "service", "description": "A unit for tests.", **data}))
        return d

    schema = FACTORY / "schema" / "unit.schema.json"
    ok = proj.load_unit(unit_dir("web", {"publish": {"output": "dist"}}), "none", schema)
    assert ok.publish == {"output": "dist", "to": "site/web", "command": None}
    for bad in ({"output": "../dist"}, {"output": "dist", "to": "."}, {"output": "dist", "to": "../out"},
                {"output": "dist", "to": ".git/x"}):
        with pytest.raises(proj.ProjectError):
            proj.load_unit(unit_dir("bad", {"publish": bad}), "none", schema)
    # The copy must live outside every unit's folder.
    api = proj.load_unit(unit_dir("api", {}), "none", schema)
    clash = proj.load_unit(unit_dir("web", {"publish": {"output": "dist", "to": "services/api/site"}}), "none", schema)
    project = SimpleNamespace(units={"web": clash, "api": api}, stages=[], name="p", modules=[])
    errors, _ = proj.check_project(project)
    assert any("overlaps unit api" in e for e in errors), errors
    project = SimpleNamespace(units={"web": ok, "api": api}, stages=[], name="p", modules=[])
    errors, _ = proj.check_project(project)
    assert not any("publish" in e for e in errors), errors
