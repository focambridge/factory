"""Test helpers: a small project that uses the acceptance module, built with the fixture builder.

Each test gets its own copy in a temporary folder, with its own git repository
and a config whose paths point there, so the real factory is never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import yaml

FACTORY = Path(__file__).resolve().parents[3]
if str(FACTORY) not in sys.path:
    sys.path.insert(0, str(FACTORY))

SETTINGS = {
    "schema_version": "1.0",
    "status": "approved",
    "summary": "A small statistics library that summarises lists of numbers for teachers.",
    "tdd": "strict",
    "units": {"calc": {"test_command": "python -m pytest -q -p no:cacheprovider --junitxml={report}",
                       "test_paths": ["tests/"]}},
}
DOMAIN = {
    "glossary": [
        {"term": "mean", "meaning": "The sum of the numbers divided by how many there are.",
         "not": "The median, which is the middle value."},
        {"term": "spread", "meaning": "The largest number minus the smallest number."},
    ],
    "contexts": [{"name": "stats", "unit": "calc", "responsibility": "Summary statistics of lists of numbers.",
                  "model": [{"name": "Summary", "kind": "value_object",
                             "description": "The mean and spread of one list."}]}],
    "rules": [{"id": "R1", "context": "stats", "statement": "The mean of an empty list is 0.",
               "examples": [{"given": "the list []", "then": "mean is 0"}]}],
}
CONSTRAINTS = {
    "architecture": [{"id": "A1", "statement": "The calc package imports only the standard library.",
                      "verification": {"method": "command", "command": "python tools/check_imports.py"}}],
    "financial": [
        {"id": "C1", "kind": "build_budget", "statement": "Building the project costs at most 5 USD of Claude.",
         "limit": {"amount": 5, "currency": "USD", "period": "project"}},
        {"id": "C2", "kind": "running_cost", "statement": "A summary costs nothing to run: no paid services.",
         "limit": {"amount": 0.01, "currency": "USD", "period": "request"},
         "verification": {"method": "review"}},
    ],
}
FEATURE = {
    "id": "F1", "title": "Summarise a list of numbers", "unit": "calc", "context": "stats",
    "story": {"as_a": "teacher", "i_want": "the mean and spread of my marks", "so_that": "I can compare classes"},
    "scenarios": [
        {"id": "F1-S1", "title": "The mean of three marks", "given": ["the marks 2, 4 and 6"],
         "when": ["I ask for the mean"], "then": ["the mean is 4"]},
        {"id": "F1-S2", "title": "The spread of three marks", "given": ["the marks 2, 4 and 9"],
         "when": ["I ask for the spread"], "then": ["the spread is 7"]},
    ],
}

UNIT = {
    "kind": "service", "description": "A small statistics library.",
    "defaults": {"stack": [{"kind": "language", "name": "python", "version": ">=3.10"},
                           {"kind": "tool", "name": "pytest"}],
                 "target": {"environment": "local"},
                 "commands": {"test": "python -m pytest -q -p no:cacheprovider"}},
}


def ticket(tid: str, seq: int, title: str, affected: list, acceptance: dict | None = None,
           criteria_ref: str = "python -m pytest -q -p no:cacheprovider", blocked_by=None) -> dict:
    t = {
        "schema_version": "1.2", "id": tid, "sequence": seq, "title": title,
        "description": f"{title}, proven by its tests.", "type": "feature",
        "goal": {"problem": "Teachers cannot summarise their marks with the library yet.",
                 "outcome": f"{title} works and its tests pass."},
        "scope": {"in": [title], "out": ["A command-line tool"], "affected_paths": affected},
        "acceptance_criteria": [{"id": "AC-1", "given": "the library", "when": "the tests run",
                                 "then": "every test passes", "verification": {
                                     "method": "static_check", "reference": criteria_ref}}],
        "size": {"estimate": "XS", "rationale": "One function and its tests.", "files_estimate": 2},
        "risk": {"level": "low"},
        "dependencies": {"blocked_by": blocked_by or []},
        "open_questions": [],
    }
    if acceptance:
        t["acceptance"] = acceptance
    return t


CHECK_IMPORTS = textwrap.dedent('''\
    import ast, pathlib, sys
    allowed = set(sys.stdlib_module_names) | {"calc"}
    bad = []
    for f in pathlib.Path("calc").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
            bad += [f"{f}: {n}" for n in names if n.split(".")[0] not in allowed]
    print("\\n".join(bad) or "ok")
    sys.exit(1 if bad else 0)
    ''')
TEST_MEAN = textwrap.dedent('''\
    from calc.stats import mean

    def test_F1_S1_mean_of_three_marks():
        assert mean([2, 4, 6]) == 4

    def test_R1_mean_of_empty_list_is_zero():
        assert mean([]) == 0
    ''')
STATS_MEAN = textwrap.dedent('''\
    def mean(values):
        values = list(values)
        return sum(values) / len(values) if values else 0
    ''')
TEST_SPREAD_VACUOUS = textwrap.dedent('''\
    def test_F1_S2_spread_of_three_marks():
        assert True
    ''')
TEST_SPREAD = textwrap.dedent('''\
    from calc.stats import spread

    def test_F1_S2_spread_of_three_marks():
        assert spread([2, 4, 9]) == 7
    ''')
STATS_SPREAD = STATS_MEAN + textwrap.dedent('''\

    def spread(values):
        values = list(values)
        return max(values) - min(values) if values else 0
    ''')


def write(path: Path, content) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, (dict, list)):
        content = yaml.safe_dump(content, sort_keys=False)
    path.write_text(content)


def git(repo: Path, *args) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


class Env:
    def __init__(self, root: Path):
        self.root = root
        self.project = root / "projects" / "stats"
        self.repo = root / "repo"
        self.config = root / "config" / "factory.yaml"
        self.batch = self.project / "services" / "calc" / "tickets" / "batch-1"

    def fixture(self, rel: str, content: str) -> None:
        write(self.project / "fixtures" / rel, content)

    def spec(self, name: str, data) -> None:
        write(self.project / "acceptance" / name, data)

    def run(self, *extra) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(FACTORY / "core" / "runner" / "run_batch.py"), str(self.batch),
                               "--builder", "fixture", "--config", str(self.config), *extra],
                              capture_output=True, text=True, cwd=self.root,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "FACTORY_REPORT_UNCOMPRESSED": "1"})

    def gate(self) -> dict:
        proc = subprocess.run([sys.executable, str(FACTORY / "core" / "ticket_check" / "dor_check.py"),
                               str(self.batch), "--json", "--config", str(self.config)],
                              capture_output=True, text=True, cwd=self.root)
        return json.loads(proc.stdout)

    def report(self, tid: str) -> dict:
        return json.loads((self.project / "artifacts" / tid / "report.json").read_text())

    def latest_run(self) -> dict:
        runs = sorted((self.project / "runs").glob("*.json"), key=lambda p: p.stat().st_mtime)
        return json.loads(runs[-1].read_text())


def make_env(tmp_path: Path) -> Env:
    e = Env(tmp_path)
    config = yaml.safe_load((FACTORY / "config" / "factory.yaml").read_text())
    for key in ("schema", "project_schema", "unit_schema", "ticket_template"):
        config["paths"][key] = str(FACTORY / config["paths"][key])
    config["paths"]["projects"] = str(tmp_path / "projects")
    config["paths"]["worktrees"] = str(tmp_path / "worktrees")
    config["paths"]["modules"] = str(FACTORY / "modules")
    write(e.config, config)

    write(e.project / "project.yaml", {"name": "stats", "workspace": str(e.repo), "base_branch": "main",
                                       "fixtures": "fixtures", "modules": ["acceptance"]})
    write(e.project / "services" / "calc" / "unit.yaml", UNIT)
    e.spec("acceptance.yaml", SETTINGS)
    e.spec("domain.yaml", DOMAIN)
    e.spec("constraints.yaml", CONSTRAINTS)
    e.spec("features/F1-summarise.yaml", FEATURE)

    write(e.batch / "001-import-check.yaml",
          ticket("ST-1", 1, "Add the standard-library import check", ["tools/"], {"constraints": ["A1"]},
                 criteria_ref="python tools/check_imports.py"))
    write(e.batch / "002-mean.yaml",
          ticket("ST-2", 2, "Compute the mean of a list of marks", ["calc/", "tests/"],
                 {"implements": ["F1-S1", "R1"], "constraints": ["C2"]}))
    write(e.batch / "003-spread.yaml",
          ticket("ST-3", 3, "Compute the spread of a list of marks", ["calc/", "tests/"],
                 {"implements": ["F1-S2"]}))

    e.fixture("ST-1/tools/check_imports.py", CHECK_IMPORTS)
    e.fixture("ST-2/phase-tests/tests/test_mean.py", TEST_MEAN)
    e.fixture("ST-2/phase-code/calc/stats.py", STATS_MEAN)
    e.fixture("ST-3/attempt-1/phase-tests/tests/test_spread.py", TEST_SPREAD_VACUOUS)
    e.fixture("ST-3/attempt-2/phase-tests/tests/test_spread.py", TEST_SPREAD)
    e.fixture("ST-3/attempt-2/phase-code/calc/stats.py", STATS_SPREAD)

    e.repo.mkdir()
    write(e.repo / ".gitignore", "__pycache__/\n.pytest_cache/\n")
    write(e.repo / "services" / "calc" / "calc" / "__init__.py", "")
    write(e.repo / "services" / "calc" / "tests" / "test_smoke.py",
          "import calc\n\n\ndef test_imports():\n    assert calc is not None\n")
    git(e.repo, "init", "-q", "-b", "main")
    git(e.repo, "add", "-A")
    git(e.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start")
    return e
