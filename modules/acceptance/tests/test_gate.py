"""The acceptance layer in the Definition-of-Ready gate."""
from __future__ import annotations

import shutil

import yaml

from acceptance_helpers import FACTORY, write


def edit(path, fn):
    data = yaml.safe_load(path.read_text())
    fn(data)
    write(path, data)


def findings(gate: dict, tid: str) -> dict:
    return next(t for t in gate["tickets"] if t["ticket"] == tid)


def test_project_without_the_module_is_unchanged(env):
    """Drop modules: [acceptance]: the spec is ignored, and an acceptance field becomes an error with a hint."""
    edit(env.project / "project.yaml", lambda d: d.pop("modules"))
    gate = env.gate()
    t = findings(gate, "ST-2")
    assert t["verdict"] == "NEEDS_INFO"
    assert any("belongs to the acceptance module" in x for x in t["needs_info"])
    for f in ("002-mean.yaml", "003-spread.yaml", "001-import-check.yaml"):
        edit(env.batch / f, lambda d: d.pop("acceptance"))
    gate = env.gate()
    assert gate["verdict"] == "READY", gate
    assert not any("acceptance" in w for w in gate["warnings"])


def test_module_not_installed(env):
    edit(env.project / "project.yaml", lambda d: d.update(modules=["acceptance", "nonesuch"]))
    gate = env.gate()
    assert gate["verdict"] == "NOT_READY"
    assert any("module 'nonesuch' is not installed" in e for e in gate["errors"])


def test_draft_spec_blocks_building(env):
    edit(env.project / "acceptance" / "acceptance.yaml", lambda d: d.update(status="draft"))
    gate = env.gate()
    assert gate["verdict"] == "NOT_READY"
    assert any("spec is a draft" in e for e in gate["errors"])


def test_spec_errors(env):
    def broken(d):
        d["scenarios"][1]["id"] = "F2-S1"          # wrong feature prefix
        d["scenarios"].append(dict(d["scenarios"][0]))  # duplicate id
        d["unit"] = "calc"
    edit(env.project / "acceptance" / "features" / "F1-summarise.yaml", broken)
    edit(env.project / "acceptance" / "domain.yaml", lambda d: d["rules"][0].update(context="nowhere"))
    joined = "\n".join(env.gate()["errors"])
    assert "must start with F1-" in joined
    assert "id F1-S1 is used 2 times" in joined
    assert "rule R1: there is no context nowhere" in joined
    # An unreadable file is reported on its own: cross-checks wait until every file can be read.
    write(env.project / "acceptance" / "features" / "F2-bad.yaml", "id: F2\ntitle: [unclosed\n")
    errors = env.gate()["errors"]
    assert len(errors) == 1 and "F2-bad.yaml: YAML syntax error at line 3" in errors[0]


def test_schema_errors_and_placeholders(env):
    edit(env.project / "acceptance" / "acceptance.yaml", lambda d: d["units"]["calc"].update(test_command="pytest"))
    edit(env.project / "acceptance" / "domain.yaml", lambda d: d["glossary"][0].update(meaning="TODO define it"))
    errors = "\n".join(env.gate()["errors"])
    assert "test_command" in errors and "does not match" in errors
    # Placeholders are reported once the files are schema-valid.
    edit(env.project / "acceptance" / "acceptance.yaml",
         lambda d: d["units"]["calc"].update(test_command="pytest --junitxml={report}"))
    errors = "\n".join(env.gate()["errors"])
    assert "placeholder text in the spec" in errors


def test_ticket_link_errors(env):
    edit(env.batch / "003-spread.yaml", lambda d: d.update(acceptance={"implements": ["F1-S9", "R1"],
                                                                         "verifies": ["R1"],
                                                                         "constraints": ["C1"]}))
    t = findings(env.gate(), "ST-3")
    joined = "\n".join(t["needs_info"] + t["warnings"])
    assert t["verdict"] == "NEEDS_INFO"
    assert "F1-S9 is not in the acceptance spec" in joined
    assert "R1 is both implemented and verified" in joined
    assert "C1 is a build budget" in joined


def test_strict_needs_test_paths_in_scope(env):
    edit(env.batch / "003-spread.yaml", lambda d: d["scope"].update(affected_paths=["calc/"]))
    t = findings(env.gate(), "ST-3")
    assert any("no affected_paths entry covers the unit's test_paths" in x for x in t["needs_info"])


def test_feature_files_are_off_limits(env):
    edit(env.batch / "003-spread.yaml", lambda d: d["scope"].update(affected_paths=["calc/", "tests/", "features/"]))
    t = findings(env.gate(), "ST-3")
    assert any("holds the feature files" in x for x in t["needs_info"])


def test_coverage_warnings(env):
    edit(env.batch / "003-spread.yaml", lambda d: d.pop("acceptance"))
    edit(env.batch / "001-import-check.yaml", lambda d: d.pop("acceptance"))
    warnings = "\n".join(env.gate()["warnings"])
    assert "not covered by any ticket yet: F1-S2" in warnings
    assert "constraint A1 is checked by a command, but no ticket establishes it" in warnings


def test_template_spec_is_valid_but_not_ready(tmp_path, env):
    """The shipped template passes the schemas; its TODOs and draft status stop it being built."""
    shutil.rmtree(env.project / "acceptance")
    shutil.copytree(FACTORY / "modules" / "acceptance" / "templates" / "acceptance", env.project / "acceptance")
    errors = env.gate()["errors"]
    assert not any(": $" in e for e in errors), errors          # no schema errors
    assert any("placeholder text" in e for e in errors)
    assert any("spec is a draft" in e for e in errors)


def test_gherkin(env):
    import sys
    sys.path.insert(0, str(FACTORY))
    from core import modules
    modules.configure(FACTORY / "modules")
    m = modules.load("acceptance")
    from acceptance_helpers import FEATURE
    sp = sys.modules[f"{modules.PACKAGE}.acceptance.spec"]
    feature = dict(FEATURE)
    feature["scenarios"] = FEATURE["scenarios"] + [{
        "id": "F1-S3", "title": "Means of different lists", "given": "the marks <marks>",
        "when": "I ask for the mean", "then": ["Then the mean is <mean>"],
        "examples": [{"marks": "1, 3", "mean": 2}, {"marks": "10", "mean": 10}]}]
    text = sp.gherkin(feature, "acceptance/features/F1.yaml")
    assert "Feature: F1 Summarise a list of numbers" in text
    assert "  As a teacher" in text
    assert "    Then the mean is 4" in text
    assert "  Scenario Outline: F1-S3 Means of different lists" in text
    assert "    Then the mean is <mean>" in text and "Then Then" not in text
    assert "      | marks | mean |" in text
    assert m.name == "acceptance"
