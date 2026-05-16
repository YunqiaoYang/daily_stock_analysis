# -*- coding: utf-8 -*-
"""Tests for PersonaReviewSnapshotRepository (P1-A).

The Senior Trader Persona review is computed once per pipeline run but the
existing analysis_history table stores one row per stock. To expose the
aggregate review on the per-stock report API without duplicating data, we
persist each run's review in its own table and look it up by
account_id + proximity to the per-stock created_at.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta

import pytest

from src.storage import DatabaseManager


@pytest.fixture
def db_manager():
    """Fresh sqlite DB for each test (uses temp file, not :memory:, so
    schema_upgrades path is exercised end-to-end)."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db_url = f"sqlite:///{tmp.name}"
    DatabaseManager._instance = None  # reset singleton between tests
    DatabaseManager._initialized = False
    manager = DatabaseManager(db_url=db_url)
    yield manager
    try:
        os.unlink(tmp.name)
    except OSError:
        pass
    DatabaseManager._instance = None
    DatabaseManager._initialized = False


def _build_review_payload():
    return {
        "verdict_one_line": "整体偏多但仓位偏激进。",
        "current_portfolio_review": "测试持仓评论",
        "per_stock_reviews": [
            {"code": "MU", "review": "止盈过早", "agreement_level": "neutral"},
        ],
        "recent_trades_review": [
            {"trade_id": 4321, "comment": "及时止损", "label": "good"},
        ],
        "style_summary_this_period": "FOMO 倾向较高",
        "advice": "下次买入前检查 R:R",
        "dissent": "我不同意你重仓 MU",
        "cool_down_mode": False,
    }


def test_table_is_created_by_schema_upgrade(db_manager):
    """The persona_review_snapshots table must exist after DatabaseManager
    init — covers fresh DBs via create_all and migrated DBs via the
    schema_upgrades path."""
    with db_manager._engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='persona_review_snapshots'"
        ).fetchall()
    assert rows, "persona_review_snapshots table was not created"


def test_persist_and_read_latest_round_trips(db_manager):
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository

    repo = PersonaReviewSnapshotRepository(db_manager)
    review = _build_review_payload()
    validation = {"is_valid": True, "violations": [], "forced_cool_down": False}

    snapshot_id = repo.persist(
        account_id=1,
        review=review,
        validation=validation,
        cool_down_required=False,
        scope="daily",
    )
    assert snapshot_id > 0

    fetched = repo.read_latest(account_id=1)
    assert fetched is not None
    assert fetched["review"]["verdict_one_line"] == "整体偏多但仓位偏激进。"
    assert fetched["validation"]["is_valid"] is True
    assert fetched["cool_down_required"] is False
    assert fetched["scope"] == "daily"


def test_read_latest_filters_by_account_and_recency(db_manager):
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository

    repo = PersonaReviewSnapshotRepository(db_manager)
    review = _build_review_payload()
    validation = {"is_valid": True, "violations": []}

    # Persist for two accounts; account 1 has a stale entry (3 days old)
    # plus a fresh entry, account 2 has only one fresh entry.
    repo.persist(
        account_id=1, review={"verdict_one_line": "OLD"},
        validation=validation, cool_down_required=False, scope="daily",
        generated_at=datetime.now() - timedelta(days=3),
    )
    repo.persist(
        account_id=1, review=review,
        validation=validation, cool_down_required=False, scope="daily",
    )
    repo.persist(
        account_id=2, review={"verdict_one_line": "OTHER"},
        validation=validation, cool_down_required=False, scope="daily",
    )

    fresh = repo.read_latest(account_id=1, max_age_hours=24)
    assert fresh is not None
    assert fresh["review"]["verdict_one_line"] == "整体偏多但仓位偏激进。"

    # Older entry beyond max_age_hours is filtered out
    only_old = repo.read_latest(account_id=1, max_age_hours=1, before=datetime.now() - timedelta(days=2))
    assert only_old is None  # nothing within ±1h of 2 days ago

    other = repo.read_latest(account_id=2)
    assert other["review"]["verdict_one_line"] == "OTHER"


def test_read_latest_returns_none_when_empty(db_manager):
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository

    repo = PersonaReviewSnapshotRepository(db_manager)
    assert repo.read_latest(account_id=99) is None


def test_persist_serializes_review_and_validation_as_json(db_manager):
    """Raw column should be readable JSON so a downstream consumer can
    join without going through the repo."""
    from src.repositories.persona_repo import PersonaReviewSnapshotRepository

    repo = PersonaReviewSnapshotRepository(db_manager)
    repo.persist(
        account_id=1,
        review={"verdict_one_line": "整体偏多"},
        validation={"is_valid": True, "violations": []},
        cool_down_required=True,
        scope="weekly",
    )

    with db_manager._engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT review_json, validation_json, cool_down_required, scope "
            "FROM persona_review_snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    parsed = json.loads(row[0])
    assert parsed["verdict_one_line"] == "整体偏多"
    assert json.loads(row[1])["is_valid"] is True
    # SQLite stores booleans as integers
    assert int(row[2]) == 1
    assert row[3] == "weekly"
