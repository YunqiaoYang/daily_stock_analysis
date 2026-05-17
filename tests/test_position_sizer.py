# -*- coding: utf-8 -*-
"""Unit tests for PositionSizer (T-019, no network)."""

import unittest
from datetime import date, timedelta

import pandas as pd

from src.services.position_sizer import PositionSizer


class KellyPositionTest(unittest.TestCase):
    """Test Kelly formula calculations."""

    def setUp(self):
        self.sizer = PositionSizer()

    def test_kelly_standard_case(self):
        """win_rate=0.60, avg_win=5%, avg_loss=3% should give reasonable position."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.60, avg_win_pct=5.0, avg_loss_pct=3.0,
            max_risk_per_trade_pct=2.0, kelly_fraction=0.5,
        )
        # f* = (0.6*5 - 0.4*3) / (5*3) = (3-1.2)/15 = 0.12
        # raw_kelly_pct = 12%, kelly_fraction=0.5 → 6%
        self.assertAlmostEqual(result.raw_kelly_pct, 12.0, delta=0.5)
        self.assertAlmostEqual(result.position_pct, 6.0, delta=0.5)
        self.assertEqual(result.kelly_fraction, 0.5)

    def test_kelly_extreme_win_rate_capped(self):
        """win_rate=0.90 should be capped within max_position_pct."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.90, avg_win_pct=8.0, avg_loss_pct=2.0,
            max_risk_per_trade_pct=2.0, kelly_fraction=0.5,
            max_position_pct=25.0,
        )
        # raw kelly would be high, but capped at 25%
        self.assertLessEqual(result.position_pct, 25.0)

    def test_kelly_negative_edge_returns_zero(self):
        """Negative expected edge should yield position_pct=0."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.30, avg_win_pct=2.0, avg_loss_pct=5.0,
        )
        self.assertEqual(result.position_pct, 0.0)

    def test_kelly_risk_based_cap(self):
        """Risk-based cap should override kelly when loss is large."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.65, avg_win_pct=10.0, avg_loss_pct=10.0,
            max_risk_per_trade_pct=2.0, kelly_fraction=0.5,
        )
        # risk_based_cap = 2.0/10.0 * 100 = 20%
        self.assertLessEqual(result.position_pct, 20.0)

    def test_kelly_outputs_inputs_for_audit(self):
        """PositionSizing.inputs should record all parameters."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.55, avg_win_pct=4.0, avg_loss_pct=2.5,
            current_price=50.0, capital=200000.0,
        )
        inputs = result.inputs
        self.assertEqual(inputs["win_rate"], 0.55)
        self.assertEqual(inputs["avg_win_pct"], 4.0)
        self.assertEqual(inputs["avg_loss_pct"], 2.5)
        self.assertEqual(inputs["current_price"], 50.0)
        self.assertEqual(inputs["capital"], 200000.0)

    def test_max_shares_computation(self):
        """max_shares = capital * position_pct / 100 / current_price."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.60, avg_win_pct=5.0, avg_loss_pct=3.0,
            current_price=50.0, capital=100000.0,
        )
        expected_shares = int(100000 * result.position_pct / 100 / 50.0)
        # Allow ±1 due to floating point rounding in int truncation
        self.assertAlmostEqual(result.max_shares, expected_shares, delta=1)

    def test_cold_start_defaults_limited(self):
        """With default (win_rate=0.50), position should be modest."""
        result = self.sizer.calculate_kelly_position(
            win_rate=0.50, avg_win_pct=3.0, avg_loss_pct=2.0,
        )
        # f* = (0.5*3 - 0.5*2) / (3*2) = 0.5/6 ≈ 0.083 → raw=8.3%, kelly half → 4.17%
        self.assertLess(result.position_pct, 15.0)


