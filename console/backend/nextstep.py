"""What the person should do next: the console's answer, on every project and draft page, to
"what is happening now, how long will it take, and what do I do next, and how?"
(the rule in console/README.md).

A step is a dict:
    title     one line: what to do, or what is happening
    text      a sentence or two: why, what the button does, and what comes after it
    tone      info | good | warn | bad
    expect    how long the action usually takes, in words ("" if it is instant)
    actions   buttons: {"label", "link"} goes to a console page; {"label", "href"} opens an address (such
              as an app running on this computer) in a new tab; {"label", "method", "path",
              "body", "confirm", "disabled", "help"} calls the API (the same shape as a module's
              action blocks). A reply that is a job is followed on the page; a reply with
              "navigate" goes there.
    job       the id of a running job: the page shows its progress, timing and what follows
    chip      a short label for the page heading (draft page)
    items     problems to show in the banner, in plain words (draft page)

Optional modules add their own steps through next_step and draft_next_step
(core/modules.py, API 1.2).
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from . import drafts
from . import factory as fx
from . import jobs
from . import previews
from .factory import dor_check, modules, proj

TONES = {"info", "good", "warn", "bad"}
# Claude's own messages when it cannot sign in (not a problem with the ticket).
SIGN_IN_PROBLEM = re.compile(r"authenticat|not logged in|please log ?in|/login|invalid api key|credit balance", re.I)


def step(title: str, text: str, tone: str = "info", actions: list | None = None, expect: str = "",
         job: str | None = None, chip: str = "", items: list | None = None) -> dict:
    return {"title": title, "text": text, "tone": tone if tone in TONES else "info", "actions": actions or [],
            "expect": expect, "job": job, "chip": chip, "items": items or []}


def link(label: str, to: str, primary: bool = True) -> dict:
    return {"label": label, "link": to, "primary": primary}


def href(label: str, url: str, primary: bool = False) -> dict:
    return {"label": label, "href": url, "primary": primary}


def call(label: str, path: str, body: dict | None = None, method: str = "POST", confirm: str = "",
         primary: bool = True, disabled: bool = False, help: str = "") -> dict:  # noqa: A002
    out = {"label": label, "method": method, "path": path, "primary": primary}
    if body is not None:
        out["body"] = body
    if confirm:
        out["confirm"] = confirm
    if disabled:
        out["disabled"] = True
    if help:
        out["help"] = help
    return out


def _complete(s: dict) -> dict:
    """A module's step with every key the page expects."""
    return step(str(s.get("title", "")), str(s.get("text", "")), str(s.get("tone", "info")),
                list(s.get("actions") or []), str(s.get("expect", "")), s.get("job"), str(s.get("chip", "")))


def _page(name: str, tail: str = "") -> str:
    return f"/p/{quote(name, safe='')}{tail}"


def _api(name: str, tail: str = "") -> str:
    return f"/api/projects/{quote(name, safe='')}{tail}"


def _batch_page(name: str, unit: str, batch: str) -> str:
    return _page(name, f"/u/{quote(unit, safe='')}/b/{quote(batch, safe='')}")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


# ----------------------------------------------------------------- running work

def _job_step(job: jobs.Job, actions: list | None = None) -> dict:
    return step(f"In progress: {job.title}", job.then, "info", actions or [], job.expect, job.id,
                chip="In progress")


def _job_actions(job: jobs.Job, here: str = "") -> list:
    """Where to watch a running job, if not on this page."""
    unit, batch = job.meta.get("unit"), job.meta.get("batch")
    if job.kind in ("run", "resume") and job.project and unit and batch:
        target = _batch_page(job.project, unit, batch)
        return [] if target == here else [link("Open the batch", target, primary=False)]
    return []


# ------------------------------------------------------------------------- apps

