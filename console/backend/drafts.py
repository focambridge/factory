"""Claude-drafted projects and batches, held in work/drafts until the person saves them.

A draft is a folder shaped like a factory project. Claude writes its files from a
name and a description (or, for a new batch, from an existing project and a
description); the gate checks it; the person reviews, edits or asks for a
revision, then saves it into projects/.

Modes: project (a new project), batch (new tickets for a project), layer (an
optional module's files added to an existing project). Optional modules can
add to the prompt, allow extra files, check the draft and hold back tickets
until a first stage is approved (meta "no_tickets").
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from . import factory as fx
from .factory import BadRequest, FACTORY_ROOT, NotFound, dor_check, modules, proj
from core import demo_ready

GUIDE = Path(__file__).with_name("planning_guide.md")
DRAFT_TIMEOUT = 1800
DRAFT_MAX_TURNS = 120   # Claude writes each file with its own tool call: a big plan takes many turns
DRAFT_LIMIT = f"If Claude has not replied after {DRAFT_TIMEOUT // 60} minutes, it gives up and says so here."


def _timing(then: str) -> dict:
    """expect/then/limit for a drafting job."""
    return {"expect": fx.DRAFT_EXPECT, "expect_max": fx.DRAFT_EXPECT_MAX, "then": then, "limit": DRAFT_LIMIT}
UNIT_FILE = r"(services|integrations)/[a-z][a-z0-9-]*/unit\.yaml"
TICKET_FILE = r"(services|integrations)/[a-z][a-z0-9-]*/tickets/batch-[0-9]+/[A-Za-z0-9._-]+\.ya?ml"
PROJECT_PARTS = [r"project\.yaml", r"README\.md", UNIT_FILE, TICKET_FILE, r"seed/[A-Za-z0-9._/-]+"]
PROJECT_FILES = re.compile("^(" + "|".join(PROJECT_PARTS) + ")$")
BATCH_FILES = re.compile(f"^({UNIT_FILE}|{TICKET_FILE})$")
SKIP_COPY = {"artifacts", "runs", "fixtures", ".DS_Store"}


def drafts_dir() -> Path:
    d = FACTORY_ROOT / "work" / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _draft_dir(draft_id: str) -> Path:
    if not re.match(r"^[A-Za-z0-9_-]+$", draft_id or ""):
        raise NotFound("no such draft")
    d = drafts_dir() / draft_id
    if not (d / "draft.json").is_file():
        raise NotFound("no such draft")
    return d


def _meta(d: Path) -> dict:
    return json.loads((d / "draft.json").read_text())


def _save_meta(d: Path, meta: dict) -> None:
    (d / "draft.json").write_text(json.dumps(meta, indent=2))


def default_workspace(name: str) -> str:
    target = FACTORY_ROOT.parent / name
    home = Path.home()
    try:
        return "~/" + str(target.relative_to(home))
    except ValueError:
        return str(target)


# ----------------------------------------------------------------- modules

def draft_modules(meta: dict) -> list:
    """The modules a draft uses (for a batch: the project's)."""
    fx.config()
    out = []
    for name in meta.get("modules") or []:
        try:
            out.append(modules.load(name))
        except modules.ModuleError:
            continue
    return out


def patterns_for(meta: dict) -> re.Pattern:
    """The files Claude may write in this draft."""
    extra = [x for m in draft_modules(meta) for x in (m.draft_files() or [])]
    mode = meta.get("mode")
    if mode == "batch":
        return BATCH_FILES
    if mode == "layer":
        return re.compile("^(" + "|".join([r"project\.yaml", r"README\.md", *extra]) + ")$")
    parts = [x for x in PROJECT_PARTS if not (meta.get("no_tickets") and x == TICKET_FILE)]
    return re.compile("^(" + "|".join(parts + extra) + ")$")


# ------------------------------------------------------------------ prompt

def _read(path: Path) -> str:
    return fx.read_text(path)


def _example_ticket() -> str:
    """A gate-passing ticket shipped with the console, as a style example."""
    return _read(Path(__file__).with_name("example_ticket.yaml"))


def build_prompt(mode: str, name: str, description: str, existing: dict | None = None,
                 current: dict | None = None, gate: dict | None = None, feedback: str = "",
                 meta: dict | None = None, draft_dir: Path | None = None) -> str:
    fx.config()
    meta = meta or {"mode": mode}
    parts = [
        "You are the planner for a software factory. Write every file of the plan with the Write tool, one call "
        "per file, at its path relative to the current folder. Use no tools other than Write, Edit and Read, and "
        "only on files in this folder. When every file is written, reply with one short JSON object only (see "
        "Output below).",
        "", _read(GUIDE), "",
        "## The ticket JSON Schema", "```json", _read(dor_check.SCHEMA_PATH), "```",
        "## The unit JSON Schema", "```json", _read(dor_check.UNIT_SCHEMA_PATH), "```",
        "## The project JSON Schema", "```json", _read(dor_check.PROJECT_SCHEMA_PATH), "```",
        "## An example ticket that passes the gate (style only; do not copy its content)",
        "```yaml", _example_ticket(), "```",
    ]
    for m in draft_modules(meta):
        lines = m.draft_prompt(mode, meta, draft_dir) or []
        if lines:
            parts += [""] + list(lines)
    if mode in ("project", "batch") and meta.get("demo_ready", True):
        parts += [""] + demo_ready.planner_lines()
    if mode == "layer":
        parts += ["", "## The existing project"]
        for path, text in (existing or {}).items():
            parts += [f"### {path}", "```", text, "```"]
        parts += ["", "## Notes from the person", description.strip() or "(none)"]
    elif mode == "project":
        parts += ["", "## The request", f"Project name: {name}",
                  f"Workspace (use exactly): {default_workspace(name)}",
                  "Description from the person:", description.strip()]
    else:
        parts += ["", "## The existing project (do not rewrite these files)"]
        for path, text in (existing or {}).items():
            parts += [f"### {path}", "```", text, "```"]
        if current is None:
            parts += ["", *wrong_project_check(name)]
        parts += ["", "## The request: a new batch of tickets for this project",
                  f"Project: {name}",
                  f"Write files only under services/<unit>/tickets/{(existing or {}).get('__next_batch__', 'batch-N')}/ "
                  "(and a new services/<unit>/unit.yaml only if a new unit is needed). Ticket ids must not "
                  "repeat existing ids; earlier tickets are merged, so blocked_by may name them.",
                  "Description from the person:", description.strip()]
    if current is not None:
        parts += ["", "## Your previous draft"]
        for path, text in current.items():
            parts += [f"### {path}", "```", text, "```"]
        if gate:
            parts += ["", "## The gate's findings on that draft", "```json", json.dumps(gate, indent=1), "```"]
        parts += ["", "## What the person wants changed", feedback.strip() or "(fix the gate's findings)",
                  "", "These files are already in the current folder. Change only what needs changing: Edit a file, "
                  "or Write it again whole. Files you leave alone stay as they are. To remove a file, list its "
                  'path in "delete" in your reply. Then reply with the JSON object as before: '
                  '{"summary": "...", "delete": ["path", ...]} (leave out "delete" when nothing goes).']
    return "\n".join(parts) + "\n"


def wrong_project_check(name: str) -> list:
    """Prompt lines: Claude checks the request is about this project before planning a batch for it."""
    return [
        "## First: is this request about this project?",
        f"The person may have opened the wrong project by mistake. This project is {name}: its project.yaml, "
        "README and tickets are above. Before you plan, decide whether the description below is about this "
        "project. If it is clearly about a different app (users, features or a subject this project does not "
        "have), write no tickets and do not bend the request to fit this project. Reply with exactly this "
        "instead, and write no files:",
        '{"wrong_project": "one or two plain sentences: what the description is about, and why that is not '
        + name + '"}',
        "If it is about this project, plan the batch as usual.",
    ]


def stop_if_wrong_project(reply: dict, d: Path, meta: dict) -> None:
    """If Claude says the request is about another project, record it on the draft and stop: nothing is written."""
    why = str(reply.get("wrong_project") or "").strip()
    if not why:
        return
    meta.update(status="wrong_project", wrong_project=why)
    meta["history"].append({"at": time.time(), "action": "wrong project"})
    _save_meta(d, meta)
    raise BadRequest(f"Nothing was drafted for {meta['name']}. Claude says this description is about a different "
                     f"project: {why} Open the project it is about and draft the batch there. Your description is "
                     "kept on this draft's page, ready to copy.")


# ------------------------------------------------------------------ claude

def _claude_env() -> tuple:
    from core.runner.builders import ClaudeBuilder
    options = dict(fx.config().get("builder") or {})
    builder = ClaudeBuilder(options, (fx.config().get("runner") or {}).get("strip_env_prefixes"))
    builder.preflight()
    env = builder._env()
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = env.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "64000")
    return builder, env