class ATRStopLossTest(unittest.TestCase):
    """Test ATR-based stop loss and take profit."""

    @staticmethod
    def _make_ohlc_df(prices: list, high_offset: float = 0.5, low_offset: float = 0.5):
        """Create a test OHLC DataFrame from a list of close prices."""
        dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(len(prices))]
        data = {
            "date": dates,
            "open": [p - 0.1 for p in prices],
            "high": [p + high_offset for p in prices],
            "low": [p - low_offset for p in prices],
            "close": prices,
            "volume": [1000000] * len(prices),
        }
        return pd.DataFrame(data)

    def test_atr_stop_loss_below_current_price(self):
        """ATR stop loss must be below the current close."""
        prices = list(range(100, 130))  # trending up, low volatility
        df = self._make_ohlc_df(prices, high_offset=0.3, low_offset=0.3)
        result = PositionSizer.calculate_atr_stop_loss(df, atr_period=14, atr_multiplier=2.0)
        self.assertIsNotNone(result)
        self.assertLess(result.stop_loss, prices[-1])
        self.assertGreater(result.take_profit, prices[-1])

    def test_atr_high_volatility_wider_stop(self):
        """High volatility stock should have wider stop distance."""
        # Low vol
        stable = [100.0 + i * 0.1 for i in range(30)]
        df_stable = self._make_ohlc_df(stable, high_offset=0.2, low_offset=0.2)
        r_stable = PositionSizer.calculate_atr_stop_loss(df_stable, atr_period=14, atr_multiplier=2.0)

        # High vol
        import random
        random.seed(42)
        vol_prices = [100.0]
        for _ in range(29):
            vol_prices.append(vol_prices[-1] + random.uniform(-4, 4))
        df_vol = self._make_ohlc_df(vol_prices, high_offset=2.0, low_offset=2.0)
        r_vol = PositionSizer.calculate_atr_stop_loss(df_vol, atr_period=14, atr_multiplier=2.0)

        self.assertIsNotNone(r_stable)
        self.assertIsNotNone(r_vol)
        # High vol ATR should be larger
        self.assertGreater(r_vol.atr_value, r_stable.atr_value)

    def test_atr_with_swing_low(self):
        """Swing low should cap the ATR stop loss if ATR stop is above swing low."""
        # Need > 14 + 20 bars for ATR calc + swing low lookback
        prices = [100.0] * 20 + [95.0] + [100.0] * 20
        df = self._make_ohlc_df(prices, high_offset=0.5, low_offset=0.5)
        result = PositionSizer.calculate_atr_stop_loss(df, atr_period=14, atr_multiplier=2.0)
        self.assertIsNotNone(result)
        self.assertIsNotNone(result.swing_low)
        self.assertLessEqual(result.stop_loss, result.swing_low + 0.01)

    def test_atr_insufficient_data(self):
        """Too few bars should return None."""
        prices = [100.0] * 5
        df = self._make_ohlc_df(prices)
        result = PositionSizer.calculate_atr_stop_loss(df, atr_period=14)
        self.assertIsNone(result)

    def test_atr_fields_are_set(self):
        """All ATRLevels fields should be populated."""
        prices = list(range(100, 130))
        df = self._make_ohlc_df(prices, high_offset=0.5, low_offset=0.5)
        result = PositionSizer.calculate_atr_stop_loss(df, atr_period=14, atr_multiplier=2.0)
        self.assertIsNotNone(result)
        self.assertGreater(result.atr_value, 0)
        self.assertGreater(result.atr_multiplier_stop, 0)
        self.assertGreater(result.atr_multiplier_tp, 0)
        self.assertGreater(result.take_profit, result.stop_loss)


