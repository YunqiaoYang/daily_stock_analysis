# -*- coding: utf-8 -*-
"""Unit tests for the P&L trade simulator."""

import unittest
from datetime import date

from src.core.pnl_simulator import CN_COST_MODEL, DailyBar, TradeSignal, TradeSimulator


class TradeSimulatorCostTestCase(unittest.TestCase):
    def test_min_commission_is_applied_to_trade_notional_not_share_price(self) -> None:
        bars = [
            DailyBar(date=date(2024, 1, 1), open=100.0, high=101.0, low=99.0, close=100.0),
            DailyBar(date=date(2024, 1, 2), open=100.0, high=101.0, low=99.0, close=100.0),
        ]
        signal = TradeSignal(direction="long")

        trade = TradeSimulator.simulate(
            signal=signal,
            bars=bars,
            cost_model=CN_COST_MODEL,
            eval_window_days=1,
        )

        self.assertIsNotNone(trade)
        assert trade is not None
        self.assertLess(trade.total_cost_pct, 1.0)
        self.assertAlmostEqual(trade.total_cost_pct, 0.25, places=3)
        self.assertAlmostEqual(trade.net_return_pct, -0.25, places=3)


if __name__ == "__main__":
    unittest.main()
