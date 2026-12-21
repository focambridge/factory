"""The demo check (core/demo_check.py): the app a run built is opened in a real browser and taken through its
demo steps; errors, files the build is missing and blank screens are problems.

The browser tests need Playwright and a browser: WebKit (Safari's engine) by default, or the one named in
FACTORY_TEST_BROWSER (e.g. chromium). Where neither is installed they are skipped.
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from core import demo_check as dc  # noqa: E402

# A tiny server: serves the folder, and like vite preview answers any missing path with index.html.
SERVER = r'''
import http.server, os, sys
class H(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        if not os.path.exists(self.translate_path(self.path)):
            self.path = "/index.html"
        return super().send_head()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''
GOOD = """<!doctype html><html><body><div id="root">
<h1>Garden</h1><p id="msg">Pick a person to begin.</p>
<button onclick="document.getElementById('msg').textContent='Mood: how are you today?'">Continue as Maria (A2)</button>
<label>Your sentence <input id="s"></label>
</div></body></html>"""
BROKEN = """<!doctype html><html><head><script type="module" src="/assets/index-OLD.js"></script></head>
<body><div id="root"></div></body></html>"""
STEPS = """steps:
  - say: Open the app
    open: /
    expect: Pick a person to begin
  - say: Maria starts her practice
    click: Continue as Maria (A2)
    expect: "Mood:"
  - fill: {label: Your sentence, text: I water the garden.}
"""


def app(tmp_path, html, steps_text=None):
    site = tmp_path / "web"
    site.mkdir()
    (site / "index.html").write_text(html)
    (site / "server.py").write_text(SERVER)
    if steps_text is not None:
        (site / dc.STEPS_FILE).write_text(steps_text)
    unit = SimpleNamespace(serve={"command": f"{sys.executable} server.py {{port}}", "build": False}, defaults={})
    return site, dc.start_plan(unit, site)


def settings():
    return dc.CheckSettings(browser=os.environ.get("FACTORY_TEST_BROWSER", "webkit"), wait_seconds=20,
                            step_timeout_seconds=3)


def need_browser():
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            getattr(p, settings().browser).launch().close()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"{settings().browser} is not installed for Playwright: {str(exc).splitlines()[0]}")


def check(tmp_path, html, steps_text=None):
    site, plan = app(tmp_path, html, steps_text)
    steps = dc.load_steps(site / dc.STEPS_FILE)[0] if steps_text else None
    return dc.run(site, plan, steps, settings(), dict(os.environ), tmp_path / "check")


# ------------------------------------------------------------------ without a browser

def test_steps_are_checked_for_shape(tmp_path):
    good = tmp_path / "good.yaml"
    good.write_text(STEPS)
    steps, problems = dc.load_steps(good)
    assert len(steps) == 3 and problems == []
    bad = tmp_path / "bad.yaml"
    bad.write_text("steps:\n  - click: Start\n    open: /\n  - tap: Go\n  - fill: {label: Name}\n")
    _, problems = dc.load_steps(bad)
    assert any("does more than one thing" in p for p in problems)
    assert any("unknown keys (tap)" in p for p in problems)
    assert any("fill needs a label and a text" in p for p in problems)


def test_how_the_app_is_started():
    vite = SimpleNamespace(serve=None, defaults={"commands": {"build": "npm run build"}})
    folder = Path(__file__).parent / "fixture_project"   # no package.json: not an app
    assert dc.start_plan(vite, folder)["not_an_app"] is True


def test_a_project_without_an_app_is_left_alone(tmp_path):
    r = dc.run(tmp_path, {"why_not": "no app", "not_an_app": True}, None, settings(), {}, tmp_path / "c")
    assert r["status"] == "not_an_app"


def test_without_playwright_it_says_how_to_turn_it_on(tmp_path, monkeypatch):
    import builtins
    real = builtins.__import__

    def no_playwright(name, *a, **k):
        if name.startswith("playwright"):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_playwright)
    site, plan = app(tmp_path, GOOD)
    r = dc.run(site, plan, None, settings(), dict(os.environ), tmp_path / "check")
    assert r["status"] == "skipped" and "playwright install" in r["reason"]


# ------------------------------------------------------------------ in a real browser

def test_a_working_app_passes_with_a_screenshot_a_step(tmp_path):
    need_browser()
    r = check(tmp_path, GOOD, STEPS)
    assert r["status"] == "pass", r
    assert [s["status"] for s in r["steps"]] == ["pass", "pass", "pass"]
    assert all((tmp_path / "check" / s["screenshot"]).is_file() for s in r["steps"])


def test_a_build_missing_its_script_is_a_blank_screen_with_the_cause_named(tmp_path):
    need_browser()
    r = check(tmp_path, BROKEN)
    assert r["status"] == "fail"
    assert r["steps"][0]["status"] == "fail" and "blank" in r["steps"][0]["error"]
    assert any("index-OLD.js came back as a web page" in p for p in r["problems"]), r["problems"]


def test_a_step_that_cannot_be_done_stops_the_check(tmp_path):
    need_browser()
    r = check(tmp_path, GOOD, STEPS.replace("Continue as Maria (A2)", "Continue as Tomasz (B1)"))
    assert r["status"] == "fail"
    assert [s["status"] for s in r["steps"]] == ["pass", "fail", "not reached"]
    assert "no button or link called \"Continue as Tomasz (B1)\"" in r["steps"][1]["error"]
