"""Schema problems in plain English: where (by name, not by index) and what to change.

The JSON Schema validator says things like "$.contexts[0].model[0]: Additional properties are not
allowed ('a name' was unexpected)". This turns that into "contexts > ideas > model > Idea: part of
a text was read as extra fields ...", with how to fix it. The technical location is kept at the
end, so Claude (asked to fix the problems) knows exactly where to look.
"""
from __future__ import annotations

FLOW_HINT = ("Part of a text was read as extra fields. This happens when a text containing a comma is written "
             "inside { }: YAML splits it at every comma. Write the item on separate lines (one field per line), "
             "or put the text in double quotes.")


def where(data, path) -> str:
    """'contexts > ideas > model > Idea' for ['contexts', 0, 'model', 0]."""
    parts, node = [], data
    for p in path:
        try:
            node = node[p]
        except (KeyError, IndexError, TypeError):
            node = None
        if isinstance(p, int):
            label = None
            if isinstance(node, dict):
                label = node.get("name") or node.get("id") or node.get("term") or node.get("title")
            parts.append(str(label) if label else f"item {p + 1}")
        else:
            parts.append(str(p))
    return " > ".join(parts) or "the top level"


def _looks_like_text(key) -> bool:
    k = str(key)
    return " " in k.strip() or k.rstrip().endswith((".", ";", ")"))


def message(err) -> str:
    """What is wrong and what to change, in plain words."""
    v, inst, sch = err.validator, err.instance, err.schema or {}
    if v == "additionalProperties" and isinstance(inst, dict):
        extra = sorted(str(k) for k in set(inst) - set(sch.get("properties", {})))
        if any(_looks_like_text(k) for k in extra):
            return FLOW_HINT
        allowed = ", ".join(sorted(sch.get("properties", {}))) or "none"
        return f"has fields the format does not allow: {', '.join(extra)}. The allowed fields are: {allowed}."
    if v == "minLength":
        field = err.absolute_path[-1] if err.absolute_path else "the text"
        return (f"{field} '{inst}' is too short: it needs at least {err.validator_value} characters. If the text "
                "was cut off at a comma, put it in double quotes.")
    if v == "maxLength":
        return f"is too long: at most {err.validator_value} characters."
    if v == "required":
        missing = str(err.message).split("'")[1] if "'" in str(err.message) else str(err.validator_value)
        return f"is missing '{missing}'. Add it."
    if v == "enum":
        return f"'{inst}' is not one of the allowed values: {', '.join(map(str, err.validator_value))}."
    if v == "type":
        want = err.validator_value if isinstance(err.validator_value, str) else " or ".join(err.validator_value)
        word = {"array": "a list", "object": "a set of fields", "string": "a text", "integer": "a whole number",
                "number": "a number", "boolean": "true or false"}.get(want, want)
        return f"should be {word}, but it is {str(inst)[:60]!r}."
    if v == "pattern":
        what = sch.get("description")
        return (f"'{inst}' does not match what this field needs" + (f": {what}" if what else
                f" (the pattern {err.validator_value})") + ".").replace("..", ".")
    if v == "minItems":
        return f"needs at least {err.validator_value} item{'s' if err.validator_value != 1 else ''}."
    return str(err.message)
