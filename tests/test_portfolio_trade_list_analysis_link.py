# -*- coding: utf-8 -*-
"""P1-B — portfolio trade list endpoint must surface the analysis link.

PortfolioTrade was given ``analysis_history_id`` / ``analysis_query_id``
columns in M1 (commit 6c25e80), but the trade list serializer never
exposed them. The Web "查看分析" jump cannot work until the schema +
serializer carry them through.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from src.config import Config
from src.storage import DatabaseManager, AnalysisHistory, PortfolioAccount, PortfolioTrade
from src.analyzer import AnalysisResult
from src.services.portfolio_service import PortfolioService
import src.auth as auth


class PortfolioTradeAnalysisLinkTestCase(unittest.TestCase):
    """Covers the M1 columns ride through the list_trades serializer."""

    def setUp(self) -> None:
        auth._auth_enabled = False
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "p1b.db")
        os.environ["DATABASE_PATH"] = self._db_path

        Config._instance = None
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

        # Bootstrap one account so the service can resolve trades.
        with self.db.get_session() as session:
            session.add(PortfolioAccount(
                name="primary", broker="Demo", market="us",
                base_currency="USD", is_active=True,
            ))
            session.commit()
            self.account_id = session.query(PortfolioAccount).first().id

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()

    def _save_analysis(self, *, code: str, query_id: str) -> int:
        result = AnalysisResult(
            code=code, name=code, sentiment_score=70,
            trend_prediction="看多", operation_advice="持有",
            analysis_summary="ok",
        )
        self.db.save_analysis_history(
            result=result, query_id=query_id, report_type="simple",
            news_content=None, context_snapshot=None, save_snapshot=False,
        )
        with self.db.get_session() as session:
            return session.query(AnalysisHistory).filter(
                AnalysisHistory.query_id == query_id,
            ).first().id

    def _insert_trade(self, *, symbol: str, history_id, query_id) -> int:
        """Insert a trade directly so we control linkage state."""
        with self.db.get_session() as session:
            trade = PortfolioTrade(
                account_id=self.account_id,
                symbol=symbol,
                market="us",
                currency="USD",
                trade_date=date(2026, 5, 16),
                side="buy",
                quantity=10,
                price=100.0,
                fee=0.0,
                tax=0.0,
                created_at=datetime.now(),
                analysis_history_id=history_id,
                analysis_query_id=query_id,
            )
            session.add(trade)
            session.commit()
            return int(trade.id)

    def test_serializer_surfaces_analysis_history_id_and_query_id(self) -> None:
        hid = self._save_analysis(code="MU", query_id="qid-mu-1")
        self._insert_trade(symbol="MU", history_id=hid, query_id="qid-mu-1")

        service = PortfolioService()
        page = service.list_trade_events(account_id=self.account_id)
        self.assertEqual(len(page["items"]), 1)
        item = page["items"][0]
        self.assertEqual(item["analysis_history_id"], hid)
        self.assertEqual(item["analysis_query_id"], "qid-mu-1")

    def test_serializer_returns_none_when_trade_has_no_link(self) -> None:
        self._insert_trade(symbol="NVDA", history_id=None, query_id=None)

        service = PortfolioService()
        page = service.list_trade_events(account_id=self.account_id)
        self.assertEqual(len(page["items"]), 1)
        item = page["items"][0]
        self.assertIsNone(item["analysis_history_id"])
        self.assertIsNone(item["analysis_query_id"])

    def test_pydantic_schema_accepts_new_fields(self) -> None:
        """The Pydantic ``PortfolioTradeListItem`` must accept the new
        analysis_history_id / analysis_query_id fields (additive)."""
        from api.v1.schemas.portfolio import PortfolioTradeListItem
        item = PortfolioTradeListItem(
            id=1, account_id=self.account_id, symbol="MU", market="us",
            currency="USD", trade_date="2026-05-16", side="buy",
            quantity=10, price=100.0, fee=0.0, tax=0.0,
            analysis_history_id=42, analysis_query_id="qid-x",
        )
        self.assertEqual(item.analysis_history_id, 42)
        self.assertEqual(item.analysis_query_id, "qid-x")


if __name__ == "__main__":
    unittest.main()
