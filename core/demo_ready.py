"""DEMO READY: projects made to be shown live, on this Mac, in Safari.

On by default for every project (project.yaml `demo_ready: true`, or no setting at all). It means: no
passwords, PINs or codes; one-click sign-in from a list of demo people; a short, obvious user flow; demo data
from the start; every screen explains itself; a small project that runs on this Mac with one command.
Switch it off (`demo_ready: false`) for a full project, where the description alone decides.

The same rules reach Claude twice: when it plans the tickets (planner_lines) and when it builds each one
(builder_lines). check_tickets flags a drafted ticket that asks for a password, a PIN or a code anyway.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

DEFAULT = True

SUMMARY = [
    "No passwords, PINs or codes",
    "One-click sign-in: pick a demo person from a list",
    "A short, obvious user flow with one clear next button",
    "Demo data from the start, and a Reset demo button",
    "Every action is recorded: other people's views and the reports show it at once",
    "Every screen says what it is for and what to do",
    "A small project that runs on this Mac with one command and works in Safari",
]

_PLANNER = """## DEMO READY (on for this project)
The person will show this app live, on their own Mac, in Safari, to an audience. Plan it for that. These rules
come before anything in the description that conflicts with them:
- No passwords, PINs, passcodes, one-time codes, sign-up, or email or phone verification, ever, not even fake
  ones. If the app has people or roles, sign-in is one click: the start screen lists the demo people (name and
  role) and the person picks one. A "Switch person" button is on every page. Several roles can be shown side by
  side when that makes the demo clearer.
- Self-explaining: the first screen says in one or two sentences what the app is for and what to do first.
  Every page has a short help note in plain words: what this page is for and what to do here. Buttons say what
  they do ("Start the interview", not "Submit"). The main menu is on every page.
- Easy flow: the main task takes as few steps as possible, with one obvious next button on each screen.
  Nothing important is hidden behind menus or settings.
- Ready to show: the app starts with realistic demo data, so every screen has something on it, and has a
  "Reset demo" button that puts the demo data back and clears what was recorded since.
- Live, shared data: every role uses one shared store, so what one person does reaches the others. Every
  action a person takes (an answer, a card made, a step finished) is recorded at once as an activity record:
  who, what, when. Every view, count and report is computed from the demo data plus the recorded activity,
  never typed in as fixed numbers, so when a student does something the teacher's view and the report change
  straight away. The data-model ticket defines the activity record with the other data. The first batch has a
  ticket that tests this across roles: one person acts, then another role's view and the report show it.
- Simple project: one unit (a web app) unless the description truly needs more, built from small tickets.
  The shared store is a JSON file kept by a small local server (needed when roles may be shown in two windows
  or browsers), or browser storage when the whole demo runs in one window with Switch person. No database
  server, no Docker, no cloud services. Nothing needs an API key or the internet to demo; an AI feature falls
  back to prepared example output when no key is set.
- Runs on this Mac with one command on localhost, and the unit has `serve:` (or is a Vite app) so the factory
  can start it. It works in Safari on current macOS: no Chrome-only features.
- Offline support (a service worker) only when the description asks for it. Then it updates itself as soon as
  a new build is served (with vite-plugin-pwa: registerType autoUpdate), so a demo never shows an old version.
- The README starts with "Demo in 2 minutes": how to start it and the steps to show, in order.
- Demo steps for the factory: the same steps go in `demo-steps.yaml` in the unit folder (in a project draft,
  write it as `seed/services/<unit>/demo-steps.yaml`). After every completed run the factory opens the app in
  Safari's engine and does each step, with a screenshot. One action a step (open a page, click a button or link
  by its exact label, fill a labelled box, choose an option, press a key), and what must then be on screen:
  ```
  steps:
    - say: Open the app
      open: /
      expect: Pick a person to begin
    - say: Maria starts her practice
      click: Continue as Maria (A2)
      expect: Mood
    - say: Maria writes her sentence
      fill: {label: Your sentence, text: I water the garden every day.}
    - say: The teacher sees it in the report
      click: Switch person
  ```
  Use the exact labels the tickets give the buttons and boxes, include the cross-role step (another role sees
  what the first did), and keep it to the demo: 5 to 15 steps.
- The last ticket of the first batch checks the whole demo: an end-to-end test that follows the README's demo
  steps.
- If the app has no screens (a command-line tool), it runs with one command, prints clear help, and ships
  example input files.
If the description asks for something these rules rule out, follow the rules and say so in the summary: the
person can switch DEMO READY off for a full project."""

_BUILDER = """## DEMO READY
This project is shown live on a Mac, in Safari. While you do this ticket:
- Never add passwords, PINs, codes or any credential field. Where someone has to be chosen, use a one-click
  pick from the demo people.
