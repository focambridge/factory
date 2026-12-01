"""The acceptance module: hooks the acceptance layer into the core factory."""
from __future__ import annotations

import copy
import json

from core import modules

from . import checks, runner
from . import spec as sp


class AcceptanceModule(modules.FactoryModule):
    title = "Acceptance criteria and tests"

    def spec(self, project) -> sp.Spec | None:
        return sp.load(project.dir)

    def usable_spec(self, project) -> sp.Spec | None:
        s = self.spec(project)
        return s if s is not None and not s.errors else None

    # ------------------------------------------------------------ gate

    def ticket_properties(self) -> dict:
        return json.loads(sp.schema_text("ticket"))["properties"]

    def check_project(self, project) -> tuple:
        return checks.check_project(project, self.spec(project))

    def adjust_ticket(self, ticket: dict, project, unit) -> dict:
        """Protect the feature files and show the spec's constraints in the ticket."""
        spec = self.usable_spec(project)
        if spec is None or spec.unit_settings(unit.name) is None:
            return ticket
        t = copy.deepcopy(ticket)
        if any(f.get("unit") == unit.name for f in spec.feature_list()):
            scope = t.get("scope")
            if isinstance(scope, dict):
                protected = list(scope.get("protected_paths") or [])
                fdir = spec.features_dir(unit.name) + "/"
                if fdir not in protected:
                    scope["protected_paths"] = protected + [fdir]
        tech = t.get("technical")
        if isinstance(tech, dict):
            existing = list(tech.get("constraints") or [])
            for c in spec.constraints_for(unit.name):
                if c.get("kind") == "build_budget":
                    continue
                statement = f"[{c['id']}] {c['statement']}"
                if not any(isinstance(e, dict) and e.get("statement") == statement for e in existing):
                    existing.append({"category": "cost" if c["group"] == "financial" else "other",
                                     "statement": statement})
            if existing:
                tech["constraints"] = existing
        return t

    def check_ticket(self, ticket: dict, project, unit) -> modules.Findings:
        return checks.check_ticket(ticket, project, unit, self.spec(project))

    # ---------------------------------------------------------- runner

    def start_run(self, run: modules.RunContext) -> dict:
        spec = self.usable_spec(run.project)
        if spec is None:
            raise modules.ModuleError("the acceptance spec cannot be read")
        info = runner.sync_features(spec, run)
        info["tdd"] = spec.tdd
        return info

    def check_resume(self, run: modules.RunContext) -> str | None:
        spec = self.spec(run.project)
        before = ((run.state.get("modules") or {}).get(self.name) or {}).get("spec_digest")
        if spec is None or (before and spec.digest() != before):
            return "the acceptance spec has changed since the run started"
        return None

    def spend_limits(self, run: modules.RunContext) -> list:
        spec = self.usable_spec(run.project)
        return runner.spend_limits(spec, run) if spec else []

    def phases(self, ticket: dict, run: modules.RunContext) -> list:
        spec = self.usable_spec(run.project)
        return runner.strict_phases(spec, ticket, run.unit) if spec else []

    def prompt(self, ctx) -> list:
        spec = self.usable_spec(ctx.project) if ctx.project is not None else None
        return runner.prompt(spec, ctx) if spec else []

    def verify(self, ctx: modules.CheckContext) -> list:
        spec = self.usable_spec(ctx.project)
        return runner.verify(spec, ctx) if spec else []

    # ---------------------------------------------------- report cards

    def report_blocks(self, project, run_state: dict) -> list:
        from . import report
        return report.blocks(project, run_state)

    # --------------------------------------------------------- console

    def console_tab(self, project) -> dict | None:
        from . import console
        return console.tab(self, project)

    def console_view(self, project) -> dict:
        from . import console
        return console.view(self, project)

    def console_ticket(self, project, unit, ticket: dict) -> list:
        from . import console
        return console.ticket_blocks(self, project, unit, ticket)

    def console_routes(self) -> list:
        from . import console
        return console.routes(self)

    def console_guide(self) -> str:
        return (self.dir / "README.md").read_text()

    def new_project_option(self) -> dict | None:
        return {"label": "Add acceptance criteria and tests (TDD)",
                "button": "Draft the acceptance spec with Claude",
                "help": "Claude first drafts an acceptance spec for you to review: a glossary and domain model, "
                        "features with Given/When/Then scenarios, domain rules for unit tests, and architectural "
                        "and financial constraints. Once you approve it, Claude drafts tickets that build it "
                        "test-first."}

    def draft_start(self, meta: dict) -> None:
        from . import console
        console.draft_start(self, meta)

    def draft_prompt(self, mode: str, meta: dict, draft_dir) -> list:
        from . import console
        return console.draft_prompt(self, mode, meta, draft_dir)

    def draft_files(self) -> list:
        return [r"acceptance/(acceptance|domain|constraints)\.yaml", r"acceptance/features/F[0-9]+[A-Za-z0-9._-]*\.ya?ml"]

    def check_draft(self, draft_dir, project, meta: dict) -> dict:
        from . import console
        return console.check_draft(self, draft_dir, project, meta)

    def draft_blocks(self, draft_dir, meta: dict) -> list:
        from . import console
        return console.draft_blocks(self, draft_dir, meta)

    def next_step(self, project) -> dict | None:
        from . import console
        return console.next_step(self, project)

    def draft_next_step(self, draft_dir, meta: dict) -> dict | None:
        from . import console
        return console.draft_next_step(self, draft_dir, meta)