def _app(name: str, unit: str, run_id: str) -> tuple:
    """A sentence and buttons about the app a run built (console/backend/previews.py), for the review
    and merge steps: where it is running, that it is getting ready, or a button that starts it."""
    try:
        info = previews.for_run(name, unit, run_id)
    except Exception:  # noqa: BLE001 - the step is still right without it
        return "", []
    if not info:
        return "", []
    p = info.get("preview")
    if p and p["status"] == "running":
        return (f" The app this run built is running at {p['url']}: try it there.",
                [href("Open the app", p["url"])])
    if p:
        return (f" The app this run built is getting ready ({p['expect']}); its address appears here when it "
                "answers.", [])
    return (" You can also run the app this run built, on this computer.",
            [call("Run the app", _api(name, "/previews"), {"unit": unit, "source": run_id}, primary=False)])


# ---------------------------------------------------------------------- modules

def _module_steps(project: proj.Project, when: str) -> list:
    out = []
    for m in modules.for_project(project):
        try:
            s = m.next_step(project)
        except Exception as exc:  # noqa: BLE001 - a broken module must not break the page
            s = {"when": "before_build", "tone": "bad", "title": f"{m.title}: the next step could not be worked out",
                 "text": f"{type(exc).__name__}: {exc}"}
        if s and s.get("when", "before_build") == when:
            out.append(_complete(s))
    return out


# --------------------------------------------------------------------- projects

