"""The acceptance layer in the console: the Acceptance tab, ticket sections, drafting.

Everything is returned as blocks (plain dicts) that the console's generic
renderer draws, so this module needs no change to the web app. Block types:
heading, text, markdown, note, stats, table, code, details, file, actions.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
from pathlib import Path

import yaml

from . import checks
from . import spec as sp

NAME = "acceptance"
GUIDE = Path(__file__).resolve().parent / "planning.md"
TEMPLATES = Path(__file__).resolve().parent / "templates" / "acceptance"
SPEC_FILE = re.compile(r"^acceptance/(acceptance|domain|constraints)\.yaml$|^acceptance/features/F[0-9]+[A-Za-z0-9._-]*\.ya?ml$")
TICKETS_FEEDBACK = (
    "The person has approved the acceptance spec in acceptance/. Do not change any file under acceptance/. "
    "Now write the tickets (services/<unit>/tickets/batch-1/...) that build it, following the section "
    "'Tickets in a project with an acceptance spec'. Return every file of the draft again.")


def _fx():
    from console.backend import factory as fx
    return fx


def _drafts():
    from console.backend import drafts
    return drafts


def _jobs():
    from console.backend import jobs
    return jobs


def api(project: str, tail: str) -> str:
    from urllib.parse import quote
    return f"/api/modules/{NAME}/projects/{quote(project, safe='')}/{tail}"


# --------------------------------------------------------------------- pieces

def findings_blocks(errors: list, warnings: list) -> list:
    out = []
    if errors:
        out.append({"type": "note", "tone": "bad", "text": "Problems to fix before anything is built:",
                    "items": errors})
    if warnings:
        out.append({"type": "note", "tone": "warn", "text": "Worth a look:", "items": warnings})
    return out


def glossary_block(spec: sp.Spec) -> list:
    glossary = spec.glossary()
    if not glossary:
        return [{"type": "note", "tone": "warn", "text": "No glossary yet. Define the terms that matter, so "
                 "the features, the tickets and the code use each one in a single sense."}]
    return [{"type": "table", "columns": ["Term", "Means", "Not to be confused with"],
             "rows": [[{"text": g.get("term"), "bold": True}, g.get("meaning", ""), g.get("not", "")]
                      for g in glossary]}]


def contexts_block(spec: sp.Spec) -> list:
    contexts = list(spec.contexts().values())
    if not contexts:
        return []
    rows = []
    for c in contexts:
        model = ", ".join(f"{m.get('name')} ({str(m.get('kind', '')).replace('_', ' ')})" for m in c.get("model") or [])
        rows.append([{"code": c["name"]}, {"code": c.get("unit")}, c.get("responsibility", ""), model])
    return [{"type": "table", "columns": ["Context", "Unit", "Responsible for", "Domain objects"], "rows": rows}]


def status_of(fx, project, tid: str, merged: set, run_states: list) -> dict:
    return fx.ticket_status(tid, merged, run_states) if tid else {"status": "not_built", "label": "Not built yet"}


def evidence_for(project, tid: str, item_id: str) -> dict | None:
    """What the ticket's latest build proved about one scenario or rule."""
    try:
        report = json.loads((project.artifacts / str(tid) / "report.json").read_text())
    except (OSError, ValueError):
        return None
    if report.get("status") not in ("done", "awaiting_approval") or not report.get("attempts"):
        return None
    last = report["attempts"][-1]
    all_checks = list(last.get("checks") or [])
    for ph in last.get("phases") or []:
        all_checks += ph.get("checks") or []
    mine = [c for c in all_checks if c.get("id") == item_id]
    test = any(c.get("kind") == "test" and c.get("status") == "pass" for c in mine)
    red = any(c.get("kind") == "red" and c.get("status") == "pass" for c in mine)
    if not test:
        return None
    return {"text": "Proven, red first" if red else "Proven", "tone": "good"}


