"""The demo check, for DEMO READY projects.

When a run completes, the factory starts the app it built and opens it in WebKit, Safari's engine (through
Playwright). It goes through the unit's demo steps: demo-steps.yaml in the unit folder, the README's
"Demo in 2 minutes" written step by step. Each step gets a screenshot. JavaScript errors, files that fail to
load (or come back as a web page where a script or style sheet was asked for: the blank-screen kind of
fault), steps that cannot be done and blank screens are problems. Without demo-steps.yaml it opens the app
and checks just that.

Nothing here fails a run: the result goes into the run record, the report card and the console, for the
person to look at before a demo.

demo-steps.yaml:

    steps:
      - say: Open the app                 # what the step shows, in plain words (optional)
        open: /                           # a page of the app
        expect: Pick a person to begin    # text that must then be on screen (or a list of texts)
      - say: Maria starts her practice
        click: Continue as Maria (A2)     # a button, link, tab or menu item, by its exact label
        expect: Mood
      - fill: {label: Your sentence, text: I water the garden every day.}
      - choose: {label: Level, option: B1}
      - press: Enter

Each step does one action (open, click, fill, choose or press) and may expect text afterwards.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

STEPS_FILE = "demo-steps.yaml"
ACTIONS = ("open", "click", "fill", "choose", "press")
ENGINE = {"webkit": "WebKit (Safari's engine)", "chromium": "Chromium", "firefox": "Firefox"}
MAX_STEPS = 40
_no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class CheckSettings:
    enabled: bool = True
    browser: str = "webkit"
    wait_seconds: int = 90           # how long the app may take to answer once started
    step_timeout_seconds: int = 10   # how long a step may wait for what it needs
    width: int = 1280
    height: int = 800


def settings_from(config: dict) -> CheckSettings:
    c = (config or {}).get("demo_check") or {}
    return CheckSettings(enabled=bool(c.get("enabled", True)), browser=str(c.get("browser") or "webkit"),
                         wait_seconds=int(c.get("wait_seconds") or 90),
                         step_timeout_seconds=int(c.get("step_timeout_seconds") or 10))


def engine_name(browser: str) -> str:
    return ENGINE.get(browser, browser)


# ------------------------------------------------------------------ demo-steps.yaml

def load_steps(path: Path) -> tuple:
    """(steps, problems) from a demo-steps.yaml; problems say what to change."""
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        return [], [f"it cannot be read: {exc}"]
    steps = data.get("steps") if isinstance(data, dict) else data
    if not isinstance(steps, list) or not steps:
        return [], ["it has no steps: list them under steps:"]
    problems = []
    if len(steps) > MAX_STEPS:
        problems.append(f"it has {len(steps)} steps; keep the demo to {MAX_STEPS} at most")
    for i, s in enumerate(steps, 1):
        if not isinstance(s, dict):
            problems.append(f"step {i} is not a mapping (say, then one of {', '.join(ACTIONS)}, and expect)")
            continue
        acts = [a for a in ACTIONS if a in s]
        unknown = sorted(set(s) - set(ACTIONS) - {"say", "expect"})
        if unknown:
            problems.append(f"step {i} has unknown keys ({', '.join(unknown)}): use say, "
                            f"{', '.join(ACTIONS)} and expect")
        if len(acts) > 1:
            problems.append(f"step {i} does more than one thing ({', '.join(acts)}): one action a step")
        if not acts and "expect" not in s:
            problems.append(f"step {i} has no action and nothing to expect")
        for key in ("open", "click", "press"):
            if key in s and not (isinstance(s[key], str) and s[key].strip()):
                problems.append(f"step {i}: {key} needs a text")
        if "fill" in s and not (isinstance(s["fill"], dict) and s["fill"].get("label") and "text" in s["fill"]):
            problems.append(f"step {i}: fill needs a label and a text, e.g. fill: {{label: Name, text: Ann}}")
        if "choose" in s and not (isinstance(s["choose"], dict) and s["choose"].get("label")
                                  and s["choose"].get("option")):
            problems.append(f"step {i}: choose needs a label and an option, e.g. choose: {{label: Level, option: B1}}")
        expect = s.get("expect")
        if expect is not None and not (isinstance(expect, str) or (
                isinstance(expect, list) and expect and all(isinstance(x, str) for x in expect))):
            problems.append(f"step {i}: expect needs a text or a list of texts")
    return steps, problems


def describe(step: dict) -> str:
    """A step in plain words, when it has no say:."""
    if step.get("say"):
        return str(step["say"])
    if "open" in step:
        return f"Open {step['open']}"
    if "click" in step:
        return f"Press {step['click']}"
    if "fill" in step:
        return f"Type in {step['fill'].get('label')}"
    if "choose" in step:
        return f"Choose {step['choose'].get('option')} in {step['choose'].get('label')}"
    if "press" in step:
        return f"Press the {step['press']} key"
    return "Check the screen"


# ------------------------------------------------------------------ starting the app

def start_plan(unit, code_dir: Path) -> dict:
    """How to start the unit's app: {"build", "command", "path"}, or {"why_not", "not_an_app": True}. The same
    rules as the console's Run it: the unit's serve: setting, else a Vite app's preview (or dev) script."""
    commands = (unit.defaults or {}).get("commands") or {}
    try:
        scripts = json.loads((code_dir / "package.json").read_text()).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        scripts = {}
    if unit.serve:
        build = unit.serve.get("build", True)
        return {"build": build if isinstance(build, str) else (commands.get("build") if build else None),
                "command": str(unit.serve["command"]), "path": unit.serve.get("path") or "/"}
    if "vite" in str(scripts.get("preview", "")):
        return {"build": commands.get("build") or "npm run build",
                "command": "npm run preview -- --port {port} --strictPort --host 127.0.0.1", "path": "/"}
    if "vite" in str(scripts.get("dev", "")):
        return {"build": None, "command": "npm run dev -- --port {port} --strictPort --host 127.0.0.1", "path": "/"}
    return {"why_not": "it has no app to open (no serve: in its unit.yaml and no Vite preview script)",
            "not_an_app": True}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _answers(url: str) -> bool:
    try:
        with _no_proxy.open(url, timeout=2):
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass


