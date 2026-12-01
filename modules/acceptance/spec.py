"""The acceptance spec of a project: load, validate, look up, render as Gherkin.

    projects/<project>/acceptance/
      acceptance.yaml        settings: status, summary, tdd mode, how each unit runs its tests
      domain.yaml            DDD: glossary, bounded contexts, domain rules (optional)
      constraints.yaml       architectural and financial constraints (optional)
      features/*.yaml        BDD: one feature (use case) per file, with scenarios

Ids: features F1, scenarios F1-S1, rules R1, architecture constraints A1,
financial constraints C1. Tests prove a scenario or rule by carrying its id in
their name (test_F1_S1_..., "F1-S1 ...", R3_...).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from . import plain_errors

SPEC_DIR = "acceptance"
SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
SETTINGS_FILE = "acceptance.yaml"
DOMAIN_FILE = "domain.yaml"
CONSTRAINTS_FILE = "constraints.yaml"
FEATURES_DIR = "features"
DEFAULT_FEATURES_DIR = "features"
STEP_KEYWORDS = re.compile(r"^(given|when|then|and|but)\s+", re.IGNORECASE)


@lru_cache(maxsize=None)
def schema(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text()))


def schema_text(name: str) -> str:
    return (SCHEMA_DIR / f"{name}.schema.json").read_text()


def steps(value) -> list:
    """Given/when/then may be one string or a list; always a list of strings."""
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    return [STEP_KEYWORDS.sub("", " ".join(str(s).split())) for s in items]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:48] or "feature"


def normalise(value):
    """YAML dates become strings, as the schemas expect."""
    import datetime as dt
    if isinstance(value, dict):
        return {k: normalise(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalise(v) for v in value]
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


# ----------------------------------------------------------------------- model

@dataclass
class Spec:
    dir: Path
    settings: dict = field(default_factory=dict)
    domain: dict = field(default_factory=dict)
    constraints: dict = field(default_factory=dict)
    features: list = field(default_factory=list)     # [(relative file, feature dict)]
    errors: list = field(default_factory=list)       # unreadable files and schema errors
    files: list = field(default_factory=list)        # every spec file, relative to dir

    # settings
    @property
    def status(self) -> str:
        return str(self.settings.get("status") or "draft")

    @property
    def tdd(self) -> str:
        return str(self.settings.get("tdd") or "off")

    def unit_settings(self, unit: str) -> dict | None:
        found = (self.settings.get("units") or {}).get(unit)
        return found if isinstance(found, dict) else None

    def features_dir(self, unit: str) -> str:
        s = self.unit_settings(unit) or {}
        return str(s.get("features_dir") or DEFAULT_FEATURES_DIR).strip("/")

    def test_paths(self, unit: str) -> list:
        return [str(p) for p in (self.unit_settings(unit) or {}).get("test_paths") or []]

    # domain
    def glossary(self) -> list:
        return [g for g in self.domain.get("glossary") or [] if isinstance(g, dict)]

    def contexts(self) -> dict:
        return {c["name"]: c for c in self.domain.get("contexts") or [] if isinstance(c, dict) and c.get("name")}

    def rules(self) -> dict:
        return {r["id"]: r for r in self.domain.get("rules") or [] if isinstance(r, dict) and r.get("id")}

    def rule_unit(self, rule: dict) -> str | None:
        ctx = self.contexts().get(rule.get("context"))
        return ctx.get("unit") if ctx else None

    # features
    def feature_list(self) -> list:
        return [f for _, f in self.features]

    def scenarios(self) -> dict:
        """scenario id -> (feature, scenario)."""
        out = {}
        for f in self.feature_list():
            for s in f.get("scenarios") or []:
                if isinstance(s, dict) and s.get("id"):
                    out.setdefault(s["id"], (f, s))
        return out

    # everything a ticket can link
    def item_unit(self, item_id: str) -> str | None:
        if item_id.startswith("R"):
            rule = self.rules().get(item_id)
            return self.rule_unit(rule) if rule else None
        found = self.scenarios().get(item_id)
        return found[0].get("unit") if found else None

    def has_item(self, item_id: str) -> bool:
        return item_id in self.rules() or item_id in self.scenarios()

    def items_for_unit(self, unit: str) -> list:
        ids = [sid for sid, (f, _) in self.scenarios().items() if f.get("unit") == unit]
        ids += [rid for rid, r in self.rules().items() if self.rule_unit(r) == unit]
        return ids

    def all_items(self) -> list:
        return list(self.scenarios()) + list(self.rules())

    # constraints
    def constraint_list(self) -> list:
        """Every constraint, each with 'group': architecture or financial."""
        out = []
        for group in ("architecture", "financial"):
            for c in self.constraints.get(group) or []:
                if isinstance(c, dict):
                    out.append({**c, "group": group})
        return out

    def constraint(self, cid: str) -> dict | None:
        return next((c for c in self.constraint_list() if c.get("id") == cid), None)

    def applies_to(self, constraint: dict, unit: str) -> bool:
        units = constraint.get("units")
        return unit in units if units else unit in (self.settings.get("units") or {})

    def constraints_for(self, unit: str) -> list:
        return [c for c in self.constraint_list() if self.applies_to(c, unit)]

    def build_budgets(self) -> list:
        return [c for c in self.constraint_list() if c.get("kind") == "build_budget"]

    def digest(self) -> str:
        h = hashlib.sha256()
        for rel in sorted(self.files):
            h.update(rel.encode() + b"\0")
            try:
                h.update((self.dir / rel).read_bytes())
            except OSError:
                pass
        return h.hexdigest()


def exists(project_dir: Path) -> bool:
    return (Path(project_dir) / SPEC_DIR / SETTINGS_FILE).is_file()


def load(project_dir: Path) -> Spec | None:
    """The project's spec, or None when it has no acceptance/acceptance.yaml.
    Problems with individual files are collected in spec.errors."""
    d = Path(project_dir) / SPEC_DIR
    if not (d / SETTINGS_FILE).is_file():
        return None
    spec = Spec(dir=d)

    def read(rel: str, schema_name: str, required: bool) -> dict:
        path = d / rel
        if not path.is_file():
            if required:
                spec.errors.append(f"{SPEC_DIR}/{rel} not found")
            return {}
        spec.files.append(rel)
        try:
            data = normalise(yaml.safe_load(path.read_text()))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" at line {mark.line + 1}" if mark is not None else ""
            spec.errors.append(f"{SPEC_DIR}/{rel}: YAML syntax error{where}: {getattr(exc, 'problem', exc)}")
            return {}
        if data is None:
            data = {}
        if not isinstance(data, dict):
            spec.errors.append(f"{SPEC_DIR}/{rel}: must be a YAML mapping")
            return {}
        flow_hint_given = set()
        for err in sorted(schema(schema_name).iter_errors(data), key=lambda e: list(map(str, e.absolute_path))):
            tech = "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in err.absolute_path)
            text = plain_errors.message(err)
            item = tuple(err.absolute_path)
            # One item split by a comma also makes its text "too short": say the cause once, not twice.
            if text == plain_errors.FLOW_HINT:
                flow_hint_given.add(item)
            elif err.validator == "minLength" and item[:-1] in flow_hint_given:
                continue
            spec.errors.append(f"{SPEC_DIR}/{rel}: {plain_errors.where(data, err.absolute_path)}: {text} (at {tech})")
        return data

    spec.settings = read(SETTINGS_FILE, "acceptance", True)
    spec.domain = read(DOMAIN_FILE, "domain", False)
    spec.constraints = read(CONSTRAINTS_FILE, "constraints", False)
    fdir = d / FEATURES_DIR
    if fdir.is_dir():
        for path in sorted(p for p in fdir.iterdir() if p.suffix in (".yaml", ".yml")
                           and not p.name.startswith(("_", "."))):
            rel = f"{FEATURES_DIR}/{path.name}"
            feature = read(rel, "feature", True)
            if feature:
                spec.features.append((rel, feature))
    return spec


# --------------------------------------------------------------------- Gherkin

def article(noun: str) -> str:
    """'a teacher', 'an examiner', 'a user', 'an hour'."""
    noun = noun.strip()
    if re.match(r"^(a|an|the)\s", noun, re.IGNORECASE):
        return noun
    low = noun.lower()
    vowel_sound = low[:1] in "aeiou" and not re.match(r"^(uni|use|usu|ute|uro|eu|one|once)", low)
    vowel_sound = vowel_sound or bool(re.match(r"^(hour|honest|honou?r|heir)", low))
    return ("an " if vowel_sound else "a ") + noun


def gherkin(feature: dict, source: str = "") -> str:
    """A feature as Gherkin, with the ids as tags and in the names, so BDD runners
    (pytest-bdd, cucumber, playwright-bdd) name their tests with the ids."""
    fid = feature.get("id", "F?")
    story = feature.get("story") or {}
    lines = []
    if source:
        lines.append(f"# Written by the factory from {source}. Do not edit: change the spec instead.")
    lines += [f"@{fid}", f"Feature: {fid} {feature.get('title', '')}".rstrip()]
    if story:
        lines += [f"  As {article(str(story.get('as_a', '')))}",
                  f"  I want {story.get('i_want', '')}",
                  f"  So that {story.get('so_that', '')}"]
    background = steps(feature.get("background"))
    if background:
        lines += ["", "  Background:"] + _step_lines("Given", background)
    for s in feature.get("scenarios") or []:
        if not isinstance(s, dict):
            continue
        outline = bool(s.get("examples"))
        lines += ["", f"  @{s.get('id', '')}",
                  f"  {'Scenario Outline' if outline else 'Scenario'}: {s.get('id', '')} {s.get('title', '')}".rstrip()]
        lines += _step_lines("Given", steps(s.get("given")))
        lines += _step_lines("When", steps(s.get("when")))
        lines += _step_lines("Then", steps(s.get("then")))
        if outline:
            rows = [r for r in s["examples"] if isinstance(r, dict)]
            keys = list(dict.fromkeys(k for r in rows for k in r))
            widths = {k: max([len(str(k))] + [len(str(r.get(k, ""))) for r in rows]) for k in keys}
            lines += ["", "    Examples:",
                      "      | " + " | ".join(str(k).ljust(widths[k]) for k in keys) + " |"]
            for r in rows:
                lines.append("      | " + " | ".join(str(r.get(k, "")).ljust(widths[k]) for k in keys) + " |")
    return "\n".join(lines) + "\n"


def _step_lines(keyword: str, items: list) -> list:
    return [f"    {keyword if i == 0 else 'And'} {text}" for i, text in enumerate(items)]


def feature_file_name(feature: dict) -> str:
    return f"{feature.get('id', 'F')}-{slug(feature.get('title', ''))}.feature"


def rule_text(rule: dict) -> str:
    lines = [f"{rule.get('id')}: {rule.get('statement', '')}"]
    for ex in rule.get("examples") or []:
        if isinstance(ex, dict):
            lines.append(f"  e.g. given {ex.get('given', '')} -> {ex.get('then', '')}")
    return "\n".join(lines)


def item_text(spec: Spec, item_id: str) -> str:
    """A scenario as Gherkin, or a rule with its examples."""
    if item_id.startswith("R"):
        rule = spec.rules().get(item_id)
        return rule_text(rule) if rule else item_id
    found = spec.scenarios().get(item_id)
    if not found:
        return item_id
    feature, scenario = found
    return gherkin({**feature, "background": feature.get("background"), "scenarios": [scenario]}).rstrip()
