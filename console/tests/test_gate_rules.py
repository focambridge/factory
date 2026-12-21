"""The gate keeps tickets small, single-purpose and in a straight order (core/ticket_check/dor_check.py)."""
import copy
import sys
from pathlib import Path

import yaml

FACTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FACTORY))

from core.ticket_check import dor_check as d  # noqa: E402

d.apply_config(d.load_config(d.DEFAULT_CONFIG), d.FACTORY_ROOT)
BATCH = Path(__file__).with_name("fixture_project") / "demo" / "services" / "calc" / "tickets" / "batch-1"
BASE = yaml.safe_load((BATCH / "002-mean.yaml").read_text())


def verdict(change) -> d.Report:
    t = copy.deepcopy(BASE)
    change(t)
    return d.check_ticket(t, None)


def test_a_title_that_joins_two_things_is_refused():
    for title in ["Add the mean and the median", "Add the mean & the median", "Add the mean as well as the median",
                  "Add the mean plus the median"]:
        r = verdict(lambda t: t.update(title=title))
        assert r.verdict == "DECOMPOSE" and any("a ticket does one thing" in x for x in r.decompose), title
    for title in ["Add drag and drop to the deck", "Add a mean function in a new calc.stats module",
                  "Show the terms and conditions page"]:
        assert not any("joins two things" in x for x in verdict(lambda t: t.update(title=title)).decompose), title


def test_tickets_stay_small():
    assert d.MAX_SIZE == "S"
    r = verdict(lambda t: t["size"].update(estimate="M"))
    assert any("size M exceeds the maximum of S" in x for x in r.decompose)
    many = [{**BASE["acceptance_criteria"][0], "id": f"AC-{i}"} for i in range(1, 6)]
    r = verdict(lambda t: t.update(acceptance_criteria=many))
    assert any("5 acceptance criteria exceeds 4" in x for x in r.decompose)


def _batch(tmp_path, edit):
    """A copy of the demo batch, outside any project, with one ticket changed."""
    out = tmp_path / "batch-1"
    out.mkdir()
    for f in BATCH.glob("*.yaml"):
        t = yaml.safe_load(f.read_text())
        edit(t)
        (out / f.name).write_text(yaml.safe_dump(t, sort_keys=False))
    return d.check_directory(out)


def _findings(result, tid):
    t = next(x for x in result["tickets"] if x["ticket"] == tid)
    return t.get("needs_info") or []


def test_a_ticket_may_mention_an_earlier_ticket_it_depends_on(tmp_path):
    result = _batch(tmp_path, lambda t: None)   # DEMO-3 mentions DEMO-1 and DEMO-2 and lists both
    assert not any("mentions" in x for x in _findings(result, "DEMO-3"))


def test_mentioning_a_ticket_without_depending_on_it_is_refused(tmp_path):
    def edit(t):
        if t["id"] == "DEMO-3":
            t["dependencies"]["blocked_by"] = ["DEMO-1"]
    found = _findings(_batch(tmp_path, edit), "DEMO-3")
    assert any("mentions DEMO-2 but dependencies.blocked_by does not list it" in x for x in found), found


def test_mentioning_a_later_ticket_is_refused(tmp_path):
    def edit(t):
        if t["id"] == "DEMO-1":
            t["description"] = "Add subtract, which DEMO-3 uses later."
    found = _findings(_batch(tmp_path, edit), "DEMO-1")
    assert any("mentions DEMO-3, which comes later in the batch" in x for x in found), found


def test_scope_out_may_name_a_later_ticket(tmp_path):
    def edit(t):
        if t["id"] == "DEMO-1":
            t["scope"]["out"] = ["The range function (DEMO-3 does it)"]
    assert not any("mentions" in x for x in _findings(_batch(tmp_path, edit), "DEMO-1"))
