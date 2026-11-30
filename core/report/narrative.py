"""The parts of a report card that need someone to read the code.

Claude Code runs headless and read-only in the run's worktree (Read, Glob,
Grep, LS only; it cannot change anything) and returns JSON:

    what_is_built   a short plain-English description of the app as it stands
    how_to_use      prerequisites, numbered steps with commands, examples, notes
    how_it_works    a few sections explaining how the code works
    code_map        the main files and what each does
    diagram         the functional diagram: boxes (with a kind) and labelled arrows
    limitations     what it does not do yet

The answer is kept in reports/<run-id>.narrative.json with the commit it was
written for, so remaking a report for the same commit costs nothing. When
Claude is not available the report is still made: fallback() builds these
parts from the README and the project's units, and says so.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import content as ct

KINDS = ("actor", "ui", "component", "service", "data", "external", "output")
FAKE_ENV = "FACTORY_REPORT_FAKE_CLAUDE"   # a stand-in for `claude` in tests
MAX_NODES = 14

SCHEMA = """{
  "what_is_built": "2 to 4 sentences for someone who has not seen the project: what it is, who it is for, what they can do with it now",
  "how_to_use": {
    "audience": "who uses it, e.g. pupils in a browser, or a developer at a terminal",
    "prerequisites": ["what must be installed first, with versions, e.g. Node.js 20 or later"],
    "steps": [{"text": "what to do, in the imperative", "command": "the exact command, or empty"}],
    "examples": [{"text": "what this example shows", "command": "an exact command or input, or empty"}],
    "notes": ["anything a first-time user must know"]
  },
  "how_it_works": [{"heading": "short heading", "text": "one or two paragraphs"}],
  "code_map": [{"path": "path from the repository root", "role": "what this file or folder does"}],
  "diagram": {
    "title": "what the diagram shows",
    "nodes": [{"id": "short-id", "label": "2 to 4 words", "kind": "actor|ui|component|service|data|external|output"}],
    "edges": [{"from": "node id", "to": "node id", "label": "2 to 5 words: what flows or happens"}]
  },
  "limitations": ["what it does not do yet"]
}"""


@dataclass
class ClaudeSettings:
    command: str = "claude"
    model: str | None = None
    env: dict | None = None
    max_turns: int = 30
    timeout: int = 600


def prompt(data: ct.ReportData) -> str:
    units = "\n".join(f"- {u['label']} (folder `{u['path']}` in the repository): {u['description']}; "
                      f"built with {', '.join(u['stack']) or 'see its files'}; commands: "
                      + (", ".join(f"{k}: `{v}`" for k, v in u["commands"].items()) or "none")
                      for u in data.units)
    tickets = "\n".join(f"- {t.id} {t.title} [{t.status_label}]: {t.what}" for t in data.tickets)
    changed = sorted({p for t in data.tickets for p in t.changed})
    return "\n".join([
        "You are writing part of a report card about a software project built by a software factory.",
        "Read the code in this repository (your working directory) to answer. You can only read files; "
        "do not try to change or run anything. Be accurate: describe only what the code actually does, and "
        "take commands from the project's own files (package.json scripts, pyproject.toml, Makefile, README).",
        "Write for a capable reader who has not seen the code: plain British English, short sentences, "
        "no marketing language. Use the project's own terms.",
        "",
        f"## The project: {data.project_name}",
        data.project_description,
        "",
        "## Its units (parts)",
        units,
        "",
        f"## The tickets in this run ({data.unit_label}, {data.batch}; the run is {data.status_label.lower()})",
        tickets,
        "",
        "## Files these tickets changed",
        "\n".join(f"- {p}" for p in changed[:80]) or "(none recorded)",
        "",
        "## What to write",
        "- how_to_use: how a person runs and uses the app as it is now, from a fresh checkout of this "
        "repository: prerequisites, then numbered steps with the exact commands (include `cd` into the unit "
        "folder where needed), then one to three examples of using it. Start-up only, not development.",
        "- how_it_works: 3 to 6 sections that explain how the code works: the main parts, how data flows "
        "through them, the important rules or algorithms, where state lives, how it is tested.",
        "- code_map: the 6 to 15 files or folders that matter most.",
        f"- diagram: a functional diagram of how the app works, at most {MAX_NODES - 2} boxes: who uses it "
        "(actor), what they see (ui), the main parts of the code (component or service), where data comes "
        "from or goes (data, external), and what it produces (output). Arrows say what flows or happens. "
        "Ids are short, lowercase, unique.",
        "- limitations: what the app does not do yet, from the tickets' scope and the code.",
        "",
        "Reply with ONLY one JSON object in exactly this shape, no prose before or after:",
        SCHEMA,
    ]) + "\n"


def ask_claude(data: ct.ReportData, worktree: Path, settings: ClaudeSettings, log_dir: Path | None) -> tuple:
    """(narrative dict, cost in USD or None). Raises RuntimeError with a reason."""
    fake = os.environ.get(FAKE_ENV)
    if fake:
        cmd = [fake]
        env = dict(os.environ)
    else:
        cmd = [settings.command, "-p", "--output-format", "json", "--max-turns", str(settings.max_turns),
               "--allowedTools", "Read", "Glob", "Grep", "LS",
               "--disallowedTools", "Edit", "MultiEdit", "Write", "Bash", "NotebookEdit", "WebFetch", "WebSearch"]
        if settings.model:
            cmd += ["--model", str(settings.model)]
        env = settings.env or dict(os.environ)
    text = prompt(data)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "narrative-prompt.md").write_text(text)
    try:
        proc = subprocess.run(cmd, input=text, cwd=worktree, env=env, capture_output=True, text=True,
                              timeout=settings.timeout)
    except FileNotFoundError as exc:
        raise RuntimeError(f"{cmd[0]!r} not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Claude did not finish within {settings.timeout}s") from exc
    if log_dir is not None:
        (log_dir / "narrative-reply.json").write_text(proc.stdout)
    try:
        envelope = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Claude exited {proc.returncode} without a reply: {proc.stderr.strip()[-300:]}") from exc
    if not isinstance(envelope, dict) or envelope.get("is_error"):
        raise RuntimeError(f"Claude reported an error: {str((envelope or {}).get('result'))[:300]}")
    reply = str(envelope.get("result") or "")
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", reply, re.S)
    candidate = fence.group(1) if fence else reply[reply.find("{"): reply.rfind("}") + 1]
    try:
        raw = json.loads(candidate)
    except ValueError as exc:
        raise RuntimeError(f"Claude's reply was not the JSON asked for ({exc})") from exc
    cost = envelope.get("total_cost_usd")
    return normalise(raw), cost if isinstance(cost, (int, float)) else None


# ------------------------------------------------------------------ normalise

def _s(value, limit: int = 2000) -> str:
    return ct.text(value)[:limit] if value is not None else ""


def _strings(value, limit: int = 12) -> list:
    return [_s(v, 400) for v in (value if isinstance(value, list) else [])[:limit] if _s(v)]


def _paragraphs(value, limit: int = 3000) -> str:
    """Keep paragraph breaks, tidy the rest."""
    parts = [" ".join(p.split()) for p in re.split(r"\n\s*\n", str(value or ""))]
    return "\n\n".join(p for p in parts if p)[:limit]


def normalise(raw) -> dict:
    """Whatever came back, in exactly the expected shape (missing parts empty)."""
    raw = raw if isinstance(raw, dict) else {}
    use = raw.get("how_to_use") if isinstance(raw.get("how_to_use"), dict) else {}

    def pairs(items, a, b, limit):
        out = []
        for x in (items if isinstance(items, list) else [])[:limit]:
            if isinstance(x, dict) and (_s(x.get(a)) or _s(x.get(b))):
                out.append({a: _s(x.get(a), 600), b: str(x.get(b) or "").strip()[:400]})
            elif isinstance(x, str) and x.strip():
                out.append({a: _s(x, 600), b: ""})
        return out

    sections = []
    for x in (raw.get("how_it_works") if isinstance(raw.get("how_it_works"), list) else [])[:8]:
        if isinstance(x, dict) and (x.get("heading") or x.get("text")):
            sections.append({"heading": _s(x.get("heading"), 120), "text": _paragraphs(x.get("text"))})
    code_map = []
    for x in (raw.get("code_map") if isinstance(raw.get("code_map"), list) else [])[:20]:
        if isinstance(x, dict) and x.get("path"):
            code_map.append({"path": str(x["path"]).strip()[:160], "role": _s(x.get("role"), 300)})
    return {
        "what_is_built": _paragraphs(raw.get("what_is_built"), 1500),
        "how_to_use": {"audience": _s(use.get("audience"), 300), "prerequisites": _strings(use.get("prerequisites")),
                       "steps": pairs(use.get("steps"), "text", "command", 12),
                       "examples": pairs(use.get("examples"), "text", "command", 5),
                       "notes": _strings(use.get("notes"), 6)},
        "how_it_works": sections,
        "code_map": code_map,
        "diagram": normalise_diagram(raw.get("diagram")),
        "limitations": _strings(raw.get("limitations"), 10),
    }


def normalise_diagram(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    nodes, seen = [], set()
    for n in (raw.get("nodes") if isinstance(raw.get("nodes"), list) else []):
        if not isinstance(n, dict):
            continue
        nid = re.sub(r"[^a-z0-9_-]+", "-", str(n.get("id") or n.get("label") or "").lower()).strip("-")[:40]
        if not nid or nid in seen:
            continue
        seen.add(nid)
        kind = str(n.get("kind") or "component").lower()
        nodes.append({"id": nid, "label": _s(n.get("label") or nid, 60), "kind": kind if kind in KINDS else "component"})
        if len(nodes) >= MAX_NODES:
            break
    ids = {n["id"] for n in nodes}
    norm = lambda v: re.sub(r"[^a-z0-9_-]+", "-", str(v or "").lower()).strip("-")[:40]  # noqa: E731
    edges = []
    for e in (raw.get("edges") if isinstance(raw.get("edges"), list) else []):
        if isinstance(e, dict) and norm(e.get("from")) in ids and norm(e.get("to")) in ids \
                and norm(e.get("from")) != norm(e.get("to")):
            edges.append({"from": norm(e.get("from")), "to": norm(e.get("to")), "label": _s(e.get("label"), 50)})
    return {"title": _s(raw.get("title"), 120), "nodes": nodes, "edges": edges[:30]}


# ------------------------------------------------------------------- fallback

def structure_diagram(data: ct.ReportData) -> dict:
    """The project's units and how they connect, from project and unit files."""
    nodes = [{"id": "user", "label": "User", "kind": "actor"}]
    edges = []
    for u in data.units:
        kind = "service" if u["kind"] == "service" else "component"
        nodes.append({"id": u["name"], "label": u["name"], "kind": kind})
    services = [u for u in data.units if u["kind"] == "service"]
    for u in data.units:
        for use in u["uses"]:
            if isinstance(use, dict) and use.get("unit"):
                edges.append({"from": u["name"], "to": use["unit"], "label": f"uses {use.get('contract', '')}"})
        for s in u["services"]:
            edges.append({"from": u["name"], "to": s, "label": "runs"})
    used = {e["to"] for e in edges}
    for u in services:
        if u["name"] not in used:
            edges.append({"from": "user", "to": u["name"], "label": "uses"})
    return normalise_diagram({"title": "The project's units and how they connect", "nodes": nodes, "edges": edges})


