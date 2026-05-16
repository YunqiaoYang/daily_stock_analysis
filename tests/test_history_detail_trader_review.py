# -*- coding: utf-8 -*-
"""P1-A — verify get_history_detail surfaces the persisted persona review.

End-to-end coverage: persist a snapshot via the repo, persist an
analysis_history record via the storage layer, then call the actual
endpoint function and assert ``trader_review`` matches the
``TraderReviewSection`` shape the React card expects.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

try:
    from api.v1.endpoints.history import get_history_detail
except ModuleNotFoundError:
    get_history_detail = None

import src.auth as auth
from src.analyzer import AnalysisResult
from src.config import Config
from src.repositories.persona_repo import PersonaReviewSnapshotRepository
from src.storage import AnalysisHistory, DatabaseManager


class HistoryDetailTraderReviewTestCase(unittest.TestCase):

    def setUp(self) -> None:
        if get_history_detail is None:
            self.skipTest("fastapi is not installed in this test environment")
        auth._auth_enabled = False
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "trader_review.db")
        os.environ["DATABASE_PATH"] = self._db_path
        # Ensure the loader can resolve a default account via env var.
        self._prev_account = os.environ.get("PERSONA_DEFAULT_ACCOUNT_ID")
        os.environ["PERSONA_DEFAULT_ACCOUNT_ID"] = "1"

        Config._instance = None
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()
        if self._prev_account is None:
            os.environ.pop("PERSONA_DEFAULT_ACCOUNT_ID", None)
        else:
            os.environ["PERSONA_DEFAULT_ACCOUNT_ID"] = self._prev_account

    def _save_record(self, query_id: str = "qid-persona") -> int:
        result = AnalysisResult(
            code="MU",
            name="Micron",
            sentiment_score=70,
            trend_prediction="看多",
            operation_advice="持有",
            analysis_summary="技术面强势",
        )
        saved = self.db.save_analysis_history(
            result=result, query_id=query_id, report_type="simple",
            news_content=None, context_snapshot=None, save_snapshot=False,
        )
        self.assertEqual(saved, 1)
        with self.db.get_session() as session:
            row = (
                session.query(AnalysisHistory)
                .filter(AnalysisHistory.query_id == query_id)
                .first()
            )
            return row.id

    def test_response_includes_trader_review_when_snapshot_exists(self) -> None:
        record_id = self._save_record()

        repo = PersonaReviewSnapshotRepository(self.db)
        repo.persist(
            account_id=1,
            review={
                "verdict_one_line": "整体偏多但 MU 已透支",
                "current_portfolio_review": "组合集中度偏高",
                "per_stock_reviews": [
                    {"code": "MU", "review": "止盈过早", "agreement_level": "neutral"},
                ],
                "recent_trades_review": [],
                "style_summary_this_period": "FOMO 倾向中等",
                "advice": "下次开仓前算一遍 R:R",
                "dissent": "我不同意你重仓 MU",
                "cool_down_mode": False,
            },
            validation={"is_valid": True, "violations": []},
            cool_down_required=False,
            scope="daily",
        )

        report = get_history_detail(str(record_id), db_manager=self.db)
        section = report.trader_review
        self.assertIsNotNone(section, "trader_review must be populated when a snapshot exists")
        self.assertEqual(section.review.verdict_one_line, "整体偏多但 MU 已透支")
        self.assertEqual(section.review.dissent, "我不同意你重仓 MU")
        self.assertEqual(len(section.review.per_stock_reviews or []), 1)
        self.assertEqual(section.review.per_stock_reviews[0].code, "MU")
        self.assertTrue(section.validation.is_valid)
        self.assertEqual(section.cool_down_required, False)

    def test_response_omits_trader_review_when_no_snapshot(self) -> None:
        """Without a snapshot the response must keep the old shape (None)."""
        record_id = self._save_record()
        report = get_history_detail(str(record_id), db_manager=self.db)
        self.assertIsNone(report.trader_review)

    def test_response_omits_trader_review_for_old_history_outside_window(self) -> None:
        """A historical report older than the lookup window should not pick
        up today's snapshot."""
        record_id = self._save_record(query_id="old-qid")

        # Backdate the analysis_history row 30 days while keeping a fresh snapshot.
        with self.db.get_session() as session:
            row = session.query(AnalysisHistory).filter(AnalysisHistory.id == record_id).first()
            row.created_at = datetime.now() - timedelta(days=30)
            session.commit()

        repo = PersonaReviewSnapshotRepository(self.db)
        repo.persist(
            account_id=1,
            review={"verdict_one_line": "today only"},
            validation={"is_valid": True, "violations": []},
            cool_down_required=False,
            scope="daily",
        )

        report = get_history_detail(str(record_id), db_manager=self.db)
        self.assertIsNone(
            report.trader_review,
            "30-day-old report must not surface today's persona snapshot",
        )


if __name__ == "__main__":
    unittest.main()
