"""Shared fixtures for geo tests."""

from __future__ import annotations

import pytest

from app.geo import overpass


@pytest.fixture(autouse=True)
def _no_real_sleep_and_clean_cache(monkeypatch):
    """Retries back off with time.sleep; tests must not actually wait.
    Also isolate the module-level result cache between tests."""
    monkeypatch.setattr(overpass, "_sleep", lambda seconds: None)
    overpass.clear_cache()
    yield
    overpass.clear_cache()