def call_claude(prompt: str, job, workdir: Path | None = None) -> str:
    """Send a prompt to Claude Code headless and return the reply text.

    Claude Code's output goes to a temporary file, not a pipe. Nothing reads a pipe until
    Claude exits, and Claude Code can exit before a pipe has taken all of a large reply, which
    cut big plans off at the pipe's size (about 64 KB on macOS). A file takes it all."""
    if os.environ.get("FACTORY_CONSOLE_FAKE_CLAUDE"):
        cmd = [os.environ["FACTORY_CONSOLE_FAKE_CLAUDE"]]
        env = dict(os.environ)
    else:
        builder, env = _claude_env()
        if workdir is None:
            cmd = [builder.command, "-p", "--output-format", "json", "--max-turns", "2"]
        else:
            # Claude writes the files itself, in a folder of its own: no single reply has to hold the whole plan.
            cmd = [builder.command, "-p", "--output-format", "json", "--max-turns", str(DRAFT_MAX_TURNS),
                   "--permission-mode", "acceptEdits", "--allowedTools", "Write", "Edit", "Read",
                   "--disallowedTools", "Bash", "WebFetch", "WebSearch", "Task"]
        if builder.model:
            cmd += ["--model", str(builder.model)]
    job.log(f"Asking Claude to draft the plan. {fx.DRAFT_EXPECT.capitalize()}.")
    start = time.time()
    if getattr(job, "stop_requested", ""):
        raise BadRequest("stopped before Claude was asked")
    with tempfile.TemporaryFile("w+", encoding="utf-8") as out_file, \
            tempfile.TemporaryFile("w+", encoding="utf-8") as err_file:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out_file, stderr=err_file,
                                text=True, env=env, cwd=workdir or FACTORY_ROOT, start_new_session=True)
        if hasattr(job, "procs"):
            job.procs.append(proc)
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            while proc.poll() is None:
                for _ in range(10):   # check every half second, so a stop request is quick
                    time.sleep(0.5)
                    if proc.poll() is not None:
                        break
                if getattr(job, "stop_requested", ""):
                    proc.kill()
                    raise BadRequest(f"stopped: {job.stop_requested}")
                elapsed = int(time.time() - start)
                if elapsed % 30 < 5:
                    written = _count_files(workdir) if workdir else 0
                    job.log(f"  still working ({elapsed // 60}m {elapsed % 60:02d}s)"
                            + (f": {written} file{'s' if written != 1 else ''} written so far" if written else ""))
                if elapsed > DRAFT_TIMEOUT:
                    proc.kill()
                    raise BadRequest(f"Claude did not finish within {DRAFT_TIMEOUT // 60} minutes")
        finally:
            if proc in getattr(job, "procs", []):
                job.procs.remove(proc)
        out_file.seek(0)
        err_file.seek(0)
        out, err = out_file.read(), err_file.read()
    _keep_last_output(out, err)
    if proc.returncode != 0 and not out.strip():
        raise BadRequest(f"Claude exited with code {proc.returncode}: {err.strip()[-500:]}")
    try:
        envelope = json.loads(out)
    except ValueError:
        if out.lstrip().startswith('{"') and '"session_id"' in out[:4000]:
            raise BadRequest(f"Claude Code's output was cut off after {len(out):,} characters, before the end "
                             "of its reply. The whole output is in work/drafts/last-claude-output.txt.") from None
        return out
    if isinstance(envelope, dict) and envelope.get("type") == "result" and envelope.get("subtype") == "error_max_turns":
        raise BadRequest(f"Claude used all {DRAFT_MAX_TURNS} of its turns before it finished the plan. Try again; "
                         "if it happens again, describe less in one go.")
    if isinstance(envelope, dict) and "result" in envelope:
        if envelope.get("is_error"):
            raise BadRequest(f"Claude reported an error: {str(envelope.get('result'))[:500]}")
        if envelope.get("stop_reason") == "max_tokens":
            raise BadRequest("Claude's reply reached its length limit and was cut off. Try a shorter "
                             "description, or ask for fewer tickets in this first batch.")
        cost = envelope.get("total_cost_usd")
        job.log(f"Claude replied after {int(time.time() - start)}s" + (f" (${cost:.2f})" if cost else ""))
        return str(envelope["result"])
    return out


