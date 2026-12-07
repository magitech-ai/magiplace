"""Global test isolation fixtures for magiplace."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _isolate_process_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Run tests in a clean cwd and restore process environment after each test."""
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
    snapshot = os.environ.copy()
    try:
        yield
    finally:
        for key in list(os.environ):
            if key not in snapshot:
                os.environ.pop(key, None)
        for key, value in snapshot.items():
            os.environ[key] = value
