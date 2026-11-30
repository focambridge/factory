"""The acceptance layer in real batch runs, with the fixture builder (no Claude)."""
from __future__ import annotations

import json

import yaml

from acceptance_helpers import STATS_MEAN, STATS_SPREAD, TEST_MEAN, TEST_SPREAD, git, write


def checks_of(attempt: dict) -> dict:
    return {(c["kind"], c["id"]): c for c in attempt.get("checks", [])}


def test_gate_is_ready(env):
    gate = env.gate()
    assert gate["verdict"] == "READY", json.dumps(gate, indent=1)
    assert gate["warnings"] == []


def test_strict_tdd_builds_tests_first(env):
    proc = env.run()
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # The features were committed first, by the factory, as Gherkin.
    run = env.latest_run()
    info = run["modules"]["acceptance"]
    assert info["features"] == 1 and info["commit"] and info["tdd"] == "strict"
    feature = (env.root / "worktrees" / "stats" / run["run_id"] / "services" / "calc" / "features" /
               "F1-summarise-a-list-of-numbers.feature").read_text()
    assert "Scenario: F1-S1 The mean of three marks" in feature and "@F1-S2" in feature

    # ST-2: two phases; the tests were red after phase 1 and green at the end.
    r2 = env.report("ST-2")
    assert [p["name"] for p in r2["phases"]] == ["tests", "code"]
    attempt = r2["attempts"][0]
    assert attempt["result"] == "pass"
    tests_phase = attempt["phases"][0]
    assert tests_phase["changed"] == ["services/calc/tests/test_mean.py"]
    assert {c["id"]: c["status"] for c in tests_phase["checks"]} == {"F1-S1": "pass", "R1": "pass"}
    checks = checks_of(attempt)
    assert checks[("test", "F1-S1")]["status"] == "pass"
    assert checks[("test", "R1")]["status"] == "pass"
    # A1 was established by ST-1, so it is checked on ST-2; C2 is reviewed by a person.
    assert checks[("constraint", "A1")]["status"] == "pass"
    assert checks[("constraint", "C2")]["status"] == "manual"

    # ST-3: attempt 1 wrote a test that passes before the code exists: rejected in phase 1.
    r3 = env.report("ST-3")
    first, second = r3["attempts"]
    assert first["result"] == "fail"
    red = first["phases"][0]["checks"][0]
    assert red["id"] == "F1-S2" and red["status"] == "fail" and "passes before the code" in red["detail"]
    assert len(first["phases"]) == 1  # the code phase never ran
    assert second["result"] == "pass"

    # The run's report card has the acceptance section, with each scenario proven red first.
    pdf = (env.project / run["report"]["pdf"]).read_bytes()
    for words in (b"Acceptance criteria and tests", b"Scenarios and rules", b"Proven, red first",
                  b"Test fails first", b"F1-S2"):
        assert words in pdf, words

    # The feature files are protected: they appear in every ticket's effective scope.
    effective = yaml.safe_load((env.project / "artifacts" / "ST-3" / "ticket.effective.yaml").read_text())
    assert "features/" in effective["scope"]["protected_paths"]
    assert any(c["statement"].startswith("[A1]") for c in effective["technical"]["constraints"])


def test_code_phase_cannot_change_frozen_tests(env):
    # Phase 2 rewrites the test file from phase 1 to make it pass trivially.
    env.fixture("ST-2/phase-code/tests/test_mean.py", "def test_F1_S1_x():\n    pass\n\ndef test_R1_x():\n    pass\n")
    proc = env.run("--max-attempts", "1")
    assert proc.returncode == 1
    attempt = env.report("ST-2")["attempts"][0]
    problems = attempt["phases"][1]["problems"]
    assert any("frozen" in p for p in problems), problems


def test_tests_phase_may_only_change_tests(env):
    env.fixture("ST-2/phase-tests/calc/stats.py", STATS_MEAN)
    proc = env.run("--max-attempts", "1")
    assert proc.returncode == 1
    problems = env.report("ST-2")["attempts"][0]["phases"][0]["problems"]
    assert any("not allowed in this phase" in p for p in problems), problems


