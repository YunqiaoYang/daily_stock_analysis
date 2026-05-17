# -*- coding: utf-8 -*-
"""P0-2 (M6): portfolio position enrichment service.

The enrichment service joins each live position with the most recent
analysis_history row for the same normalized symbol so the position
table can display distance-to-stop / distance-to-target / R:R without
making N+1 calls from the browser.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import List

from src.config import Config
from src.services.portfolio_position_enrichment_service import (
    enrich_positions_with_analysis,
)
from src.storage import AnalysisHistory, DatabaseManager


class _EnrichmentTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "enrichment.db"
        self.env_path.write_text(
            "\n".join(
                [
                    "STOCK_LIST=600519",
                    "GEMINI_API_KEY=test",
                    "ADMIN_AUTH_ENABLED=false",
                    f"DATABASE_PATH={self.db_path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        os.environ["ENV_FILE"] = str(self.env_path)
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _save_history(
        self,
        *,
        code: str,
        ideal_buy: float | None = 100.0,
        stop_loss: float | None = 90.0,
        take_profit: float | None = 120.0,
        created_at: datetime | None = None,
    ) -> int:
        row = AnalysisHistory(
            query_id=f"q_{code}_{created_at or datetime.now()}",
            code=code,
            name=code,
            report_type="detailed",
            sentiment_score=70,
            operation_advice="buy",
            trend_prediction="bullish",
            analysis_summary="enrich-test",
            raw_result=json.dumps({}),
            ideal_buy=ideal_buy,
            stop_loss=stop_loss,
            take_profit=take_profit,
            created_at=created_at or datetime.now(),
        )
        with self.db.get_session() as session:
            session.add(row)
            session.flush()
            row_id = row.id
            session.commit()
        return row_id


class EnrichPositionsWithAnalysisTest(_EnrichmentTestBase):
    """5 cases from the M6 spec §2.2."""

    def test_hit_recent_analysis_attaches_levels(self) -> None:
        history_id = self._save_history(code="600519", ideal_buy=1700.0, stop_loss=1650.0, take_profit=1900.0)
        positions = [{"symbol": "600519", "market": "cn", "currency": "CNY", "quantity": 100}]
        enriched = enrich_positions_with_analysis(
            db_manager=self.db,
            account_id=1,
            positions=positions,
            max_age_days=30,
        )
        self.assertEqual(len(enriched), 1)
        row = enriched[0]
        self.assertAlmostEqual(row["ideal_buy"], 1700.0)
        self.assertAlmostEqual(row["stop_loss"], 1650.0)
        self.assertAlmostEqual(row["take_profit"], 1900.0)
        self.assertEqual(row["last_analysis_history_id"], history_id)
        self.assertIsNotNone(row["last_analysis_at"])

    def test_old_analysis_outside_window_is_ignored(self) -> None:
        # 31 days old → outside the 30-day window
        old = datetime.now() - timedelta(days=31)
        self._save_history(code="AAPL", created_at=old)
        positions = [{"symbol": "AAPL", "market": "us", "currency": "USD", "quantity": 10}]
        enriched = enrich_positions_with_analysis(
            db_manager=self.db,
            account_id=1,
            positions=positions,
            max_age_days=30,
        )
        self.assertEqual(len(enriched), 1)
        self.assertIsNone(enriched[0]["ideal_buy"])
        self.assertIsNone(enriched[0]["stop_loss"])
        self.assertIsNone(enriched[0]["take_profit"])
        self.assertIsNone(enriched[0]["last_analysis_history_id"])

    def test_multi_market_symbol_lookup_works_for_us_and_cn(self) -> None:
        self._save_history(code="AAPL", ideal_buy=200.0, stop_loss=180.0, take_profit=240.0)
        self._save_history(code="600519", ideal_buy=1700.0, stop_loss=1600.0, take_profit=1900.0)
        positions = [
            {"symbol": "AAPL", "market": "us", "currency": "USD", "quantity": 10},
            {"symbol": "600519", "market": "cn", "currency": "CNY", "quantity": 100},
        ]
        enriched = enrich_positions_with_analysis(
            db_manager=self.db,
            account_id=1,
            positions=positions,
            max_age_days=30,
        )
        symbols = {row["symbol"]: row for row in enriched}
        self.assertAlmostEqual(symbols["AAPL"]["take_profit"], 240.0)
        self.assertAlmostEqual(symbols["600519"]["take_profit"], 1900.0)

    def test_enrichment_fail_soft_when_db_session_raises(self) -> None:
        """Any unexpected exception from the lookup must leave positions
        unchanged — the snapshot must not blow up just because an analysis
        join failed.
        """

        class _ExplodingDb:
            def get_analysis_history(self, *args, **kwargs):  # noqa: D401
                raise RuntimeError("boom")

        positions = [{"symbol": "AAPL", "market": "us", "currency": "USD", "quantity": 10}]
        enriched = enrich_positions_with_analysis(
            db_manager=_ExplodingDb(),
            account_id=1,
            positions=positions,
            max_age_days=30,
        )
        self.assertEqual(len(enriched), 1)
        self.assertIsNone(enriched[0]["ideal_buy"])
        self.assertIsNone(enriched[0]["stop_loss"])

    def test_missing_fields_in_history_row_are_propagated_as_none(self) -> None:
        # Save a history row that has *some* fields but lacks stop_loss / take_profit.
        self._save_history(code="MU", ideal_buy=80.0, stop_loss=None, take_profit=None)
        positions = [{"symbol": "MU", "market": "us", "currency": "USD", "quantity": 5}]
        enriched = enrich_positions_with_analysis(
            db_manager=self.db,
            account_id=1,
            positions=positions,
            max_age_days=30,
        )
        self.assertAlmostEqual(enriched[0]["ideal_buy"], 80.0)
        self.assertIsNone(enriched[0]["stop_loss"])
        self.assertIsNone(enriched[0]["take_profit"])
        self.assertIsNotNone(enriched[0]["last_analysis_history_id"])


if __name__ == "__main__":
    unittest.main()
