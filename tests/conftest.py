"""Shared pytest configuration and fixtures.

pytest's built-in ``tmp_path`` derives from a base temp directory outside the
workspace (``%LOCALAPPDATA%\\Temp``), which confined environments deny, so every
test using it failed with a PermissionError.

The replacement below uses a single fixed directory in the workspace root, with
one uniquely named subdirectory per test:

* One directory only — confined processes can delete a subdirectory of the
  workspace root, but deleting the workspace-root child itself can be denied,
  so the base is created once and reused rather than replaced per session.
* Per-test subdirectories are removed in a ``finally``, so runs do not
  accumulate cruft. Anything that survives (an interrupted run) is gitignored.
"""

import shutil
import uuid
from pathlib import Path

import pytest

_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
_BASE = _WORKSPACE_ROOT / ".pytest_tmp"


@pytest.fixture
def tmp_path() -> Path:
    """A unique, empty, writable directory inside the workspace."""
    _BASE.mkdir(parents=True, exist_ok=True)
    directory = _BASE / f"t{uuid.uuid4().hex[:12]}"
    directory.mkdir()
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)
