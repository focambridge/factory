"""Acceptance criteria and tests: an optional layer for the factory.

Adds an acceptance spec between a project's description and its tickets:
a domain model and glossary (DDD), features with scenarios (BDD), domain rules
(unit tests), and architectural and financial constraints, built test-first.
See README.md. The core loads MODULE (see core/modules.py).
"""
from .module import AcceptanceModule

MODULE = AcceptanceModule()
