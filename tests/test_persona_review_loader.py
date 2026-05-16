# -*- coding: utf-8 -*-
"""P1-A — tests for the shared persona review loader used by the
history detail and analysis task-status endpoints."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from src.services.persona_review_loader import load_trader_review_section
from src.storage import DatabaseManager


@pytest.fixture
def db_manager():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    DatabaseManager._instance = None
    DatabaseManager._initialized = False
    manager = DatabaseManager(db_url=f"sqlite:///{tmp.name}")
    yield manager
    try:
        os.unlink(tmp.name)
    except OSError:
        pass
    DatabaseManager._instance = None
    DatabaseManager._initialized = False


def _persist(db_manager, *, account_id=1, review=None, validation=None,
             cool_down=False, generated_at=None):
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository
    repo = PersonaReviewSnapshotRepository(db_manager)
    repo.persist(
        account_id=account_id,
        review=review or {"verdict_one_line": "stay calm"},
        validation=validation or {"is_valid": True, "violations": []},
        cool_down_required=cool_down,
        scope="daily",
        generated_at=generated_at,
    )


def test_returns_none_when_no_account_id_provided_and_env_empty(db_manager):
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("PERSONA_DEFAULT_ACCOUNT_ID", None)
        result = load_trader_review_section(db_manager=db_manager)
    assert result is None


def test_returns_section_for_recent_snapshot(db_manager):
    _persist(
        db_manager,
        account_id=7,
        review={"verdict_one_line": "整体偏多", "dissent": "我不同意 MU 加仓"},
        validation={"is_valid": True, "violations": []},
        cool_down=True,
    )

    section = load_trader_review_section(db_manager=db_manager, account_id=7)
    assert section is not None
    assert section["review"]["verdict_one_line"] == "整体偏多"
    assert section["review"]["dissent"] == "我不同意 MU 加仓"
    assert section["validation"]["is_valid"] is True
    assert section["validation"]["violations"] == []
    assert section["cool_down_required"] is True
    assert section["generated_at"] is not None


def test_anchored_lookup_respects_created_at(db_manager):
    """A historical report 5 days old should not pick up today's review
    if it sits outside the configured window."""
    _persist(db_manager, account_id=7,
             review={"verdict_one_line": "current"},
             generated_at=datetime.now())

    section = load_trader_review_section(
        db_manager=db_manager,
        account_id=7,
        created_at=datetime.now() - timedelta(days=5),
        max_age_hours=48,
    )
    assert section is None


def test_falls_back_to_env_var_when_account_omitted(db_manager):
    _persist(db_manager, account_id=42, review={"verdict_one_line": "via env"})

    with patch.dict(os.environ, {"PERSONA_DEFAULT_ACCOUNT_ID": "42"}):
        section = load_trader_review_section(db_manager=db_manager)
    assert section is not None
    assert section["review"]["verdict_one_line"] == "via env"


def test_handles_iso_string_created_at(db_manager):
    _persist(db_manager, account_id=1, review={"verdict_one_line": "ok"})

    section = load_trader_review_section(
        db_manager=db_manager,
        account_id=1,
        created_at=datetime.now().isoformat(),
    )
    assert section is not None
    assert section["review"]["verdict_one_line"] == "ok"


def test_missing_validation_fields_default_safely(db_manager):
    """The loader must never raise on a snapshot with sparse validation."""
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository
    repo = PersonaReviewSnapshotRepository(db_manager)
    repo.persist(
        account_id=1,
        review={"verdict_one_line": "sparse"},
        validation={},
        cool_down_required=False,
        scope="daily",
    )

    section = load_trader_review_section(db_manager=db_manager, account_id=1)
    assert section is not None
    assert section["validation"]["is_valid"] is True
    assert section["validation"]["violations"] == []
