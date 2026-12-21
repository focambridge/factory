"""Drafting: Claude writes the plan's files with its Write tool, one by one, then replies with a short summary
(console/backend/drafts.py ask_claude). A plan bigger than any single reply is not cut off."""
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from console.backend import drafts  # noqa: E402

FAKE = Path(__file__).with_name("fake_claude_files.py")


class Job:
    procs: list = []
    stop_requested = ""

    def __init__(self):
        self.lines = []

    def log(self, line):
        self.lines.append(line)


def test_a_plan_written_file_by_file_is_read_back_whole(monkeypatch):
    monkeypatch.setenv("FACTORY_CONSOLE_FAKE_CLAUDE", str(FAKE))
    reply = drafts.ask_claude("Project name: Big\nDescription from the person:\nA big app.", Job())
    assert reply["summary"] == "A big plan, written file by file."
    assert set(reply["files"]) == {"project.yaml", "README.md", "seed/.gitignore", "seed/notes.md"}
    assert len(reply["files"]["README.md"]) > 300_000   # far more than one reply could hold


def test_a_revision_starts_from_the_draft_and_can_delete(monkeypatch):
    monkeypatch.setenv("FACTORY_CONSOLE_FAKE_CLAUDE", str(FAKE))
    current = {"project.yaml": "name: Big\n", "README.md": "# Big\n", "seed/notes.md": "notes\n"}
    reply = drafts.ask_claude("## What the person wants changed\nShorter.", Job(), start_files=current)
    assert reply["summary"] == "Revised: README.md, project.yaml, seed/notes.md"   # it saw the draft's files
    assert set(reply["files"]) == {"project.yaml", "README.md"}                      # notes.md deleted
    assert reply["files"]["README.md"].endswith("Revised.\n")


def test_the_prompt_asks_for_files_and_a_short_reply():
    prompt = drafts.build_prompt("project", "X", "A quiz.", meta={"mode": "project"})
    assert "Write every file of the plan with the Write tool" in prompt
    assert '{"summary": "two or three sentences' in prompt and '"files": {"project.yaml"' not in prompt


def test_a_closing_message_without_files_or_json_fails_plainly(tmp_path):
    try:
        drafts.read_reply("I could not do it.", tmp_path)
    except drafts.BadRequest as exc:
        assert "not valid JSON" in str(exc)
    else:
        raise AssertionError("expected BadRequest")
    (tmp_path / "project.yaml").write_text("name: X\n")
    assert drafts.read_reply("Done, no JSON here.", tmp_path)["files"] == {"project.yaml": "name: X\n"}
