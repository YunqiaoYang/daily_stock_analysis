# -*- coding: utf-8 -*-
"""Unit tests for portfolio replay service (P0 PR1 scope)."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from sqlalchemy.exc import OperationalError
from sqlalchemy import select

from data_provider.futu_fetcher import FutuPosition
from src.config import Config
from src.repositories.portfolio_repo import PortfolioBusyError, PortfolioRepository
from src.services.portfolio_futu_sync_service import PortfolioFutuSyncService
from src.services.portfolio_service import PortfolioConflictError, PortfolioOversellError, PortfolioService
from src.storage import (
    DatabaseManager,
    PortfolioDailySnapshot,
    PortfolioPosition,
    PortfolioPositionLot,
    PortfolioQuoteCache,
    PortfolioTrade,
    StockDaily,
)


class _Date20260105(date):
    @classmethod
    def today(cls):
        return cls(2026, 1, 5)


class _Date20260106(date):
    @classmethod
    def today(cls):
        return cls(2026, 1, 6)


class PortfolioServiceTestCase(unittest.TestCase):
    """Portfolio service replay tests for FIFO/AVG and corporate actions."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "portfolio_test.db"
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

    def _save_close(self, symbol: str, on_date: date, close: float) -> None:
        df = pd.DataFrame(
            [
                {
                    "date": on_date,
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "volume": 1.0,
                    "amount": close,
                    "pct_chg": 0.0,
                }
            ]
        )
        self.db.save_daily_data(df, code=symbol, data_source="unit-test")

    def test_snapshot_fifo_vs_avg_on_partial_sell(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=100000,
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=100,
            price=10,
            fee=10,
            tax=0,
            market="cn",
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 3),
            side="buy",
            quantity=100,
            price=20,
            fee=10,
            tax=0,
            market="cn",
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 4),
            side="sell",
            quantity=150,
            price=30,
            fee=10,
            tax=5,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 5), 25)

        fifo = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 5), cost_method="fifo")
        avg = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 5), cost_method="avg")

        fifo_acc = fifo["accounts"][0]
        avg_acc = avg["accounts"][0]
        self.assertAlmostEqual(fifo_acc["total_equity"], avg_acc["total_equity"], places=6)

        self.assertAlmostEqual(fifo_acc["realized_pnl"], 2470.0, places=6)
        self.assertAlmostEqual(avg_acc["realized_pnl"], 2220.0, places=6)
        self.assertAlmostEqual(fifo_acc["unrealized_pnl"], 245.0, places=6)
        self.assertAlmostEqual(avg_acc["unrealized_pnl"], 495.0, places=6)

        self.assertEqual(len(fifo_acc["positions"]), 1)
        self.assertEqual(len(avg_acc["positions"]), 1)
        self.assertAlmostEqual(fifo_acc["positions"][0]["quantity"], 50.0, places=6)
        self.assertAlmostEqual(avg_acc["positions"][0]["quantity"], 50.0, places=6)

    def test_corporate_actions_dividend_and_split(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=10000,
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=100,
            price=10,
            fee=0,
            tax=0,
            market="cn",
            currency="CNY",
        )
        self.service.record_corporate_action(
            account_id=aid,
            symbol="600519",
            effective_date=date(2026, 1, 3),
            action_type="cash_dividend",
            market="cn",
            currency="CNY",
            cash_dividend_per_share=1.0,
        )
        self.service.record_corporate_action(
            account_id=aid,
            symbol="600519",
            effective_date=date(2026, 1, 4),
            action_type="split_adjustment",
            market="cn",
            currency="CNY",
            split_ratio=2.0,
        )
        self._save_close("600519", date(2026, 1, 5), 6.0)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 5), cost_method="fifo")
        acc = snapshot["accounts"][0]
        pos = acc["positions"][0]

        self.assertAlmostEqual(acc["total_cash"], 9100.0, places=6)
        self.assertAlmostEqual(acc["total_market_value"], 1200.0, places=6)
        self.assertAlmostEqual(acc["total_equity"], 10300.0, places=6)
        self.assertAlmostEqual(pos["quantity"], 200.0, places=6)
        self.assertAlmostEqual(pos["avg_cost"], 5.0, places=6)

    def test_same_day_dividend_processed_before_trade(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=2000,
            currency="CNY",
        )
        self.service.record_corporate_action(
            account_id=aid,
            symbol="600519",
            effective_date=date(2026, 1, 2),
            action_type="cash_dividend",
            market="cn",
            currency="CNY",
            cash_dividend_per_share=1.0,
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=100,
            price=10,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 2), 10.0)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 2), cost_method="fifo")
        acc = snapshot["accounts"][0]

        self.assertAlmostEqual(acc["total_cash"], 1000.0, places=6)
        self.assertAlmostEqual(acc["total_market_value"], 1000.0, places=6)
        self.assertAlmostEqual(acc["total_equity"], 2000.0, places=6)

    def test_same_day_split_processed_before_trade(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=2000,
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 1),
            side="buy",
            quantity=100,
            price=10,
            market="cn",
            currency="CNY",
        )
        self.service.record_corporate_action(
            account_id=aid,
            symbol="600519",
            effective_date=date(2026, 1, 2),
            action_type="split_adjustment",
            market="cn",
            currency="CNY",
            split_ratio=2.0,
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="sell",
            quantity=100,
            price=6,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 2), 6.0)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 2), cost_method="fifo")
        acc = snapshot["accounts"][0]
        pos = acc["positions"][0]

        self.assertAlmostEqual(acc["realized_pnl"], 100.0, places=6)
        self.assertAlmostEqual(acc["total_cash"], 1600.0, places=6)
        self.assertAlmostEqual(pos["quantity"], 100.0, places=6)
        self.assertAlmostEqual(pos["avg_cost"], 5.0, places=6)

    def test_sell_oversell_rejected_before_write(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=10,
            market="cn",
            currency="CNY",
        )

        with self.assertRaises(PortfolioOversellError):
            self.service.record_trade(
                account_id=aid,
                symbol="600519",
                trade_date=date(2026, 1, 3),
                side="sell",
                quantity=20,
                price=11,
                market="cn",
                currency="CNY",
            )

        trades = self.service.list_trade_events(account_id=aid, page=1, page_size=20)
        self.assertEqual(len(trades["items"]), 1)
        self.assertEqual(trades["items"][0]["side"], "buy")

    def test_duplicate_full_close_sell_keeps_conflict_semantics(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 1),
            side="buy",
            quantity=10,
            price=10,
            market="cn",
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="sell",
            quantity=10,
            price=11,
            market="cn",
            currency="CNY",
            trade_uid="sell-full-close-1",
        )

        with self.assertRaises(PortfolioConflictError) as ctx:
            self.service.record_trade(
                account_id=aid,
                symbol="600519",
                trade_date=date(2026, 1, 2),
                side="sell",
                quantity=10,
                price=11,
                market="cn",
                currency="CNY",
                trade_uid="sell-full-close-1",
            )

        self.assertIn("Duplicate trade_uid", str(ctx.exception))

    def test_backdated_trade_write_invalidates_future_cache(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=10000,
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 3),
            side="buy",
            quantity=10,
            price=100,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 3), 100.0)
        self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 3), cost_method="fifo")

        with self.db.get_session() as session:
            snapshot_count = session.execute(
                select(PortfolioDailySnapshot).where(PortfolioDailySnapshot.account_id == aid)
            ).scalars().all()
            position_count = session.execute(
                select(PortfolioPosition).where(PortfolioPosition.account_id == aid)
            ).scalars().all()
            lot_count = session.execute(
                select(PortfolioPositionLot).where(PortfolioPositionLot.account_id == aid)
            ).scalars().all()
        self.assertEqual(len(snapshot_count), 1)
        self.assertEqual(len(position_count), 1)
        self.assertEqual(len(lot_count), 1)

        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=5,
            price=80,
            market="cn",
            currency="CNY",
        )

        with self.db.get_session() as session:
            snapshot_rows = session.execute(
                select(PortfolioDailySnapshot).where(PortfolioDailySnapshot.account_id == aid)
            ).scalars().all()
            position_rows = session.execute(
                select(PortfolioPosition).where(PortfolioPosition.account_id == aid)
            ).scalars().all()
            lot_rows = session.execute(
                select(PortfolioPositionLot).where(PortfolioPositionLot.account_id == aid)
            ).scalars().all()
        self.assertEqual(len(snapshot_rows), 0)
        self.assertEqual(len(position_rows), 0)
        self.assertEqual(len(lot_rows), 0)

    def test_delete_trade_invalidates_cache_and_removes_source_event(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=10000,
            currency="CNY",
        )
        trade = self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=100,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 2), 100.0)
        self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 2), cost_method="fifo")

        self.assertTrue(self.service.delete_trade_event(trade["id"]))

        with self.db.get_session() as session:
            trade_rows = session.execute(
                select(PortfolioTrade).where(PortfolioTrade.account_id == aid)
            ).scalars().all()
            snapshot_rows = session.execute(
                select(PortfolioDailySnapshot).where(PortfolioDailySnapshot.account_id == aid)
            ).scalars().all()
            lot_rows = session.execute(
                select(PortfolioPositionLot).where(PortfolioPositionLot.account_id == aid)
            ).scalars().all()
        self.assertEqual(len(trade_rows), 0)
        self.assertEqual(len(snapshot_rows), 0)
        self.assertEqual(len(lot_rows), 0)

    def test_concurrent_sell_race_allows_only_one_write(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 1),
            side="buy",
            quantity=10,
            price=10,
            market="cn",
            currency="CNY",
        )

        barrier = threading.Barrier(3)
        results: list[str] = []
        errors: list[Exception] = []

        def _worker(uid: str) -> None:
            svc = PortfolioService()
            barrier.wait()
            try:
                svc.record_trade(
                    account_id=aid,
                    symbol="600519",
                    trade_date=date(2026, 1, 2),
                    side="sell",
                    quantity=10,
                    price=11,
                    market="cn",
                    currency="CNY",
                    trade_uid=uid,
                )
                results.append(uid)
            except Exception as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        threads = [
            threading.Thread(target=_worker, args=(f"sell-race-{idx}",), daemon=True)
            for idx in range(2)
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], PortfolioOversellError)

        trades = self.service.list_trade_events(account_id=aid, page=1, page_size=20)
        sell_count = sum(1 for item in trades["items"] if item["side"] == "sell")
        self.assertEqual(sell_count, 1)

    def test_concurrent_duplicate_full_close_sell_keeps_conflict_semantics(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 1),
            side="buy",
            quantity=10,
            price=10,
            market="cn",
            currency="CNY",
        )

        barrier = threading.Barrier(3)
        results: list[str] = []
        errors: list[Exception] = []

        def _worker() -> None:
            svc = PortfolioService()
            barrier.wait()
            try:
                svc.record_trade(
                    account_id=aid,
                    symbol="600519",
                    trade_date=date(2026, 1, 2),
                    side="sell",
                    quantity=10,
                    price=11,
                    market="cn",
                    currency="CNY",
                    trade_uid="dup-race-sell-1",
                )
                results.append("ok")
            except Exception as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        threads = [threading.Thread(target=_worker, daemon=True) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], PortfolioConflictError)
        self.assertIn("Duplicate trade_uid", str(errors[0]))

    def test_futu_seed_sync_replaces_existing_seed_events_and_updates_snapshot(self) -> None:
        class _FakeFetcher:
            def __init__(self, positions, account_info):
                self._positions = positions
                self._account_info = account_info

            def connect(self):
                return True

            def get_positions(self):
                return list(self._positions)

            def get_account_info(self):
                return dict(self._account_info)

            def close(self):
                return None

        account = self.service.create_account(name="Futu US", broker="futu", market="us", base_currency="USD")
        aid = account["id"]
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)
        self._save_close("AAPL", date(2026, 1, 5), 108.0)

        first_fetcher = _FakeFetcher(
            positions=[
                FutuPosition(
                    code="US.AAPL",
                    stock_name="Apple",
                    qty=2.0,
                    can_sell_qty=2.0,
                    cost_price=100.0,
                    market_val=220.0,
                    pl_ratio=10.0,
                    pl_val=20.0,
                    today_pl_val=5.0,
                    current_price=110.0,
                    position_side="LONG",
                ),
            ],
            account_info={
                "cash": 500.0,
                "currency": "USD",
                "total_assets": 720.0,
                "market_val": 220.0,
            },
        )
        second_fetcher = _FakeFetcher(
            positions=[
                FutuPosition(
                    code="US.AAPL",
                    stock_name="Apple",
                    qty=3.0,
                    can_sell_qty=3.0,
                    cost_price=105.0,
                    market_val=360.0,
                    pl_ratio=14.0,
                    pl_val=45.0,
                    today_pl_val=8.0,
                    current_price=120.0,
                    position_side="LONG",
                ),
            ],
            account_info={
                "cash": 200.0,
                "currency": "USD",
                "total_assets": 560.0,
                "market_val": 360.0,
            },
        )

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", side_effect=[first_fetcher, second_fetcher]):
                with patch("src.services.portfolio_futu_sync_service.date", _Date20260105):
                    first = sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 5))
                self.assertEqual(first["seed_trade_count"], 1)
                self.assertEqual(first["cash_amount"], 500.0)
                snapshot_first = self.service.get_portfolio_snapshot(
                    account_id=aid,
                    as_of=date(2026, 1, 5),
                    cost_method="fifo",
                )
                first_account = snapshot_first["accounts"][0]
                self.assertAlmostEqual(first_account["total_cash"], 500.0, places=6)
                self.assertAlmostEqual(first_account["total_market_value"], 216.0, places=6)
                self.assertAlmostEqual(first_account["total_equity"], 716.0, places=6)
                self.assertAlmostEqual(first_account["positions"][0]["last_price"], 108.0, places=6)

                with patch("src.services.portfolio_futu_sync_service.date", _Date20260106):
                    second = sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 6))
                self.assertEqual(second["removed_trade_count"], 1)
                self.assertEqual(second["removed_cash_count"], 1)
                self.assertEqual(second["seed_trade_count"], 1)

        trades = self.service.list_trade_events(account_id=aid, page=1, page_size=20)
        cash = self.service.list_cash_ledger_events(account_id=aid, page=1, page_size=20)
        self.assertEqual(trades["total"], 1)
        self.assertEqual(cash["total"], 1)

        snapshot_second = self.service.get_portfolio_snapshot(
            account_id=aid,
            as_of=date(2026, 1, 6),
            cost_method="fifo",
        )
        second_account = snapshot_second["accounts"][0]
        self.assertAlmostEqual(second_account["total_cash"], 200.0, places=6)
        self.assertAlmostEqual(second_account["total_market_value"], 360.0, places=6)
        self.assertAlmostEqual(second_account["total_equity"], 560.0, places=6)
        self.assertAlmostEqual(second_account["positions"][0]["quantity"], 3.0, places=6)
        self.assertAlmostEqual(second_account["positions"][0]["last_price"], 120.0, places=6)

        with self.db.get_session() as session:
            stock_daily = session.execute(
                select(StockDaily).where(
                    StockDaily.code == "AAPL",
                    StockDaily.date == date(2026, 1, 5),
                )
            ).scalar_one()
            quote_rows = session.execute(
                select(PortfolioQuoteCache)
                .where(PortfolioQuoteCache.symbol == "AAPL")
                .order_by(PortfolioQuoteCache.quote_date.asc())
            ).scalars().all()

        self.assertAlmostEqual(float(stock_daily.close), 108.0, places=6)
        self.assertEqual(len(quote_rows), 2)
        self.assertEqual(quote_rows[0].quote_date, date(2026, 1, 5))
        self.assertAlmostEqual(float(quote_rows[0].close), 110.0, places=6)
        self.assertEqual(quote_rows[1].quote_date, date(2026, 1, 6))
        self.assertAlmostEqual(float(quote_rows[1].close), 120.0, places=6)

        repo = PortfolioRepository(db_manager=self.db)
        self.assertAlmostEqual(repo.get_latest_close("AAPL", date(2026, 1, 5)), 108.0, places=6)
        self.assertAlmostEqual(repo.get_latest_close("AAPL", date(2026, 1, 6)), 120.0, places=6)

    def test_futu_seed_sync_fails_without_clearing_seed_events_when_position_query_fails(self) -> None:
        class _PositionQueryFailedFetcher:
            last_positions_error = None

            def connect(self):
                return True

            def get_positions(self):
                self.last_positions_error = "position_list_query failed: timeout"
                return []

            def get_account_info(self):
                return {"cash": 100.0, "currency": "USD", "total_assets": 100.0, "market_val": 0.0}

            def close(self):
                return None

        account = self.service.create_account(name="Futu US", broker="futu", market="us", base_currency="USD")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="AAPL",
            trade_date=date(2026, 1, 5),
            side="buy",
            quantity=2.0,
            price=100.0,
            market="us",
            currency="USD",
            trade_uid="futu_sync_seed:trade:us:AAPL",
            note="futu_sync_seed:position:US.AAPL",
        )
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", return_value=_PositionQueryFailedFetcher()):
                with patch("src.services.portfolio_futu_sync_service.date", _Date20260105):
                    with self.assertRaisesRegex(ValueError, "Futu 持仓查询失败"):
                        sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 5))

        trades = self.service.list_trade_events(account_id=aid, page=1, page_size=20)
        self.assertEqual(trades["total"], 1)

    def test_futu_seed_sync_passes_trade_env_and_security_firm_to_fetcher(self) -> None:
        class _FakeFetcher:
            last_positions_error = None

            def connect(self):
                return True

            def get_positions(self):
                return []

            def get_account_info(self):
                return {"cash": 100.0, "currency": "USD", "total_assets": 100.0, "market_val": 0.0}

            def close(self):
                return None

        config = SimpleNamespace(
            futu_host="127.0.0.9",
            futu_port=2222,
            futu_trade_pwd="pwd",
            futu_market="US",
            futu_trade_env="SIMULATE",
            futu_security_firm="FUTUSECURITIES",
        )
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_config", return_value=config):
                with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", return_value=_FakeFetcher()) as mock_get_fetcher:
                    sync_service._load_futu_snapshot()

        mock_get_fetcher.assert_called_once_with(
            host="127.0.0.9",
            port=2222,
            trade_password="pwd",
            market="US",
            trade_env="SIMULATE",
            security_firm="FUTUSECURITIES",
        )

    def test_futu_seed_sync_supports_multi_currency_cash_items(self) -> None:
        class _FakeFetcher:
            def connect(self):
                return True

            def get_positions(self):
                return [
                    FutuPosition(
                        code="US.AAPL",
                        stock_name="Apple",
                        qty=1.0,
                        can_sell_qty=1.0,
                        cost_price=100.0,
                        market_val=120.0,
                        pl_ratio=20.0,
                        pl_val=20.0,
                        today_pl_val=5.0,
                        current_price=120.0,
                        position_side="LONG",
                    ),
                ]

            def get_account_info(self):
                return {
                    "total_assets": 1370.0,
                    "market_val": 840.0,
                    "currency": "MULTI",
                    "summary_currency": "CNY",
                    "cash_items": [
                        {
                            "currency": "USD",
                            "cash": 50.0,
                            "frozen_cash": 0.0,
                            "avl_withdrawal_cash": 50.0,
                            "power": 50.0,
                        },
                        {
                            "currency": "HKD",
                            "cash": 200.0,
                            "frozen_cash": 0.0,
                            "avl_withdrawal_cash": 200.0,
                            "power": 200.0,
                        },
                    ],
                }

            def close(self):
                return None

        account = self.service.create_account(name="Futu Multi", broker="futu", market="us", base_currency="CNY")
        aid = account["id"]
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)
        repo = PortfolioRepository(db_manager=self.db)
        repo.save_fx_rate(from_currency="USD", to_currency="CNY", rate_date=date(2026, 1, 5), rate=7.0)
        repo.save_fx_rate(from_currency="HKD", to_currency="CNY", rate_date=date(2026, 1, 5), rate=0.9)

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", return_value=_FakeFetcher()):
                with patch("src.services.portfolio_futu_sync_service.date", _Date20260105):
                    result = sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 5))

        self.assertEqual(result["cash_entry_count"], 2)
        self.assertEqual(len(result["cash_items"]), 2)
        self.assertEqual(result["summary_currency"], "CNY")

        snapshot = self.service.get_portfolio_snapshot(
            account_id=aid,
            as_of=date(2026, 1, 5),
            cost_method="fifo",
        )
        account_snapshot = snapshot["accounts"][0]
        self.assertAlmostEqual(account_snapshot["total_cash"], 530.0, places=6)
        self.assertAlmostEqual(account_snapshot["total_market_value"], 840.0, places=6)
        self.assertAlmostEqual(account_snapshot["total_equity"], 1370.0, places=6)

        cash_rows = self.service.list_cash_ledger_events(account_id=aid, page=1, page_size=20)
        self.assertEqual(cash_rows["total"], 2)

    def test_futu_seed_sync_keeps_ambiguous_multi_currency_totals_as_none(self) -> None:
        class _FakeFetcher:
            def connect(self):
                return True

            def get_positions(self):
                return []

            def get_account_info(self):
                return {
                    "total_assets": None,
                    "market_val": None,
                    "currency": "MULTI",
                    "summary_currency": None,
                    "cash_items": [
                        {
                            "currency": "USD",
                            "cash": 50.0,
                            "frozen_cash": 0.0,
                            "avl_withdrawal_cash": 50.0,
                            "power": 50.0,
                        },
                        {
                            "currency": "HKD",
                            "cash": 200.0,
                            "frozen_cash": 0.0,
                            "avl_withdrawal_cash": 200.0,
                            "power": 200.0,
                        },
                    ],
                }

            def close(self):
                return None

        account = self.service.create_account(name="Futu Multi Raw", broker="futu", market="us", base_currency="USD")
        aid = account["id"]
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", return_value=_FakeFetcher()):
                with patch("src.services.portfolio_futu_sync_service.date", _Date20260105):
                    result = sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 5))

        self.assertIsNone(result["total_assets"])
        self.assertIsNone(result["market_val"])
        self.assertEqual(len(result["cash_items"]), 2)

    def test_single_account_aggregate_snapshot_uses_account_base_currency(self) -> None:
        account = self.service.create_account(name="US Main", broker="Demo", market="us", base_currency="USD")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=2000.0,
            currency="USD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="AAPL",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=100.0,
            market="us",
            currency="USD",
        )
        self._save_close("AAPL", date(2026, 1, 5), 120.0)

        snapshot = self.service.get_portfolio_snapshot(as_of=date(2026, 1, 5), cost_method="fifo")

        self.assertEqual(snapshot["currency"], "USD")
        self.assertAlmostEqual(snapshot["total_cash"], 1000.0, places=6)
        self.assertAlmostEqual(snapshot["total_market_value"], 1200.0, places=6)
        self.assertAlmostEqual(snapshot["total_equity"], 2200.0, places=6)

    def test_position_base_valuation_flags_unreliable_when_fx_pair_is_missing(self) -> None:
        account = self.service.create_account(name="US HKD", broker="Demo", market="us", base_currency="HKD")
        aid = account["id"]

        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=1000.0,
            currency="USD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="AAPL",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=2,
            price=180.0,
            market="us",
            currency="USD",
        )
        self._save_close("AAPL", date(2026, 1, 5), 201.39)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 5), cost_method="fifo")

        account_snapshot = snapshot["accounts"][0]
        position = account_snapshot["positions"][0]
        self.assertTrue(account_snapshot["fx_stale"])
        self.assertFalse(position["market_value_base_reliable"])
        self.assertFalse(position["unrealized_pnl_base_reliable"])
        self.assertAlmostEqual(position["market_value_base"], 402.78, places=6)

    def test_futu_seed_sync_rejects_accounts_with_manual_events(self) -> None:
        class _FakeFetcher:
            def connect(self):
                return True

            def get_positions(self):
                return []

            def get_account_info(self):
                return {"cash": 100.0, "currency": "USD", "total_assets": 100.0, "market_val": 0.0}

            def close(self):
                return None

        account = self.service.create_account(name="Mixed", broker="Demo", market="us", base_currency="USD")
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=1000.0,
            currency="USD",
            note="manual_seed",
        )
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)

        with patch("src.services.portfolio_futu_sync_service.FUTU_AVAILABLE", True):
            with patch("src.services.portfolio_futu_sync_service.get_futu_fetcher", return_value=_FakeFetcher()):
                with patch("src.services.portfolio_futu_sync_service.date", _Date20260105):
                    with self.assertRaises(PortfolioConflictError):
                        sync_service.sync_account(account_id=aid, as_of=date(2026, 1, 5))

    def test_futu_seed_sync_rejects_backdated_as_of(self) -> None:
        account = self.service.create_account(name="Futu Live", broker="futu", market="us", base_currency="USD")
        sync_service = PortfolioFutuSyncService(portfolio_service=self.service)
        historical_date = date.today() - timedelta(days=1)

        with patch.object(sync_service, "_load_futu_snapshot") as load_snapshot:
            with self.assertRaisesRegex(ValueError, "仅支持当天日期"):
                sync_service.sync_account(account_id=account["id"], as_of=historical_date)

        load_snapshot.assert_not_called()

    def test_portfolio_write_session_maps_sqlite_locked_error(self) -> None:
        repo = PortfolioRepository(db_manager=self.db)
        session = self.db.get_session()
        stmt_exc = OperationalError(
            "BEGIN IMMEDIATE",
            None,
            sqlite3.OperationalError("database is locked"),
        )

        with patch.object(self.db, "get_session", return_value=session):
            with patch.object(
                session.connection(),
                "exec_driver_sql",
                side_effect=stmt_exc,
            ):
                with self.assertRaises(PortfolioBusyError):
                    with repo.portfolio_write_session():
                        pass


if __name__ == "__main__":
    unittest.main()
