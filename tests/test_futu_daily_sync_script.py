# -*- coding: utf-8 -*-
"""Unit tests for scripts/futu_daily_sync.py.

Covers the anchor-date discovery (so the script never re-pulls the same
window twice), the fail-soft default, and the strict-mode exit code.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from src.config import Config
from src.repositories.portfolio_repo import PortfolioRepository
from src.services.portfolio_futu_sync_service import FUTU_SYNC_TRADE_UID_PREFIX
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager

import scripts.futu_daily_sync as daily_sync


class FutuDailySyncScriptTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "futu_daily_sync.db"
        self.env_path.write_text(
            "\n".join(
                [
                    "STOCK_LIST=AAPL",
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
        self.repo = PortfolioRepository(db_manager=self.db)
        self.service = PortfolioService(repo=self.repo)
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        self.account_id = account["id"]

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def test_latest_seed_trade_date_returns_none_when_no_seed(self) -> None:
        result = daily_sync._latest_seed_trade_date(account_id=self.account_id)
        self.assertIsNone(result)

    def test_latest_seed_trade_date_picks_most_recent_seed(self) -> None:
        self.repo.add_trade(
            account_id=self.account_id,
            trade_uid=f"{FUTU_SYNC_TRADE_UID_PREFIX}:us:AMD",
            symbol="AMD",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 1),
            side="buy",
            quantity=1.0,
            price=200.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.AMD",
            auto_link_analysis=False,
        )
        self.repo.add_trade(
            account_id=self.account_id,
            trade_uid=f"{FUTU_SYNC_TRADE_UID_PREFIX}:us:NVDA",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 5),
            side="buy",
            quantity=2.0,
            price=200.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.NVDA",
            auto_link_analysis=False,
        )

        result = daily_sync._latest_seed_trade_date(account_id=self.account_id)
        self.assertEqual(result, date(2026, 5, 5))

    def test_run_daily_sync_fail_soft_returns_zero(self) -> None:
        # All three sub-steps raise; default mode swallows errors so cron
        # never reports a red build for a transient Futu outage.
        with patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.backfill_trades",
            side_effect=RuntimeError("backfill boom"),
        ), patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.sync_account",
            side_effect=RuntimeError("sync boom"),
        ), patch(
            "scripts.futu_daily_sync.PortfolioService.refresh_fx_rates",
            side_effect=RuntimeError("fx boom"),
        ):
            code = daily_sync.run_daily_sync(
                account_id=self.account_id,
                start=date(2026, 5, 6),
                end=date(2026, 5, 17),
                refresh_fx=True,
                strict=False,
            )
        self.assertEqual(code, 0)

    def test_run_daily_sync_strict_returns_one_on_failure(self) -> None:
        with patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.backfill_trades",
            side_effect=RuntimeError("backfill boom"),
        ), patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.sync_account",
            return_value={
                "seed_trade_count": 0,
                "cash_entry_count": 0,
                "warnings": [],
            },
        ), patch(
            "scripts.futu_daily_sync.PortfolioService.refresh_fx_rates",
            return_value={
                "pair_count": 0,
                "updated_count": 0,
                "stale_count": 0,
                "error_count": 0,
            },
        ):
            code = daily_sync.run_daily_sync(
                account_id=self.account_id,
                start=date(2026, 5, 6),
                end=date(2026, 5, 17),
                refresh_fx=True,
                strict=True,
            )
        self.assertEqual(code, 1)

    def test_run_daily_sync_uses_anchor_when_start_omitted(self) -> None:
        self.repo.add_trade(
            account_id=self.account_id,
            trade_uid=f"{FUTU_SYNC_TRADE_UID_PREFIX}:us:AMD",
            symbol="AMD",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 5),
            side="buy",
            quantity=1.0,
            price=200.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.AMD",
            auto_link_analysis=False,
        )

        seen_starts: list = []

        def _capture(*, account_id: int, start: date, end: date) -> dict:
            seen_starts.append(start)
            return {
                "account_id": account_id,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "fetched_count": 0,
                "inserted_count": 0,
                "duplicate_count": 0,
                "skipped_count": 0,
                "warnings": [],
            }

        with patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.backfill_trades",
            side_effect=_capture,
        ), patch(
            "scripts.futu_daily_sync.PortfolioFutuSyncService.sync_account",
            return_value={"seed_trade_count": 0, "cash_entry_count": 0, "warnings": []},
        ), patch(
            "scripts.futu_daily_sync.PortfolioService.refresh_fx_rates",
            return_value={"pair_count": 0, "updated_count": 0, "stale_count": 0, "error_count": 0},
        ):
            daily_sync.run_daily_sync(
                account_id=self.account_id,
                end=date(2026, 5, 17),
                refresh_fx=True,
                strict=False,
            )

        self.assertEqual(len(seen_starts), 1)
        # Anchor + 1 day: 2026-05-05 + 1 = 2026-05-06.
        self.assertEqual(seen_starts[0], date(2026, 5, 6))


if __name__ == "__main__":
    unittest.main()
