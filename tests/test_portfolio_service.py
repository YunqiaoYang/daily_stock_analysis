# -*- coding: utf-8 -*-
"""Unit tests for portfolio replay service (P0 PR1 scope)."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import patch

import pandas as pd
from sqlalchemy.exc import OperationalError
from sqlalchemy import select

from src.config import Config
from src.repositories.portfolio_repo import PortfolioBusyError, PortfolioRepository
from src.services.portfolio_service import _AvgState, PortfolioConflictError, PortfolioOversellError, PortfolioService
from src.storage import DatabaseManager, PortfolioDailySnapshot, PortfolioPosition, PortfolioPositionLot, PortfolioTrade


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

    def _create_account_with_position(
        self,
        *,
        market: str,
        currency: str,
        symbol: str,
        quantity: float = 10.0,
        price: float = 100.0,
        close: Optional[float] = None,
        close_date: Optional[date] = None,
    ) -> int:
        account = self.service.create_account(name=f"{market}-account", broker="Demo", market=market, base_currency=currency)
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=100000,
            currency=currency,
        )
        self.service.record_trade(
            account_id=aid,
            symbol=symbol,
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=quantity,
            price=price,
            market=market,
            currency=currency,
        )
        if close is not None:
            self._save_close(self.service._normalize_symbol(symbol), close_date or date(2026, 1, 3), close)
        return aid

    def test_current_snapshot_uses_realtime_price_when_close_missing(self) -> None:
        today = date.today()
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=today,
            side="buy",
            quantity=10,
            price=100,
            market="cn",
            currency="CNY",
        )

        with patch.object(PortfolioService, "_fetch_realtime_position_price", return_value=(125.0, "unit-test")):
            snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=today, cost_method="fifo")

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertAlmostEqual(pos["last_price"], 125.0, places=6)
        self.assertAlmostEqual(pos["market_value_base"], 1250.0, places=6)
        self.assertAlmostEqual(pos["unrealized_pnl_base"], 250.0, places=6)
        self.assertEqual(pos["price_source"], "realtime_quote")
        self.assertEqual(pos["price_provider"], "unit-test")
        self.assertTrue(pos["price_available"])

    def test_current_snapshot_uses_close_before_realtime_fallback(self) -> None:
        today = date.today()
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=today,
            side="buy",
            quantity=10,
            price=100,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", today, 118.0)

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            side_effect=AssertionError("close price should be used before realtime fallback"),
        ):
            snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=today, cost_method="fifo")

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertAlmostEqual(pos["last_price"], 118.0, places=6)
        self.assertAlmostEqual(pos["market_value_base"], 1180.0, places=6)
        self.assertAlmostEqual(pos["unrealized_pnl_base"], 180.0, places=6)
        self.assertEqual(pos["price_source"], "history_close")
        self.assertTrue(pos["price_available"])

    def test_historical_snapshot_marks_missing_price_without_cost_fallback(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_trade(
            account_id=aid,
            symbol="600519",
            trade_date=date(2026, 1, 1),
            side="buy",
            quantity=10,
            price=100,
            market="cn",
            currency="CNY",
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            side_effect=AssertionError("historical snapshot should not fetch realtime quote"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid,
                as_of=date(2026, 1, 2),
                cost_method="fifo",
            )

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertEqual(pos["last_price"], 0.0)
        self.assertEqual(pos["market_value_base"], 0.0)
        self.assertEqual(pos["unrealized_pnl_base"], 0.0)
        self.assertEqual(pos["price_source"], "missing")
        self.assertFalse(pos["price_available"])
        self.assertTrue(pos["price_stale"])
        self.assertEqual(snapshot["accounts"][0]["total_market_value"], 0.0)
        self.assertEqual(snapshot["accounts"][0]["unrealized_pnl"], 0.0)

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

    def test_snapshot_position_price_metadata_uses_backend_values_for_cn_hk_us(self) -> None:
        for market, currency, symbol, close, expected_symbol in [
            ("cn", "CNY", "600519", 12.5, "600519"),
            ("hk", "HKD", "hk700", 420.0, "HK00700"),
            ("us", "USD", "aapl", 210.0, "AAPL"),
        ]:
            with self.subTest(market=market):
                aid = self._create_account_with_position(market=market, currency=currency, symbol=symbol, close=close)
                position = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 3), cost_method="fifo")["accounts"][0]["positions"][0]

                self.assertEqual(position["symbol"], expected_symbol)
                self.assertEqual(position["price_source"], "history_close")
                self.assertEqual(position["price_date"], "2026-01-03")
                self.assertFalse(position["price_stale"])
                self.assertTrue(position["price_available"])
                self.assertAlmostEqual(position["last_price"], close, places=6)
                self.assertAlmostEqual(position["market_value_base"], close * 10, places=6)
                self.assertAlmostEqual(position["unrealized_pnl_base"], close * 10 - 1000, places=6)
                self.assertAlmostEqual(position["unrealized_pnl_pct"], (close * 10 - 1000) / 1000 * 100, places=6)

    def test_snapshot_marks_stale_close_and_missing_price(self) -> None:
        aid = self._create_account_with_position(
            market="cn",
            currency="CNY",
            symbol="600519",
            close=110,
            close_date=date(2026, 1, 2),
        )
        self.service.record_trade(
            account_id=aid,
            symbol="000001",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=5,
            price=20,
            market="cn",
            currency="CNY",
        )
        self._save_close("600519", date(2026, 1, 2), 110)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 3), cost_method="fifo")
        positions = {item["symbol"]: item for item in snapshot["accounts"][0]["positions"]}

        stale_close = positions["600519"]
        self.assertEqual(stale_close["price_source"], "history_close")
        self.assertEqual(stale_close["price_date"], "2026-01-02")
        self.assertTrue(stale_close["price_stale"])
        self.assertTrue(stale_close["price_available"])
        self.assertAlmostEqual(stale_close["last_price"], 110.0, places=6)
        self.assertAlmostEqual(stale_close["unrealized_pnl_pct"], 10.0, places=6)

        missing = positions["000001"]
        self.assertEqual(missing["price_source"], "missing")
        self.assertIsNone(missing["price_date"])
        self.assertTrue(missing["price_stale"])
        self.assertFalse(missing["price_available"])
        self.assertAlmostEqual(missing["last_price"], 0.0, places=6)
        self.assertAlmostEqual(missing["market_value_base"], 0.0, places=6)
        self.assertAlmostEqual(missing["unrealized_pnl_base"], 0.0, places=6)
        self.assertIsNone(missing["unrealized_pnl_pct"])

    def test_build_positions_handles_zero_cost_without_division(self) -> None:
        account = SimpleNamespace(base_currency="CNY")

        positions, _, _, _, _ = self.service._build_positions(
            account=account,
            as_of_date=date(2026, 1, 3),
            cost_method="avg",
            fifo_lots={},
            avg_state={("AAPL", "us", "USD"): _AvgState(quantity=10.0, total_cost=0.0)},
        )

        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["price_source"], "missing")
        self.assertIsNone(positions[0]["unrealized_pnl_pct"])
        self.assertAlmostEqual(positions[0]["last_price"], 0.0, places=6)

    def test_symbol_filter_matches_legacy_prefix_suffix_variants(self) -> None:
        account = self.service.create_account(name="Legacy", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        for symbol in ["600519", "SH600519", "600519.SH", "600519.SS"]:
            self.service.repo.add_trade(
                account_id=aid,
                trade_uid=None,
                symbol=symbol,
                market="cn",
                currency="CNY",
                trade_date=date(2026, 1, 2),
                side="buy",
                quantity=1,
                price=10,
                fee=0,
                tax=0,
            )

        rows = self.service.list_trade_events(account_id=aid, symbol="600519", page=1, page_size=20)["items"]
        self.assertEqual({row["symbol"] for row in rows}, {"600519", "SH600519", "600519.SH", "600519.SS"})

    def test_symbol_filter_matches_legacy_hk_variants(self) -> None:
        account = self.service.create_account(name="Legacy HK", broker="Demo", market="hk", base_currency="HKD")
        aid = account["id"]
        for symbol in ["HK00700", "HK700", "00700.HK", "700.HK"]:
            self.service.repo.add_trade(
                account_id=aid,
                trade_uid=None,
                symbol=symbol,
                market="hk",
                currency="HKD",
                trade_date=date(2026, 1, 2),
                side="buy",
                quantity=1,
                price=10,
                fee=0,
                tax=0,
            )

        rows = self.service.list_trade_events(account_id=aid, symbol="HK00700", page=1, page_size=20)["items"]
        self.assertEqual({row["symbol"] for row in rows}, {"HK00700", "HK700", "00700.HK", "700.HK"})

    def test_explicit_exchange_symbol_filter_does_not_match_other_exchanges(self) -> None:
        account = self.service.create_account(name="Mixed", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        for symbol in ["SH000001", "SZ000001", "000001.SH", "000001.SZ"]:
            self.service.repo.add_trade(
                account_id=aid,
                trade_uid=None,
                symbol=symbol,
                market="cn",
                currency="CNY",
                trade_date=date(2026, 1, 2),
                side="buy",
                quantity=1,
                price=10,
                fee=0,
                tax=0,
            )

        rows = self.service.list_trade_events(account_id=aid, symbol="SH000001", page=1, page_size=20)["items"]
        self.assertEqual({row["symbol"] for row in rows}, {"SH000001", "000001.SH"})

    def test_explicit_exchange_symbols_are_preserved_in_position_snapshot_and_validation(self) -> None:
        account = self.service.create_account(name="Explicit", broker="Demo", market="cn", base_currency="CNY")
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
            symbol="SH000001",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=1,
            price=10,
            currency="CNY",
            market="cn",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="000001.SZ",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=1,
            price=10,
            currency="CNY",
            market="cn",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="BJ920748",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=1,
            price=10,
            currency="CNY",
            market="cn",
        )

        sh_trades = self.service.list_trade_events(account_id=aid, symbol="SH000001", page=1, page_size=20)["items"]
        sz_trades = self.service.list_trade_events(account_id=aid, symbol="000001.SZ", page=1, page_size=20)["items"]
        bj_trades = self.service.list_trade_events(account_id=aid, symbol="BJ920748", page=1, page_size=20)["items"]
        self.assertEqual(sh_trades[0]["symbol"], "SH000001")
        self.assertEqual(sz_trades[0]["symbol"], "000001.SZ")
        self.assertEqual(bj_trades[0]["symbol"], "BJ920748")

        snapshot = self.service.get_portfolio_snapshot(
            account_id=aid,
            as_of=date(2026, 1, 4),
            cost_method="fifo",
        )
        symbols = {item["symbol"] for item in snapshot["accounts"][0]["positions"]}
        self.assertEqual(symbols, {"SH000001", "SZ000001", "BJ920748"})

        with self.assertRaises(PortfolioOversellError):
            self.service.record_trade(
                account_id=aid,
                symbol="SZ000001",
                trade_date=date(2026, 1, 5),
                side="sell",
                quantity=2,
                price=10,
                market="cn",
                currency="CNY",
            )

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

    def test_normalize_symbol_preserves_cn_exchange_prefix_and_suffix(self) -> None:
        self.assertEqual(self.service._normalize_symbol("sh600519"), "SH600519")
        self.assertEqual(self.service._normalize_symbol("600519.SH"), "SH600519")
        self.assertEqual(self.service._normalize_symbol("SZ000001"), "SZ000001")
        self.assertEqual(self.service._normalize_symbol("000001.SZ"), "SZ000001")

    def test_explicit_exchange_position_valuation_uses_exchange_qualified_symbol(self) -> None:
        account = self.service.create_account(name="Explicit Valuation", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=20000,
            currency="CNY",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="SH600519",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=1,
            price=10,
            currency="CNY",
            market="cn",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="000001.SZ",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=2,
            price=8,
            currency="CNY",
            market="cn",
        )
        self._save_close(self.service._normalize_symbol("SH600519"), date(2026, 1, 3), 12.0)
        self._save_close(self.service._normalize_symbol("000001.SZ"), date(2026, 1, 3), 9.0)

        snapshot = self.service.get_portfolio_snapshot(account_id=aid, as_of=date(2026, 1, 3), cost_method="fifo")
        positions = {item["symbol"]: item for item in snapshot["accounts"][0]["positions"]}
        self.assertEqual(set(positions), {"SH600519", "SZ000001"})
        self.assertEqual(positions["SH600519"]["price_source"], "history_close")
        self.assertAlmostEqual(positions["SH600519"]["last_price"], 12.0, places=6)
        self.assertEqual(positions["SZ000001"]["price_source"], "history_close")
        self.assertAlmostEqual(positions["SZ000001"]["last_price"], 9.0, places=6)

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

    def test_event_symbol_filters_match_legacy_prefixed_symbols(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="legacy-prefixed-trade",
            symbol="SH600519",
            market="cn",
            currency="CNY",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=100,
            fee=0,
            tax=0,
        )
        self.service.repo.add_corporate_action(
            account_id=aid,
            symbol="SH600519",
            market="cn",
            currency="CNY",
            effective_date=date(2026, 1, 3),
            action_type="cash_dividend",
            cash_dividend_per_share=1.0,
        )

        trades = self.service.list_trade_events(account_id=aid, symbol="600519", page=1, page_size=20)
        actions = self.service.list_corporate_action_events(account_id=aid, symbol="600519", page=1, page_size=20)

        self.assertEqual(trades["total"], 1)
        self.assertEqual(actions["total"], 1)
        self.assertEqual(trades["items"][0]["symbol"], "SH600519")
        self.assertEqual(actions["items"][0]["symbol"], "SH600519")

    def test_event_symbol_filters_match_legacy_suffix_symbols(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="cn", base_currency="CNY")
        aid = account["id"]

        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="legacy-suffix-trade",
            symbol="600519.SH",
            market="cn",
            currency="CNY",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=100,
            fee=0,
            tax=0,
        )
        self.service.repo.add_corporate_action(
            account_id=aid,
            symbol="600519.SH",
            market="cn",
            currency="CNY",
            effective_date=date(2026, 1, 3),
            action_type="cash_dividend",
            cash_dividend_per_share=1.0,
        )

        trades = self.service.list_trade_events(account_id=aid, symbol="600519", page=1, page_size=20)
        actions = self.service.list_corporate_action_events(account_id=aid, symbol="600519", page=1, page_size=20)

        self.assertEqual(trades["total"], 1)
        self.assertEqual(actions["total"], 1)
        self.assertEqual(trades["items"][0]["symbol"], "600519.SH")
        self.assertEqual(actions["items"][0]["symbol"], "600519.SH")

    def test_event_symbol_filters_match_legacy_hk_variants(self) -> None:
        account = self.service.create_account(name="Main", broker="Demo", market="hk", base_currency="HKD")
        aid = account["id"]

        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="legacy-hk-prefixed-trade",
            symbol="HK700",
            market="hk",
            currency="HKD",
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=10,
            price=400,
            fee=0,
            tax=0,
        )
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="legacy-hk-suffix-trade",
            symbol="00700.HK",
            market="hk",
            currency="HKD",
            trade_date=date(2026, 1, 3),
            side="buy",
            quantity=5,
            price=410,
            fee=0,
            tax=0,
        )
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="legacy-hk-short-suffix-trade",
            symbol="700.HK",
            market="hk",
            currency="HKD",
            trade_date=date(2026, 1, 4),
            side="buy",
            quantity=3,
            price=415,
            fee=0,
            tax=0,
        )
        self.service.repo.add_corporate_action(
            account_id=aid,
            symbol="HK700",
            market="hk",
            currency="HKD",
            effective_date=date(2026, 1, 4),
            action_type="cash_dividend",
            cash_dividend_per_share=1.0,
        )
        self.service.repo.add_corporate_action(
            account_id=aid,
            symbol="00700.HK",
            market="hk",
            currency="HKD",
            effective_date=date(2026, 1, 5),
            action_type="cash_dividend",
            cash_dividend_per_share=1.5,
        )
        self.service.repo.add_corporate_action(
            account_id=aid,
            symbol="700.HK",
            market="hk",
            currency="HKD",
            effective_date=date(2026, 1, 6),
            action_type="cash_dividend",
            cash_dividend_per_share=2.0,
        )

        trades = self.service.list_trade_events(account_id=aid, symbol="HK00700", page=1, page_size=20)
        actions = self.service.list_corporate_action_events(account_id=aid, symbol="HK00700", page=1, page_size=20)

        self.assertEqual(trades["total"], 3)
        self.assertEqual(actions["total"], 3)
        self.assertEqual({item["symbol"] for item in trades["items"]}, {"HK700", "00700.HK", "700.HK"})
        self.assertEqual({item["symbol"] for item in actions["items"]}, {"HK700", "00700.HK", "700.HK"})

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


class PortfolioServiceFxLastPriceBaseTestCase(unittest.TestCase):
    """Snapshot must expose last_price converted into the account base currency.

    Without this, a HKD-base account holding US stocks renders the raw USD
    price next to a HKD-converted market value — making the position table
    impossible to read. See P2-FX milestone notes.
    """

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "portfolio_fx_test.db"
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
        self.service = PortfolioService()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _seed_fx(self, *, src: str, dst: str, rate: float, on: date, stale: bool = False) -> None:
        self.service.repo.save_fx_rate(
            from_currency=src,
            to_currency=dst,
            rate_date=on,
            rate=rate,
            source="unit-test",
            is_stale=stale,
        )

    def test_us_position_hkd_account_exposes_converted_last_price(self) -> None:
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="AMD",
            trade_date=today,
            side="buy",
            quantity=10,
            price=250.0,
            market="us",
            currency="USD",
        )
        self._seed_fx(src="USD", dst="HKD", rate=7.8, on=today)

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(265.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertAlmostEqual(pos["last_price"], 265.0, places=6)
        # New invariant: last_price_base is FX-converted into the account
        # base currency (HKD) so the price column matches market_value_base.
        self.assertIn("last_price_base", pos)
        self.assertAlmostEqual(pos["last_price_base"], 265.0 * 7.8, places=6)
        # Round-trip: market_value_base must equal qty * last_price_base.
        self.assertAlmostEqual(
            pos["market_value_base"], pos["quantity"] * pos["last_price_base"], places=6
        )
        self.assertEqual(pos["valuation_currency"], "HKD")

    def test_same_currency_position_last_price_base_equals_last_price(self) -> None:
        today = date.today()
        account = self.service.create_account(
            name="Futu-hk", broker="Futu", market="hk", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="HK00700",
            trade_date=today,
            side="buy",
            quantity=100,
            price=300.0,
            market="hk",
            currency="HKD",
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(320.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertAlmostEqual(pos["last_price"], 320.0, places=6)
        self.assertAlmostEqual(pos["last_price_base"], 320.0, places=6)

    def test_unavailable_price_yields_zero_last_price_base(self) -> None:
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        self.service.record_trade(
            account_id=aid,
            symbol="LUNR",
            trade_date=today,
            side="buy",
            quantity=50,
            price=20.0,
            market="us",
            currency="USD",
        )
        self._seed_fx(src="USD", dst="HKD", rate=7.8, on=today)

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(None, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        pos = snapshot["accounts"][0]["positions"][0]
        self.assertFalse(pos["price_available"])
        self.assertAlmostEqual(pos["last_price"], 0.0, places=6)
        self.assertAlmostEqual(pos["last_price_base"], 0.0, places=6)
        self.assertAlmostEqual(pos["market_value_base"], 0.0, places=6)


class PortfolioServiceRealDealPrecedenceTestCase(unittest.TestCase):
    """When real Futu deals (futu_real:deal:*) coexist with the seed pseudo-trade
    (futu_sync_seed:trade:*) for the same symbol, replay must trust the real
    deals and ignore the seed snapshot — otherwise the position counts double.
    """

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "real_deal_precedence.db"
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
        self.service = PortfolioService()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def test_real_deal_wins_when_seed_and_real_coexist(self) -> None:
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )

        # Seed snapshot says we hold 100 NVDA bought at 200 — this is the
        # synthetic "buy" that the Futu sync writes every time it runs.
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_sync_seed:trade:us:NVDA",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=100.0,
            price=200.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.NVDA",
            auto_link_analysis=False,
        )
        # Real deals: bought 50 then sold 20 — actual final position is 30.
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_real:deal:R1",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=50.0,
            price=210.0,
            fee=0.0,
            tax=0.0,
            note="futu_real_deal:R1",
            auto_link_analysis=False,
        )
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_real:deal:R2",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=today,
            side="sell",
            quantity=20.0,
            price=230.0,
            fee=0.0,
            tax=0.0,
            note="futu_real_deal:R2",
            auto_link_analysis=False,
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(240.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        positions = snapshot["accounts"][0]["positions"]
        self.assertEqual(len(positions), 1)
        pos = positions[0]
        # Real-deal-only quantity: 50 - 20 = 30 (NOT 100 + 50 - 20 = 130).
        self.assertAlmostEqual(pos["quantity"], 30.0, places=6)
        self.assertAlmostEqual(pos["last_price"], 240.0, places=6)

    def test_seed_only_unchanged_when_no_real_deals(self) -> None:
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_sync_seed:trade:us:AMD",
            symbol="AMD",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=10.0,
            price=250.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.AMD",
            auto_link_analysis=False,
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(260.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        positions = snapshot["accounts"][0]["positions"]
        self.assertEqual(len(positions), 1)
        self.assertAlmostEqual(positions[0]["quantity"], 10.0, places=6)

    def test_orphan_real_deal_sell_is_skipped_not_raised(self) -> None:
        """Real Futu deals reach back at most 90 days. A sell within that
        window whose matching buy is older arrives without any replayable
        lots; replay must skip it gracefully rather than raise PortfolioOversellError,
        matching the user observation on 2026-05-05 MU sells.
        """
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        # Real deal sell with no prior buy — purely orphan.
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_real:deal:ORPHAN",
            symbol="MU",
            market="us",
            currency="USD",
            trade_date=today,
            side="sell",
            quantity=0.5,
            price=629.51,
            fee=0.0,
            tax=0.0,
            note="futu_real_deal:ORPHAN",
            auto_link_analysis=False,
        )
        # Subsequent real buy — replay should still record this lot.
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_real:deal:R7",
            symbol="MU",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=4.0,
            price=700.0,
            fee=0.0,
            tax=0.0,
            note="futu_real_deal:R7",
            auto_link_analysis=False,
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(720.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        # Orphan sell skipped (not raised) → only the 4.0 buy survives.
        positions = snapshot["accounts"][0]["positions"]
        self.assertEqual(len(positions), 1)
        self.assertAlmostEqual(positions[0]["quantity"], 4.0, places=6)

    def test_real_deal_isolation_per_symbol(self) -> None:
        """If only AMD has real deals, NVDA's seed is still used."""
        today = date.today()
        account = self.service.create_account(
            name="Futu-us", broker="Futu", market="us", base_currency="HKD"
        )
        aid = account["id"]
        self.service.record_cash_ledger(
            account_id=aid,
            event_date=today,
            direction="in",
            amount=100_000,
            currency="HKD",
        )
        # AMD: seed + real deals — real wins
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_sync_seed:trade:us:AMD",
            symbol="AMD",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=10.0,
            price=250.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.AMD",
            auto_link_analysis=False,
        )
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_real:deal:R3",
            symbol="AMD",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=5.0,
            price=260.0,
            fee=0.0,
            tax=0.0,
            note="futu_real_deal:R3",
            auto_link_analysis=False,
        )
        # NVDA: seed only — seed wins (no real deals for this symbol)
        self.service.repo.add_trade(
            account_id=aid,
            trade_uid="futu_sync_seed:trade:us:NVDA",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=today,
            side="buy",
            quantity=20.0,
            price=200.0,
            fee=0.0,
            tax=0.0,
            note="futu_sync_seed:position:US.NVDA",
            auto_link_analysis=False,
        )

        with patch.object(
            PortfolioService,
            "_fetch_realtime_position_price",
            return_value=(300.0, "unit-test"),
        ):
            snapshot = self.service.get_portfolio_snapshot(
                account_id=aid, as_of=today, cost_method="fifo"
            )

        positions = {p["symbol"]: p for p in snapshot["accounts"][0]["positions"]}
        self.assertAlmostEqual(positions["AMD"]["quantity"], 5.0, places=6)
        self.assertAlmostEqual(positions["NVDA"]["quantity"], 20.0, places=6)


if __name__ == "__main__":
    unittest.main()
