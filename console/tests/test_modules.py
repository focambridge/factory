"""The module system, tested with small throwaway modules written by the tests.

These tests use no real module, so they keep passing whatever is in modules/.
Each real module tests itself in modules/<name>/tests.

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests
"""
from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import pytest
import yaml

from console.testing import call, copy_factory, start_console, wait

FAKE = Path(__file__).with_name("fake_claude.py")
DEMO = Path(__file__).with_name("fixture_project") / "demo"

HELLO = textwrap.dedent('''\
    """A tiny module that uses most hooks, for the tests."""
    from core import modules


    class Hello(modules.FactoryModule):
        def ticket_properties(self):
            return {"hello": {"type": "string", "minLength": 2}}

        def check_project(self, project):
            return [], ["say hello"]

        def adjust_ticket(self, ticket, project, unit):
            scope = ticket.get("scope")
            if isinstance(scope, dict):
                scope["protected_paths"] = list(scope.get("protected_paths") or []) + ["greetings/"]
            return ticket

        def check_ticket(self, ticket, project, unit):
            found = modules.Findings()
            if ticket.get("hello") == "nope":
                found.needs_info.append("hello must not be nope")
            return found

        def start_run(self, run):
            path = run.unit.repo_dir(run.worktree) / "greetings" / "hello.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("hello\\n")
            run.git("add", "-A")
            return {"commit": run.commit("Hello: greetings\\n")}

        def verify(self, ctx):
            ok = (ctx.unit_dir / "greetings" / "hello.txt").is_file()
            return [modules.check(self.name, "H1", "greeting", "pass" if ok else "fail", label="Greeting is there",
                                  detail="greetings/hello.txt")]

        def console_tab(self, project):
            return {"label": "Hello"}

        def console_view(self, project):
            return {"blocks": [{"type": "text", "text": f"Hello {project.name}"},
                               {"type": "actions", "items": [{"label": "Wave", "method": "POST",
                                                              "path": f"/api/modules/hello/projects/{project.name}/wave"}]}]}

        def console_ticket(self, project, unit, ticket):
            return [{"type": "text", "text": f"hello {ticket.get('hello')}"}] if ticket.get("hello") else []

        def console_routes(self):
            def wave(req, q, body, p):
                from console.backend import module_api
                project = module_api.load_project(p)
                return {"waved": project.name, **module_api.module_view(project.name, "hello")}

            return [("POST", "/api/modules/hello/projects/{p}/wave", wave),
                    ("POST", "/api/projects/{p}/hijack", wave)]   # outside /api/modules/hello/: ignored

        def console_guide(self):
            return "How hello works."

        def new_project_option(self):
            return {"label": "Add hello", "help": "Says hello.", "button": "Draft with hello"}


    MODULE = Hello()
    ''')


def write_module(root: Path, name: str, code: str, requires_api: str | None = "1.0") -> None:
    d = root / "modules" / name
    d.mkdir(parents=True, exist_ok=True)
    info = {"name": name, "title": f"{name.title()} layer", "version": "0.1", "description": f"The {name} module."}
    if requires_api is not None:
        info["requires_api"] = requires_api
    (d / "module.yaml").write_text(yaml.safe_dump(info))
    (d / "__init__.py").write_text(code)


@pytest.fixture(scope="module")
def console(tmp_path_factory):
    root = copy_factory(tmp_path_factory.mktemp("factory"))
    write_module(root, "hello", HELLO)
    write_module(root, "broken", "raise RuntimeError('this module is broken')\n")
    write_module(root, "future", HELLO, requires_api="9.0")
    write_module(root, "unversioned", HELLO, requires_api=None)
    shutil.copytree(DEMO, root / "projects" / "demo", ignore=shutil.ignore_patterns(".DS_Store"))
    # A second copy of the demo that uses hello, with its own repository.
    shutil.copytree(DEMO, root / "projects" / "hello-demo", ignore=shutil.ignore_patterns(".DS_Store", "*.sh"))
    pj = root / "projects" / "hello-demo" / "project.yaml"
    pj.write_text(pj.read_text().replace("name: demo", "name: hello-demo")
                  .replace("work/demo-workspace", "work/hello-workspace") + "modules: [hello]\n")
    base, proc = start_console(root, FAKE)
    yield base, root
    proc.terminate()


def test_installed_modules_are_listed_with_their_problems(console):
    base, _ = console
    _, config = call(base, "GET", "/api/config")
    found = {m["name"]: m for m in config["modules"]}
    assert set(found) == {"hello", "broken", "future", "unversioned"}
    assert found["hello"]["new_project"]["button"] == "Draft with hello" and "error" not in found["hello"]
    assert "this module is broken" in found["broken"]["error"]
    assert "needs module API 9.0" in found["future"]["error"]
    assert "requires_api" in found["unversioned"]["error"]
    _, guide = call(base, "GET", "/api/guide")
    assert [m["module"] for m in guide["modules"]] == ["hello"]


