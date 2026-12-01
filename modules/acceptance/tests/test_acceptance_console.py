"""The acceptance layer in the console: tab, spec-first drafting, retrofitting a project.

The console runs on a copy of the factory with only this module, and a stand-in
for Claude (fake_claude.py next to this file).
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from acceptance_helpers import UNIT, ticket, write
from console.testing import call, copy_factory, start_console, wait

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture(scope="module")
def console(tmp_path_factory):
    root = copy_factory(tmp_path_factory.mktemp("factory"), modules=["acceptance"], fixtures=False)
    # An existing project that does not use the module yet.
    project = root / "projects" / "calc"
    write(project / "project.yaml", {"name": "calc", "workspace": "../../work/calc-workspace"})
    write(project / "services" / "calc" / "unit.yaml", UNIT)
    write(project / "services" / "calc" / "tickets" / "batch-1" / "001-subtract.yaml",
          ticket("CA-1", 1, "Subtract two numbers in the library", ["calc/", "tests/"]))
    base, proc = start_console(root, FAKE)
    yield base, root
    proc.terminate()


def actions(blocks: list) -> list:
    return [a for b in blocks if b["type"] == "actions" for a in b["items"]]


def test_module_is_offered(console):
    base, _ = console
    _, config = call(base, "GET", "/api/config")
    m = next(m for m in config["modules"] if m["name"] == "acceptance")
    assert m["new_project"]["button"] == "Draft the acceptance spec with Claude" and "error" not in m
    _, guide = call(base, "GET", "/api/guide")
    assert any(g["module"] == "acceptance" and "Test-first" in g["text"] for g in guide["modules"])
    _, project = call(base, "GET", "/api/projects/calc")
    assert project["modules"] == [] and {"module": "acceptance", "label": "Acceptance", "used": False} in \
        project["module_tabs"]
    _, view = call(base, "GET", "/api/projects/calc/modules/acceptance")
    assert view["used"] is False
    assert "Draft an acceptance spec with Claude" in [a["label"] for a in actions(view["blocks"])]


def test_spec_first_draft(console):
    base, root = console
    job = wait(base, call(base, "POST", "/api/drafts", {"name": "D901_Greeter", "modules": ["acceptance"],
                                                        "description": "A tiny tool that greets people politely."})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    draft_id = job["result"]["draft_id"]
    _, d = call(base, "GET", f"/api/drafts/{draft_id}")
    # Step 1: the spec only. The ticket Claude wrote anyway was dropped.
    assert d["stage"] == "spec" and d["no_tickets"] is True
    assert not any("/tickets/" in f for f in d["files"])
    assert "acceptance/features/F1-greet.yaml" in d["files"]
    assert d["check"]["ready"] is True, d["check"]
    assert "modules: [acceptance]" in (root / "work" / "drafts" / draft_id / "project.yaml").read_text()
    approve = actions(d["module_blocks"][0]["blocks"])[0]
    assert approve["label"] == "Approve the spec and draft the tickets" and not approve["disabled"]
    # The banner at the top says it is step 1 of 2, with the same Approve button, and how long the tickets take.
    step = d["next_step"]
    assert step["chip"] == "Step 1 of 2" and step["title"].startswith("Step 1 of 2: read the acceptance spec")
    assert step["actions"][0]["path"] == approve["path"] and "2 to 6 minutes" in step["expect"]
    _, drafts = call(base, "GET", "/api/drafts")
    assert next(x for x in drafts if x["id"] == draft_id)["label"] == "step 1 of 2"
    # There are no tickets yet, so the draft cannot be saved: the project would have nothing to build.
    status, refused = call(base, "POST", f"/api/drafts/{draft_id}/save")
    assert status == 400 and "no tickets yet" in refused["error"]
    # Step 2: approve; Claude drafts the tickets; the approved spec stays as it was.
    started = call(base, "POST", approve["path"])[1]
    assert started["expect"] == "usually 2 to 6 minutes" and "step 2 of 2" in started["then"]
    assert "gives up" in started["limit"]
    job = wait(base, started["id"])
    assert job["status"] == "succeeded", job["lines"]
    _, d = call(base, "GET", f"/api/drafts/{draft_id}")
    assert d["stage"] == "tickets" and d["rejected"] == []
    assert d["next_step"]["title"] == "Step 2 of 2: review the tickets below, then save"
    assert d["next_step"]["chip"] == "Step 2 of 2"
    settings = (root / "work" / "drafts" / draft_id / "acceptance" / "acceptance.yaml").read_text()
    assert "status: approved" in settings and "tdd: strict" in settings
    assert d["check"]["ready"] is True, d["check"]
    assert d["files"]["services/tool/tickets/batch-1/001-greet.yaml"]["ticket"]["acceptance"] == {
        "implements": ["F1-S1", "R1"]}
    assert call(base, "POST", f"/api/drafts/{draft_id}/save")[0] == 200
    # The saved project uses the module: its ticket shows the linked scenario.
    _, t = call(base, "GET", "/api/projects/D901_Greeter/units/tool/batches/batch-1/tickets/001-greet.yaml")
    assert t["check"]["verdict"] == "READY", t["check"]
    assert "features/" in t["effective"]["scope"]["protected_paths"]
    texts = [b.get("text", "") for s in t["module_blocks"] for b in s["blocks"]]
    assert any("Scenario: F1-S1 Greet Ann" in x for x in texts)
    _, view = call(base, "GET", "/api/projects/D901_Greeter/modules/acceptance")
    assert view["used"] is True and any(b["type"] == "stats" for b in view["blocks"])


def test_retrofit_existing_project(console):
    base, root = console
    job = wait(base, call(base, "POST", "/api/modules/acceptance/projects/calc/retrofit",
                          {"notes": "Keep it small."})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    draft_id = job["result"]["draft_id"]
    _, d = call(base, "GET", f"/api/drafts/{draft_id}")
    assert d["mode"] == "layer" and d["layer"] == "acceptance"
    assert sorted(d["files"]) == ["acceptance/acceptance.yaml", "acceptance/domain.yaml",
                                  "acceptance/features/F1-greet.yaml", "project.yaml"]
    assert d["check"]["ready"] is True, d["check"]
    status, d = call(base, "POST", f"/api/modules/acceptance/drafts/{draft_id}/approve")
    assert status == 200 and d["stage"] == "approved"
    status, saved = call(base, "POST", f"/api/drafts/{draft_id}/save")
    assert status == 200, saved
    _, project = call(base, "GET", "/api/projects/calc")
    assert project["modules"] == ["acceptance"]
    assert any("not covered by any ticket yet: F1-S1, R1" in w for w in project["check"]["warnings"])
    _, view = call(base, "GET", "/api/projects/calc/modules/acceptance")
    assert "Draft tickets for the 2 uncovered item(s)" in [a["label"] for a in actions(view["blocks"])]
    # The project's next step: its repository first, then building its ticket. With no tickets left
    # to build, the banner offers to draft the tickets the spec still needs.
    _, step = call(base, "GET", "/api/projects/calc/next")
    assert step["title"] == "Create the project's repository"
    assert wait(base, call(base, "POST", "/api/projects/calc/setup")[1]["id"])["status"] == "succeeded"
    _, step = call(base, "GET", "/api/projects/calc/next")
    assert step["title"] == "Build calc/batch-1"
    ticket_file = root / "projects" / "calc" / "services" / "calc" / "tickets" / "batch-1" / "001-subtract.yaml"
    kept = ticket_file.read_text()
    ticket_file.unlink()
    _, step = call(base, "GET", "/api/projects/calc/next")
    assert step["title"] == "Draft the tickets that build the acceptance spec" and "F1-S1, R1" in step["text"]
    assert step["actions"][0]["path"] == "/api/projects/calc/draft-batch" and step["expect"] == "usually 2 to 6 minutes"
    ticket_file.write_text(kept)
    # Spec files are saved through the module's route and checked; bad YAML and other paths are refused.
    assert call(base, "PUT", "/api/modules/acceptance/projects/calc/file",
                {"path": "acceptance/domain.yaml", "raw": "glossary: [unclosed"})[0] == 400
    assert call(base, "PUT", "/api/modules/acceptance/projects/calc/file",
                {"path": "../project.yaml", "raw": "name: x"})[0] == 400
    # Stop using it: the tab offers it again and the files stay.
    status, view = call(base, "POST", "/api/modules/acceptance/projects/calc/stop")
    assert status == 200 and view["used"] is False
    assert (root / "projects" / "calc" / "acceptance" / "acceptance.yaml").is_file()
    assert "modules" not in yaml.safe_load((root / "projects" / "calc" / "project.yaml").read_text())
