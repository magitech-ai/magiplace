"""Global test isolation fixtures for magiplace."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _isolate_process_environment() -> Iterator[None]:
    """Restore process environment variables after each test to prevent ``.env`` leaks."""
    snapshot = os.environ.copy()
    try:
        yield
    finally:
        for key in list(os.environ):
            if key not in snapshot:
                os.environ.pop(key, None)
        for key, value in snapshot.items():
            os.environ[key] = value
