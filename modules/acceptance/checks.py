"""Gate checks for the acceptance layer: the spec itself, ticket links, coverage."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import yaml

from core import project as proj
from core.modules import Findings

from . import spec as sp

PLACEHOLDER = re.compile(r"\b(TBD|TBC|TODO|FIXME|XXX)\b|\?\?\?")
VAGUE = re.compile(
    r"\b(etc|and so on|as needed|as appropriate|appropriate(ly)?|properly|correctly|robust(ly)?|"
    r"user[- ]friendly|intuitive|seamless(ly)?|fast|quick(ly)?|efficient(ly)?|better|improved?|"
    r"optimi[sz]ed?|various|several|where possible|if possible|ideally|gracefully)\b",
    re.IGNORECASE,
)
LINKS = ("implements", "verifies")


def links(ticket: dict) -> dict:
    a = ticket.get("acceptance") if isinstance(ticket, dict) else None
    a = a if isinstance(a, dict) else {}
    return {k: [str(x) for x in a.get(k) or [] if isinstance(x, (str, int))] for k in (*LINKS, "constraints")}


def walk_strings(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk_strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_strings(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def literal_prefix(pattern: str) -> str:
    """The part of a path pattern before its first wildcard."""
    m = re.search(r"[*?\[]", pattern)
    return pattern[:m.start()] if m else pattern


def is_test_path(path: str, tests: list) -> bool:
    """Is a unit-relative path (or pattern) inside the unit's test paths?"""
    prefix = literal_prefix(path)
    return any(proj.path_matches(path, t) or (literal_prefix(t) and prefix.startswith(literal_prefix(t)))
               for t in tests)


def may_overlap(a: str, b: str) -> bool:
    """Could two unit-relative path patterns cover a common file?"""
    pa, pb = literal_prefix(a.strip()), literal_prefix(b.strip())
    return pa.startswith(pb) or pb.startswith(pa)


# ----------------------------------------------------------------- the index

def ticket_index(project) -> list:
    """Every ticket in the project that links the spec: id, unit, batch, file, links."""
    out = []
    for unit in project.units.values():
        for batch in unit.batches():
            for path in proj.ticket_files(batch):
                try:
                    data = yaml.safe_load(path.read_text())
                except (OSError, yaml.YAMLError):
                    continue
                if not isinstance(data, dict):
                    continue
                found = links(data)
                if any(found.values()):
                    out.append({"id": data.get("id"), "unit": unit.name, "batch": batch.name, "file": path.name,
                                "sequence": data.get("sequence"), "links": found})
    return out


def coverage(project, spec: sp.Spec) -> dict:
    """item or constraint id -> [{ticket, unit, batch, file, link}]."""
    out: dict = defaultdict(list)
    for t in ticket_index(project):
        for kind, ids in t["links"].items():
            for i in ids:
                out[i].append({"ticket": t["id"], "unit": t["unit"], "batch": t["batch"], "file": t["file"],
                               "link": kind})
    return dict(out)


# ------------------------------------------------------------------- project

def check_project(project, spec: sp.Spec | None) -> tuple:
    errors: list = []
    warnings: list = []
    if spec is None:
        errors.append("acceptance/acceptance.yaml not found: add the acceptance spec "
                      "(copy modules/acceptance/templates/acceptance into the project) or draft one in the console")
        return errors, warnings
    errors += spec.errors
    if spec.errors:
        return errors, warnings

    for path, text in walk_strings({"settings": spec.settings, "domain": spec.domain,
                                    "constraints": spec.constraints,
                                    **{rel: f for rel, f in spec.features}}):
        if PLACEHOLDER.search(text):
            errors.append(f"placeholder text in the spec at {path}: {text.strip()[:60]!r}")

    if spec.status != "approved":
        errors.append("the acceptance spec is a draft: read it and approve it (status: approved) before building")

    units = project.units
    settings_units = spec.settings.get("units") or {}
    for name, s in settings_units.items():
        if name not in units:
            errors.append(f"acceptance.yaml units: there is no unit {name} in the project")
        elif units[name].kind != "service":
            warnings.append(f"acceptance.yaml units: {name} is an integration; features usually belong to services")
        fdir = str(s.get("features_dir") or sp.DEFAULT_FEATURES_DIR)
        if proj.escapes(fdir):
            errors.append(f"acceptance.yaml units.{name}.features_dir {fdir!r} must stay inside the unit")

    # ids are unique, scenarios carry their feature's id
    ids = Counter()
    for f in spec.feature_list():
        ids[f.get("id")] += 1
        for s in f.get("scenarios") or []:
            ids[s.get("id")] += 1
            if not str(s.get("id", "")).startswith(f"{f.get('id')}-"):
                errors.append(f"scenario {s.get('id')} is in feature {f.get('id')}: its id must start with "
                              f"{f.get('id')}-")
    for r in spec.domain.get("rules") or []:
        ids[r.get("id")] += 1
    for c in spec.constraint_list():
        ids[c.get("id")] += 1
    for i, n in sorted(ids.items()):
        if n > 1:
            errors.append(f"id {i} is used {n} times in the spec")

    # glossary
    glossary = spec.glossary()
    if not glossary:
        warnings.append("domain.yaml has no glossary: define the project's key terms so features, tickets and "
                        "code use them in one sense")
    names = Counter(str(n).strip().lower() for g in glossary for n in [g.get("term"), *(g.get("aliases") or [])])
    for n, count in sorted(names.items()):
        if count > 1:
            errors.append(f"glossary: {n!r} is defined more than once (terms and aliases must be unique)")

    # contexts, rules, features point at things that exist
    contexts = spec.contexts()
    for c in contexts.values():
        if c.get("unit") not in units:
            errors.append(f"context {c['name']}: there is no unit {c.get('unit')}")
    for g in glossary:
        if g.get("context") and g["context"] not in contexts:
            errors.append(f"glossary term {g.get('term')!r}: there is no context {g['context']}")
    for rid, r in spec.rules().items():
        if r.get("context") not in contexts:
            errors.append(f"rule {rid}: there is no context {r.get('context')}")
        elif spec.rule_unit(r) not in settings_units:
            errors.append(f"rule {rid}: unit {spec.rule_unit(r)} has no test settings in acceptance.yaml units")
        for ex in r.get("examples") or []:
            m = VAGUE.search(str(ex.get("then", "")))
            if m:
                warnings.append(f"rule {rid}: vague term {m.group(0)!r} in an example")
    for rel, f in spec.features:
        fid = f.get("id")
        if f.get("unit") not in units:
            errors.append(f"{rel}: there is no unit {f.get('unit')}")
        elif f.get("unit") not in settings_units:
            errors.append(f"{rel}: unit {f.get('unit')} has no test settings in acceptance.yaml units")
        if f.get("context") and f["context"] not in contexts:
            errors.append(f"{rel}: there is no context {f['context']}")
        elif f.get("context") and contexts[f["context"]].get("unit") != f.get("unit"):
            warnings.append(f"{fid}: context {f['context']} is built in unit {contexts[f['context']].get('unit')}, "
                            f"but the feature's tests are in {f.get('unit')}")
        for s in f.get("scenarios") or []:
            for step in sp.steps(s.get("then")):
                m = VAGUE.search(step)
                if m:
                    warnings.append(f"{s.get('id')}: vague term {m.group(0)!r} in a then step")
                    break
    if not spec.all_items() and not spec.constraint_list():
        errors.append("the spec has no features, rules or constraints")

    for c in spec.constraint_list():
        for u in c.get("units") or []:
            if u not in units:
                errors.append(f"constraint {c.get('id')}: there is no unit {u}")

    # coverage: every scenario and rule is linked by a ticket; command constraints are established
    cov = coverage(project, spec)
    uncovered = [i for i in spec.all_items() if not any(x["link"] in LINKS for x in cov.get(i, []))]
    if uncovered:
        warnings.append(f"not covered by any ticket yet: {', '.join(uncovered)}")
    for c in spec.constraint_list():
        method = (c.get("verification") or {}).get("method")
        if method == "command" and not cov.get(c["id"]):
            warnings.append(f"constraint {c['id']} is checked by a command, but no ticket establishes it "
                            f"(acceptance.constraints: [{c['id']}]), so it is never run")
    return errors, warnings