def for_project(name: str) -> dict:
    """The one thing to do next on a project, or what is happening on it now."""
    project = fx.load(name)

    live = jobs.running(project=name)
    if live:
        return _job_step(live[0], _job_actions(live[0]))

    if not proj.is_git_repo(project.workspace):
        seed = " and copies in the project's starting files" if (project.dir / "seed").is_dir() else ""
        return step("Create the project's repository",
                    f"The project's code lives in its own git repository, at {project.workspace}. It does not "
                    f"exist yet, so nothing can be built. Press the button: it makes the repository{seed}. "
                    "After that, this banner shows the next step.",
                    "warn", [call("Create repository", _api(name, "/setup"))], "a few seconds")

    unfinished = [d for d in drafts.list_drafts() if d.get("name") == name and not d.get("saved")
                  and d.get("mode") in ("batch", "layer") and d.get("status") == "drafting"]
    if unfinished:
        d = unfinished[0]
        why = jobs.last_failure(d["id"])
        return step("Claude did not finish drafting",
                    (f"It stopped with this message: {why}. " if why else "It was interrupted. ") +
                    "Open the draft to discard it, then try again. If it happens again, check that the claude "
                    "command works in Terminal.",
                    "bad", [link("Open the draft", f"/drafts/{quote(d['id'], safe='')}")])

    waiting = [d for d in drafts.list_drafts() if d.get("name") == name and not d.get("saved")
               and d.get("mode") in ("batch", "layer") and d.get("status") == "ready"]
    if waiting:
        d = waiting[0]
        what = "new tickets" if d.get("mode") == "batch" else "files for an optional layer"
        return step("Review the draft Claude wrote",
                    f"Claude has drafted {what} for this project. They are not added until you review and save "
                    "them. Open the draft: read it, change anything, then save it (or discard it).",
                    "info", [link("Review the draft", f"/drafts/{quote(d['id'], safe='')}")])

    blocking = _module_steps(project, "before_build")
    if blocking:
        return blocking[0]

    run_states = fx.runs(project)
    batches = []
    all_ids = []
    for unit in project.units.values():
        for b in unit.batches():
            tickets = [s for s in map(fx._ticket_summary, proj.ticket_files(b))]
            all_ids += [t["id"] for t in tickets if t.get("id")]
            states = [s for s in run_states if Path(s.get("batch", "")).resolve() == b.resolve()]
            # A run you set aside (you will not merge it) does not count: the batch is as if not built.
            latest = states[0] if states and not states[0].get("set_aside") else None
            batches.append({"unit": unit.name, "batch": b.name, "dir": b, "tickets": tickets,
                            "latest": latest, "states": states})
    merged = fx._merged_ids(project, all_ids)
    for b in batches:
        for t in b["tickets"]:
            if t.get("id"):
                t.update(fx.ticket_status(t["id"], merged, b["states"]))

    for b in batches:
        latest = b["latest"]
        if latest and latest.get("status") == "paused":
            waiting_on = next((t for t in latest.get("tickets", []) if t.get("status") == "awaiting_approval"), {})
            tid = waiting_on.get("id", "a ticket")
            app, buttons = _app(name, b["unit"], latest.get("run_id", ""))
            return step(f"Your review is needed: {tid} in {b['unit']}/{b['batch']}",
                        f"The build paused because {tid} asks for a person to look before it goes on. Open the "
                        "batch: read what changed, then press Approve and continue. Nothing is merged until you "
                        f"merge it.{app}",
                        "warn", [link("Open the batch to review it", _batch_page(name, b["unit"], b["batch"])),
                                 *buttons])

    for b in batches:
        latest = b["latest"]
        failed = [t for t in b["tickets"] if t.get("status") == "failed"]
        if latest and latest.get("status") == "failed" and failed:
            tid = failed[0].get("id")
            attempts = (fx.artifact_summary(project, tid) or {}).get("attempts") or [{}]
            said = f"{attempts[-1].get('message') or ''} {attempts[-1].get('summary') or ''}"
            if SIGN_IN_PROBLEM.search(said):
                return step("Claude could not sign in, so the build stopped",
                            f"The last build of {b['unit']}/{b['batch']} stopped at {tid} because Claude Code could not "
                            "sign in; the ticket itself is fine. In Terminal, run claude and log in (or check your "
                            "API key, if you build with one). Then open the batch and press Run again.",
                            "bad", [link("Open the batch", _batch_page(name, b["unit"], b["batch"]))])
            return step(f"The last build of {b['unit']}/{b['batch']} stopped at {tid}",
                        f"{tid} did not pass its checks. Open the batch: it shows Claude's explanation and what "
                        "failed, and how to fix the ticket and build again.",
                        "bad", [link("See why and what to do", _batch_page(name, b["unit"], b["batch"]))])

    unmerged = set(fx.workspace_info(name).get("unmerged_branches") or [])
    for b in batches:
        latest = b["latest"]
        if latest and latest.get("status") == "completed" and latest.get("branch") in unmerged:
            app, buttons = _app(name, b["unit"], latest.get("run_id", ""))
            demo = latest.get("demo_check") or {}
            demo_note = ""
            if demo.get("status") == "fail":
                first = next((x.get("error") for x in demo.get("steps") or [] if x.get("error")), None) or \
                    next(iter(demo.get("problems") or []), "")
                demo_note = (f" But the demo check in {demo.get('browser') or 'Safari'} found problems ({first}): "
                             "the batch page shows each step with a screenshot. Fix them before you demo it.")
            elif demo.get("status") == "pass":
                demo_note = (f" The demo check went through all {len(demo.get('steps') or [])} demo steps in "
                             f"{demo.get('browser') or 'Safari'} without a problem.")
            return step(f"Look at the built work in {b['unit']}/{b['batch']}, then merge it",
                        f"Every ticket in {b['unit']}/{b['batch']} passed its checks. The work is on the branch "
                        f"{latest['branch']}, not yet in {project.base_branch}. Open the batch to look at it (each "
                        "ticket's report, the report card, the code), then press Merge. Merged tickets count as "
                        f"done.{demo_note}{app}",
                        "warn" if demo.get("status") == "fail" else "good",
                        [link("Open the batch", _batch_page(name, b["unit"], b["batch"])), *buttons],
                        "merging takes a few seconds")

    for b in batches:
        todo = [t for t in b["tickets"] if t.get("status") in ("not_built", None)]
        if not todo:
            continue
        here = _batch_page(name, b["unit"], b["batch"])
        gate = dor_check.check_directory(b["dir"], project.workspace)
        if gate["verdict"] != "READY":
            bad = [t for t in gate["tickets"] if t.get("verdict") != "READY"]
            return step(f"Fix the tickets in {b['unit']}/{b['batch']} before building",
                        f"The gate (the check every ticket must pass before it is built) found problems in "
                        f"{_plural(len(bad), 'ticket') if bad else 'this batch'}. Open the batch: each problem is "
                        "listed with what to change. The check runs again when you save a ticket.",
                        "warn", [link("Open the batch", here)])
        est = fx.build_estimate(project, len(todo))
        how = ("Claude builds it on a separate copy of the code, and the factory tests it before it counts"
               if len(todo) == 1 else "Claude builds them one at a time on a separate copy of the code, and the "
               "factory tests each one before it counts")
        return step(f"Build {b['unit']}/{b['batch']}",
                    f"{_plural(len(todo), 'ticket')} {'is' if len(todo) == 1 else 'are'} ready. Open the batch and "
                    f"press Build this batch: {how}. You can leave the page while it works.",
                    "info", [link("Open the batch to build it", here)], est["text"])

    if not all_ids:
        more = _module_steps(project, "no_work")
        if more:
            return more[0]
        return step("Draft the first tickets",
                    "This project has no tickets yet, so there is nothing to build. On the Tickets tab, describe "
                    "what to build first: Claude drafts a batch of small, testable tickets for you to review "
                    "before anything is added.",
                    "warn", [link("Draft tickets with Claude", _page(name, "/tickets?draft=1"))], fx.DRAFT_EXPECT)

    more = _module_steps(project, "no_work")
    if more:
        return more[0]
    return step("Everything is built and merged",
                f"All {_plural(len(all_ids), 'ticket')} are in {project.base_branch}. See the result on the Outputs "
                "tab. To add more, describe it on the Tickets tab and Claude drafts a new batch.",
                "good", [link("See the outputs", _page(name, "/outputs")),
                         link("Demo it", _page(name, "/demo"), primary=False),
                         link("Add more work", _page(name, "/tickets?draft=1"), primary=False)])


