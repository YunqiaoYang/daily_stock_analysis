# -*- coding: utf-8 -*-
"""P4 单元测试: PositionSizer correlation matrix + VaR/CVaR."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.services.position_sizer import PositionSizer


def _gen_returns(seed: int, n: int = 200, mean: float = 0.0, std: float = 1.0):
    rng = np.random.default_rng(seed)
    return pd.Series(rng.normal(mean, std, size=n), index=pd.date_range("2024-01-01", periods=n))


class CorrelationMatrixTest(unittest.TestCase):
    def test_two_codes_uncorrelated(self):
        ret = {"AAA": _gen_returns(1), "BBB": _gen_returns(2)}
        m = PositionSizer.calculate_correlation_matrix(ret)
        self.assertIsNotNone(m)
        self.assertEqual(m.shape, (2, 2))
        # Diagonal must be ~1.0
        self.assertAlmostEqual(m.loc["AAA", "AAA"], 1.0, places=5)
        # Symmetry
        self.assertAlmostEqual(m.loc["AAA", "BBB"], m.loc["BBB", "AAA"], places=10)
        # Independent normals correlation should be close to 0
        self.assertLess(abs(m.loc["AAA", "BBB"]), 0.3)

    def test_perfectly_correlated_pair(self):
        base = _gen_returns(3)
        ret = {"AAA": base, "BBB": base * 2.0}  # perfectly correlated (linear)
        m = PositionSizer.calculate_correlation_matrix(ret)
        self.assertAlmostEqual(m.loc["AAA", "BBB"], 1.0, places=5)

    def test_single_code_returns_none(self):
        ret = {"AAA": _gen_returns(4)}
        m = PositionSizer.calculate_correlation_matrix(ret)
        self.assertIsNone(m)

    def test_insufficient_data_drops_code(self):
        ret = {
            "AAA": _gen_returns(5),
            "BBB": pd.Series([0.01, 0.02]),  # only 2 points → dropped
        }
        m = PositionSizer.calculate_correlation_matrix(ret)
        self.assertIsNone(m)  # only one valid code left


class PortfolioVaRCVaRTest(unittest.TestCase):
    def setUp(self):
        # Construct deterministic loss-prone returns to make VaR meaningful
        self.ret = {
            "AAA": _gen_returns(seed=10, n=300, mean=-0.001, std=0.02),
            "BBB": _gen_returns(seed=20, n=300, mean=0.0, std=0.015),
        }

    def test_var_returns_negative_for_loss_distribution(self):
        var = PositionSizer.calculate_portfolio_var(
            weights={"AAA": 0.6, "BBB": 0.4},
            returns_by_code=self.ret,
            alpha=0.05,
        )
        self.assertIsNotNone(var)
        self.assertLess(var, 0.0, "5%-tail VaR should be negative for any normal-mean dist")

    def test_cvar_more_conservative_than_var(self):
        weights = {"AAA": 0.6, "BBB": 0.4}
        var = PositionSizer.calculate_portfolio_var(weights, self.ret, alpha=0.05)
        cvar = PositionSizer.calculate_portfolio_cvar(weights, self.ret, alpha=0.05)
        self.assertIsNotNone(var)
        self.assertIsNotNone(cvar)
        # CVaR <= VaR (more negative)
        self.assertLessEqual(cvar, var)

    def test_weights_normalized(self):
        """Result must be identical whether weights sum to 1 or to 2."""
        w_a = {"AAA": 0.5, "BBB": 0.5}
        w_b = {"AAA": 1.0, "BBB": 1.0}  # un-normalised — same after normalization
        var_a = PositionSizer.calculate_portfolio_var(w_a, self.ret, 0.05)
        var_b = PositionSizer.calculate_portfolio_var(w_b, self.ret, 0.05)
        self.assertAlmostEqual(var_a, var_b, places=10)

    def test_empty_weights_returns_none(self):
        self.assertIsNone(
            PositionSizer.calculate_portfolio_var({}, self.ret, 0.05)
        )
        self.assertIsNone(
            PositionSizer.calculate_portfolio_cvar({}, self.ret, 0.05)
        )

    def test_zero_weights_returns_none(self):
        self.assertIsNone(
            PositionSizer.calculate_portfolio_var(
                {"AAA": 0.0, "BBB": 0.0}, self.ret, 0.05
            )
        )

    def test_insufficient_history_returns_none(self):
        short = {
            "AAA": pd.Series([0.01] * 10),
            "BBB": pd.Series([0.02] * 10),
        }
        # 10 < 20 minimum → None
        self.assertIsNone(PositionSizer.calculate_portfolio_var(
            {"AAA": 0.5, "BBB": 0.5}, short, 0.05
        ))

    def test_alpha_bounds(self):
        weights = {"AAA": 1.0}
        ret = {"AAA": _gen_returns(7)}
        self.assertIsNone(PositionSizer.calculate_portfolio_var(weights, ret, alpha=0.0))
        self.assertIsNone(PositionSizer.calculate_portfolio_var(weights, ret, alpha=1.0))


if __name__ == "__main__":
    unittest.main()
