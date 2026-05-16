# -*- coding: utf-8 -*-
"""Unit tests for the Futu real-deal backfill path on PortfolioFutuSyncService.

The historical seed-only sync rewrites a synthetic "buy" each time, so
the trade table never captured real intra-period executions. backfill_trades
plugs that gap by reading Futu history_deal_list_query and writing actual
deals back, deduplicated by deal_id.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import List, Optional
from unittest.mock import patch

from data_provider.futu_fetcher import FutuDeal
from src.config import Config
from src.repositories.portfolio_repo import PortfolioRepository
from src.services.portfolio_futu_sync_service import (
    FUTU_REAL_DEAL_NOTE_PREFIX,
    FUTU_REAL_DEAL_UID_PREFIX,
    PortfolioFutuSyncService,
)
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager, PortfolioTrade
from sqlalchemy import select


class _FakeFetcher:
    """Records connect/close calls and serves a canned deal list."""

    def __init__(self, deals: List[FutuDeal]) -> None:
        self._deals = deals
        self.connect_called = False
        self.close_called = False
        self.last_kwargs: dict = {}

    def connect(self) -> bool:
        self.connect_called = True
        return True

    def get_history_deals(self, *, start: str, end: str, code: str = "") -> List[FutuDeal]:
        self.last_kwargs = {"start": start, "end": end, "code": code}
        return list(self._deals)

    def close(self) -> None:
        self.close_called = True


class PortfolioFutuBackfillTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "futu_backfill.db"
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
        self.portfolio_service = PortfolioService(repo=self.repo)
        self.service = PortfolioFutuSyncService(
            portfolio_service=self.portfolio_service, repo=self.repo, db=self.db
        )
        account = self.portfolio_service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        self.account_id = account["id"]

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _run_backfill(
        self,
        deals: List[FutuDeal],
        start: Optional[date] = None,
        end: Optional[date] = None,
    ) -> dict:
        fake = _FakeFetcher(deals)
        with patch(
            "src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True
        ), patch(
            "src.services.portfolio_futu_sync_service.get_futu_fetcher",
            return_value=fake,
        ):
            return self.service.backfill_trades(
                account_id=self.account_id,
                start=start or date(2026, 5, 6),
                end=end or date(2026, 5, 17),
            )

    def _list_real_deal_trades(self) -> List[PortfolioTrade]:
        with self.db.get_session() as session:
            rows = (
                session.execute(
                    select(PortfolioTrade).where(
                        PortfolioTrade.account_id == self.account_id
                    )
                )
                .scalars()
                .all()
            )
        return [
            row
            for row in rows
            if str(getattr(row, "trade_uid", "") or "").startswith(
                FUTU_REAL_DEAL_UID_PREFIX
            )
        ]

    def test_backfill_inserts_buy_and_sell_real_deals(self) -> None:
        deals = [
            FutuDeal(
                deal_id="A1",
                code="US.AMD",
                stock_name="AMD",
                deal_market="US",
                qty=10.0,
                price=250.0,
                trd_side="BUY",
                create_time="2026-05-08 22:31:55",
            ),
            FutuDeal(
                deal_id="A2",
                code="HK.00700",
                stock_name="Tencent",
                deal_market="HK",
                qty=5.0,
                price=320.0,
                trd_side="SELL",
                create_time="2026-05-10 10:01:02",
            ),
        ]

        # Seed an HK position so the SELL has lots to consume; otherwise
        # the replay layer would oversell. The seed itself is the existing
        # futu_sync_seed:trade pattern we leave untouched.
        self.repo.add_trade(
            account_id=self.account_id,
            trade_uid="futu_sync_seed:trade:hk:HK00700",
            symbol="HK00700",
            market="hk",
            currency="HKD",
            trade_date=date(2026, 5, 5),
            side="buy",
            quantity=100.0,
            price=300.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:HK.00700",
            auto_link_analysis=False,
        )

        result = self._run_backfill(deals)

        self.assertEqual(result["inserted_count"], 2)
        self.assertEqual(result["duplicate_count"], 0)
        self.assertEqual(result["skipped_count"], 0)
        real_trades = self._list_real_deal_trades()
        self.assertEqual(len(real_trades), 2)
        symbols = {row.symbol for row in real_trades}
        self.assertEqual(symbols, {"AMD", "HK00700"})
        sides = {row.side for row in real_trades}
        self.assertEqual(sides, {"buy", "sell"})
        # Both flow through the futu_real namespace; never collide with seed.
        for row in real_trades:
            self.assertTrue(row.trade_uid.startswith(FUTU_REAL_DEAL_UID_PREFIX))
            self.assertTrue(str(row.note or "").startswith(FUTU_REAL_DEAL_NOTE_PREFIX))

    def test_backfill_is_idempotent_via_deal_id(self) -> None:
        deals = [
            FutuDeal(
                deal_id="B1",
                code="US.AMD",
                stock_name="AMD",
                deal_market="US",
                qty=10.0,
                price=250.0,
                trd_side="BUY",
                create_time="2026-05-08 22:31:55",
            ),
        ]

        first = self._run_backfill(deals)
        second = self._run_backfill(deals)

        self.assertEqual(first["inserted_count"], 1)
        self.assertEqual(first["duplicate_count"], 0)
        self.assertEqual(second["inserted_count"], 0)
        self.assertEqual(second["duplicate_count"], 1)
        self.assertEqual(len(self._list_real_deal_trades()), 1)

    def test_backfill_skips_unsupported_markets(self) -> None:
        deals = [
            FutuDeal(
                deal_id="C1",
                code="JP.7203",
                stock_name="Toyota",
                deal_market="JP",
                qty=10.0,
                price=2500.0,
                trd_side="BUY",
                create_time="2026-05-09 10:00:00",
            ),
            FutuDeal(
                deal_id="C2",
                code="US.NVDA",
                stock_name="NVIDIA",
                deal_market="US",
                qty=1.0,
                price=900.0,
                trd_side="BUY",
                create_time="2026-05-09 11:00:00",
            ),
        ]

        result = self._run_backfill(deals)

        self.assertEqual(result["inserted_count"], 1)
        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(len(self._list_real_deal_trades()), 1)
        self.assertEqual(self._list_real_deal_trades()[0].symbol, "NVDA")

    def test_backfill_skips_zero_qty_or_price(self) -> None:
        deals = [
            FutuDeal(
                deal_id="D1",
                code="US.AMD",
                stock_name="AMD",
                deal_market="US",
                qty=0.0,
                price=250.0,
                trd_side="BUY",
                create_time="2026-05-08 22:31:55",
            ),
            FutuDeal(
                deal_id="D2",
                code="US.AMD",
                stock_name="AMD",
                deal_market="US",
                qty=5.0,
                price=0.0,
                trd_side="BUY",
                create_time="2026-05-08 22:31:55",
            ),
        ]

        result = self._run_backfill(deals)

        self.assertEqual(result["inserted_count"], 0)
        self.assertEqual(result["skipped_count"], 2)
        self.assertEqual(len(self._list_real_deal_trades()), 0)

    def test_backfill_returns_zero_when_empty(self) -> None:
        result = self._run_backfill([])

        self.assertEqual(result["inserted_count"], 0)
        self.assertEqual(result["duplicate_count"], 0)
        self.assertEqual(result["skipped_count"], 0)

    def test_sync_account_tolerates_existing_real_deal_trades(self) -> None:
        """After backfill_trades runs, the regular sync_account snapshot pass
        must still succeed — real-deal rows are sibling data, not foreign
        manual events that should block the seed-managed account.
        """
        deals = [
            FutuDeal(
                deal_id="E1",
                code="US.AMD",
                stock_name="AMD",
                deal_market="US",
                qty=2.0,
                price=420.0,
                trd_side="BUY",
                create_time="2026-05-12 22:30:00",
            ),
        ]
        self._run_backfill(deals)
        self.assertEqual(len(self._list_real_deal_trades()), 1)

        # Now feed sync_account a Futu snapshot with a different position.
        class _FakePosition:
            def __init__(self, code, simple_code, market, qty, cost_price, current_price):
                self.code = code
                self.simple_code = simple_code
                self.market = market
                self.qty = qty
                self.cost_price = cost_price
                self.current_price = current_price
                self.position_side = "LONG"

        positions = [
            _FakePosition(
                code="US.NVDA",
                simple_code="NVDA",
                market="US",
                qty=3.0,
                cost_price=210.0,
                current_price=225.0,
            )
        ]
        account_info = {
            "currency": "HKD",
            "summary_currency": "HKD",
            "cash": 50_000.0,
            "frozen_cash": 0.0,
            "avl_withdrawal_cash": 50_000.0,
            "power": 50_000.0,
            "total_assets": None,
            "market_val": None,
        }
        with patch.object(
            PortfolioFutuSyncService,
            "_load_futu_snapshot",
            return_value=(positions, account_info),
        ):
            result = self.service.sync_account(account_id=self.account_id, as_of=date.today())

        self.assertEqual(result["seed_trade_count"], 1)
        # The pre-existing real-deal trade must remain in place even after a
        # fresh sync re-seeds the snapshot.
        self.assertEqual(len(self._list_real_deal_trades()), 1)


if __name__ == "__main__":
    unittest.main()