def _keep_last_output(out: str, err: str) -> None:
    """Keep Claude Code's last raw output, so a failed draft can be looked into."""
    try:
        (drafts_dir() / "last-claude-output.txt").write_text(
            out + ("\n\n----- stderr -----\n" + err if err.strip() else ""), encoding="utf-8")
    except OSError:
        pass


def _count_files(folder: Path) -> int:
    try:
        return sum(1 for p in folder.rglob("*") if p.is_file() and not _hidden(p.relative_to(folder)))
    except OSError:
        return 0


def _hidden(rel: Path) -> bool:
    """Claude Code's own files in the folder, not part of the plan."""
    return rel.parts[0] in (".claude", ".git") if rel.parts else True


def ask_claude(prompt: str, job, start_files: dict | None = None) -> dict:
    """Ask Claude to write the draft's files with its Write tool, in a scratch folder of its own (holding
    start_files to begin with, for a revision), then read them back. Returns {"summary", "files", ...}, as the
    single JSON reply used to. Each file is its own tool call, so however big the plan, no reply is cut off."""
    scratch = Path(tempfile.mkdtemp(prefix="factory-draft-"))
    try:
        for rel, text in (start_files or {}).items():
            target = fx.safe_child(scratch, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(text))
        where = (f"\n## Where to write\nThe current folder is {scratch}. Write each file at its full path there, "
                 f"for example {scratch / 'project.yaml'}.\n")
        text = call_claude(prompt + where, job, scratch)
        return read_reply(text, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def read_reply(text: str, folder: Path) -> dict:
    """The files Claude wrote in the folder, with its closing JSON (summary, delete, wrong_project)."""
    files = {}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if p.is_file() and not _hidden(rel):
            files[rel.as_posix()] = p.read_text(errors="replace")
    try:
        data = parse_reply_json(text)
    except BadRequest:
        if not files:
            raise
        data = {}   # the files are what matters; a missing summary is not worth failing the draft for
    returned = data.get("files")
    if isinstance(returned, dict):   # an older-style reply that carries the files itself
        files.update({str(k): v for k, v in returned.items()})
    for rel in data.get("delete") or []:
        files.pop(str(rel).strip(), None)
    data["files"] = files
    if not files and not str(data.get("wrong_project") or "").strip():
        raise BadRequest("Claude finished without writing any files. Try again.")
    return data


def parse_reply_json(text: str) -> dict:
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    candidate = fence.group(1) if fence else text[text.find("{"): text.rfind("}") + 1]
    try:
        data = json.loads(candidate)
    except ValueError as exc:
        raise BadRequest(f"Claude's closing message was not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise BadRequest("Claude's closing message was not a JSON object")
    return data


def extract_json(text: str) -> dict:
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    candidate = fence.group(1) if fence else text[text.find("{"): text.rfind("}") + 1]
    try:
        data = json.loads(candidate)
    except ValueError as exc:
        raise BadRequest(f"Claude's reply was not valid JSON ({exc}); it may have been cut off") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise BadRequest("Claude's reply had no files")
    return data


# ------------------------------------------------------------------ drafts

def _write_files(d: Path, files: dict, pattern: re.Pattern) -> list:
    written, rejected = [], []
    for rel, text in files.items():
        rel = str(rel).strip().lstrip("./") if str(rel).startswith("./") else str(rel).strip()
        if not pattern.match(rel) or proj.escapes(rel) or ".git/" in rel:
            rejected.append(rel)
            continue
        target = fx.safe_child(d, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(text) if str(text).endswith("\n") else str(text) + "\n")
        written.append(rel)
    if rejected:
        (d / "rejected-files.txt").write_text("\n".join(rejected) + "\n")
    elif (d / "rejected-files.txt").is_file():
        (d / "rejected-files.txt").unlink()  # from an earlier reply
    return sorted(written)


def _force_project_identity(d: Path, name: str, module_names: list | None = None) -> None:
    path = d / "project.yaml"
    if not path.is_file():
        path.write_text(f"name: {name}\ndescription: \"\"\nworkspace: {default_workspace(name)}\nbase_branch: main\n")
    text = path.read_text()
    text = re.sub(r"^name:.*$", f"name: {name}", text, count=1, flags=re.M)
    if re.search(r"^workspace:", text, re.M):
        text = re.sub(r"^workspace:.*$", f"workspace: {default_workspace(name)}", text, count=1, flags=re.M)
    else:
        text += f"workspace: {default_workspace(name)}\n"
    path.write_text(text)
    meta = _meta(d) if (d / "draft.json").is_file() else {}
    demo_ready.set_in_file(path, meta.get("demo_ready", True) is not False)
    if module_names:
        add_modules(path, module_names)


def add_modules(path: Path, module_names: list) -> None:
    """Make sure project.yaml lists these modules, keeping its comments."""
    try:
        modules.set_project_modules(path, add=module_names)
    except yaml.YAMLError:
        return


def check_draft(d: Path) -> dict:
    """The gate on every batch in the draft, plus project-level problems."""
    fx.config()
    result = {"project_error": None, "batches": [], "ready": False}
    try:
        project = proj.load_project(d, dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
    except proj.ProjectError as exc:
        result["project_error"] = str(exc)
        return result
    meta = _meta(d)
    only = set(meta.get("files", [])) if meta.get("mode") in ("batch", "layer") else None
    for unit in project.units.values():
        for b in unit.batches():
            rel_batch = str(b.relative_to(d))
            if only is not None and not any(f.startswith(rel_batch + "/") for f in only):
                continue
            gate = dor_check.check_directory(b, None)
            result["batches"].append({
                "unit": unit.name, "batch": b.name, "path": rel_batch,
                "verdict": gate["verdict"], "errors": gate["errors"],
                "warnings": [w for w in gate["warnings"] if "not a git repository yet" not in w],
                "tickets": gate["tickets"],
            })
    batches_ok = all(b["verdict"] == "READY" for b in result["batches"])
    result["modules"] = {}
    for m in draft_modules(meta):
        try:
            result["modules"][m.name] = m.check_draft(d, project, meta)
        except Exception as exc:  # noqa: BLE001 - shown to the person
            result["modules"][m.name] = {"ready": False, "errors": [f"{type(exc).__name__}: {exc}"], "warnings": []}
    modules_ok = all(r.get("ready") for r in result["modules"].values())
    if meta.get("mode") in ("project", "batch") and meta.get("demo_ready", True) is not False:
        result["demo_ready"] = {"errors": demo_ready.check_tickets(d, meta.get("files") or [])
                                + demo_ready.check_steps_files(d, meta.get("files") or [])}
        modules_ok = modules_ok and not result["demo_ready"]["errors"]
    if meta.get("no_tickets") or meta.get("mode") == "layer":
        result["ready"] = batches_ok and modules_ok
    else:
        result["ready"] = bool(result["batches"]) and batches_ok and modules_ok
    return result


def _files_of(d: Path, meta: dict) -> dict:
    return {rel: fx.read_text(d / rel) for rel in meta.get("files", []) if (d / rel).is_file()}


def start_project_draft(name: str, description: str, module_names: list | None = None, demo_on: bool = True):
    from . import jobs
    module_names = list(dict.fromkeys(module_names or []))
    for m in module_names:
        if m not in modules.installed():
            raise BadRequest(f"module {m!r} is not installed")
    if not fx.PROJECT_NAME.match(name or ""):
        raise BadRequest("Project names start with a letter and use letters, digits, _ or - (e.g. D501_Quiz_Builder)")
    if (fx.projects_dir() / name).exists():
        raise BadRequest(f"a project called {name} already exists")
    if len(description.strip()) < 30:
        raise BadRequest("Please describe the project in at least a sentence or two")
    draft_id = f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"

    def work(job):
        d = drafts_dir() / draft_id
        d.mkdir(parents=True)
        meta = {"id": draft_id, "mode": "project", "name": name, "description": description,
                "created": time.time(), "status": "drafting", "files": [], "history": [],
                "modules": module_names, "demo_ready": bool(demo_on)}
        job.log("DEMO READY is " + ("on: Claude plans it to be shown live on this Mac in Safari." if demo_on
                                     else "off: a full project, as the description says."))
        for m in draft_modules(meta):
            m.draft_start(meta)
        _save_meta(d, meta)
        reply = ask_claude(build_prompt("project", name, description, meta=meta, draft_dir=d), job)
        files = _write_files(d, reply["files"], patterns_for(meta))
        _force_project_identity(d, name, module_names)
        if "project.yaml" not in files:
            files.append("project.yaml")
        meta.update(status="ready", files=sorted(set(files)), summary=reply.get("summary", ""))
        meta["history"].append({"at": time.time(), "action": "drafted"})
        _save_meta(d, meta)
        meta["check"] = check_draft(d)
        _save_meta(d, meta)
        fix_after_draft(d, meta, job)
        job.log(f"Draft ready: {len(meta['files'])} files. "
                + ("The checks found no problems." if not problems(d, meta) else "Some problems are left."))
        return {"draft_id": draft_id}

    return jobs.start_callable("draft", f"Draft project {name}", None, work, {"draft_id": draft_id, "name": name},
                               **_timing("When it finishes, the draft opens for you to review. Nothing is saved "
                                         "until you press Save."))


def start_batch_draft(project_name: str, description: str, expected_project: str | None = None):
    """`expected_project` is the project named on the form the person filled in; if it is not the project
    the request is for, nothing is drafted (a form must never carry work from one project to another)."""
    from . import jobs
    project = fx.load(project_name)
    if expected_project is not None and expected_project != project.name:
        raise BadRequest(f"Nothing was drafted. The form was filled in for {expected_project}, but the request "
                         f"went to {project.name}. Open {expected_project} and draft the batch there.")
    if len(description.strip()) < 30:
        raise BadRequest("Please describe the new work in at least a sentence or two")
    draft_id = f"{project.name}-batch-{time.strftime('%Y%m%d-%H%M%S')}"

    def work(job):
        d = drafts_dir() / draft_id
        job.log(f"Project: {project.name}. A new batch goes into this project only.")
        shutil.copytree(project.dir, d, ignore=shutil.ignore_patterns(*SKIP_COPY))
        existing = {}
        for p in sorted(d.rglob("*")):
            rel = str(p.relative_to(d))
            if p.is_file() and (rel in ("project.yaml", "README.md") or rel.endswith("unit.yaml")
                                or "/tickets/" in rel) and not rel.startswith("seed/"):
                existing[rel] = fx.read_text(p)
        numbers = [int(m.group(1)) for rel in existing for m in [re.search(r"/tickets/batch-(\d+)/", rel)] if m]
        existing["__next_batch__"] = f"batch-{(max(numbers) if numbers else 0) + 1}"
        meta = {"id": draft_id, "mode": "batch", "name": project.name, "description": description,
                "created": time.time(), "status": "drafting", "files": [], "history": [],
                "next_batch": existing["__next_batch__"], "modules": list(project.modules),
                "demo_ready": project.demo_ready}
        job.log("DEMO READY is " + ("on for this project: the new tickets keep it simple and ready to show." if
                                     project.demo_ready else "off for this project."))
        _save_meta(d, meta)
        reply = ask_claude(build_prompt("batch", project.name, description, existing, meta=meta, draft_dir=d), job)
        stop_if_wrong_project(reply, d, meta)
        new_files = {k: v for k, v in reply["files"].items() if k not in existing or k.endswith("unit.yaml")}
        files = _write_files(d, new_files, BATCH_FILES)
        meta.update(status="ready", files=files, summary=reply.get("summary", ""))
        meta["history"].append({"at": time.time(), "action": "drafted"})
        _save_meta(d, meta)
        meta["check"] = check_draft(d)
        _save_meta(d, meta)
        fix_after_draft(d, meta, job)
        job.log(f"Draft ready: {len(meta['files'])} files.")
        return {"draft_id": draft_id}

    return jobs.start_callable("draft", f"Draft a new batch for {project.name}", project.name, work,
                               {"draft_id": draft_id, "name": project.name},
                               **_timing("When it finishes, the new tickets open as a draft for you to review. "
                                         "They are added to the project only when you save them."))


def existing_files(d: Path, meta: dict) -> dict | None:
    """For batch and layer drafts: the project's files that are not part of the draft."""
    if meta["mode"] not in ("batch", "layer"):
        return None
    existing = {}
    for p in sorted(d.rglob("*")):
        rel = str(p.relative_to(d))
        if not p.is_file() or rel in meta["files"] or rel.startswith("seed/") or rel in ("draft.json",
                                                                                          "rejected-files.txt"):
            continue
        if rel in ("project.yaml", "README.md") or rel.endswith(".yaml") or rel.endswith(".yml"):
            existing[rel] = fx.read_text(p)
    if meta["mode"] == "batch":
        existing["__next_batch__"] = meta.get("next_batch", "batch-N")
    return existing


def redraft(d: Path, meta: dict, feedback: str, job, keep: tuple = (), fix: bool = True) -> dict:
    """Ask Claude for the whole draft again with the person's feedback. Files under
    a `keep` prefix are left exactly as they are, whatever Claude returns. Then, if the
    checks find problems in what Claude wrote, Claude is asked once to fix them (fix=True)."""
    current = _files_of(d, meta)
    prompt = build_prompt(meta["mode"], meta["name"], meta["description"], existing_files(d, meta), current,
                          meta.get("check"), feedback, meta, d)
    reply = ask_claude(prompt, job, start_files=current)
    kept = lambda rel: any(rel == k or rel.startswith(k.rstrip("/") + "/") for k in keep)  # noqa: E731
    returned = {k: v for k, v in reply["files"].items() if not kept(str(k).strip())}
    for rel in meta["files"]:
        if rel not in reply["files"] and rel != "project.yaml" and not kept(rel) and (d / rel).is_file():
            (d / rel).unlink()
    files = _write_files(d, returned, patterns_for(meta))
    files += [rel for rel in meta["files"] if kept(rel) and (d / rel).is_file()]
    if meta["mode"] == "project":
        _force_project_identity(d, meta["name"], meta.get("modules"))
        files.append("project.yaml")
    elif meta["mode"] == "layer" and (d / "project.yaml").is_file():
        add_modules(d / "project.yaml", meta.get("modules") or [])
    meta.update(files=sorted(set(files)), summary=reply.get("summary", meta.get("summary", "")))
    meta["history"].append({"at": time.time(), "action": "revised", "feedback": feedback})
    _save_meta(d, meta)
    meta["check"] = check_draft(d)
    _save_meta(d, meta)
    if fix:
        fix_after_draft(d, meta, job, keep)
    return meta


# ---------------------------------------------------- problems, and fixing them

FIX_MARKER = "The factory's checks found these problems in the draft."
SPLIT_RULE = ("Where a ticket must be split (too big, or its title joins two things), replace it with smaller "
              "tickets that each do one thing, in order: give them the next free ids, renumber the sequence of the "
              "tickets after them, and update blocked_by and any mention of the old ticket in later tickets, so "
              "every ticket still only builds on earlier ones.")
YAML_STYLE = ("Write YAML in block style, one field per line. Never put text that contains a comma or a colon "
              "inside { } or [ ]; put such text in double quotes.")


def problems(d: Path, meta: dict, check: dict | None = None) -> list:
    """What the checks found that stops the draft from being used: [{"file", "text"}].
    `file` is the draft file to change, when it is known."""
    check = check if check is not None else (meta.get("check") or {})
    files = set(meta.get("files") or [])
    out = []
    if check.get("project_error"):
        out.append({"file": "project.yaml" if "project.yaml" in files else None, "text": check["project_error"]})
    for b in check.get("batches", []):
        for e in b.get("errors", []):
            out.append({"file": None, "text": f"{b['path']}: {e}"})
        for t in b.get("tickets", []):
            if t.get("verdict") == "READY":
                continue
            rel = f"{b['path']}/{t.get('file')}"
            for finding in (t.get("decompose") or []) + (t.get("needs_info") or []):
                out.append({"file": rel if rel in files else None,
                            "text": f"{rel} ({t.get('ticket') or t.get('file')}): {finding}"})
    for e in (check.get("demo_ready") or {}).get("errors") or []:
        first = str(e).split(":", 1)[0].strip()
        out.append({"file": first if first in files else None, "text": str(e)})
    for result in (check.get("modules") or {}).values():
        for e in result.get("errors") or []:
            first = str(e).split(":", 1)[0].strip()
            out.append({"file": first if first in files else None, "text": str(e)})
    return out


def fix_feedback(found: list) -> str:
    """What to ask Claude, to fix exactly these problems."""
    return "\n".join([FIX_MARKER, "Fix exactly these in the files in the current folder, and change nothing else:",
                      *[f"- {p['text']}" for p in found[:40]], YAML_STYLE, SPLIT_RULE])


def fix_after_draft(d: Path, meta: dict, job, keep: tuple = ()) -> None:
    """If the checks found problems in what Claude just wrote, ask Claude once to fix them, so
    the person is not handed a draft that cannot be used."""
    found = problems(d, meta)
    if not found:
        return
    job.log(f"The checks found {len(found)} problem{'s' if len(found) != 1 else ''} in Claude's draft. "
            "Asking Claude to fix them.")
    if hasattr(job, "expect"):
        job.expect = "usually 2 to 6 more minutes: Claude is fixing problems the checks found in its draft"
        job.expect_max = int(time.time() - job.started) + fx.DRAFT_EXPECT_MAX
    try:
        redraft(d, meta, fix_feedback(found), job, keep, fix=False)
    except BadRequest as exc:
        if getattr(job, "stop_requested", ""):
            raise
        job.log(f"Claude could not fix them ({exc}). The draft page lists the problems and how to fix them.")
        return
    left = problems(d, meta)
    job.log("Claude fixed them: the checks found no problems." if not left else
            f"{len(left)} problem{'s are' if len(left) != 1 else ' is'} left. The draft page lists "
            f"{'them' if len(left) != 1 else 'it'} and how to fix {'them' if len(left) != 1 else 'it'}.")


def start_fix(draft_id: str):
    """Ask Claude to fix exactly the problems the checks found in a draft (one click)."""
    from . import jobs
    d = _draft_dir(draft_id)
    meta = _meta(d)
    if meta.get("saved"):
        raise BadRequest("this draft has already been saved")
    if jobs.running(draft_id=draft_id):
        raise BadRequest("Claude is already working on this draft: the top of the page shows how far it has got.")
    meta["check"] = check_draft(d)
    found = problems(d, meta)
    if not found:
        raise BadRequest("The checks found nothing to fix in this draft.")

    def work(job):
        redraft(d, meta, fix_feedback(found), job, keep=tuple(meta.get("keep") or ()))
        return {"draft_id": draft_id}

    return jobs.start_callable("draft", f"Fix the problems in {meta['name']}", meta["name"] if meta["mode"] != "project"
                               else None, work, {"draft_id": draft_id, "name": meta["name"]},
                               **_timing("When it finishes, this page shows the draft again, checked. If any "
                                         "problem is left, the top of the page says how to fix it."))


def start_revision(draft_id: str, feedback: str):
    from . import jobs
    d = _draft_dir(draft_id)
    meta = _meta(d)

    def work(job):
        redraft(d, meta, feedback, job, keep=tuple(meta.get("keep") or ()))
        job.log("Revision ready.")
        return {"draft_id": draft_id}

    return jobs.start_callable("draft", f"Revise draft {meta['name']}", meta["name"] if meta["mode"] != "project"
                               else None, work, {"draft_id": draft_id, "name": meta["name"]},
                               **_timing("When it finishes, this page shows the revised draft and the gate's "
                                         "check of it."))


def start_layer_draft(project_name: str, module_name: str, notes: str, title: str, first: dict):
    """A draft that adds a module's files to an existing project (e.g. an acceptance spec).
    `first` sets extra meta (stage etc.) before Claude is asked."""
    from . import jobs
    project = fx.load(project_name)
    if module_name not in modules.installed():
        raise BadRequest(f"module {module_name!r} is not installed")
    draft_id = f"{project.name}-{module_name}-{time.strftime('%Y%m%d-%H%M%S')}"

    def work(job):
        d = drafts_dir() / draft_id
        shutil.copytree(project.dir, d, ignore=shutil.ignore_patterns(*SKIP_COPY))
        meta = {"id": draft_id, "mode": "layer", "name": project.name, "description": notes,
                "created": time.time(), "status": "drafting", "files": [], "history": [],
                "modules": sorted(set(project.modules) | {module_name}), "layer": module_name,
                "may_overwrite": ["project.yaml", "README.md"], **first}
        _save_meta(d, meta)
        prompt = build_prompt("layer", project.name, notes, existing_files(d, meta), meta=meta, draft_dir=d)
        reply = ask_claude(prompt, job)
        files = _write_files(d, reply["files"], patterns_for(meta))
        add_modules(d / "project.yaml", [module_name])
        files = sorted(set(files) | {"project.yaml"})
        meta.update(status="ready", files=files, summary=reply.get("summary", ""))
        meta["history"].append({"at": time.time(), "action": "drafted"})
        _save_meta(d, meta)
        meta["check"] = check_draft(d)
        _save_meta(d, meta)
        fix_after_draft(d, meta, job)
        job.log(f"Draft ready: {len(meta['files'])} files.")
        return {"draft_id": draft_id, "navigate": f"/drafts/{draft_id}"}

    return jobs.start_callable("draft", title, project.name, work, {"draft_id": draft_id, "name": project.name},
                               **_timing("When it finishes, the draft opens for you to review. Nothing changes in "
                                         "the project until you save it."))


def list_drafts() -> list:
    items = []
    for d in sorted(drafts_dir().iterdir(), reverse=True):
        if (d / "draft.json").is_file():
            m = _meta(d)
            items.append({k: m.get(k) for k in ("id", "mode", "name", "status", "created", "saved")}
                         | {"ready": (m.get("check") or {}).get("ready"), "label": _short_label(m)})
    return items


def _short_label(meta: dict) -> str:
    """Where a draft stands, in a word or two (the menu shows it)."""
    from . import jobs
    if jobs.running(draft_id=meta.get("id")):
        return "Claude is writing"
    if meta.get("status") == "wrong_project":
        return "wrong project"
    if meta.get("status") == "drafting":
        return "not finished"
    if meta.get("no_tickets") and meta.get("mode") in ("project", "batch"):
        return "step 1 of 2" if meta.get("stage") == "spec" else "no tickets yet"
    return "ready to save" if (meta.get("check") or {}).get("ready") else "needs changes"


def draft_detail(draft_id: str) -> dict:
    from . import jobs
    d = _draft_dir(draft_id)
    meta = _meta(d)
    # Check it again now (unless Claude is writing it), so problems are described by today's checks.
    if meta.get("status") == "ready" and not meta.get("saved") and not jobs.running(draft_id=draft_id):
        meta["check"] = check_draft(d)
        _save_meta(d, meta)
    files = {}
    for rel in meta.get("files", []):
        p = d / rel
        if p.is_file():
            entry = {"path": rel, "raw": fx.read_text(p)}
            if "/tickets/" in rel:
                try:
                    entry["ticket"] = dor_check.load_ticket(p)
                except Exception as exc:  # noqa: BLE001
                    entry["error"] = dor_check.describe_error(exc)
            files[rel] = entry
    rejected = fx.read_text(d / "rejected-files.txt").split()
    module_blocks = []
    for m in draft_modules(meta):
        try:
            blocks = m.draft_blocks(d, meta) or []
        except Exception as exc:  # noqa: BLE001 - shown to the person
            blocks = [{"type": "note", "tone": "bad", "text": f"{m.title}: {type(exc).__name__}: {exc}"}]
        if blocks:
            module_blocks.append({"module": m.name, "title": m.title, "blocks": blocks})
    detail = {**meta, "dir": str(d), "files": files, "rejected": rejected, "module_blocks": module_blocks,
              "has_tickets": any("/tickets/" in rel for rel in files)}
    from . import nextstep
    detail["next_step"] = nextstep.for_draft(d, detail)
    return detail


def save_draft_file(draft_id: str, rel: str, raw: str) -> dict:
    d = _draft_dir(draft_id)
    meta = _meta(d)
    if rel not in meta.get("files", []):
        raise BadRequest("only files in the draft can be edited here")
    if rel.endswith((".yaml", ".yml")):
        try:
            yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise BadRequest(dor_check.describe_error(exc)) from exc
    (d / rel).write_text(raw if raw.endswith("\n") else raw + "\n")
    if meta["mode"] == "project" and rel == "project.yaml":
        _force_project_identity(d, meta["name"], meta.get("modules"))
    meta["check"] = check_draft(d)
    meta["history"].append({"at": time.time(), "action": "edited", "file": rel})
    _save_meta(d, meta)
    return draft_detail(draft_id)


def save_draft(draft_id: str) -> dict:
    """Copy the draft into projects/. Returns the project name."""
    d = _draft_dir(draft_id)
    meta = _meta(d)
    if meta.get("saved"):
        raise BadRequest("this draft has already been saved")
    from . import jobs
    if jobs.running(draft_id=draft_id):
        raise BadRequest("Claude is still writing this draft. Wait until it finishes (the top of the page shows "
                         "how far it has got), then save.")
    if meta.get("status") == "wrong_project":
        raise BadRequest(f"Claude found this description is about a different project, so there is nothing to add "
                         f"to {meta['name']}. Discard this draft.")
    if meta.get("status") != "ready":
        raise BadRequest("Claude did not finish this draft, so there is nothing to save. Discard it and start again.")
    if meta.get("no_tickets") and meta["mode"] in ("project", "batch"):
        raise BadRequest("This draft has no tickets yet, so the project would have nothing to build. Finish the "
                         "step at the top of the page first: Claude then drafts the tickets, and you save after that.")
    if meta["mode"] == "project":
        target = fx.projects_dir() / meta["name"]
        if target.exists():
            raise BadRequest(f"a project called {meta['name']} already exists")
        shutil.copytree(d, target, ignore=shutil.ignore_patterns("draft.json", "rejected-files.txt"))
    else:
        target = fx.projects_dir() / meta["name"]
        if not (target / "project.yaml").is_file():
            raise BadRequest(f"The project {meta['name']} no longer exists, so these tickets have nowhere to go. "
                             "Nothing was saved. Discard this draft.")
        may_overwrite = set(meta.get("may_overwrite") or [])
        for rel in meta["files"]:
            dest = fx.safe_child(target, rel)
            if dest.exists() and not rel.endswith("unit.yaml") and rel not in may_overwrite:
                raise BadRequest(f"{rel} already exists in the project")
        for rel in meta["files"]:
            dest = fx.safe_child(target, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(d / rel, dest)
    meta["saved"] = time.time()
    meta["history"].append({"at": time.time(), "action": "saved"})
    _save_meta(d, meta)
    target_tab = {"batch": "/tickets", "layer": f"/m-{meta.get('layer')}"}.get(meta["mode"], "")
    return {"project": meta["name"], "navigate": f"/p/{meta['name']}{target_tab}"}


def discard_draft(draft_id: str) -> dict:
    """Throw a draft away, at any stage: if Claude is still writing it, Claude is stopped first."""
    from . import jobs
    d = _draft_dir(draft_id)
    left = jobs.stop_and_wait(jobs.running(draft_id=draft_id), "the draft was discarded")
    if left:
        raise BadRequest("Claude did not stop. Nothing was discarded; try again in a moment.")
    shutil.rmtree(d, ignore_errors=True)
    return {"discarded": draft_id}
