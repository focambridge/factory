"""Fixtures for the acceptance module's tests. The helpers are in acceptance_helpers.py."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from acceptance_helpers import make_env  # noqa: E402


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)