def coverage_rows(project, spec: sp.Spec, ids: list, describe) -> list:
    fx = _fx()
    cov = checks.coverage(project, spec)
    tickets = sorted({x["ticket"] for i in ids for x in cov.get(i, []) if x.get("ticket")})
    merged = fx._merged_ids(project, tickets)
    run_states = fx.runs(project)
    rows = []
    for i in ids:
        linked = [x for x in cov.get(i, []) if x["link"] in checks.LINKS]
        cells, proof = [], None
        for x in linked:
            st = status_of(fx, project, x["ticket"], merged, run_states)
            tone = {"merged": "good", "built": "info", "awaiting_approval": "warn", "failed": "bad"}.get(
                st["status"], "muted")
            cells.append({"text": f"{x['ticket']}{' (verifies)' if x['link'] == 'verifies' else ''}", "tone": tone,
                          "title": st["label"],
                          "link": f"/p/{project.name}/u/{x['unit']}/b/{x['batch']}/t/{x['file']}"})
            proof = proof or evidence_for(project, x["ticket"], i)
        evidence = proof or ({"text": "Linked, not proven yet", "tone": "muted"} if linked else
                             {"text": "Not covered", "tone": "warn"})
        rows.append([{"code": i}, describe(i), cells or "-", evidence])
    return rows


def features_blocks(project, spec: sp.Spec, editable: bool) -> list:
    out = []
    scenarios = spec.scenarios()
    for rel, f in spec.features:
        story = f.get("story") or {}
        ids = [s.get("id") for s in f.get("scenarios") or [] if s.get("id")]
        inner = [{"type": "text", "text": f"As {sp.article(str(story.get('as_a', '')))}, I want "
                  f"{story.get('i_want', '')}, so that {story.get('so_that', '')}."},
                 {"type": "text", "text": f"Tests in unit {f.get('unit')}" +
                  (f", context {f['context']}" if f.get("context") else "") + f". File: acceptance/{rel}",
                  "muted": True}]
        if project is not None:
            inner.append({"type": "table", "columns": ["Scenario", "", "Covered by", "Evidence"],
                          "rows": coverage_rows(project, spec, ids, lambda i: scenarios[i][1].get("title", ""))})
        inner.append({"type": "code", "title": "Gherkin (written into the repository by the factory)",
                      "text": sp.gherkin(f)})
        out.append({"type": "details", "title": f"{f.get('id')}: {f.get('title')}", "open": len(spec.features) == 1,
                    "blocks": inner})
    return out


def rules_blocks(project, spec: sp.Spec) -> list:
    rules = spec.rules()
    if not rules:
        return []

    def describe(rid):
        r = rules[rid]
        examples = "; ".join(f"{e.get('given')} -> {e.get('then')}" for e in r.get("examples") or [])
        return f"{r.get('statement', '')} (e.g. {examples})" if examples else r.get("statement", "")

    if project is None:
        return [{"type": "table", "columns": ["Rule", "Statement and examples"],
                 "rows": [[{"code": rid}, describe(rid)] for rid in rules]}]
    return [{"type": "table", "columns": ["Rule", "Statement and examples", "Covered by", "Evidence"],
             "rows": coverage_rows(project, spec, list(rules), describe)}]


def constraints_blocks(project, spec: sp.Spec) -> list:
    items = spec.constraint_list()
    if not items:
        return []
    cov = checks.coverage(project, spec) if project is not None else {}
    rows = []
    for c in items:
        v = c.get("verification") or {}
        if c.get("kind") == "build_budget":
            how = "Enforced by the factory: no attempt starts once it is spent"
        elif v.get("method") == "command":
            how = {"code": v.get("command", "")}
        else:
            how = "Reviewed by a person at approval"
        limit = c.get("limit") or {}
        kind = c.get("kind", "architecture").replace("_", " ")
        if limit:
            kind += f": {limit.get('amount')} {limit.get('currency')} per {limit.get('period')}"
        row = [{"code": c["id"]}, kind, c.get("statement", ""), how]
        if project is not None:
            est = [str(x["ticket"]) for x in cov.get(c["id"], [])]
            quiet = c.get("kind") == "build_budget" or v.get("method") == "review"
            row.append(", ".join(est) or ("-" if quiet else {"text": "Not established", "tone": "warn"}))
        rows.append(row)
    columns = ["Id", "Kind", "Statement", "How it is checked"] + (["Established by"] if project is not None else [])
    return [{"type": "table", "columns": columns, "rows": rows}]


