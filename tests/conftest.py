"""Shared pytest fixtures for the NameRescue test suite.

Kept intentionally small: most tests just need ``tmp_path`` (builtin) plus
a way to locate the repo root without hardcoding paths (SPEC/WP-00 rule:
tests must be venv- and machine-independent).
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def repo_root() -> Path:
    """Absolute path to the repository root (parent of ``tests/``)."""
    return Path(__file__).resolve().parent.parent
