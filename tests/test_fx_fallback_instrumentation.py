# -*- coding: utf-8 -*-
"""P1-3 (M6): FX 1:1 fallback + snapshot metadata observability.

Snapshots that hit the silent 1:1 FX fallback (because the cache lacks
a rate for the pair) used to leak invisibly through the API. After
P1-3:

  * ``_convert_amount`` emits a structured ``fx_fallback_1to1`` log
    line so the path is grep-able.
  * ``get_portfolio_snapshot`` returns a ``metadata`` payload counting
    how many fallbacks fired and which symbols had no price.
"""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.config import Config
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager


class _SnapshotMetadataTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "obs.db"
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
        self.service = PortfolioService()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()


class FxFallbackLogTest(_SnapshotMetadataTestBase):
    def test_convert_amount_emits_fallback_log_line(self) -> None:
        # USD account that aggregates into CNY without any rate stored →
        # _convert_amount must hit the 1:1 fallback path.
        with self.assertLogs("src.services.portfolio_service", level="INFO") as cm:
            value, stale, source = self.service.convert_amount(
                amount=100.0,
                from_currency="USD",
                to_currency="CNY",
                as_of_date=date(2026, 5, 15),
            )
        self.assertEqual(source, "fallback_1_to_1")
        self.assertTrue(stale)
        self.assertEqual(value, 100.0)
        self.assertTrue(
            any("fx_fallback_1to1" in record for record in cm.output),
            cm.output,
        )

    def test_snapshot_metadata_counts_fallbacks_and_missing_prices(self) -> None:
        account = self.service.create_account(
            name="USD",
            broker="Demo",
            market="us",
            base_currency="USD",
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=10_000,
            currency="USD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="AAPL",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=100,
            market="us",
            currency="USD",
        )
        # No close stored → price missing path
        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 5))
        self.assertIn("metadata", snapshot)
        meta = snapshot["metadata"]
        # snapshot currency = USD here (single account), so the aggregate
        # _convert_amount calls hit the identity path and don't fall back.
        # But the price-missing counter must contain AAPL.
        self.assertIn("AAPL", meta["missing_price_symbols"])


class PersonaDegradedLogTest(unittest.TestCase):
    def test_persona_failure_emits_structured_log(self) -> None:
        from unittest.mock import MagicMock, patch
        from src.core.pipeline import compute_and_persist_persona_review

        db = MagicMock()
        with patch(
            "src.services.trader_persona_service.TraderPersonaService",
        ) as svc_cls:
            svc_cls.return_value.run_review.side_effect = RuntimeError("boom")
            with self.assertLogs("src.core.pipeline", level="WARNING") as cm:
                result = compute_and_persist_persona_review(
                    db_manager=db,
                    enabled_override=True,
                    env_enabled=False,
                    account_id=1,
                    scope="daily",
                )
        self.assertIsNone(result)
        self.assertTrue(
            any("persona_status=degraded" in line for line in cm.output),
            cm.output,
        )


if __name__ == "__main__":
    unittest.main()