def spec_blocks(project, spec: sp.Spec, errors: list, warnings: list) -> list:
    n_scen, n_rules = len(spec.scenarios()), len(spec.rules())
    blocks = [{"type": "stats", "items": [
        {"label": "status", "value": spec.status, "tone": "good" if spec.status == "approved" else "warn"},
        {"label": "test-first", "value": {"strict": "strict", "red_check": "red check", "off": "off"}.get(spec.tdd,
                                                                                                     spec.tdd)},
        {"label": "features", "value": len(spec.features)},
        {"label": "scenarios", "value": n_scen},
        {"label": "domain rules", "value": n_rules},
        {"label": "constraints", "value": len(spec.constraint_list())},
    ]}]
    blocks += findings_blocks(errors, warnings)
    if spec.settings.get("summary"):
        blocks += [{"type": "heading", "text": "What the app must do"},
                   {"type": "text", "text": " ".join(str(spec.settings["summary"]).split())}]
    blocks += [{"type": "heading", "text": "Glossary (the ubiquitous language)"}] + glossary_block(spec)
    ctx = contexts_block(spec)
    if ctx:
        blocks += [{"type": "heading", "text": "Bounded contexts"}] + ctx
    if spec.features:
        blocks += [{"type": "heading", "text": "Features and scenarios (BDD)"}] + features_blocks(project, spec, True)
    rules = rules_blocks(project, spec)
    if rules:
        blocks += [{"type": "heading", "text": "Domain rules (unit tests)"}] + rules
    cons = constraints_blocks(project, spec)
    if cons:
        blocks += [{"type": "heading", "text": "Architectural and financial constraints"}] + cons
    return blocks


def file_blocks(spec_dir: Path, save_path: str, extra_path_key: str = "path", root: str = "acceptance") -> list:
    out = []
    files = sorted(p for p in spec_dir.rglob("*") if p.is_file() and p.suffix in (".yaml", ".yml"))
    for p in files:
        rel = f"{root}/{p.relative_to(spec_dir)}"
        out.append({"type": "file", "title": rel, "path": rel, "raw": p.read_text(),
                    "save": {"method": "PUT", "path": save_path, "field": "raw", "extra": {extra_path_key: rel}}})
    return out


# ----------------------------------------------------------------- project tab

def tab(module, project) -> dict:
    return {"label": "Acceptance"}


def view(module, project) -> dict:
    spec = sp.load(project.dir)
    if module.name not in project.modules:
        return {"blocks": not_used_blocks(project, spec)}
    if spec is None:
        return {"blocks": [
            {"type": "note", "tone": "bad", "text": "This project uses the acceptance layer but has no "
             "acceptance/acceptance.yaml yet, so nothing can be built."},
            *start_actions(project)]}
    errors, warnings = checks.check_project(project, spec)
    blocks = []
    if spec.errors:
        blocks += findings_blocks(errors, [])
    else:
        blocks += spec_blocks(project, spec, errors, warnings)
    actions = []
    if spec.status != "approved" and not spec.errors:
        actions.append({"label": "Approve the spec", "method": "POST", "path": api(project.name, "approve"),
                        "primary": True,
                        "confirm": "Approve the acceptance spec? Tickets are built and judged against it from now on.",
                        "help": "Read it first: the glossary, every scenario and the constraints."})
    uncovered = [i for i in spec.all_items() if not any(
        x["link"] in checks.LINKS for x in checks.coverage(project, spec).get(i, []))] if not spec.errors else []
    if uncovered and spec.status == "approved":
        actions.append({"label": f"Draft tickets for the {len(uncovered)} uncovered item(s)", "method": "POST",
                        "path": f"/api/projects/{project.name}/draft-batch",
                        "body": {"description": "Write tickets that cover these parts of the acceptance spec, "
                                                "which no ticket covers yet: " + ", ".join(uncovered) + ". Use "
                                                "verifies for behaviour the project already has, implements for "
                                                "new behaviour."},
                        "help": "Claude drafts a new batch linked to these scenarios and rules; you review it."})
    actions.append({"label": "Add a feature", "method": "POST", "path": api(project.name, "feature"),
                    "help": "Adds features/F<n>-new-feature.yaml from the template to edit below."})
    blocks += [{"type": "actions", "items": actions},
               {"type": "heading", "text": "Edit the spec"},
               {"type": "text", "text": "The spec's files, in projects/" + project.dir.name + "/acceptance/. "
                "Each save is checked straight away.", "muted": True}]
    blocks += [{"type": "details", "title": b["title"], "blocks": [b]} for b in
               file_blocks(spec.dir, api(project.name, "file"))]
    blocks += [{"type": "actions", "items": [{
        "label": "Stop using the acceptance layer", "method": "POST", "path": api(project.name, "stop"),
        "danger": True,
        "confirm": "Remove acceptance from this project's modules? The spec files stay; tickets that link the "
                   "spec will need their acceptance field removed before they build."}]}]
    return {"blocks": blocks}


