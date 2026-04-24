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


if __name__ == "__main__":
    unittest.main()