def fallback(data: ct.ReportData, reason: str) -> dict:
    """The narrative parts from the README and the units, when Claude cannot write them."""
    run_it = ""
    for names in (("how to use", "usage", "use the app", "using"), ("run it", "how to run", "getting started",
                                                                     "quick start", "running")):
        run_it = run_it or ct.readme_section(data.readme, *names)
    steps = []
    for block in re.findall(r"```[a-z]*\n(.*?)```", run_it, re.S):
        for line in block.strip().splitlines():
            if line.strip():
                steps.append({"text": "Run this command (from the README):", "command": line.strip()})
    prose = ct.text(re.sub(r"```.*?```", " ", run_it, flags=re.S))
    return {
        "what_is_built": data.readme_intro or data.project_description,
        "how_to_use": {"audience": "", "prerequisites": [], "steps": steps[:10],
                       "examples": [], "notes": [prose[:900]] if prose else []},
        "how_it_works": [{"heading": u["label"], "text": (u["description"] or "") + (
            f" Built with {', '.join(u['stack'])}." if u["stack"] else "")} for u in data.units],
        "code_map": [],
        "diagram": structure_diagram(data),
        "limitations": [],
        "fallback": reason,
    }


# ----------------------------------------------------------------------- main

def narrative_for(data: ct.ReportData, worktree: Path | None, commit: str | None, cache: Path,
                  settings: ClaudeSettings | None, log_dir: Path | None = None, fresh: bool = False) -> tuple:
    """(narrative, note, cost). Uses the cache when it was written for this commit."""
    if not fresh and cache.is_file():
        try:
            kept = json.loads(cache.read_text())
            if kept.get("commit") == commit and kept.get("narrative") and not kept["narrative"].get("fallback"):
                return kept["narrative"], kept.get("note", "Written by Claude from the code."), 0.0
        except (OSError, ValueError):
            pass
    if settings is None:
        reason = "Claude was not asked (the run used a test builder, or reports.narrative is none)"
        return fallback(data, reason), f"Made without Claude: {reason}.", 0.0
    if worktree is None or not Path(worktree).is_dir():
        reason = "the run's code could not be found"
        return fallback(data, reason), f"Made without Claude: {reason}.", 0.0
    try:
        narrative, cost = ask_claude(data, Path(worktree), settings, log_dir)
    except RuntimeError as exc:
        return fallback(data, str(exc)), f"Made without Claude: {exc}.", 0.0
    if not (narrative["what_is_built"] or narrative["how_it_works"] or narrative["how_to_use"]["steps"]):
        reason = "Claude's reply was empty"
        return fallback(data, reason), f"Made without Claude: {reason}.", cost or 0.0
    if len(narrative["diagram"]["nodes"]) < 2:
        narrative["diagram"] = structure_diagram(data)
    note = "Written by Claude from the code" + (f" (${cost:.2f})" if cost else "") + "."
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"commit": commit, "note": note, "narrative": narrative}, indent=1))
    return narrative, note, cost or 0.0