class PortfolioCorrelationTest(unittest.TestCase):
    """Test portfolio correlation / concentration checks."""

    def test_no_existing_positions(self):
        result = PositionSizer.check_portfolio_correlation(
            "600519", "consumer", [], []
        )
        self.assertFalse(result.correlation_warning)
        self.assertFalse(result.overconcentration_warning)
        self.assertEqual(result.same_sector_count, 0)

    def test_one_same_sector_warns(self):
        result = PositionSizer.check_portfolio_correlation(
            "600519", "consumer",
            ["000858"], ["consumer"]
        )
        self.assertTrue(result.correlation_warning)
        self.assertFalse(result.overconcentration_warning)
        self.assertEqual(result.same_sector_count, 1)

    def test_three_same_sector_overconcentration(self):
        result = PositionSizer.check_portfolio_correlation(
            "600519", "consumer",
            ["000858", "002304", "000568"], ["consumer", "consumer", "consumer"]
        )
        self.assertTrue(result.correlation_warning)
        self.assertTrue(result.overconcentration_warning)
        self.assertEqual(result.same_sector_count, 3)

    def test_different_sectors_no_warning(self):
        result = PositionSizer.check_portfolio_correlation(
            "AAPL", "technology",
            ["JPM", "XOM"], ["finance", "energy"]
        )
        self.assertFalse(result.correlation_warning)
        self.assertFalse(result.overconcentration_warning)


