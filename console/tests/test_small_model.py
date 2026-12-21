"""A smaller model for the first attempt of the smallest tickets (core/runner/builders.py ClaudeBuilder);
every retry goes back to the usual model."""
import json
import os
import stat
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from core.runner.builders import BuildContext, ClaudeBuilder  # noqa: E402


def ctx(tmp_path, size, attempt):
    return BuildContext(ticket={"id": "A-1", "title": "Add a page", "size": {"estimate": size}},
                        ticket_path=tmp_path / "t.yaml", worktree=tmp_path, unit_dir=tmp_path, project_dir=tmp_path,
                        fixtures_dir=tmp_path, attempt=attempt, log_dir=tmp_path)


def builder(sizes, command="claude"):
    return ClaudeBuilder({"claude": {"command": command, "model": "sonnet", "small_model": "haiku",
                                     "small_sizes": sizes}})


def test_the_smallest_tickets_first_attempt_uses_the_smaller_model(tmp_path):
    b = builder(["XS"])
    assert b.model_for(ctx(tmp_path, "XS", 1)) == "haiku"
    assert b.model_for(ctx(tmp_path, "XS", 2)) == "sonnet"     # a retry goes back to the usual model
    assert b.model_for(ctx(tmp_path, "S", 1)) == "sonnet"
    assert "haiku for XS tickets, first attempt" in b.describe()
    both = builder(["XS", "S"])
    assert both.model_for(ctx(tmp_path, "S", 1)) == "haiku" and "XS and S" in both.describe()


def test_off_by_default(tmp_path):
    b = builder([])
    assert b.model_for(ctx(tmp_path, "XS", 1)) == "sonnet" and "haiku" not in b.describe()


def test_the_model_reaches_claude_and_the_report(tmp_path):
    fake = tmp_path / "fake_claude.py"
    fake.write_text("#!" + sys.executable + "\n"
                    "import json, sys\n"
                    "sys.stdin.read()\n"
                    f"open({str(tmp_path / 'argv.json')!r}, 'w').write(json.dumps(sys.argv))\n"
                    "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'num_turns': 3,\n"
                    "                  'result': 'Done.', 'total_cost_usd': 0.04}))\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    b = builder(["XS"], command=str(fake))
    outcome = b.build(ctx(tmp_path, "XS", 1))
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[argv.index("--model") + 1] == "haiku"
    assert outcome.ok and outcome.details["model"] == "haiku" and outcome.message.endswith(", haiku")
    b.build(ctx(tmp_path, "XS", 2))
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[argv.index("--model") + 1] == "sonnet"