# ------------------------------------------------------------------ the check

def run(code_dir: Path, plan: dict, steps: list | None, settings: CheckSettings, env: dict, out_dir: Path,
        build_timeout: int = 600) -> dict:
    """Start the app, go through the steps in the browser, stop the app. Returns the result:
    {status: pass | fail | skipped | not_an_app, browser, reason, problems, steps, url, seconds, at}.
    Screenshots and logs go to out_dir."""
    result = {"status": "skipped", "browser": engine_name(settings.browser), "engine": settings.browser,
              "reason": "", "problems": [], "steps": [], "url": "", "seconds": 0, "steps_file": steps is not None,
              "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if plan.get("why_not"):
        result.update(status="not_an_app" if plan.get("not_an_app") else "skipped", reason=plan["why_not"])
        return result
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        result["reason"] = (f"Playwright is not installed, so the app was not checked in {engine_name(settings.browser)}. "
                            f"To turn the check on, run in the factory folder: .venv/bin/pip install playwright && "
                            f".venv/bin/python -m playwright install {settings.browser}")
        return result
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("step-*.png"):
        old.unlink()
    started = time.monotonic()
    env = dict(env)
    if plan.get("build"):
        with open(out_dir / "build.log", "w") as log:
            try:
                code = subprocess.run(plan["build"], shell=True, cwd=code_dir, env=env, stdout=log,
                                      stderr=subprocess.STDOUT, timeout=build_timeout).returncode
            except subprocess.TimeoutExpired:
                code = "timeout"
        if code != 0:
            result.update(status="fail", seconds=round(time.monotonic() - started),
                          problems=[f"The build ({plan['build']}) failed ({code}): see build.log in the check's folder."])
            return result
    port = free_port()
    env["PORT"] = str(port)
    base = f"http://127.0.0.1:{port}"
    url = base + (plan.get("path") or "/")
    with open(out_dir / "app.log", "w") as log:
        proc = subprocess.Popen(plan["command"].replace("{port}", str(port)), shell=True, cwd=code_dir, env=env,
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            end = time.monotonic() + settings.wait_seconds
            while not _answers(url):
                if proc.poll() is not None:
                    result.update(status="fail", problems=[f"The app stopped by itself (exit {proc.returncode}) "
                                                           "before it answered: see app.log in the check's folder."])
                    return result
                if time.monotonic() > end:
                    result.update(status="fail", problems=[f"The app did not answer at {url} within "
                                                           f"{settings.wait_seconds} seconds: see app.log."])
                    return result
                time.sleep(0.4)
            result["url"] = url
            _browse(sync_playwright, base, plan.get("path") or "/", steps, settings, out_dir, result)
        finally:
            _stop(proc)
            result["seconds"] = round(time.monotonic() - started)
    if result["status"] == "skipped":
        return result
    bad = result["problems"] or any(s["status"] != "pass" for s in result["steps"])
    result["status"] = "fail" if bad else "pass"
    return result


def _short(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return text.replace("Locator.", "").replace("Page.", "")[:300]


def _browse(sync_playwright, base: str, path: str, steps: list | None, settings: CheckSettings, out_dir: Path,
            result: dict) -> None:
    problems = result["problems"]

    def problem(text: str) -> None:
        if text not in problems:
            problems.append(text)

    with sync_playwright() as p:
        try:
            browser = getattr(p, settings.browser).launch()
        except Exception as exc:  # noqa: BLE001 - said to the person
            if "Executable doesn't exist" in str(exc) or "playwright install" in str(exc):
                result["reason"] = (f"{engine_name(settings.browser)} is not installed for Playwright, so the app was "
                                    f"not checked. Run in the factory folder: .venv/bin/python -m playwright install "
                                    f"{settings.browser}")
            else:
                result["reason"] = f"{engine_name(settings.browser)} could not start: {_short(exc)}"
            result["status"] = "skipped"
            return
        result["status"] = "running"
        try:
            context = browser.new_context(viewport={"width": settings.width, "height": settings.height},
                                          base_url=base)
            page = context.new_page()
            page.set_default_timeout(settings.step_timeout_seconds * 1000)
            reported: set = set()   # files already named, so one missing file is one problem

            def on_console(m):
                # The browser's own "Failed to load resource" repeats what the response check says better.
                if m.type == "error" and not m.text.startswith("Failed to load resource"):
                    problem(f"JavaScript error: {m.text[:300]}")
            page.on("console", on_console)
            page.on("pageerror", lambda e: problem(f"Uncaught error in the page: {str(e)[:300]}"))

            def on_response(r):
                if not r.url.startswith(base):
                    return
                name = r.url[len(base):] or "/"
                kind = r.request.resource_type
                if r.status >= 400:
                    reported.add(name)
                    missing = " (it is not in the build that is being served)" if r.status == 404 and kind in (
                        "script", "stylesheet") else ""
                    problem(f"{name} answered {r.status}{missing}")
                elif kind in ("script", "stylesheet") and "text/html" in (r.headers.get("content-type") or ""):
                    reported.add(name)
                    problem(f"{name} came back as a web page instead of a {kind}: the file is not in the build "
                            "that is being served (this is what makes a blank screen)")
            page.on("response", on_response)
            page.on("requestfailed", lambda q: q.url.startswith(base) and (q.url[len(base):] or "/") not in reported
                    and problem(f"{q.url[len(base):] or '/'} did not load ({q.failure})"))

            todo = list(steps) if steps else [{"say": "Open the app", "open": path}]
            if "open" not in todo[0]:
                todo.insert(0, {"say": "Open the app", "open": path})
            failed = False
            for i, step in enumerate(todo, 1):
                rec = {"n": i, "say": describe(step), "status": "pass", "error": "", "screenshot": ""}
                if failed:
                    rec["status"] = "not reached"
                    result["steps"].append(rec)
                    continue
                before = len(problems)
                try:
                    _do(page, step)
                    _settle(page)
                    for text in ([step["expect"]] if isinstance(step.get("expect"), str) else step.get("expect") or []):
                        try:
                            page.get_by_text(text).first.wait_for(state="visible")
                        except Exception:  # noqa: BLE001
                            raise AssertionError(f"expected to see \"{text}\", but it is not on the screen") from None
                    if page.evaluate("() => document.body ? document.body.innerText.trim().length : 0") == 0:
                        raise AssertionError("the page is blank")
                except Exception as exc:  # noqa: BLE001 - recorded for the person
                    rec.update(status="fail", error=_short(exc))
                    failed = True
                if rec["status"] == "pass" and len(problems) > before:
                    rec.update(status="problem", error=problems[before])
                shot = out_dir / f"step-{i:02d}.png"
                try:
                    page.screenshot(path=str(shot))
                    rec["screenshot"] = shot.name
                except Exception:  # noqa: BLE001
                    pass
                result["steps"].append(rec)
        finally:
            browser.close()


def _do(page, step: dict) -> None:
    if "open" in step:
        page.goto(step["open"], wait_until="load")
    elif "click" in step:
        name = step["click"]
        target = page.get_by_role("button", name=name, exact=True)
        for role in ("link", "tab", "menuitem", "radio", "checkbox", "option"):
            target = target.or_(page.get_by_role(role, name=name, exact=True))
        target = target.or_(page.get_by_text(name, exact=True))
        try:
            target.first.wait_for(state="visible")
        except Exception:  # noqa: BLE001
            raise AssertionError(f"there is no button or link called \"{name}\" on the screen") from None
        target.first.click()
    elif "fill" in step:
        label = step["fill"]["label"]
        box = page.get_by_label(label).or_(page.get_by_placeholder(label)).first
        try:
            box.wait_for(state="visible")
        except Exception:  # noqa: BLE001
            raise AssertionError(f"there is no box labelled \"{label}\" on the screen") from None
        box.fill(str(step["fill"].get("text", "")))
    elif "choose" in step:
        page.get_by_label(step["choose"]["label"]).first.select_option(label=str(step["choose"]["option"]))
    elif "press" in step:
        page.keyboard.press(str(step["press"]))


def _settle(page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=3000)
    except Exception:  # noqa: BLE001 - a page that keeps polling is fine
        pass
    page.wait_for_timeout(300)


# ------------------------------------------------------------------ again, for a finished run

def main(argv=None) -> int:
    """Check a finished run's app again (e.g. after installing WebKit, or changing demo-steps.yaml), then make
    its report card again (Claude's earlier write-up is reused while the code is unchanged)."""
    import argparse
    import sys
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from core import project as proj
    from core.report import content, report_card
    from core.runner import run_batch
    from core.ticket_check import dor_check

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("project", type=Path, help="projects/<project>")
    parser.add_argument("--run", metavar="RUN_ID", help="default: the newest run")
    args = parser.parse_args(argv)
    config_path = dor_check.DEFAULT_CONFIG.resolve()
    try:
        config = dor_check.load_config(config_path)
        dor_check.apply_config(config, config_path.parent.parent)
        project = proj.load_project(args.project.resolve(), dor_check.PROJECT_SCHEMA_PATH, dor_check.UNIT_SCHEMA_PATH)
        state = content.load_run(project, args.run)
        settings = run_batch.load_settings(config, config_path.parent.parent)
    except (OSError, ValueError, proj.ProjectError, run_batch.RunnerError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    unit = project.units.get(str(state.get("unit", "")).split("/")[-1])
    if unit is None or not Path(state.get("worktree") or "").is_dir():
        print("ERROR: this run's copy of the code is not there any more, so its app cannot be started.",
              file=sys.stderr)
        return 1
    if not project.demo_ready:
        print("DEMO READY is off for this project, so its runs are not checked.")
        return 0
    settings.demo_check.enabled = True
    run_batch.run_demo_check(state, project, unit, settings)
    info = report_card.make_safely(project, state, settings.reports, None)
    if info:
        report_card.save_report_info(project, state, info)
        print(f"Report card: {project.dir / info['pdf']}")
    return 0 if (state.get("demo_check") or {}).get("status") in ("pass", "not_an_app") else 1


if __name__ == "__main__":
    raise SystemExit(main())
