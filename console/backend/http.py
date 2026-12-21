"""HTTP routing for the console API, plus serving the built web app."""
from __future__ import annotations

import json
import mimetypes
import re
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import deleting, demo, drafts, factory as fx, jobs, nextstep, previews, tidying
from .factory import BadRequest, NotFound, modules

WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
TEXT_TYPES = {".md", ".txt", ".patch", ".log", ".yaml", ".yml", ".py", ".ts", ".tsx", ".js", ".jsx", ".css",
              ".html", ".jsonl", ".toml", ".cfg", ".ini", ".sh", ".csv"}

ROUTES = []


def route(method, pattern):
    regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

    def deco(fn):
        ROUTES.append((method, regex, fn))
        return fn
    return deco


# ----------------------------------------------------------------- routes

@route("GET", "/api/config")
def _config(req, q, body):
    return fx.public_config()


@route("GET", "/api/guide")
def _guide(req, q, body):
    fx.config()
    guides = []
    for name in modules.installed():
        try:
            m = modules.load(name)
            guides.append({"module": name, "title": m.title, "text": m.console_guide()})
        except Exception:  # noqa: BLE001
            continue
    return {"planning_guide": drafts.GUIDE.read_text(), "modules": guides}


@route("GET", "/api/projects/{p}/modules/{m}")
def _module_view(req, q, body, p, m):
    return fx.module_view(p, m)


@route("GET", "/api/projects")
def _projects(req, q, body):
    out = []
    for item in fx.list_projects():
        if not item.get("error"):
            try:
                item["next_step"] = nextstep.for_project(item["name"])
            except Exception as exc:  # noqa: BLE001 - shown on the card, never breaks the list
                item["next_step"] = nextstep.step("The next step could not be worked out", str(exc), "bad")
        out.append(item)
    return out


@route("GET", "/api/projects/{p}")
def _project(req, q, body, p):
    return {**fx.project_detail(p), "next_step": nextstep.for_project(p)}


@route("GET", "/api/projects/{p}/next")
def _project_next(req, q, body, p):
    return nextstep.for_project(p)


@route("GET", "/api/projects/{p}/delete-info")
def _delete_info(req, q, body, p):
    return deleting.delete_info(p)


@route("POST", "/api/projects/{p}/delete")
def _delete_project(req, q, body, p):
    return deleting.delete_project(p, str(body.get("confirm", "")), bool(body.get("delete_code")))


@route("PUT", "/api/projects/{p}/project-yaml")
def _project_yaml(req, q, body, p):
    return fx.save_config_file(p, "project", body.get("raw", ""))


@route("PUT", "/api/projects/{p}/units/{u}/unit-yaml")
def _unit_yaml(req, q, body, p, u):
    return fx.save_config_file(p, "unit", body.get("raw", ""), u)


@route("POST", "/api/projects/{p}/units/{u}/batches")
def _new_batch(req, q, body, p, u):
    return fx.new_batch(p, u)


@route("GET", "/api/projects/{p}/units/{u}/batches/{b}")
def _batch(req, q, body, p, u, b):
    return fx.batch_detail(p, u, b)


@route("POST", "/api/projects/{p}/units/{u}/batches/{b}/tickets")
def _new_ticket(req, q, body, p, u, b):
    return fx.new_ticket(p, u, b)


@route("GET", "/api/projects/{p}/units/{u}/batches/{b}/tickets/{f}")
def _ticket(req, q, body, p, u, b, f):
    return fx.ticket_detail(p, u, b, f)


@route("PUT", "/api/projects/{p}/units/{u}/batches/{b}/tickets/{f}")
def _save_ticket(req, q, body, p, u, b, f):
    return fx.save_ticket(p, u, b, f, body.get("raw", ""))


@route("POST", "/api/projects/{p}/units/{u}/batches/{b}/run")
def _run(req, q, body, p, u, b):
    return jobs.start_run(p, u, b, body.get("builder") or None, body.get("auth") or None,
                          _small(body), body.get("build_anyway") is True).view()


@route("POST", "/api/projects/{p}/runs/{r}/set-aside")
def _set_aside(req, q, body, p, r):
    return fx.set_aside(p, r, body.get("on") is not False)


