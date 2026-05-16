# -*- coding: utf-8 -*-
"""P1-A — verify the pipeline persists each persona review snapshot.

The pipeline owns ``_compute_persona_review_safe``: when persona is
enabled and TraderPersonaService returns a review, the result must be
written to the new persona_review_snapshots table so the per-stock API
can read it back. Failure to persist must NOT bubble up — the markdown
render path stays unaffected.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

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


def _make_pipeline_instance(db_manager, *, persona_enabled, account_id):
    """Skip the real heavy __init__ — we only need the attributes
    _compute_persona_review_safe consults."""
    from src.core.pipeline import StockAnalysisPipeline

    pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
    pipeline.db = db_manager
    pipeline.config = SimpleNamespace(
        persona_enabled=persona_enabled,
        persona_default_account_id=account_id,
    )
    return pipeline


def test_persists_snapshot_when_review_succeeds(db_manager):
    pipeline = _make_pipeline_instance(db_manager, persona_enabled=True, account_id=42)

    fake_result = SimpleNamespace(
        review={"verdict_one_line": "ok"},
        validation={"is_valid": True, "violations": []},
        style_profile={},
        cool_down_required=False,
        observations_recorded=2,
        generated_at=datetime.now(),
    )

    with patch(
        "src.services.trader_persona_service.TraderPersonaService"
    ) as svc_cls:
        svc_cls.return_value.run_review.return_value = fake_result
        returned = pipeline._compute_persona_review_safe(results=[object()])

    assert returned is fake_result

    from src.repositories.persona_repo import PersonaReviewSnapshotRepository
    repo = PersonaReviewSnapshotRepository(db_manager)
    snapshot = repo.read_latest(account_id=42)
    assert snapshot is not None
    assert snapshot["review"]["verdict_one_line"] == "ok"
    assert snapshot["scope"] == "daily"


def test_persistence_failure_does_not_break_render_path(db_manager):
    pipeline = _make_pipeline_instance(db_manager, persona_enabled=True, account_id=42)

    fake_result = SimpleNamespace(
        review={"verdict_one_line": "ok"},
        validation={},
        style_profile={},
        cool_down_required=False,
        observations_recorded=0,
        generated_at=datetime.now(),
    )

    with patch(
        "src.services.trader_persona_service.TraderPersonaService"
    ) as svc_cls, patch(
        "src.repositories.persona_repo.PersonaReviewSnapshotRepository"
    ) as repo_cls:
        svc_cls.return_value.run_review.return_value = fake_result
        repo_instance = MagicMock()
        repo_instance.persist.side_effect = RuntimeError("disk full")
        repo_cls.return_value = repo_instance

        returned = pipeline._compute_persona_review_safe(results=[object()])

    # Even when persistence blows up the in-memory result must still
    # propagate so the markdown/notification path keeps the same payload.
    assert returned is fake_result


def test_disabled_persona_does_not_persist(db_manager):
    pipeline = _make_pipeline_instance(db_manager, persona_enabled=False, account_id=42)

    with patch(
        "src.services.trader_persona_service.TraderPersonaService"
    ) as svc_cls:
        returned = pipeline._compute_persona_review_safe(results=[object()])

    assert returned is None
    svc_cls.assert_not_called()

    from src.repositories.persona_repo import PersonaReviewSnapshotRepository
    repo = PersonaReviewSnapshotRepository(db_manager)
    assert repo.read_latest(account_id=42) is None