# -------------------------------------------------------------------- ticket

def check_ticket(ticket: dict, project, unit, spec: sp.Spec | None) -> Findings:
    found = Findings()
    if spec is None or spec.errors:
        if ticket.get("acceptance"):
            found.needs_info.append("the ticket links the acceptance spec, but the spec cannot be read "
                                    "(see the project's errors)")
        return found
    linked = links(ticket)
    impl, ver = linked["implements"], linked["verifies"]
    settings = spec.unit_settings(unit.name)
    fdir = spec.features_dir(unit.name)

    for p in (ticket.get("scope") or {}).get("affected_paths") or []:
        if settings and str(p).strip().rstrip("/") and literal_prefix(str(p)).startswith(fdir):
            found.needs_info.append(f"affected_paths {p!r}: {fdir}/ holds the feature files, which the factory "
                                    f"writes from the spec; tickets cannot change them")

    if not (impl or ver or linked["constraints"]):
        return found
    for i in sorted(set(impl) & set(ver)):
        found.needs_info.append(f"{i} is both implemented and verified: choose one")
    for i in impl + ver:
        if not spec.has_item(i):
            found.needs_info.append(f"{i} is not in the acceptance spec")
        elif spec.item_unit(i) != unit.name:
            found.needs_info.append(f"{i} belongs to unit {spec.item_unit(i)}; link it from a ticket in that unit")
    if (impl or ver) and settings is None:
        found.needs_info.append(f"unit {unit.name} has no test settings in acceptance.yaml units, so its "
                                f"tests cannot be run")
    for cid in linked["constraints"]:
        c = spec.constraint(cid)
        if c is None:
            found.needs_info.append(f"constraint {cid} is not in the acceptance spec")
        elif c.get("kind") == "build_budget":
            found.warnings.append(f"constraint {cid} is a build budget: the factory enforces it on every run; "
                                  f"no ticket needs to link it")
        elif not spec.applies_to(c, unit.name):
            found.needs_info.append(f"constraint {cid} does not apply to unit {unit.name}")

    from core.ticket_check import dor_check  # loaded by then; limits come from the config
    limit = getattr(dor_check, "MAX_CRITERIA", 7)
    if len(impl) + len(ver) > limit:
        found.decompose.append(f"links {len(impl) + len(ver)} scenarios and rules; at most {limit} per ticket")

    if impl and settings and spec.tdd == "strict":
        affected = [str(p) for p in (ticket.get("scope") or {}).get("affected_paths") or []]
        tests = spec.test_paths(unit.name)
        if not any(may_overlap(a, t) for a in affected for t in tests):
            found.needs_info.append(f"tdd is strict, so the builder writes the tests first, but no affected_paths "
                                    f"entry covers the unit's test_paths ({', '.join(tests)})")
        if affected and all(is_test_path(a, tests) for a in affected):
            found.warnings.append("every affected path is a test path, so the code phase cannot change any code; "
                                  "use verifies for tests of behaviour that already exists")
    if ver and not impl and ticket.get("type") == "feature":
        found.warnings.append("a feature ticket that only verifies existing behaviour: should it implement it?")
    return found