def not_used_blocks(project, spec) -> list:
    blocks = [
        {"type": "text", "text": "An optional layer between the description and the tickets. It states what is "
         "acceptable for the app to pass: a glossary and domain model (DDD), features as Given/When/Then "
         "scenarios (BDD), domain rules proven by unit tests, and architectural and financial constraints. "
         "Tickets link to it, and the factory builds them test-first: tests are written and seen failing "
         "before the code is written."},
        {"type": "text", "text": "This project does not use it. The factory works as before without it.",
         "muted": True},
    ]
    if spec is not None:
        blocks.append({"type": "note", "tone": "info", "text": "The project already has an acceptance/ folder; "
                       "starting the layer uses it as it is."})
    return blocks + start_actions(project, has_spec=spec is not None)


def start_actions(project, has_spec: bool = False) -> list:
    items = [{"label": "Draft an acceptance spec with Claude", "method": "POST", "path": api(project.name, "retrofit"),
              "primary": True,
              "input": {"key": "notes", "label": "Anything Claude should know (optional)", "multiline": True,
                        "placeholder": "e.g. what 'rationale' means here; the cost limits; what must never happen"},
              "help": "Claude reads the README, units and tickets and drafts the spec as a draft for you to review, "
                      "edit and approve. Your project is not changed until you save the draft."}]
    items.append({"label": "Use the existing acceptance/ folder" if has_spec else "Start from the blank template",
                  "method": "POST", "path": api(project.name, "start"),
                  "confirm": "Add acceptance to this project's modules? Nothing builds until the spec is complete "
                             "and approved."})
    return [{"type": "actions", "items": items}]


# ---------------------------------------------------------------- ticket page

def ticket_blocks(module, project, unit, ticket: dict) -> list:
    spec = sp.load(project.dir)
    linked = checks.links(ticket)
    if spec is None or spec.errors or not any(linked.values()):
        return []
    blocks = []
    mode = {"strict": "Built test-first in two phases: Claude writes only the tests, the factory checks they fail, "
                      "then the tests are frozen while Claude writes the code.",
            "red_check": "Built in one go; the factory then checks that the new tests fail against the old code "
                         "and pass against the new.",
            "off": "The linked tests must pass; there is no test-first check."}.get(spec.tdd, "")
    if linked["implements"]:
        blocks.append({"type": "text", "text": mode, "muted": True})
    for kind, label in (("implements", "Implements (new behaviour)"), ("verifies", "Verifies (existing behaviour)")):
        for i in linked[kind]:
            blocks.append({"type": "code", "title": f"{label}: {i}", "text": sp.item_text(spec, i)})
            ev = evidence_for(project, ticket.get("id"), i)
            if ev:
                blocks.append({"type": "chips", "items": [ev]})
    for cid in linked["constraints"]:
        c = spec.constraint(cid)
        if c:
            v = c.get("verification") or {}
            if v.get("method") == "command":
                text = (f"**Establishes {cid}**: {c['statement']} (checked with `{v['command']}` on this ticket "
                        f"and every later one in the unit)")
            else:
                text = f"**Review at approval, {cid}**: {c['statement']}"
            blocks.append({"type": "markdown", "text": text})
    return blocks


# ----------------------------------------------------------------- the routes

