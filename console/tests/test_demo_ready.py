"""DEMO READY: on by default; the rules reach Claude when it plans and when it builds; tickets that ask for a
password, a PIN or a code are caught."""
import sys
from pathlib import Path
from types import SimpleNamespace

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from core import demo_ready  # noqa: E402
from core.runner.builders import BuildContext, ClaudeBuilder  # noqa: E402


def test_the_setting_is_on_unless_switched_off(tmp_path):
    assert demo_ready.is_on({}) and demo_ready.is_on({"demo_ready": True}) and not demo_ready.is_on({"demo_ready": False})
    f = tmp_path / "project.yaml"
    f.write_text("# my project\nname: X  # keep this comment\nworkspace: ../x\n")
    demo_ready.set_in_file(f, False)
    assert f.read_text().endswith("demo_ready: false\n") and "# keep this comment" in f.read_text()
    demo_ready.set_in_file(f, True)
    assert f.read_text().count("demo_ready:") == 1 and "demo_ready: true" in f.read_text()


def test_tickets_asking_for_secrets_are_caught():
    asks = ["Sign in with a password and email", "Enter the 4-digit PIN to start", "Show a Sign up button",
            "Password field on the form", "The panel uses a one-time code", "Verify by email with a magic link"]
    fine = ["No passwords or PINs; pick a person from the list.", "Pin a note to the board",
            "Teachers sign in without a password", "pin the header", "Pick a person; no sign-up."]
    for text in asks:
        assert demo_ready.findings({"description": text}), text
    for text in fine:
        assert not demo_ready.findings({"description": text}), text
    # What a ticket rules out (scope.out) is not a request.
    assert not demo_ready.findings({"scope": {"out": ["Passwords and accounts"]}})


def test_check_names_the_file_and_what_to_change(tmp_path):
    t = tmp_path / "services" / "app" / "tickets" / "batch-1" / "001-login.yaml"
    t.parent.mkdir(parents=True)
    t.write_text("id: A-1\ntitle: Add a login page\ndescription: Teachers sign in with a password.\n")
    found = demo_ready.check_tickets(tmp_path, ["services/app/tickets/batch-1/001-login.yaml", "project.yaml"])
    assert len(found) == 1 and found[0].startswith("services/app/tickets/batch-1/001-login.yaml: DEMO READY is on")
    assert "one-click pick from the demo people" in found[0]


def _prompt(tmp_path, on):
    ctx = BuildContext(ticket={"id": "A-1", "title": "Add a page"}, ticket_path=tmp_path / "t.yaml",
                       worktree=tmp_path, unit_dir=tmp_path, project_dir=tmp_path, fixtures_dir=tmp_path,
                       attempt=1, log_dir=tmp_path, project=SimpleNamespace(demo_ready=on, units={}))
    return ClaudeBuilder({}).prompt(ctx)


def test_the_builder_is_told_the_rules_only_when_it_is_on(tmp_path):
    assert "## DEMO READY" in _prompt(tmp_path, True)
    assert "Record every action a person takes in the shared store" in _prompt(tmp_path, True)
    assert "Build on what earlier tickets made, with their exact names" in _prompt(tmp_path, False)
    assert "## DEMO READY" not in _prompt(tmp_path, False)


def test_the_planner_is_told_the_rules_only_when_it_is_on():
    from console.backend import drafts
    on = drafts.build_prompt("project", "X", "A quiz.", meta={"mode": "project"})
    off = drafts.build_prompt("project", "X", "A quiz.", meta={"mode": "project", "demo_ready": False})
    assert "## DEMO READY (on for this project)" in on and "No passwords, PINs" in on
    assert "recorded at once as an activity record" in on and "the teacher's view and the report change" in on
    assert "## DEMO READY" not in off
