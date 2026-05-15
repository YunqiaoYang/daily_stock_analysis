# -*- coding: utf-8 -*-
"""Q1.4 — Portfolio backtest harness unit tests.

Verify the position-sizing / correlation / VaR constraints fire under
deterministic synthetic conditions.
"""

from __future__ import annotations

import unittest

import pandas as pd

from scripts.backtest_portfolio_v3 import (  # noqa: E402
    PortfolioBacktestConfig,
    _summarize,
)
from src.services.position_sizer import PositionSizer


class PortfolioBacktestConfigTest(unittest.TestCase):
    def test_defaults_are_safe(self):
        cfg = PortfolioBacktestConfig()
        self.assertGreater(cfg.capital, 0)
        self.assertGreater(cfg.max_position_pct, 0)
        self.assertLessEqual(cfg.max_position_pct, 100)
        self.assertGreater(cfg.max_portfolio_exposure_pct, cfg.max_position_pct)
        self.assertLess(cfg.var_threshold_pct, 0, "VaR threshold must be a loss")
        self.assertGreater(cfg.eval_window_days, 0)


class SummarizeTest(unittest.TestCase):
    def test_empty_summary(self):
        s = _summarize([])
        self.assertEqual(s, {"trades": 0})

    def test_pure_wins(self):
        s = _summarize([0.01, 0.02, 0.03], unit="pct_of_capital")
        self.assertEqual(s["trades"], 3)
        self.assertEqual(s["win_rate_pct"], 100.0)
        self.assertGreater(s["profit_factor"], 90.0)
        self.assertGreater(s["sharpe_ratio"], 0)

    def test_mixed_returns_sharpe_sign(self):
        s_pos = _summarize([0.02, 0.01, -0.005], unit="pct_of_capital")
        s_neg = _summarize([-0.02, -0.01, 0.005], unit="pct_of_capital")
        self.assertGreater(s_pos["sharpe_ratio"], 0)
        self.assertLess(s_neg["sharpe_ratio"], 0)


class PositionSizerIntegrationTest(unittest.TestCase):
    """Verify that the harness's risk methods plug into PositionSizer correctly."""

    def test_correlation_drops_below_cap(self):
        # Two independent series → correlation < cap
        idx = pd.date_range("2026-01-01", periods=30, freq="D")
        a = pd.Series([0.01, -0.01] * 15, index=idx)
        b = pd.Series([-0.01, 0.01] * 15, index=idx)  # exact opposite → corr=-1
        corr = PositionSizer.calculate_correlation_matrix({"A": a, "B": b})
        self.assertIsNotNone(corr)
        # Should reflect strong negative correlation
        self.assertLess(corr.at["A", "B"], -0.5)

    def test_portfolio_var_returns_negative_for_losses(self):
        idx = pd.date_range("2026-01-01", periods=40, freq="D")
        # Half negative returns
        a = pd.Series([-0.02 if i < 20 else 0.01 for i in range(40)], index=idx)
        b = pd.Series([-0.01 if i < 20 else 0.005 for i in range(40)], index=idx)
        var = PositionSizer.calculate_portfolio_var(
            {"A": 0.5, "B": 0.5}, {"A": a, "B": b}, alpha=0.05
        )
        self.assertIsNotNone(var)
        self.assertLess(var, 0)

    def test_portfolio_cvar_at_least_as_extreme_as_var(self):
        idx = pd.date_range("2026-01-01", periods=40, freq="D")
        a = pd.Series([-0.05 if i < 5 else 0.005 for i in range(40)], index=idx)
        var = PositionSizer.calculate_portfolio_var(
            {"A": 1.0}, {"A": a}, alpha=0.10
        )
        cvar = PositionSizer.calculate_portfolio_cvar(
            {"A": 1.0}, {"A": a}, alpha=0.10
        )
        self.assertIsNotNone(var)
        self.assertIsNotNone(cvar)
        self.assertLessEqual(cvar, var + 1e-9)


if __name__ == "__main__":
    unittest.main()