# ----------------------------------------------------------------------- drafts

def for_draft(d: Path, detail: dict) -> dict:
    """The one thing to do next on a draft page, or what is happening to the draft now."""
    did, name, mode = detail["id"], detail["name"], detail.get("mode")
    live = jobs.running(draft_id=did)
    if live:
        s = _job_step(live[0])
        s["chip"] = "Claude is writing"
        return s

    if detail.get("saved"):
        target = {"batch": "/tickets", "layer": f"/m-{detail.get('layer')}"}.get(mode, "")
        return step("Saved", "This draft is in the factory now. The project page shows what to do next.", "good",
                    [link("Go to the project", _page(name, target))], chip="Saved")

    if detail.get("status") == "wrong_project":
        return step(f"This description is not about {name}",
                    f"Claude wrote no tickets, because the description reads as work for a different project: "
                    f"{detail.get('wrong_project')} Nothing was added to {name}. Copy your description from below, "
                    "open the project it is about, and draft the batch there. Then discard this draft.",
                    "bad", [call("Discard this draft", f"/api/drafts/{quote(did, safe='')}", method="DELETE",
                                 confirm="Discard this draft?"), link("All projects", "/", primary=False)], chip="Wrong project")

    if detail.get("status") == "drafting":
        why = jobs.last_failure(did)
        reason = (f"It stopped with this message: {why}. " if why else
                  "It was interrupted, for example because the console was closed while Claude was working. ")
        return step("Claude did not finish this draft",
                    reason + "Discard this draft and start again. If it happens again, check that the claude "
                    "command works in Terminal.",
                    "bad", [call("Discard this draft", f"/api/drafts/{quote(did, safe='')}", method="DELETE",
                                 confirm="Discard this draft?")], chip="Not finished")

    prefix, module_step = "", None
    for m in drafts.draft_modules(detail):
        try:
            s = m.draft_next_step(d, detail)
        except Exception as exc:  # noqa: BLE001 - shown to the person
            s = {"tone": "bad", "title": f"{m.title}: the next step could not be worked out",
                 "text": f"{type(exc).__name__}: {exc}"}
        if s and s.get("prefix"):
            prefix = str(s["prefix"])
        elif s and module_step is None:
            module_step = _complete(s)
    found = drafts.problems(d, detail)
    if module_step:
        return _with_fix(module_step, detail, found) if found else module_step

    save_path = f"/api/drafts/{quote(did, safe='')}/save"
    if mode == "layer":
        s = step("Review the files below, then add them to the project",
                 f"Saving adds them to {name} and lists the layer in its project.yaml. Nothing changes in the "
                 "project before that.", "info", [call("Add to the project", save_path)], chip="Ready to save")
    elif not detail.get("has_tickets"):
        s = step("Claude wrote no tickets",
                 "There is nothing to build in this draft. Ask Claude to change it in the box below (for example: "
                 "write the tickets), or discard the draft.", "warn", chip="No tickets")
    else:
        check = detail.get("check") or {}
        n = sum(len(b.get("tickets", [])) for b in check.get("batches", []))
        est = fx.build_estimate(None, n)["text"]
        if mode == "batch":
            after = (f"Saving adds them to {name}. Then open the batch from the project's Tickets tab and build it "
                     f"({est}).")
            label = f"Add these tickets to {name}"
        else:
            after = (f"Saving adds {name} to the menu. Then, on the project page, you create its repository (a few "
                     f"seconds) and build the first batch ({est}).")
            label = "Save the project"
        if check.get("ready"):
            s = step("Review the tickets below, then save",
                     "Read each ticket; change any, or ask Claude to change them (box below). " + after,
                     "info", [call(label, save_path)], chip="Ready to save")
        else:
            bad = sum(1 for b in check.get("batches", []) for t in b.get("tickets", []) if t.get("verdict") != "READY")
            problem = (f"the project settings do not load ({check['project_error']})" if check.get("project_error")
                       else f"{_plural(bad, 'ticket')} need{'s' if bad == 1 else ''} changes" if bad
                       else "the draft needs changes")
            s = step("Fix what the gate found, then save",
                     f"The gate (the check every ticket must pass before it is built) says {problem}. Each problem "
                     "is listed below with what to change: edit the ticket, or ask Claude to fix it (box below). You "
                     "can save anyway, but a batch does not build until its tickets pass. " + after,
                     "warn", [call(label, save_path, primary=False)], chip="Needs attention")
    if prefix:
        s["title"] = f"{prefix}: {s['title'][0].lower()}{s['title'][1:]}"
        s["chip"] = prefix
    return _with_fix(s, detail, found) if found else s