- Keep the words on screen short and plain, keep each page's help note true, and make buttons say what they do.
- Record every action a person takes in the shared store as it happens (who, what, when), and compute views,
  counts and reports from the stored data and activity, never from fixed numbers, so other roles see it.
- Keep the demo data and the Reset demo button (if there is one) working.
- Keep demo-steps.yaml in the unit folder true: when you change a label, a screen or a step it uses, update it
  in the same ticket (it is always yours to change). The factory follows it in Safari's engine after the run.
- Use only browser features that work in Safari, and nothing that needs an API key, the internet or another
  service to run. If the app has a service worker, it must update itself as soon as a new build is served.
If the ticket seems to ask for something against these rules, do it the way that keeps them and say so in your
summary."""


def planner_lines() -> list:
    return _PLANNER.split("\n")


def builder_lines() -> list:
    return _BUILDER.split("\n")


# ------------------------------------------------------------------ the setting

def is_on(data: dict | None) -> bool:
    """The setting in a project.yaml mapping; on unless it says demo_ready: false."""
    value = (data or {}).get("demo_ready", DEFAULT)
    return value is not False


def set_in_file(path: Path, on: bool) -> None:
    """Write demo_ready into a project.yaml, keeping everything else (comments included)."""
    text = path.read_text() if path.is_file() else ""
    line = f"demo_ready: {'true' if on else 'false'}"
    if re.search(r"^demo_ready:.*$", text, re.M):
        text = re.sub(r"^demo_ready:.*$", line, text, count=1, flags=re.M)
    else:
        text = (text if text.endswith("\n") or not text else text + "\n") + line + "\n"
    path.write_text(text)


# ------------------------------------------------------------------ the check

# Words that ask for a secret. "PIN" only in capitals, so "pin a note" is not caught.
_ASKS = re.compile(
    r"\b(passwords?|passcodes?|pass ?phrases?|PINs?|pin codes?|one-time (?:pass)?codes?|OTPs?|two-factor|2FA|"
    r"verification codes?|magic links?|sign[- ]?up|register (?:an|a new) account|create an account|"
    r"log ?in with (?:an )?email)\b", re.I)
_CAPS_ONLY = {"PIN", "PINs", "OTP", "OTPs"}
# A sentence that rules the thing out is fine: "no passwords", "without a PIN", "never asks for a code".
_RULED_OUT = re.compile(r"\b(no|not|never|without|instead of|rather than|none|nor|removes?|removed|drops?|"
                        r"replaces?|replaced|avoids?|free of)\b", re.I)


def _strings(value, path=""):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")


def findings(ticket: dict) -> list:
    """What in a ticket asks for a password, a PIN or a code: [(field, word, sentence)]."""
    out = []
    for field, text in _strings(ticket):
        if field.startswith(("scope.out", "scope.affected_paths", "scope.protected_paths", "id", "schema_version")):
            continue
        for sentence in re.split(r"(?<=[.;!?])\s+|\n", text):
            for m in _ASKS.finditer(sentence):
                word = m.group(0)
                if word.lower() == word and word.upper() in _CAPS_ONLY:
                    continue   # "pin", "otp" in lower case are other words
                if re.fullmatch(r"(?i)pins?", word) and word not in ("PIN", "PINs"):
                    continue
                if _RULED_OUT.search(sentence):
                    continue
                out.append((field, word, sentence.strip()))
                break
    return out


def check_steps_files(base: Path, files: list) -> list:
    """Problems in drafted demo-steps.yaml files, as 'file: what to change' lines."""
    from core import demo_check
    out = []
    for rel in files:
        if rel.endswith("/" + demo_check.STEPS_FILE) or rel == demo_check.STEPS_FILE:
            for problem in demo_check.load_steps(base / rel)[1]:
                out.append(f"{rel}: {problem}")
    return out


def check_tickets(base: Path, files: list) -> list:
    """Problems in drafted ticket files (paths relative to base), as 'file: what to change' lines."""
    problems = []
    for rel in files:
        if "/tickets/" not in rel or not rel.endswith((".yaml", ".yml")):
            continue
        try:
            ticket = yaml.safe_load((base / rel).read_text())
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(ticket, dict):
            continue
        for field, word, sentence in findings(ticket)[:3]:
            problems.append(f"{rel}: DEMO READY is on, but {field} asks for {word!r} (\"{sentence[:140]}\"). "
                            "Use a one-click pick from the demo people instead, with no password, PIN or code; "
                            "or switch DEMO READY off for this project.")
    return problems