def test_project_without_modules_is_untouched(console):
    base, _ = console
    _, project = call(base, "GET", "/api/projects/demo")
    assert project["modules"] == [] and project["check"] == {"errors": [], "warnings": []}
    assert project["module_tabs"] == [{"module": "hello", "label": "Hello", "used": False}]
    _, t = call(base, "GET", "/api/projects/demo/units/calc/batches/batch-1/tickets/001-subtract.yaml")
    assert t["check"]["verdict"] == "READY" and t["module_blocks"] == []
    assert "greetings/" not in (t["effective"]["scope"].get("protected_paths") or [])


def test_module_hooks_in_the_gate(console):
    base, root = console
    path = "/api/projects/hello-demo/units/calc/batches/batch-1/tickets/001-subtract.yaml"
    _, project = call(base, "GET", "/api/projects/hello-demo")
    assert "hello: say hello" in project["check"]["warnings"]
    _, t = call(base, "GET", path)
    assert "greetings/" in t["effective"]["scope"]["protected_paths"]
    status, t = call(base, "PUT", path, {"raw": t["raw"] + "hello: nope\n"})
    assert t["check"]["verdict"] == "NEEDS_INFO"
    assert "hello: hello must not be nope" in t["check"]["needs_info"]
    assert t["module_blocks"] == [{"module": "hello", "title": "Hello layer", "blocks": [
        {"type": "text", "text": "hello nope"}]}]
    status, t = call(base, "PUT", path, {"raw": t["raw"].replace("hello: nope", "hello: there")})
    assert t["check"]["verdict"] == "READY"
    # The same field in a project that does not use the module is refused, with a hint.
    demo = "/api/projects/demo/units/calc/batches/batch-1/tickets/002-mean.yaml"
    _, t = call(base, "GET", demo)
    _, t = call(base, "PUT", demo, {"raw": t["raw"] + "hello: there\n"})
    assert any("belongs to the hello module" in x for x in t["check"]["needs_info"])
    call(base, "PUT", demo, {"raw": t["raw"].replace("hello: there\n", "")})


def test_module_tab_routes_and_unusable_modules(console):
    base, root = console
    _, view = call(base, "GET", "/api/projects/hello-demo/modules/hello")
    assert view["used"] is True and view["blocks"][0] == {"type": "text", "text": "Hello hello-demo"}
    status, waved = call(base, "POST", "/api/modules/hello/projects/hello-demo/wave")
    assert status == 200 and waved["waved"] == "hello-demo" and waved["blocks"]
    assert call(base, "POST", "/api/projects/hello-demo/hijack")[0] == 404
    assert call(base, "GET", "/api/projects/demo/modules/broken")[0] == 404
    # A project that lists a module that cannot load is refused by the gate.
    shutil.copytree(root / "projects" / "demo", root / "projects" / "uses-broken")
    pj = root / "projects" / "uses-broken" / "project.yaml"
    pj.write_text(pj.read_text().replace("name: demo", "name: uses-broken") + "modules: [broken, future]\n")
    _, project = call(base, "GET", "/api/projects/uses-broken")
    errors = "\n".join(project["check"]["errors"])
    assert "this module is broken" in errors and "needs module API 9.0" in errors
    _, batch = call(base, "GET", "/api/projects/uses-broken/units/calc/batches/batch-1")
    assert batch["gate"]["verdict"] == "NOT_READY"
    shutil.rmtree(root / "projects" / "uses-broken")


def test_module_hooks_in_a_run(console):
    """start_run commits before the first ticket, resume still works, verify checks are evidence."""
    base, root = console
    job = wait(base, call(base, "POST", "/api/projects/hello-demo/setup")[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    job = wait(base, call(base, "POST", "/api/projects/hello-demo/units/calc/batches/batch-1/run",
                          {"builder": "fixture"})[1]["id"])
    assert job["status"] == "paused", job["lines"]
    _, batch = call(base, "GET", "/api/projects/hello-demo/units/calc/batches/batch-1")
    run = batch["latest_run"]
    assert run["modules"]["hello"]["commit"] and run["start_commit"] == run["modules"]["hello"]["commit"]
    job = wait(base, call(base, "POST", "/api/projects/hello-demo/units/calc/batches/batch-1/resume",
                          {"run_id": run["run_id"], "approve": ["DEMO-2"], "builder": "fixture"})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    _, t = call(base, "GET", "/api/projects/hello-demo/units/calc/batches/batch-1/tickets/003-value-range.yaml")
    last = t["artifact"]["attempts"][-1]
    assert last["checks"] == [{"module": "hello", "id": "H1", "kind": "greeting", "status": "pass",
                               "label": "Greeting is there", "detail": "greetings/hello.txt"}]


def test_new_project_draft_with_a_module(console):
    base, root = console
    job = wait(base, call(base, "POST", "/api/drafts", {"name": "D950_Hello", "modules": ["hello"],
                                                        "description": "A tiny quiz tool that greets people politely."})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    _, d = call(base, "GET", f"/api/drafts/{job['result']['draft_id']}")
    assert d["modules"] == ["hello"]
    assert "modules: [hello]" in (root / "work" / "drafts" / d["id"] / "project.yaml").read_text()
    assert call(base, "POST", "/api/drafts", {"name": "D951_X", "modules": ["nonesuch"],
                                              "description": "A tiny quiz tool that greets people politely."})[0] == 400
