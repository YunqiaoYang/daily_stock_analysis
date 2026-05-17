# -*- coding: utf-8 -*-
"""P1-A — load the latest persona review for an analysis record.

Single source of truth for converting a persisted persona snapshot into
the ``TraderReviewSection`` schema the React TraderReviewCard expects.

Used by both the history detail endpoint and the analysis task-status
endpoint so the report API behaves identically regardless of how the
report is fetched.

Lookup semantics
================
A persona snapshot is generated AFTER all per-stock analyses for a run
have completed, so ``snapshot.generated_at`` is always a few seconds to
minutes later than each ``analysis_history.created_at``. To pair a stock
report with the run's review we widen the anchor: a snapshot is
considered a match when

    record.created_at - ``max_age_hours`` <= snapshot.generated_at
    <= record.created_at + ``forward_window_hours``

The forward window covers in-run drift (the longest observed run takes
~30min). Snapshots older than ``max_age_hours`` before the record fall
out so a historical report does not accidentally surface a recent run's
review.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# Older snapshots than this (relative to the record) are not surfaced.
_DEFAULT_MAX_AGE_HOURS = 48.0

# Snapshots persisted within this window AFTER the analysis_history row
# was created are still considered part of the same run.
_FORWARD_WINDOW_HOURS = 6.0


def load_trader_review_section(
    *,
    db_manager,
    created_at: Optional[Any] = None,
    account_id: Optional[int] = None,
    max_age_hours: float = _DEFAULT_MAX_AGE_HOURS,
) -> Optional[Dict[str, Any]]:
    """Return a dict shaped like ``TraderReviewSection`` or ``None``.

    Returns ``None`` (and never raises) when:
    - The account id is missing (persona disabled, no PERSONA_DEFAULT_ACCOUNT_ID).
    - There is no recent snapshot in the lookup window.
    - The repository read fails for any reason.
    """
    resolved_account = account_id if account_id is not None else _resolve_default_account_id()
    if resolved_account is None:
        return None

    record_at = _coerce_datetime(created_at)
    # The pipeline always persists the snapshot AFTER the per-stock analysis
    # finishes — extend the anchor a few hours forward so the record can be
    # paired with the run's review.
    anchor = (
        (record_at + timedelta(hours=_FORWARD_WINDOW_HOURS))
        if record_at is not None
        else datetime.now()
    )

    try:
        from src.repositories.persona_repo import PersonaReviewSnapshotRepository
        repo = PersonaReviewSnapshotRepository(db_manager=db_manager)
        snapshot = repo.read_latest(
            account_id=int(resolved_account),
            before=anchor,
            max_age_hours=max_age_hours,
        )
    except Exception as exc:
        logger.warning("load_trader_review_section: repo lookup failed: %s", exc)
        return None

    # Guard against malformed return values from custom repositories /
    # mocked db_manager instances in tests — only a real dict whose
    # generated_at slot is a string (or absent) can satisfy the
    # TraderReviewSection schema downstream.
    if not isinstance(snapshot, dict):
        return None
    generated_at_raw = snapshot.get("generated_at")
    if generated_at_raw is None:
        generated_at: Optional[str] = None
    elif isinstance(generated_at_raw, str):
        generated_at = generated_at_raw
    else:
        # MagicMocks, datetimes, and other shapes mean we cannot trust the
        # rest of the row either — skip persona surfacing for this run.
        return None
    review_raw = snapshot.get("review")
    review = review_raw if isinstance(review_raw, dict) else {}
    validation_raw = snapshot.get("validation")
    validation = validation_raw if isinstance(validation_raw, dict) else {}
    violations_raw = validation.get("violations")
    return {
        "review": review,
        "validation": {
            "is_valid": bool(validation.get("is_valid", True)),
            "violations": list(violations_raw) if isinstance(violations_raw, list) else [],
            "forced_cool_down": validation.get("forced_cool_down"),
        },
        "cool_down_required": bool(snapshot.get("cool_down_required")),
        "generated_at": generated_at,
    }


def _resolve_default_account_id() -> Optional[int]:
    """Cheap env-based lookup so the API doesn't need to depend on
    Config.get_instance() (the API layer historically avoids that)."""
    raw = os.getenv("PERSONA_DEFAULT_ACCOUNT_ID")
    if not raw:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _coerce_datetime(value: Any) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None
