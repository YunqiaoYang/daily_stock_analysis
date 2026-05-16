# -*- coding: utf-8 -*-
"""Senior Trader Persona — review snapshot repository (P1-A).

Persists the aggregate review produced once per pipeline run so the
per-stock analysis report API can surface it without duplicating data
into every analysis_history row.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from sqlalchemy import desc, select

from src.storage import DatabaseManager, PersonaReviewSnapshot

logger = logging.getLogger(__name__)


class PersonaReviewSnapshotRepository:
    """CRUD for the persona_review_snapshots table."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    def persist(
        self,
        *,
        account_id: int,
        review: Dict[str, Any],
        validation: Dict[str, Any],
        cool_down_required: bool,
        scope: str = "daily",
        generated_at: Optional[datetime] = None,
    ) -> int:
        """Insert a new snapshot and return its primary key.

        ``review`` and ``validation`` are JSON-serialised; callers should
        ensure their contents are JSON-safe (everything we feed in today is
        Dict[str, primitive | list | dict]).
        """
        moment = generated_at or datetime.now()

        def _write(session) -> PersonaReviewSnapshot:
            row = PersonaReviewSnapshot(
                account_id=int(account_id),
                scope=scope,
                review_json=json.dumps(review or {}, ensure_ascii=False),
                validation_json=json.dumps(validation or {}, ensure_ascii=False),
                cool_down_required=bool(cool_down_required),
                generated_at=moment,
            )
            session.add(row)
            session.flush()
            return row

        try:
            with self.db.get_session() as session:
                row = _write(session)
                snapshot_id = int(row.id)
                session.commit()
                return snapshot_id
        except Exception as exc:
            logger.error("persist persona review snapshot failed: %s", exc)
            return 0

    def read_latest(
        self,
        *,
        account_id: int,
        max_age_hours: Optional[float] = 48.0,
        before: Optional[datetime] = None,
        scope: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return the most-recent snapshot for ``account_id``.

        - ``max_age_hours``: drop snapshots older than this window relative
          to ``before`` (defaults to "now"). ``None`` disables the window.
        - ``before``: anchor point for the window; defaults to ``datetime.now()``.
          Snapshots strictly after ``before`` are still excluded so callers
          can look back from a historical report's ``created_at``.
        - ``scope``: optional filter ("daily" / "weekly"); ``None`` matches both.
        """
        anchor = before or datetime.now()
        cutoff = (
            anchor - timedelta(hours=max_age_hours)
            if max_age_hours is not None else None
        )

        try:
            with self.db.get_session() as session:
                stmt = select(PersonaReviewSnapshot).where(
                    PersonaReviewSnapshot.account_id == int(account_id),
                    PersonaReviewSnapshot.generated_at <= anchor,
                )
                if cutoff is not None:
                    stmt = stmt.where(PersonaReviewSnapshot.generated_at >= cutoff)
                if scope is not None:
                    stmt = stmt.where(PersonaReviewSnapshot.scope == scope)
                stmt = stmt.order_by(desc(PersonaReviewSnapshot.generated_at)).limit(1)
                row = session.execute(stmt).scalar_one_or_none()
                if row is None:
                    return None
                return _row_to_dict(row)
        except Exception as exc:
            logger.error("read_latest persona review snapshot failed: %s", exc)
            return None


def _row_to_dict(row: PersonaReviewSnapshot) -> Dict[str, Any]:
    """Decode the JSON columns once at the boundary."""
    try:
        review = json.loads(row.review_json or "{}")
    except (TypeError, ValueError):
        review = {}
    try:
        validation = json.loads(row.validation_json or "{}")
    except (TypeError, ValueError):
        validation = {}
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "scope": row.scope,
        "review": review,
        "validation": validation,
        "cool_down_required": bool(row.cool_down_required),
        "generated_at": row.generated_at.isoformat() if row.generated_at else None,
    }
