# -*- coding: utf-8 -*-
"""Unit tests for FutuFetcher account-info aggregation."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from data_provider.futu_fetcher import FutuDataFetcher


class _FakeTradeContext:
    def __init__(self, rows):
        self._rows = rows

    def accinfo_query(self, **kwargs):
        return 0, pd.DataFrame(self._rows)


class FutuFetcherAccountInfoTestCase(unittest.TestCase):
    def _make_fetcher(self, rows):
        fetcher = FutuDataFetcher.__new__(FutuDataFetcher)
        fetcher._trd_ctx = _FakeTradeContext(rows)
        fetcher._unlocked = True
        fetcher.trade_env = "REAL"
        fetcher._real_acc_id = None
        return fetcher

    def test_get_account_info_returns_single_currency_totals(self) -> None:
        fetcher = self._make_fetcher(
            [
                {
                    "currency": "USD",
                    "cash": 500.0,
                    "frozen_cash": 20.0,
                    "avl_withdrawal_cash": 480.0,
                    "power": 900.0,
                    "total_assets": 720.0,
                    "market_val": 220.0,
                }
            ]
        )

        with patch("data_provider.futu_fetcher.TrdEnv", SimpleNamespace(REAL="REAL"), create=True), patch(
            "data_provider.futu_fetcher.RET_OK",
            0,
            create=True,
        ):
            result = fetcher.get_account_info()

        self.assertIsNotNone(result)
        self.assertEqual(result["summary_currency"], "USD")
        self.assertAlmostEqual(result["total_assets"], 720.0, places=6)
        self.assertAlmostEqual(result["market_val"], 220.0, places=6)

    def test_get_account_info_does_not_sum_conflicting_multi_currency_totals(self) -> None:
        fetcher = self._make_fetcher(
            [
                {
                    "currency": "USD",
                    "cash": 50.0,
                    "frozen_cash": 0.0,
                    "avl_withdrawal_cash": 50.0,
                    "power": 50.0,
                    "total_assets": 1000.0,
                    "market_val": 400.0,
                },
                {
                    "currency": "HKD",
                    "cash": 200.0,
                    "frozen_cash": 0.0,
                    "avl_withdrawal_cash": 200.0,
                    "power": 200.0,
                    "total_assets": 2000.0,
                    "market_val": 800.0,
                },
            ]
        )

        with patch("data_provider.futu_fetcher.TrdEnv", SimpleNamespace(REAL="REAL"), create=True), patch(
            "data_provider.futu_fetcher.RET_OK",
            0,
            create=True,
        ):
            result = fetcher.get_account_info()

        self.assertIsNotNone(result)
        self.assertEqual(result["currency"], "MULTI")
        self.assertIsNone(result["summary_currency"])
        self.assertIsNone(result["total_assets"])
        self.assertIsNone(result["market_val"])
        self.assertEqual(len(result["cash_items"]), 2)


class _FakeHistoryDealsContext:
    """Records history_deal_list_query kwargs and returns canned DataFrame."""

    def __init__(self, ret_code: int, payload):
        self._ret_code = ret_code
        self._payload = payload
        self.last_kwargs: dict = {}

    def history_deal_list_query(self, **kwargs):
        self.last_kwargs = kwargs
        return self._ret_code, self._payload


class FutuFetcherHistoryDealsTestCase(unittest.TestCase):
    """get_history_deals must surface Futu real deals so the portfolio sync
    can stop pretending each snapshot is a fresh buy and instead replay the
    actual trade history.
    """

    def _make_fetcher(self, fake_ctx):
        fetcher = FutuDataFetcher.__new__(FutuDataFetcher)
        fetcher._trd_ctx = fake_ctx
        fetcher._unlocked = True
        fetcher.trade_env = "REAL"
        fetcher._real_acc_id = None
        return fetcher

    def test_get_history_deals_parses_dataframe_rows(self) -> None:
        rows = [
            {
                "deal_id": "100001",
                "code": "US.AMD",
                "stock_name": "Advanced Micro",
                "deal_market": "US",
                "qty": 10.0,
                "price": 250.0,
                "trd_side": "BUY",
                "create_time": "2026-05-08 22:31:55",
                "status": "OK",
            },
            {
                "deal_id": "100002",
                "code": "HK.00700",
                "stock_name": "Tencent",
                "deal_market": "HK",
                "qty": 5.0,
                "price": 320.0,
                "trd_side": "SELL",
                "create_time": "2026-05-10 10:01:02",
                "status": "OK",
            },
        ]
        ctx = _FakeHistoryDealsContext(0, pd.DataFrame(rows))
        fetcher = self._make_fetcher(ctx)

        with patch("data_provider.futu_fetcher.TrdEnv", SimpleNamespace(REAL="REAL"), create=True), patch(
            "data_provider.futu_fetcher.RET_OK", 0, create=True
        ):
            deals = fetcher.get_history_deals(start="2026-05-06", end="2026-05-17")

        self.assertEqual(len(deals), 2)
        self.assertEqual(deals[0].deal_id, "100001")
        self.assertEqual(deals[0].code, "US.AMD")
        self.assertEqual(deals[0].trd_side, "BUY")
        self.assertAlmostEqual(deals[0].qty, 10.0, places=6)
        self.assertAlmostEqual(deals[0].price, 250.0, places=6)
        self.assertEqual(deals[0].deal_market, "US")
        self.assertEqual(deals[0].create_time, "2026-05-08 22:31:55")
        self.assertEqual(deals[1].deal_id, "100002")
        self.assertEqual(deals[1].trd_side, "SELL")
        self.assertEqual(deals[1].deal_market, "HK")
        # Verify kwargs forwarded — date range and trade env piped through.
        self.assertEqual(ctx.last_kwargs.get("start"), "2026-05-06")
        self.assertEqual(ctx.last_kwargs.get("end"), "2026-05-17")

    def test_get_history_deals_returns_empty_list_on_empty_dataframe(self) -> None:
        ctx = _FakeHistoryDealsContext(0, pd.DataFrame())
        fetcher = self._make_fetcher(ctx)

        with patch("data_provider.futu_fetcher.TrdEnv", SimpleNamespace(REAL="REAL"), create=True), patch(
            "data_provider.futu_fetcher.RET_OK", 0, create=True
        ):
            deals = fetcher.get_history_deals(start="2026-05-06", end="2026-05-17")

        self.assertEqual(deals, [])

    def test_get_history_deals_returns_empty_on_ret_error(self) -> None:
        # RET_OK is patched to 0; non-zero return signals failure.
        ctx = _FakeHistoryDealsContext(-1, "Futu API quota exceeded")
        fetcher = self._make_fetcher(ctx)

        with patch("data_provider.futu_fetcher.TrdEnv", SimpleNamespace(REAL="REAL"), create=True), patch(
            "data_provider.futu_fetcher.RET_OK", 0, create=True
        ):
            deals = fetcher.get_history_deals(start="2026-05-06", end="2026-05-17")

        # Fail-soft: caller (sync_service) gets [] and decides what to log.
        self.assertEqual(deals, [])

    def test_get_history_deals_returns_empty_when_not_connected(self) -> None:
        fetcher = FutuDataFetcher.__new__(FutuDataFetcher)
        fetcher._trd_ctx = None
        fetcher._unlocked = True
        fetcher.trade_env = "REAL"
        fetcher._real_acc_id = None

        deals = fetcher.get_history_deals(start="2026-05-06", end="2026-05-17")

        self.assertEqual(deals, [])


if __name__ == "__main__":
    unittest.main()
