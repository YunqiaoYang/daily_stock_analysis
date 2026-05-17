# -*- coding: utf-8 -*-
"""Pytest-wide fixtures for the daily_stock_analysis test suite.

The persona env vars (PERSONA_ENABLED / PERSONA_DEFAULT_ACCOUNT_ID) are
read at multiple layers (Config, analysis endpoints, pipeline helpers).
When a developer keeps these values in their local .env, they leak into
the suite and create order-dependent failures — most recently the four
test_get_analysis_status_* regressions on 2026-05-17.

The autouse fixture below scrubs both vars before every test runs.
Tests that need the vars present must opt back in explicitly (the
existing persona test cases already do so via os.environ / monkeypatch
in their setUp()).
"""

from __future__ import annotations

import os

import pytest

_PERSONA_ENV_KEYS = ("PERSONA_ENABLED", "PERSONA_DEFAULT_ACCOUNT_ID")


@pytest.fixture(autouse=True)
def _isolate_persona_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop persona env vars at the start of every test.

    monkeypatch automatically restores the original values when the
    test finishes, so a developer-local .env can no longer leak
    PERSONA_DEFAULT_ACCOUNT_ID into mocked code paths and yet a
    legitimate test can still call ``monkeypatch.setenv(...)`` or
    ``os.environ[key] = ...`` inside setUp() to opt back in.
    """

    for key in _PERSONA_ENV_KEYS:
        if key in os.environ:
            monkeypatch.delenv(key, raising=False)
