"""PDF report cards: the diagram layout, the narrative, the PDF, and report cards made by runs.

Run from the factory folder:  .venv/bin/python -m pytest -q console/tests
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

FACTORY = Path(__file__).resolve().parents[2]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

from console.testing import call, copy_factory, start_console, wait  # noqa: E402
from core.report import content, diagram, narrative  # noqa: E402

FAKE = Path(__file__).with_name("fake_claude.py")
FAKE_REPORT = Path(__file__).with_name("fake_report_claude.py")
DEMO = Path(__file__).with_name("fixture_project") / "demo"


# ------------------------------------------------------------------ pieces

def overlaps(a, b) -> bool:
    return not (a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)


def test_diagram_layout_has_no_overlaps_and_handles_cycles():
    d = {"nodes": [{"id": i, "label": f"Box {i} with a longer label to wrap", "kind": k} for i, k in
                   [("a", "actor"), ("b", "ui"), ("c", "component"), ("d", "data"), ("e", "service"),
                    ("f", "external"), ("g", "output")]],
         "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "d", "to": "c"},
                   {"from": "c", "to": "e"}, {"from": "e", "to": "c", "label": "back"}, {"from": "a", "to": "g"},
                   {"from": "e", "to": "f"}, {"from": "b", "to": "g"}]}
    boxes, chains, back, height = diagram.layout(d, 480)
    real = [b for b in boxes.values() if b.kind != "dummy"]
    assert len(real) == 7 and height > 0
    for i, a in enumerate(real):
        assert 0 <= a.x and a.x + a.w <= 480
        for b in real[i + 1:]:
            assert not overlaps(a, b), (a.id, b.id)
    assert [e["label"] for e in back] == ["back"]
    # a -> g skips rows: it gets a waypoint in each row it crosses, never over a box
    long = next(path for e, path in chains if e["from"] == "a" and e["to"] == "g")
    assert len(long) > 2 and all(boxes[w].kind == "dummy" for w in long[1:-1])
    assert diagram.drawing(d, 480).height > height       # draws, with a legend


def test_narrative_is_normalised():
    raw = {"what_is_built": "  An app.  ", "how_to_use": {"steps": ["Open it", {"text": "Run", "command": "go"}]},
           "how_it_works": [{"heading": "Part", "text": "One.\n\nTwo."}, "junk"],
           "diagram": {"nodes": [{"id": "A b", "label": "A", "kind": "weird"}, {"id": "a-b"}, {"label": "C"}],
                       "edges": [{"from": "A b", "to": "c"}, {"from": "a-b", "to": "a-b"}, {"from": "x", "to": "c"}]}}
    n = narrative.normalise(raw)
    assert n["what_is_built"] == "An app."
    assert n["how_to_use"]["steps"] == [{"text": "Open it", "command": ""}, {"text": "Run", "command": "go"}]
    assert n["how_it_works"] == [{"heading": "Part", "text": "One.\n\nTwo."}]
    assert [x["id"] for x in n["diagram"]["nodes"]] == ["a-b", "c"]
    assert n["diagram"]["nodes"][0]["kind"] == "component"
    assert n["diagram"]["edges"] == [{"from": "a-b", "to": "c", "label": ""}]
    assert narrative.normalise("not even a dict")["how_to_use"]["steps"] == []


def test_readme_helpers():
    readme = "# Title\n\nThe intro paragraph\nover two lines.\n\n## Run it\n\n```\nmake run\n```\n\n## Other\n\nx\n"
    assert content.readme_intro(readme) == "The intro paragraph over two lines."
    assert content.readme_section(readme, "run it") == "```\nmake run\n```"
    assert content.readme_section(readme, "nothing") == ""


# ------------------------------------------------------------- end to end

@pytest.fixture(scope="module")
def console(tmp_path_factory):
    root = copy_factory(tmp_path_factory.mktemp("factory"))
    shutil.copytree(DEMO, root / "projects" / "demo", ignore=shutil.ignore_patterns(".DS_Store"))
    base, proc = start_console(root, FAKE, env={"FACTORY_REPORT_FAKE_CLAUDE": str(FAKE_REPORT),
                                                "FACTORY_REPORT_UNCOMPRESSED": "1"})
    yield base, root
    proc.terminate()


def pdf_text(path: Path) -> bytes:
    data = path.read_bytes()
    assert data.startswith(b"%PDF")
    return data


def test_runs_make_report_cards(console):
    base, root = console
    assert wait(base, call(base, "POST", "/api/projects/demo/setup")[1]["id"])["status"] == "succeeded"
    job = wait(base, call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/run",
                          {"builder": "fixture"})[1]["id"])
    assert job["status"] == "paused" and any("Report card:" in line for line in job["lines"]), job["lines"]
    _, batch = call(base, "GET", "/api/projects/demo/units/calc/batches/batch-1")
    run = batch["latest_run"]
    report = run["report"]
    assert report["pdf"] == f"reports/{run['run_id']}.pdf"
    assert report["narrative"].startswith("Written by Claude") and report["cost_usd"] == 0.31
    pdf = pdf_text(root / "projects" / "demo" / report["pdf"])
    for words in (b"REPORT CARD", b"How to use it", b"What is being built", b"The tickets in this run",
                  b"How it works", b"Tickets in detail", b"Run details", b"DEMO-1", b"Python program",
                  b"python -m pytest -q", b"Two modules", b"Paused for approval"):
        assert words in pdf, words
    # The PDF is served by the console.
    import urllib.request
    with urllib.request.urlopen(f"{base}/api/projects/demo/reports/{run['run_id']}.pdf") as r:
        assert r.headers["Content-Type"] == "application/pdf" and r.read(4) == b"%PDF"
    assert call(base, "GET", "/api/projects/demo/reports/..%2Fproject.yaml")[0] == 404
    # Resuming makes the report again, for the completed run.
    job = wait(base, call(base, "POST", "/api/projects/demo/units/calc/batches/batch-1/resume",
                          {"run_id": run["run_id"], "approve": ["DEMO-2"], "builder": "fixture"})[1]["id"])
    assert job["status"] == "succeeded"
    assert b"Completed" in pdf_text(root / "projects" / "demo" / report["pdf"])


def test_make_a_report_again_without_claude(console):
    base, root = console
    _, project = call(base, "GET", "/api/projects/demo")
    run_id = project["runs"][0]["run_id"]
    # Claude's narrative for the same commit is kept and reused, at no cost.
    job = wait(base, call(base, "POST", "/api/projects/demo/reports", {"run_id": run_id, "claude": False})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    _, project = call(base, "GET", "/api/projects/demo")
    assert project["runs"][0]["report"]["narrative"].startswith("Written by Claude")
    # Without it, the report is still made, from the README and the project's settings.
    (root / "projects" / "demo" / "reports" / f"{run_id}.narrative.json").unlink()
    job = wait(base, call(base, "POST", "/api/projects/demo/reports", {"run_id": run_id, "claude": False})[1]["id"])
    assert job["status"] == "succeeded", job["lines"]
    _, project = call(base, "GET", "/api/projects/demo")
    assert project["runs"][0]["report"]["narrative"].startswith("Made without Claude")
    pdf = pdf_text(root / "projects" / "demo" / "reports" / f"{run_id}.pdf")
    assert b"taken from the README" in pdf
    assert call(base, "POST", "/api/projects/demo/reports", {"run_id": "nonesuch"})[0] == 404