@route("POST", "/api/projects/{p}/units/{u}/batches/{b}/resume")
def _resume(req, q, body, p, u, b):
    return jobs.start_resume(p, u, b, body["run_id"], body.get("approve") or [], body.get("builder") or None,
                             body.get("auth") or None, _small(body)).view()


def _small(body: dict) -> str | None:
    """The run's choice for the smallest tickets: none, XS or XS,S (anything else: the config's setting)."""
    value = str(body.get("small_tickets") or "").strip()
    return value if value in ("none", "XS", "XS,S") else None


@route("GET", "/api/projects/{p}/reports/{f}")
def _report(req, q, body, p, f):
    return fx.report_file(p, f)


@route("POST", "/api/projects/{p}/reports")
def _make_report(req, q, body, p):
    return jobs.start_report(p, str(body.get("run_id", "")), bool(body.get("claude", True))).view()


@route("POST", "/api/projects/{p}/demo-check")
def _demo_check(req, q, body, p):
    return jobs.start_demo_check(p, str(body.get("run_id", ""))).view()


@route("POST", "/api/projects/{p}/setup")
def _setup(req, q, body, p):
    return jobs.start_setup(p).view()


@route("POST", "/api/projects/{p}/merge")
def _merge(req, q, body, p):
    return jobs.start_merge(p, body.get("branch", "")).view()


@route("GET", "/api/projects/{p}/workspace")
def _workspace(req, q, body, p):
    return fx.workspace_info(p)


@route("GET", "/api/projects/{p}/workspace/list")
def _workspace_list(req, q, body, p):
    return fx.workspace_list(p, q.get("path", ""))


@route("GET", "/api/projects/{p}/workspace/file")
def _workspace_file(req, q, body, p):
    return fx.workspace_file(p, q.get("path", ""))


@route("GET", "/api/projects/{p}/file")
def _project_file(req, q, body, p):
    return fx.project_file(p, q.get("path", ""))


@route("POST", "/api/projects/{p}/draft-batch")
def _draft_batch(req, q, body, p):
    return drafts.start_batch_draft(p, body.get("description", ""), body.get("project")).view()


@route("GET", "/api/tidy")
def _tidy_plan(req, q, body):
    return tidying.plan()


@route("POST", "/api/tidy")
def _tidy(req, q, body):
    ids = [str(i) for i in body.get("ids") or []]
    if not ids:
        raise fx.BadRequest("Nothing was ticked, so nothing was moved.")
    return jobs.start_callable(
        "tidy", "Tidy up", None, lambda job: tidying.run(ids, job), {"ids": ids}, expect="a few seconds",
        expect_max=60, then="When it finishes, this page lists what went to the Trash.").view()


@route("GET", "/api/jobs")
def _jobs(req, q, body):
    return jobs.recent()


@route("GET", "/api/jobs/{j}")
def _job(req, q, body, j):
    return jobs.get(j).view(int(q.get("since", 0) or 0))


@route("GET", "/api/drafts")
def _drafts(req, q, body):
    return drafts.list_drafts()


@route("POST", "/api/drafts")
def _new_draft(req, q, body):
    return drafts.start_project_draft(body.get("name", "").strip(), body.get("description", ""),
                                      [str(m) for m in body.get("modules") or []],
                                      body.get("demo_ready", True) is not False).view()


@route("POST", "/api/projects/{p}/demo-ready")
def _demo_ready(req, q, body, p):
    return fx.set_demo_ready(p, bool(body.get("on")))


@route("GET", "/api/drafts/{d}")
def _draft(req, q, body, d):
    return drafts.draft_detail(d)


@route("PUT", "/api/drafts/{d}/file")
def _draft_file(req, q, body, d):
    return drafts.save_draft_file(d, body.get("path", ""), body.get("raw", ""))


@route("POST", "/api/drafts/{d}/revise")
def _revise(req, q, body, d):
    return drafts.start_revision(d, body.get("feedback", "")).view()


@route("POST", "/api/drafts/{d}/fix")
def _fix_draft(req, q, body, d):
    return drafts.start_fix(d).view()