def _with_fix(s: dict, detail: dict, found: list) -> dict:
    """A draft step when the checks found problems: what they are, and two ways to fix them, with
    the buttons that do it."""
    did, n = quote(detail["id"], safe=""), len(found)
    files = []
    for p in found:
        if p.get("file") and p["file"] not in files:
            files.append(p["file"])
    rest = [{**a, "primary": False} for a in s.get("actions", [])]
    prefix = s["chip"] if str(s.get("chip", "")).startswith("Step ") else ""
    title = f"Fix the {_plural(n, 'problem')} the checks found in Claude's draft"
    s.update(
        title=f"{prefix}: {title[0].lower()}{title[1:]}" if prefix else title,
        tone="warn",
        chip=prefix or "Needs fixing",
        text=(f"The draft cannot be used until {'it is' if n == 1 else 'they are'} fixed. "
              "**The quickest way:** press *Ask Claude to fix these problems*. Claude changes only what the checks "
              "found, then the draft is checked again. **Or fix them yourself:** *Edit* opens the file on this "
              "page; change it, then press *Save and check*. Each problem says what to change."),
        expect=f"Claude's fix: {fx.DRAFT_EXPECT}",
        actions=[call("Ask Claude to fix these problems", f"/api/drafts/{did}/fix"),
                 *[link(f"Edit {f}", f"/drafts/{did}?edit={quote(f, safe='')}", primary=False) for f in files[:3]],
                 *rest],
        items=[p["text"] for p in found[:6]] + ([f"... and {n - 6} more, listed further down."] if n > 6 else []),
    )
    return s
