#!/usr/bin/env python3
"""Make the PDF report card for a run.

Usage:
    python core/report/report_card.py projects/<project> [--run RUN_ID] [--no-claude] [--fresh]
        [--auth subscription|api_key] [--config PATH]

Writes projects/<project>/reports/<run-id>.pdf (by default the newest run).
Runs make their report automatically whenever they stop (config reports.auto);
use this to make one again, e.g. after merging.

The report says what the project is, how to use it, what the run's tickets
are for (why, what they add, how they are proven, their tests and coding
constraints), how the code works with a functional diagram, and the run's
details. Claude reads the code (read-only) to write the parts about using and
understanding the app; with --no-claude, or when Claude is not available,
those parts come from the README and the project's settings.

Exit codes: 0 made, 1 not made (no such run, or an error), 3 bad arguments or config.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parents[2]
if str(FACTORY_ROOT) not in sys.path:
    sys.path.insert(0, str(FACTORY_ROOT))

from core import project as proj  # noqa: E402
from core.report import content, narrative  # noqa: E402

DEFAULTS = {"auto": True, "folder": "reports", "narrative": "claude", "max_turns": 30, "timeout_seconds": 600}


@dataclass
class ReportSettings:
    auto: bool = True
    folder: str = "reports"
    narrative: str = "claude"      # claude | none
    max_turns: int = 30
    timeout: int = 600
    compress: bool = True


def settings_from(config: dict) -> ReportSettings:
    r = {**DEFAULTS, **(config.get("reports") or {})}
    return ReportSettings(auto=bool(r["auto"]), folder=str(r["folder"]), narrative=str(r["narrative"]),
                          max_turns=int(r["max_turns"]), timeout=int(r["timeout_seconds"]),
                          compress=os.environ.get("FACTORY_REPORT_UNCOMPRESSED") != "1")


def claude_settings(builder, rs: ReportSettings) -> narrative.ClaudeSettings | None:
    """How to ask Claude for the narrative: through the run's Claude builder (same sign-in), or a
    stand-in in tests. None when the run used a test builder or narratives are off."""
    if rs.narrative != "claude":
        return None
    if os.environ.get(narrative.FAKE_ENV):
        return narrative.ClaudeSettings(max_turns=rs.max_turns, timeout=rs.timeout)
    if builder is None or getattr(builder, "name", "") != "claude":
        return None
    return narrative.ClaudeSettings(command=builder.command, model=builder.model, env=builder._env(),
                                    max_turns=rs.max_turns, timeout=rs.timeout)


def git(repo: Path, *args) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def code_commit(state: dict) -> str:
    """The commit the tickets' code ends at: the last ticket's commit. A completed run's branch may end
    one commit later, with the report card and built output added for the repository
    (core/runner/publish.py); the code, and so Claude's cached narrative, belong to the ticket's commit."""
    return next((t.get("commit") for t in reversed(state.get("tickets") or []) if t.get("commit")), "")


def make(project, state: dict, rs: ReportSettings, claude: narrative.ClaudeSettings | None,
         log=print, fresh: bool = False) -> dict:
    """Make the report for a run record. Returns {"pdf", "made", "narrative", "cost_usd"} (pdf relative to the
    project folder)."""
    run_id = state["run_id"]
    folder = project.dir / rs.folder
    data = content.gather(project, state)
    data.module_sections = content.module_sections(project, state)
    worktree = Path(state.get("worktree") or "")
    temporary = None
    if not worktree.is_dir() and proj.is_git_repo(project.workspace) and state.get("branch"):
        # The run's worktree has gone (e.g. after merging): read the branch from a temporary checkout.
        commit = code_commit(state) or git(project.workspace, "rev-parse", "--verify", "-q", state["branch"])
        if commit:
            temporary = Path(tempfile.mkdtemp(prefix="report-")) / "checkout"
            if subprocess.run(["git", "-C", str(project.workspace), "worktree", "add", "--detach", "-q",
                               str(temporary), commit], capture_output=True).returncode == 0:
                worktree = temporary
            else:
                temporary = None
    try:
        commit = (code_commit(state) or git(worktree, "rev-parse", "HEAD")) if worktree.is_dir() else None
        if claude is not None:
            log("Making the report card: Claude is reading the code (usually one to three minutes)...")
        data.narrative, data.narrative_note, cost = narrative.narrative_for(
            data, worktree if worktree.is_dir() else None, commit, folder / f"{run_id}.narrative.json", claude,
            log_dir=folder / ".logs" / run_id, fresh=fresh)
    finally:
        if temporary is not None:
            subprocess.run(["git", "-C", str(project.workspace), "worktree", "remove", "--force", str(temporary)],
                           capture_output=True)
    from core.report import pdf   # needs reportlab; imported here so a missing package gives a clear message
    out = pdf.build(data, folder / f"{run_id}.pdf", compress=rs.compress)
    return {"pdf": str(out.relative_to(project.dir)), "made": data.generated.isoformat(timespec="seconds"),
            "narrative": data.narrative_note, "cost_usd": round(cost or 0.0, 4)}


def make_safely(project, state: dict, rs: ReportSettings, claude, log=print, fresh: bool = False) -> dict | None:
    """make(), but a report that cannot be made never stops anything: the reason is printed."""
    try:
        return make(project, state, rs, claude, log, fresh)
    except ModuleNotFoundError as exc:
        log(f"Report card not made: Python package {exc.name!r} is missing. "
            f"Install the factory's requirements: .venv/bin/pip install -r requirements.txt")
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        log(f"Report card not made: {type(exc).__name__}: {exc}")
    return None


def save_report_info(project, state: dict, info: dict) -> None:
    path = project.runs / f"{state['run_id']}.json"
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    record["report"] = info
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n")
    tmp.replace(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path, help="projects/<project>")
    parser.add_argument("--run", metavar="RUN_ID", help="default: the newest run")
    parser.add_argument("--no-claude", action="store_true", help="do not ask Claude to read the code")
    parser.add_argument("--fresh", action="store_true", help="ask Claude again even for the same commit")
    parser.add_argument("--auth", choices=["subscription", "api_key"], help="how Claude signs in (default: config)")
    parser.add_argument("--config", type=Path, help="factory config file (default: config/factory.yaml)")
    args = parser.parse_args(argv)

    from core.ticket_check import dor_check
    from core.runner.builders import BuilderError, ClaudeBuilder
    config_path = (args.config or Path(os.environ.get("FACTORY_CONFIG", dor_check.DEFAULT_CONFIG))).resolve()
    try:
        config = dor_check.load_config(config_path)
        dor_check.apply_config(config, config_path.parent.parent)
        project = proj.load_project(args.project.resolve(), dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
    except (OSError, ValueError, proj.ProjectError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    rs = settings_from(config)
    claude = None
    if not args.no_claude and rs.narrative == "claude":
        options = dict(config.get("builder") or {})
        if args.auth:
            options["auth"] = args.auth
        builder = ClaudeBuilder(options, (config.get("runner") or {}).get("strip_env_prefixes"))
        try:
            if not os.environ.get(narrative.FAKE_ENV):
                builder.preflight()
            claude = claude_settings(builder, rs)
        except BuilderError as exc:
            print(f"Claude is not available ({exc}); making the report without it.")
    try:
        state = content.load_run(project, args.run)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    info = make_safely(project, state, rs, claude, fresh=args.fresh)
    if info is None:
        return 1
    save_report_info(project, state, info)
    print(f"Report card: {project.dir / info['pdf']}")
    print(f"  {info['narrative']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