@route("POST", "/api/drafts/{d}/save")
def _save_draft(req, q, body, d):
    return drafts.save_draft(d)


@route("DELETE", "/api/drafts/{d}")
def _discard(req, q, body, d):
    return drafts.discard_draft(d)


@route("GET", "/api/projects/{p}/previews")
def _project_previews(req, q, body, p):
    return previews.project_view(p)


@route("POST", "/api/projects/{p}/previews")
def _start_preview(req, q, body, p):
    return previews.start(p, str(body.get("unit", "")), str(body.get("source", ""))).view()


@route("GET", "/api/projects/{p}/demo")
def _demo_info(req, q, body, p):
    return demo.info(p, q.get("unit") or None)


@route("POST", "/api/projects/{p}/demo")
def _demo_start(req, q, body, p):
    return demo.start(p, str(body.get("unit") or "") or None).view()


@route("POST", "/api/projects/{p}/demo/open")
def _demo_open(req, q, body, p):
    return demo.open_again(p)


@route("GET", "/api/previews")
def _previews(req, q, body):
    return [x.view(0) for x in previews.all_previews()]


@route("GET", "/api/previews/{i}")
def _preview(req, q, body, i):
    return previews.get(i).view(200)


@route("POST", "/api/previews/{i}/stop")
def _stop_preview(req, q, body, i):
    return previews.stop(previews.get(i)).view()


@route("POST", "/api/previews/{i}/restart")
def _restart_preview(req, q, body, i):
    return previews.restart(i).view()


@route("POST", "/api/open")
def _open(req, q, body):
    return jobs.open_path(body.get("path", ""))


def register_module_routes() -> None:
    """Routes that installed modules add, under /api/modules/<name>/."""
    fx.config()
    for name in modules.installed():
        try:
            extra = modules.load(name).console_routes() or []
        except Exception as exc:  # noqa: BLE001 - the console still starts without the module
            print(f"module {name}: not loaded: {exc}")
            continue
        for method, pattern, fn in extra:
            if not pattern.startswith(f"/api/modules/{name}/"):
                print(f"module {name}: route {pattern} ignored (module routes start with /api/modules/{name}/)")
                continue
            route(method, pattern)(fn)


register_module_routes()


# ---------------------------------------------------------------- handler

class Handler(BaseHTTPRequestHandler):
    server_version = "FactoryConsole/1.0"

    def log_message(self, fmt, *args):  # quieter console
        line = str(args[0])
        if not line.startswith(("GET /api/jobs/", "GET /assets/")) and not (line.startswith("GET ") and "/previews" in line):
            super().log_message(fmt, *args)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        url = urlparse(self.path)
        path = unquote(url.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if not path.startswith("/api/"):
            if method == "GET":
                return self._static(path)
            return self._json({"error": "not found"}, 404)
        body = {}
        if method in ("POST", "PUT"):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._json({"error": "the request body is not valid JSON"}, 400)
        for m, regex, fn in ROUTES:
            match = regex.match(path)
            if m == method and match:
                try:
                    result = fn(self, query, body, **{k: unquote(v) for k, v in match.groupdict().items()})
                except NotFound as exc:
                    return self._json({"error": str(exc)}, 404)
                except (BadRequest, KeyError) as exc:
                    return self._json({"error": str(exc).strip("'\"")}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
                if isinstance(result, Path):
                    return self._file(result)
                return self._json(result)
        return self._json({"error": "not found"}, 404)

    def _json(self, data, status=200):
        payload = json.dumps(data, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _file(self, path: Path, static: bool = False):
        suffix = path.suffix.lower()
        if static:
            ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8",
                     ".svg": "image/svg+xml"}.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        elif suffix in TEXT_TYPES or path.name in (".gitignore",):
            ctype = "text/plain; charset=utf-8"
        else:
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'inline; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def _static(self, path):
        if not WEB_DIST.is_dir():
            msg = b"The web app is not built. Run: cd console/web && npm install && npm run build"
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(msg)
            return
        target = (WEB_DIST / path.lstrip("/")).resolve()
        if WEB_DIST.resolve() not in target.parents or not target.is_file():
            target = WEB_DIST / "index.html"
        self._file(target, static=True)