def test_red_check_mode(env):
    settings = yaml.safe_load((env.project / "acceptance" / "acceptance.yaml").read_text())
    settings["tdd"] = "red_check"
    env.spec("acceptance.yaml", settings)
    # One build per attempt: flat fixtures instead of phases.
    for tid, files in {"ST-2": {"tests/test_mean.py": TEST_MEAN, "calc/stats.py": STATS_MEAN},
                       "ST-3": {"tests/test_spread.py": TEST_SPREAD, "calc/stats.py": STATS_SPREAD}}.items():
        for rel, text in files.items():
            env.fixture(f"red/{tid}/{rel}", text)
    import shutil
    for tid in ("ST-2", "ST-3"):
        shutil.rmtree(env.project / "fixtures" / tid)
        shutil.move(str(env.project / "fixtures" / "red" / tid), str(env.project / "fixtures" / tid))
    proc = env.run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    attempt = env.report("ST-3")["attempts"][0]
    assert "phases" not in attempt
    checks = checks_of(attempt)
    assert checks[("red", "F1-S2")]["status"] == "pass"
    assert checks[("test", "F1-S2")]["status"] == "pass"
    # The commit holds exactly the builder's changes, after the code was swapped out and back.
    commit = env.report("ST-3")["commit"]
    files = git(env.repo, "show", "--name-only", "--format=", commit).split()
    assert sorted(files) == ["services/calc/calc/stats.py", "services/calc/tests/test_spread.py"]
    assert "def spread" in git(env.repo, "show", f"{commit}:services/calc/calc/stats.py")


def test_red_check_rejects_a_test_that_passes_without_the_code(env):
    settings = yaml.safe_load((env.project / "acceptance" / "acceptance.yaml").read_text())
    settings["tdd"] = "red_check"
    env.spec("acceptance.yaml", settings)
    import shutil
    shutil.rmtree(env.project / "fixtures" / "ST-2")
    env.fixture("ST-2/tests/test_mean.py", "def test_F1_S1_x():\n    assert 4 == 4\n\ndef test_R1_x():\n    pass\n")
    env.fixture("ST-2/calc/stats.py", STATS_MEAN)
    proc = env.run("--max-attempts", "1")
    assert proc.returncode == 1
    checks = checks_of(env.report("ST-2")["attempts"][0])
    assert checks[("red", "F1-S1")]["status"] == "fail"
    assert checks[("test", "F1-S1")]["status"] == "pass"


def test_missing_test_for_a_linked_scenario_fails(env):
    settings = yaml.safe_load((env.project / "acceptance" / "acceptance.yaml").read_text())
    settings["tdd"] = "off"
    env.spec("acceptance.yaml", settings)
    import shutil
    shutil.rmtree(env.project / "fixtures" / "ST-2")
    env.fixture("ST-2/tests/test_mean.py", "from calc.stats import mean\n\ndef test_R1_x():\n    assert mean([]) == 0\n")
    env.fixture("ST-2/calc/stats.py", STATS_MEAN)
    proc = env.run("--max-attempts", "1")
    assert proc.returncode == 1
    checks = checks_of(env.report("ST-2")["attempts"][0])
    assert checks[("test", "F1-S1")]["status"] == "fail"
    assert "no test named with F1-S1" in checks[("test", "F1-S1")]["detail"]
    assert checks[("test", "R1")]["status"] == "pass"


def test_build_budget_stops_the_run(env):
    write(env.project / "runs" / "earlier.json", json.dumps({
        "run_id": "earlier", "batch": str(env.batch), "unit": "services/calc",
        "tickets": [{"id": "X-1", "cost_usd": 5.25}]}))
    proc = env.run()
    assert proc.returncode == 1
    report = env.report("ST-1")
    assert report["attempts"] == [] and "C1: build budget per project" in report["stopped"]


def test_resume_refused_after_the_spec_changes(env):
    # ST-2 needs approval, so the run pauses after it.
    path = env.batch / "002-mean.yaml"
    t = yaml.safe_load(path.read_text())
    t["risk"] = {"level": "low", "human_approval_required": True}
    write(path, t)
    proc = env.run()
    assert proc.returncode == 2, proc.stdout + proc.stderr
    run_id = env.latest_run()["run_id"]
    feature = yaml.safe_load((env.project / "acceptance" / "features" / "F1-summarise.yaml").read_text())
    feature["title"] = "Summarise a list of marks"
    env.spec("features/F1-summarise.yaml", feature)
    proc = env.run("--resume", run_id, "--approve", "ST-2")
    assert proc.returncode == 3
    assert "acceptance spec has changed" in proc.stderr
