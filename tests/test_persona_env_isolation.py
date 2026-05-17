# -*- coding: utf-8 -*-
"""Regression: persona env vars must not leak into mocked test paths.

`tests/conftest.py` installs an autouse fixture that scrubs
``PERSONA_ENABLED`` and ``PERSONA_DEFAULT_ACCOUNT_ID`` from
``os.environ`` before each test. These tests prove the scrub is
actually in place so a future refactor cannot silently drop it.
"""

from __future__ import annotations

import os

import pytest


@pytest.mark.parametrize(
    "env_key",
    ("PERSONA_ENABLED", "PERSONA_DEFAULT_ACCOUNT_ID"),
)
def test_persona_env_keys_are_absent_by_default(env_key: str) -> None:
    """At test start the env keys are gone, regardless of developer .env."""

    assert env_key not in os.environ, (
        f"{env_key} leaked into the test process — the conftest autouse "
        "fixture probably stopped scrubbing it."
    )


def test_monkeypatch_setenv_still_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that opts in with monkeypatch sees its own value."""

    monkeypatch.setenv("PERSONA_ENABLED", "true")
    monkeypatch.setenv("PERSONA_DEFAULT_ACCOUNT_ID", "999")

    assert os.environ["PERSONA_ENABLED"] == "true"
    assert os.environ["PERSONA_DEFAULT_ACCOUNT_ID"] == "999"


def test_local_os_environ_writes_survive_within_test() -> None:
    """A test that writes to os.environ directly is responsible for cleanup
    in tearDown but the autouse fixture only runs once per test, so writes
    during the test are not silently undone mid-test.
    """

    os.environ["PERSONA_ENABLED"] = "true"
    try:
        assert os.environ["PERSONA_ENABLED"] == "true"
    finally:
        os.environ.pop("PERSONA_ENABLED", None)