def routes(module) -> list:
    fx = _fx

    def project_of(p):
        project = fx().load(p)
        return project

    def approve(req, q, body, p):
        project = project_of(p)
        spec = sp.load(project.dir)
        if spec is None:
            raise fx().BadRequest("there is no acceptance spec to approve")
        if spec.errors:
            raise fx().BadRequest("fix the spec's errors first: " + "; ".join(spec.errors[:3]))
        approve_file(spec.dir / sp.SETTINGS_FILE)
        return fx().module_view(project.name, NAME)

    def save_file(req, q, body, p):
        project = project_of(p)
        rel = str(body.get("path", ""))
        if not SPEC_FILE.match(rel):
            raise fx().BadRequest("only files of the acceptance spec can be saved here")
        raw = str(body.get("raw", ""))
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise fx().BadRequest(f"not saved: {exc}") from exc
        if data is not None and not isinstance(data, dict):
            raise fx().BadRequest("not saved: the file must be a YAML mapping")
        target = fx().safe_child(project.dir, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(raw if raw.endswith("\n") else raw + "\n")
        return fx().module_view(project.name, NAME)

    def new_feature(req, q, body, p):
        project = project_of(p)
        fdir = project.dir / sp.SPEC_DIR / sp.FEATURES_DIR
        fdir.mkdir(parents=True, exist_ok=True)
        spec = sp.load(project.dir)
        numbers = [int(m.group(1)) for f in (spec.feature_list() if spec else [])
                   for m in [re.match(r"^F(\d+)$", str(f.get("id", "")))] if m]
        numbers += [int(m.group(1)) for x in fdir.glob("F*.y*ml") for m in [re.match(r"^F(\d+)", x.name)] if m]
        n = max(numbers or [0]) + 1
        text = (TEMPLATES / "features" / "F1-example.yaml").read_text()
        text = text.replace("id: F1\n", f"id: F{n}\n").replace("F1-S", f"F{n}-S")
        units = list((spec.settings.get("units") or {}) if spec else []) or list(project.units)
        if units:
            text = re.sub(r"^unit: app\b.*$", f"unit: {units[0]}", text, count=1, flags=re.M)
        (fdir / f"F{n}-new-feature.yaml").write_text(text)
        return fx().module_view(project.name, NAME)

    def retrofit(req, q, body, p):
        project = project_of(p)
        return _drafts().start_layer_draft(
            project.name, NAME, str(body.get("notes", "")), f"Draft an acceptance spec for {project.name}",
            {"stage": "spec"}).view()

    def start(req, q, body, p):
        project = project_of(p)
        target = project.dir / sp.SPEC_DIR
        if not (target / sp.SETTINGS_FILE).is_file():
            shutil.copytree(TEMPLATES, target, dirs_exist_ok=True)
            services = [u.name for u in project.units.values() if u.kind == "service"] or list(project.units)
            if services:
                for f in target.rglob("*.yaml"):
                    text = f.read_text().replace("unit: app", f"unit: {services[0]}")
                    f.write_text(re.sub(r"^  app:", f"  {services[0]}:", text, flags=re.M))
        _drafts().add_modules(project.source, [NAME])
        return fx().module_view(project.name, NAME)

    def stop(req, q, body, p):
        project = project_of(p)
        text = project.source.read_text()
        data = yaml.safe_load(text) or {}
        remaining = [m for m in data.get("modules") or [] if m != NAME]
        if remaining:
            text = re.sub(r"^modules:.*(\n[ \t]+-.*)*", f"modules: [{', '.join(remaining)}]", text, count=1,
                          flags=re.M)
        else:
            text = re.sub(r"^modules:.*(\n[ \t]+-.*)*\n?", "", text, count=1, flags=re.M)
        project.source.write_text(text)
        return fx().module_view(project.name, NAME)

    def approve_draft(req, q, body, d):
        drafts, jobs = _drafts(), _jobs()
        ddir = drafts._draft_dir(d)
        meta = drafts._meta(ddir)
        spec = sp.load(ddir)
        if spec is None:
            raise fx().BadRequest("the draft has no acceptance/acceptance.yaml")
        result = check_draft(module, ddir, None, {**meta, "stage": "spec"})
        if result["errors"]:
            raise fx().BadRequest("fix the spec first: " + "; ".join(result["errors"][:3]))
        approve_file(spec.dir / sp.SETTINGS_FILE)
        meta["keep"] = sorted(set(meta.get("keep") or []) | {"acceptance/"})
        meta["history"].append({"at": dt.datetime.now().timestamp(), "action": "approved the acceptance spec"})
        if meta["mode"] == "project" and meta.get("stage") == "spec":
            meta.update(stage="tickets", no_tickets=False)
            drafts._save_meta(ddir, meta)

            def work(job):
                drafts.redraft(ddir, meta, TICKETS_FEEDBACK, job, keep=("acceptance/",))
                job.log("Tickets drafted.")
                return {"draft_id": d}

            return jobs.start_callable("draft", f"Draft the tickets for {meta['name']}", None, work,
                                       {"draft_id": d, "name": meta["name"]}).view()
        meta["stage"] = "approved"
        drafts._save_meta(ddir, meta)
        meta["check"] = drafts.check_draft(ddir)
        drafts._save_meta(ddir, meta)
        return drafts.draft_detail(d)

    return [
        ("POST", f"/api/modules/{NAME}/projects/{{p}}/approve", approve),
        ("PUT", f"/api/modules/{NAME}/projects/{{p}}/file", save_file),
        ("POST", f"/api/modules/{NAME}/projects/{{p}}/feature", new_feature),
        ("POST", f"/api/modules/{NAME}/projects/{{p}}/retrofit", retrofit),
        ("POST", f"/api/modules/{NAME}/projects/{{p}}/start", start),
        ("POST", f"/api/modules/{NAME}/projects/{{p}}/stop", stop),
        ("POST", f"/api/modules/{NAME}/drafts/{{d}}/approve", approve_draft),
    ]


def approve_file(path: Path) -> None:
    """status: approved, with today's date, keeping the file's comments."""
    text = path.read_text()
    today = dt.date.today().isoformat()
    if re.search(r"^status:.*$", text, re.M):
        text = re.sub(r"^status:.*$", "status: approved", text, count=1, flags=re.M)
    else:
        text = "status: approved\n" + text
    if re.search(r"^approved:.*$", text, re.M):
        text = re.sub(r"^approved:.*(\n[ \t]+.*)*", f"approved: {{date: {today}}}", text, count=1, flags=re.M)
    else:
        text = re.sub(r"^status: approved$", f"status: approved\napproved: {{date: {today}}}", text, count=1,
                      flags=re.M)
    path.write_text(text)


# ------------------------------------------------------------------- drafting

def draft_start(module, meta: dict) -> None:
    if meta.get("mode") == "project":
        meta.update(stage="spec", no_tickets=True)


def spec_reference() -> list:
    """The guide and the schemas Claude needs to write a spec."""
    return [
        GUIDE.read_text(), "",
        "## acceptance/acceptance.yaml JSON Schema", "```json", sp.schema_text("acceptance"), "```",
        "## acceptance/domain.yaml JSON Schema", "```json", sp.schema_text("domain"), "```",
        "## acceptance/constraints.yaml JSON Schema", "```json", sp.schema_text("constraints"), "```",
        "## acceptance/features/<id>-<name>.yaml JSON Schema", "```json", sp.schema_text("feature"), "```",
        "## The ticket field added by the acceptance module", "```json", sp.schema_text("ticket"), "```",
    ]


def spec_files_text(d: Path) -> list:
    out = []
    spec_dir = d / sp.SPEC_DIR
    for p in sorted(spec_dir.rglob("*")) if spec_dir.is_dir() else []:
        if p.is_file() and p.suffix in (".yaml", ".yml"):
            out += [f"### {p.relative_to(d)}", "```yaml", p.read_text(), "```"]
    return out


def draft_prompt(module, mode: str, meta: dict, d: Path | None) -> list:
    stage = meta.get("stage")
    lines = ["# The acceptance layer (the project uses the acceptance module)"] + spec_reference()
    if mode == "project" and stage == "spec":
        lines += ["", "## This step: the acceptance spec only",
                  "Write project.yaml, README.md, the unit.yaml files, the seed/ files and the acceptance/ files "
                  "(acceptance.yaml, domain.yaml, constraints.yaml, features/F<n>-<name>.yaml). Do NOT write any "
                  "tickets yet: the person reads and approves the spec first, then the tickets are written from it. "
                  "Set status: draft in acceptance.yaml. In README.md, list the features instead of tickets."]
    elif mode == "project":
        lines += ["", "## This step: the tickets",
                  "The acceptance spec (files under acceptance/ in the draft) is approved. Do not change it. "
                  "Write the tickets that build it."]
    elif mode == "batch":
        lines += ["", "## The project's approved acceptance spec (do not change it)"]
        lines += spec_files_text(d) if d else []
        spec = sp.load(d) if d else None
        if spec is not None and not spec.errors:
            from core import project as proj
            try:
                from core.ticket_check import dor_check
                project = proj.load_project(d, dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
                cov = checks.coverage(project, spec)
                gaps = [i for i in spec.all_items() if not any(x["link"] in checks.LINKS for x in cov.get(i, []))]
                lines.append("Not covered by any ticket yet: " + (", ".join(gaps) if gaps else "(none)"))
            except Exception:  # noqa: BLE001 - the prompt is still useful without coverage
                pass
        lines.append("Link every new ticket that adds or tests behaviour to the spec (acceptance.implements / "
                     "verifies / constraints), following 'Tickets in a project with an acceptance spec'.")
    elif mode == "layer":
        lines += ["", "## This step: add an acceptance spec to an existing project",
                  "The project below already exists and may have tickets that are built and merged. Write ONLY the "
                  "acceptance/ files (acceptance.yaml, domain.yaml, constraints.yaml, features/F<n>-<name>.yaml), "
                  "describing what the project's description, README and tickets say it must do, in the "
                  "project's own terms. Do not write or change tickets, unit.yaml or any other file. Set "
                  "status: draft. Pick test_command and test_paths that suit each unit's existing commands and "
                  "tests (look at its unit.yaml and tickets)."]
        if stage != "spec" and d:
            lines += ["", "## The current spec"] + spec_files_text(d)
    return lines


def check_draft(module, d: Path, project, meta: dict) -> dict:
    spec = sp.load(d)
    if project is None:
        from core import project as proj
        from core.ticket_check import dor_check
        try:
            project = proj.load_project(d, dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
        except proj.ProjectError as exc:
            return {"ready": False, "errors": [str(exc)], "warnings": []}
    errors, warnings = checks.check_project(project, spec)
    if meta.get("stage") == "spec":
        # Before approval: being a draft is expected, and there are no tickets to cover anything yet.
        errors = [e for e in errors if "spec is a draft" not in e]
        warnings = [w for w in warnings if "not covered by any ticket" not in w and "no ticket establishes" not in w]
    return {"ready": not errors, "errors": errors, "warnings": warnings}


def draft_blocks(module, d: Path, meta: dict) -> list:
    spec = sp.load(d)
    if spec is None:
        return [{"type": "note", "tone": "warn", "text": "Claude wrote no acceptance/acceptance.yaml yet. Ask for a "
                 "revision, or add the files below."}]
    result = check_draft(module, d, None, meta)
    stage = meta.get("stage")
    blocks = []
    if stage == "spec":
        blocks.append({"type": "note", "tone": "info", "text": "Step 1 of 2: the acceptance spec. Read the glossary, "
                       "every scenario and the constraints. Edit files below or ask Claude to revise. When it says "
                       "what you mean, approve it" + (" and Claude drafts the tickets that build it." if
                                                      meta.get("mode") == "project" else ", then save the draft.")})
    elif stage == "tickets":
        blocks.append({"type": "note", "tone": "good", "text": "Step 2 of 2: the spec is approved and the tickets "
                       "are drafted from it. The spec is kept as approved when Claude revises the draft."})
        if not spec.errors and not any("not covered" in w for w in result["warnings"]):
            blocks.append({"type": "text", "text": f"Every scenario and rule ({len(spec.all_items())}) is linked "
                           f"to a ticket.", "muted": True})
    if spec.errors:
        blocks += findings_blocks(spec.errors, [])
    else:
        project = None
        blocks += spec_blocks(project, spec, result["errors"], result["warnings"]) if stage in ("spec", None) or \
            meta.get("mode") == "layer" else findings_blocks(result["errors"], result["warnings"])
    if stage == "spec" and not meta.get("saved"):
        from urllib.parse import quote
        label = "Approve the spec and draft the tickets" if meta.get("mode") == "project" else "Approve the spec"
        blocks.append({"type": "actions", "items": [{
            "label": label, "method": "POST", "path": f"/api/modules/{NAME}/drafts/{quote(meta['id'], safe='')}/approve",
            "primary": True, "disabled": bool(result["errors"]),
            "help": "Fix the problems above first." if result["errors"] else
                    "The spec is marked approved; the tickets that follow are built and judged against it."}]})
    return blocks