class ResolveKellyInputsTest(unittest.TestCase):
    """Test Kelly input resolution from backtest summaries."""

    def test_no_summary_returns_defaults(self):
        result = PositionSizer.resolve_kelly_inputs(None)
        self.assertEqual(result["win_rate"], 0.50)
        self.assertEqual(result["avg_win_pct"], 3.0)
        self.assertEqual(result["avg_loss_pct"], 2.0)
        self.assertEqual(result["sample_count"], 0)
        self.assertEqual(result["blend_factor"], 0.0)

    def test_full_sample_uses_backtest_only(self):
        summary = {
            "total_evaluations": 50,
            "completed_count": 40,
            "win_rate_pct": 65.0,
            "profitable_count": 26,
            "avg_win_pct": 4.5,
            "avg_loss_pct": 3.0,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertAlmostEqual(result["win_rate"], 0.65, delta=0.01)
        self.assertAlmostEqual(result["avg_win_pct"], 4.5, delta=0.01)
        self.assertEqual(result["blend_factor"], 1.0)

    def test_low_sample_blends_with_defaults(self):
        summary = {
            "total_evaluations": 10,
            "completed_count": 10,
            "win_rate_pct": 70.0,
            "profitable_count": 7,
            "avg_win_pct": 6.0,
            "avg_loss_pct": 2.5,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        # blend = 10/20 = 0.5
        # wr = 0.50*0.5 + 0.70*0.5 = 0.60
        self.assertAlmostEqual(result["blend_factor"], 0.5, delta=0.01)
        self.assertAlmostEqual(result["win_rate"], 0.60, delta=0.01)
        self.assertEqual(result["sample_count"], 10)

    def test_win_rate_from_ratio(self):
        """When win_rate_pct is None, use win_rate ratio."""
        summary = {
            "total_evaluations": 30,
            "completed_count": 30,
            "profitable_count": 18,
            "win_rate": 0.60,
            "avg_win_pct": 4.0,
            "avg_loss_pct": 2.0,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertAlmostEqual(result["win_rate"], 0.60, delta=0.01)

    def test_win_rate_from_profitable_count(self):
        """When no win_rate fields, derive from profitable_count / completed_count."""
        summary = {
            "total_evaluations": 30,
            "completed_count": 30,
            "profitable_count": 15,
            "avg_win_pct": 3.0,
            "avg_loss_pct": 2.0,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertAlmostEqual(result["win_rate"], 0.50, delta=0.01)

    def test_uses_avg_win_pct_over_avg_net_return(self):
        """avg_win_pct should be preferred over avg_simulated_return_pct (T-021)."""
        summary = {
            "total_evaluations": 50,
            "completed_count": 50,
            "win_rate_pct": 60.0,
            "profitable_count": 30,
            "avg_win_pct": 8.0,  # average of winning trades only
            "avg_loss_pct": 4.0,  # average of losing trades only
            "avg_simulated_return_pct": 3.2,  # overall average — should NOT be used
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertAlmostEqual(result["avg_win_pct"], 8.0, delta=0.01)
        self.assertAlmostEqual(result["avg_loss_pct"], 4.0, delta=0.01)
        self.assertEqual(result["blend_factor"], 1.0)

    def test_missing_avg_win_pct_defaults_no_fallback(self):
        """When avg_win_pct is missing, use cold-start default — no fallback (T-021)."""
        summary = {
            "total_evaluations": 50,
            "completed_count": 50,
            "win_rate_pct": 60.0,
            "profitable_count": 30,
            "avg_simulated_return_pct": 3.2,  # must NOT be used
            "avg_net_return_pct": 2.8,  # must NOT be used
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertAlmostEqual(result["avg_win_pct"], 3.0, delta=0.01)  # cold-start default
        self.assertAlmostEqual(result["avg_loss_pct"], 2.0, delta=0.01)  # cold-start default

    def test_fat_tail_loss_not_overestimated(self):
        """High win rate but fat-tail avg_loss should not overestimate position (T-021)."""
        sizer = PositionSizer()
        # Scenario: 80% win rate, but avg loss is 15% (fat tail)
        pos = sizer.calculate_kelly_position(
            win_rate=0.80, avg_win_pct=5.0, avg_loss_pct=15.0,
            max_risk_per_trade_pct=2.0, kelly_fraction=0.5,
            max_position_pct=25.0,
        )
        # risk_based_cap = 2.0/15.0 * 100 = 13.33%
        # Even with high win rate, large loss should cap position
        self.assertLessEqual(pos.position_pct, 14.0)
        self.assertGreater(pos.inputs["avg_loss_pct"], 10.0)


class ConfigGatingTest(unittest.TestCase):
    """Test that disabled config returns None from pipeline init."""

    def test_disabled_sizer_identifies_as_disabled(self):
        from src.analysis_config import PositionSizerConfig
        cfg = PositionSizerConfig(enabled=False)
        sizer = PositionSizer(cfg)
        self.assertFalse(sizer._enabled)


class KellyColdStartLabellingTest(unittest.TestCase):
    """P0-3: when the closed-trade sample count is below the threshold,
    resolve_kelly_inputs must label the result as cold-start so downstream
    consumers can downgrade to a conservative fixed allocation rather than
    let a tiny sample fake a Kelly fraction.
    """

    def test_low_sample_count_labels_cold_start_with_2pct_default(self):
        summary = {
            "total_evaluations": 10,
            "completed_count": 5,
            "win_rate_pct": 70.0,
            "profitable_count": 4,
            "avg_win_pct": 6.0,
            "avg_loss_pct": 2.5,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertEqual(result["kelly_sample_status"], "cold_start")
        self.assertEqual(result["kelly_sample_count"], 5)
        self.assertEqual(result["cold_start_position_pct"], 2.0)
        # kelly_reason must explain *why* — the audit trail needs the actual
        # threshold so a future debugger can act on it.
        self.assertIn("sample_insufficient_5_lt_20", result["kelly_reason"])

    def test_at_threshold_uses_data_driven_status(self):
        summary = {
            "total_evaluations": 25,
            "completed_count": 20,
            "win_rate_pct": 55.0,
            "profitable_count": 11,
            "avg_win_pct": 3.5,
            "avg_loss_pct": 2.0,
        }
        result = PositionSizer.resolve_kelly_inputs(summary, min_samples=20)
        self.assertEqual(result["kelly_sample_status"], "data_driven")
        self.assertEqual(result["kelly_sample_count"], 20)
        # data_driven branch must not advertise a cold-start position pct so
        # the pipeline can tell the two paths apart.
        self.assertIsNone(result["cold_start_position_pct"])

    def test_none_summary_labels_cold_start(self):
        result = PositionSizer.resolve_kelly_inputs(None, min_samples=20)
        self.assertEqual(result["kelly_sample_status"], "cold_start")
        self.assertEqual(result["kelly_sample_count"], 0)
        self.assertEqual(result["cold_start_position_pct"], 2.0)
        self.assertIn("no_backtest_summary", result["kelly_reason"])


if __name__ == '__main__':
    unittest.main()
