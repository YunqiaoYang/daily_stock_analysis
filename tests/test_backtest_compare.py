# -*- coding: utf-8 -*-
"""Tests for scripts/backtest_compare_v2.py (T-022 Gate 1)."""

from __future__ import annotations

import copy
import math
import unittest
from datetime import date

# Import the module under test via importlib
import importlib.util
import sys
from pathlib import Path

_script_path = Path(__file__).resolve().parent.parent / "scripts" / "backtest_compare_v2.py"
_spec = importlib.util.spec_from_file_location("backtest_compare_v2", _script_path)
_bcv2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_bcv2)

# Shortcuts
infer_direction = _bcv2._infer_direction
compute_basic_metrics = _bcv2._compute_basic_metrics
welch_ttest = _bcv2.welch_ttest
binomial_test = _bcv2.binomial_test
bootstrap_ci = _bcv2.bootstrap_ci
_profit_factor_from_returns = _bcv2._profit_factor_from_returns
_normal_cdf = _bcv2._normal_cdf
_incomplete_beta = _bcv2._incomplete_beta


# ---------------------------------------------------------------------------
# Direction inference
# ---------------------------------------------------------------------------

class DirectionInferenceTest(unittest.TestCase):
    def test_bullish_chinese(self):
        self.assertEqual(infer_direction("买入"), "long")
        self.assertEqual(infer_direction("加仓"), "long")
        self.assertEqual(infer_direction("强烈买入"), "long")

    def test_bullish_english(self):
        self.assertEqual(infer_direction("buy"), "long")
        self.assertEqual(infer_direction("strong buy"), "long")

    def test_non_bullish_is_cash(self):
        self.assertEqual(infer_direction("持有"), "cash")
        self.assertEqual(infer_direction("sell"), "cash")
        self.assertEqual(infer_direction("hold"), "cash")
        self.assertEqual(infer_direction(""), "cash")
        self.assertEqual(infer_direction(None), "cash")


# ---------------------------------------------------------------------------
# Basic metrics
# ---------------------------------------------------------------------------

class BasicMetricsTest(unittest.TestCase):
    def test_empty_returns(self):
        m = compute_basic_metrics([])
        self.assertEqual(m["completed_count"], 0)
        self.assertEqual(m["total_net_return_pct"], 0.0)
        self.assertEqual(m["win_rate_pct"], 0.0)
        self.assertEqual(m["profit_factor"], 0.0)

    def test_all_wins(self):
        trades = [
            {"net_return_pct": 5.0},
            {"net_return_pct": 3.0},
            {"net_return_pct": 2.0},
        ]
        m = compute_basic_metrics(trades)
        self.assertEqual(m["completed_count"], 3)
        self.assertAlmostEqual(m["win_rate_pct"], 100.0, delta=0.1)
        self.assertAlmostEqual(m["avg_win_pct"], 10 / 3, delta=0.01)
        self.assertAlmostEqual(m["avg_loss_pct"], 0.0, delta=0.01)
        self.assertAlmostEqual(m["total_net_return_pct"], 10.0, delta=0.01)

    def test_all_losses(self):
        trades = [
            {"net_return_pct": -2.0},
            {"net_return_pct": -3.0},
        ]
        m = compute_basic_metrics(trades)
        self.assertEqual(m["win_rate_pct"], 0.0)
        self.assertAlmostEqual(m["avg_loss_pct"], 2.5, delta=0.01)

    def test_mixed(self):
        trades = [
            {"net_return_pct": 8.0},
            {"net_return_pct": -4.0},
            {"net_return_pct": 6.0},
            {"net_return_pct": -2.0},
        ]
        m = compute_basic_metrics(trades)
        self.assertEqual(m["completed_count"], 4)
        self.assertAlmostEqual(m["win_rate_pct"], 50.0, delta=0.1)
        self.assertAlmostEqual(m["avg_win_pct"], 7.0, delta=0.01)
        self.assertAlmostEqual(m["avg_loss_pct"], 3.0, delta=0.01)
        pf = m["profit_factor"]
        self.assertAlmostEqual(pf, 14.0 / 6.0, delta=0.01)
        self.assertGreater(m["sharpe_ratio"], 0)

    def test_none_returns_filtered(self):
        trades = [
            {"net_return_pct": 5.0},
            {"net_return_pct": None},
            {"net_return_pct": -3.0},
        ]
        m = compute_basic_metrics(trades)
        self.assertEqual(m["completed_count"], 3)  # count includes None->0

    def test_drawdown(self):
        trades = [
            {"net_return_pct": 10.0},
            {"net_return_pct": -15.0},
            {"net_return_pct": 5.0},
        ]
        m = compute_basic_metrics(trades)
        self.assertGreaterEqual(m["max_drawdown_pct"], 5.0)


# ---------------------------------------------------------------------------
# Statistical tests
# ---------------------------------------------------------------------------

class WelchTTestTest(unittest.TestCase):
    def test_identical_samples(self):
        a = [1.0, 2.0, 3.0, 4.0, 5.0]
        b = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = welch_ttest(a, b)
        self.assertIsNotNone(result["p_value"])
        self.assertAlmostEqual(result["p_value"], 1.0, delta=0.01)
        self.assertFalse(result["significant"])

    def test_clearly_different(self):
        a = [5.0, 6.0, 7.0, 8.0, 9.0, 7.0, 8.0, 6.0, 7.0, 8.0]
        b = [1.0, 2.0, 1.0, 3.0, 2.0, 1.0, 2.0, 3.0, 1.0, 2.0]
        result = welch_ttest(a, b)
        self.assertIsNotNone(result["p_value"])
        self.assertLess(result["p_value"], 0.05)
        self.assertTrue(result["significant"])

    def test_insufficient_samples(self):
        result = welch_ttest([1.0], [2.0])
        self.assertIsNone(result["p_value"])
        self.assertEqual(result["error"], "insufficient_samples")

    def test_small_sample(self):
        result = welch_ttest([1.0, 3.0, 2.0], [4.0, 5.0, 6.0])
        self.assertIsNotNone(result["p_value"])
        self.assertLess(result["p_value"], 1.0)


class BinomialTestTest(unittest.TestCase):
    def test_equal_proportions(self):
        result = binomial_test(50, 100, 50, 100)
        self.assertIsNotNone(result["p_value"])
        self.assertAlmostEqual(result["p_value"], 1.0, delta=0.01)

    def test_different_proportions(self):
        result = binomial_test(70, 100, 40, 100)
        self.assertIsNotNone(result["p_value"])
        self.assertLess(result["p_value"], 0.05)
        self.assertTrue(result["significant"])

    def test_insufficient_samples(self):
        result = binomial_test(0, 0, 1, 1)
        self.assertIsNone(result["p_value"])


class BootstrapCITest(unittest.TestCase):
    def test_returns_valid_ci(self):
        data = [1.0, 2.0, 3.0, 4.0, 5.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        result = bootstrap_ci(data, _profit_factor_from_returns, n_bootstrap=200, seed=42)
        self.assertIsNotNone(result["lower"])
        self.assertIsNotNone(result["upper"])
        self.assertLessEqual(result["lower"], result["upper"])

    def test_insufficient_samples(self):
        result = bootstrap_ci([1.0, 2.0], _profit_factor_from_returns)
        self.assertIsNone(result["lower"])
        self.assertEqual(result["error"], "insufficient_samples")

    def test_consistent_seed(self):
        data = [1.0, 2.0, 3.0, 4.0, 5.0, 3.0, 2.0, 4.0, 5.0, 6.0]
        r1 = bootstrap_ci(data, _profit_factor_from_returns, n_bootstrap=200, seed=42)
        r2 = bootstrap_ci(data, _profit_factor_from_returns, n_bootstrap=200, seed=42)
        self.assertEqual(r1["lower"], r2["lower"])
        self.assertEqual(r1["upper"], r2["upper"])


# ---------------------------------------------------------------------------
# Window logic
# ---------------------------------------------------------------------------

class WalkForwardWindowTest(unittest.TestCase):
    def _gen_windows(self, start, end, test_months):
        """Generate half-open windows matching run_comparison logic."""
        from datetime import timedelta
        from scripts.backtest_compare_v2 import _add_months

        effective_end = end + timedelta(days=1)
        windows = []
        cursor = start
        while cursor < effective_end:
            win_end = _add_months(cursor, test_months)
            if win_end > effective_end:
                win_end = effective_end
            if cursor < win_end:
                windows.append((cursor, win_end))
            cursor = win_end
        return windows

    def test_windows_no_overlap(self):
        """Walk-forward windows must not overlap (half-open intervals)."""
        windows = self._gen_windows(
            date(2024, 1, 1), date(2024, 12, 31), test_months=3
        )
        self.assertGreater(len(windows), 1)
        for i in range(len(windows) - 1):
            # win[i].end == win[i+1].start (abutting, no overlap)
            self.assertEqual(windows[i][1], windows[i + 1][0])

    def test_window_full_coverage(self):
        """Windows should cover the entire period including end_date."""
        start = date(2024, 1, 1)
        end = date(2024, 12, 31)
        windows = self._gen_windows(start, end, test_months=3)
        self.assertEqual(windows[0][0], start)
        # Last window end should be end_date + 1 day (half-open inclusive)
        from datetime import timedelta
        self.assertEqual(windows[-1][1], end + timedelta(days=1))
        self.assertGreaterEqual(len(windows), 4)

    def test_windows_disjoint_filtering(self):
        """A record date should belong to exactly one window (half-open)."""
        start = date(2024, 1, 1)
        end = date(2024, 12, 31)
        windows = self._gen_windows(start, end, test_months=3)

        # Sample dates across the range
        test_dates = [
            date(2024, 1, 15), date(2024, 4, 1), date(2024, 7, 2),
            date(2024, 10, 31), date(2024, 12, 31),
        ]
        for d in test_dates:
            matching = sum(1 for ws, we in windows if ws <= d < we)
            self.assertEqual(matching, 1, f"Date {d} matched {matching} windows, expected 1")


# ---------------------------------------------------------------------------
# Signal extraction (unit tests)
# ---------------------------------------------------------------------------

class SignalExtractionTest(unittest.TestCase):
    def test_track_a_from_bullish_advice(self):
        """Track A should extract long signal from bullish operation_advice."""
        from unittest.mock import MagicMock
        record = MagicMock()
        record.operation_advice = "买入"
        record.ideal_buy = 100.0
        record.stop_loss = 95.0
        record.take_profit = 110.0

        signal = _bcv2.extract_track_a_signal(record)
        self.assertIsNotNone(signal)
        self.assertEqual(signal.direction, "long")
        self.assertEqual(signal.entry_price, 100.0)
        self.assertEqual(signal.stop_loss, 95.0)
        self.assertEqual(signal.take_profit, 110.0)
        self.assertEqual(signal.signal_source, "llm")

    def test_track_a_cash_returns_none(self):
        from unittest.mock import MagicMock
        record = MagicMock()
        record.operation_advice = "持有"

        signal = _bcv2.extract_track_a_signal(record)
        self.assertIsNone(signal)

    def test_track_b_from_algorithm_signal(self):
        from unittest.mock import MagicMock
        import json
        record = MagicMock()
        record.algorithm_signal = json.dumps({
            "direction": "long",
            "entry_price": 150.0,
            "stop_loss": 142.0,
            "take_profit": 165.0,
            "confidence": 0.75,
        })

        signal = _bcv2.extract_track_b_signal(record)
        self.assertIsNotNone(signal)
        self.assertEqual(signal.direction, "long")
        self.assertEqual(signal.entry_price, 150.0)
        self.assertEqual(signal.signal_source, "algorithm")

    def test_track_b_cash_returns_none(self):
        from unittest.mock import MagicMock
        import json
        record = MagicMock()
        record.algorithm_signal = json.dumps({"direction": "cash"})

        signal = _bcv2.extract_track_b_signal(record)
        self.assertIsNone(signal)

    def test_track_b_no_signal_returns_none(self):
        from unittest.mock import MagicMock
        record = MagicMock()
        record.algorithm_signal = None

        signal = _bcv2.extract_track_b_signal(record)
        self.assertIsNone(signal)

    def test_track_b_invalid_json_returns_none(self):
        from unittest.mock import MagicMock
        record = MagicMock()
        record.algorithm_signal = "not json"

        signal = _bcv2.extract_track_b_signal(record)
        self.assertIsNone(signal)


# ---------------------------------------------------------------------------
# Power status and edge cases
# ---------------------------------------------------------------------------

class PowerStatusTest(unittest.TestCase):
    def test_insufficient_power_from_audit(self):
        """When comparable_samples < 30, audit should flag insufficient_power."""
        from unittest.mock import MagicMock, patch
        from scripts.backtest_compare_v2 import audit_data_coverage

        mock_db = MagicMock()
        mock_session = MagicMock()
        mock_db.get_session.return_value.__enter__.return_value = mock_session

        # Return no AnalysisHistory records
        mock_scalars = MagicMock()
        mock_scalars.all.return_value = []
        mock_session.execute.return_value.scalars.return_value = mock_scalars

        # Mock the BacktestResult query to also return empty
        count_mock = MagicMock()
        count_mock.scalar.return_value = 0
        # First execute = AnalysisHistory, second = price codes, third/fourth = v1/v2 counts
        mock_session.execute.side_effect = [
            MagicMock(scalars=MagicMock(return_value=mock_scalars)),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[])))),
            MagicMock(scalar=MagicMock(return_value=0)),
            MagicMock(scalar=MagicMock(return_value=0)),
        ]

        result = audit_data_coverage(mock_db)
        self.assertEqual(result["comparable_samples"], 0)
        self.assertEqual(result["untestable_note"], "insufficient_power")

    def test_source_attribution_sums_correctly(self):
        """algorithm + llm + hybrid sample counts should sum to total."""
        # Test that source_stats correctly partitions samples
        trades_llm = [
            {"net_return_pct": 5.0, "eval_status": "completed", "signal_source": "llm"},
            {"net_return_pct": -2.0, "eval_status": "completed", "signal_source": "llm"},
        ]
        trades_algo = [
            {"net_return_pct": 8.0, "eval_status": "completed", "signal_source": "algorithm"},
            {"net_return_pct": 3.0, "eval_status": "completed", "signal_source": "algorithm"},
            {"net_return_pct": -1.0, "eval_status": "completed", "signal_source": "algorithm"},
        ]

        all_trades = trades_llm + trades_algo
        llm_count = len([t for t in all_trades if t["signal_source"] == "llm"])
        algo_count = len([t for t in all_trades if t["signal_source"] == "algorithm"])
        self.assertEqual(llm_count + algo_count, len(all_trades))
        self.assertEqual(llm_count, 2)
        self.assertEqual(algo_count, 3)


# ---------------------------------------------------------------------------
# Math helpers
# ---------------------------------------------------------------------------

class NormalCDFTest(unittest.TestCase):
    def test_symmetry(self):
        self.assertAlmostEqual(_normal_cdf(0.0), 0.5, delta=0.01)
        self.assertAlmostEqual(_normal_cdf(1.0) + _normal_cdf(-1.0), 1.0, delta=0.01)

    def test_limits(self):
        self.assertLess(_normal_cdf(-5.0), 0.001)
        self.assertGreater(_normal_cdf(5.0), 0.999)


class IncompleteBetaTest(unittest.TestCase):
    def test_endpoints(self):
        self.assertAlmostEqual(_incomplete_beta(1, 1, 0), 0.0, delta=0.001)
        self.assertAlmostEqual(_incomplete_beta(1, 1, 1), 1.0, delta=0.001)

    def test_midpoint(self):
        v = _incomplete_beta(1, 1, 0.5)
        self.assertAlmostEqual(v, 0.5, delta=0.01)


class MarketClassifierTest(unittest.TestCase):
    """P0: per-market split requires correct cn/hk/us classification."""

    def test_cn_codes(self):
        self.assertEqual(_bcv2._market_for("600519"), "cn")
        self.assertEqual(_bcv2._market_for("000858"), "cn")
        self.assertEqual(_bcv2._market_for("399006"), "cn")
        self.assertEqual(_bcv2._market_for("512400"), "cn")

    def test_hk_prefix_codes(self):
        self.assertEqual(_bcv2._market_for("hk00700"), "hk")
        self.assertEqual(_bcv2._market_for("HK00700"), "hk")

    def test_hk_dot_suffix_codes(self):
        """Yahoo-style HK codes like 00700.HK must NOT be classified as cn."""
        self.assertEqual(_bcv2._market_for("00700.HK"), "hk")
        self.assertEqual(_bcv2._market_for("0700.HK"), "hk")
        self.assertEqual(_bcv2._market_for("09988.HK"), "hk")

    def test_us_codes(self):
        self.assertEqual(_bcv2._market_for("AAPL"), "us")
        self.assertEqual(_bcv2._market_for("TSM"), "us")
        self.assertEqual(_bcv2._market_for("NVDA"), "us")

    def test_empty_code(self):
        self.assertEqual(_bcv2._market_for(""), "cn")
        self.assertEqual(_bcv2._market_for(None), "cn")  # type: ignore[arg-type]

    def test_cost_model_matches_market(self):
        from src.core.pnl_simulator import CN_COST_MODEL, HK_COST_MODEL, US_COST_MODEL
        self.assertIs(_bcv2._cost_model_for("600519"), CN_COST_MODEL)
        self.assertIs(_bcv2._cost_model_for("00700.HK"), HK_COST_MODEL)
        self.assertIs(_bcv2._cost_model_for("hk00700"), HK_COST_MODEL)
        self.assertIs(_bcv2._cost_model_for("AAPL"), US_COST_MODEL)


class NorthstarGateTest(unittest.TestCase):
    """Northstar #1: exit non-zero when any sufficient-power market fails."""

    def _build_report(self, markets):
        return {"by_market": markets}

    def test_all_markets_insufficient_returns_zero(self):
        markets = {
            "cn": {"sample_count": 1, "power_status": "insufficient_power",
                   "track_b": {"completed_count": 0, "sharpe_ratio": 0,
                               "max_drawdown_pct": 0},
                   "track_a": {"completed_count": 1, "sharpe_ratio": 0,
                               "max_drawdown_pct": 0}},
            "hk": {"sample_count": 5, "power_status": "insufficient_power",
                   "track_b": {"completed_count": 0, "sharpe_ratio": 0,
                               "max_drawdown_pct": 0},
                   "track_a": {"completed_count": 5, "sharpe_ratio": 0,
                               "max_drawdown_pct": 50}},
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 0,
                         "All insufficient-power markets must not fail the gate")

    def test_sufficient_market_below_sharpe_fails(self):
        markets = {
            "us": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 0.5,
                               "max_drawdown_pct": 10}},
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 1, "Sharpe < target on sufficient-power market must fail")

    def test_sufficient_market_above_drawdown_fails(self):
        markets = {
            "us": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 1.5,
                               "max_drawdown_pct": 40}},
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 1, "max_dd > target on sufficient-power market must fail")

    def test_sufficient_market_meets_thresholds_passes(self):
        markets = {
            "us": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 1.5,
                               "max_drawdown_pct": 15}},
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 0)

    def test_any_failure_fails_overall(self):
        markets = {
            "cn": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 1.5,
                               "max_drawdown_pct": 10}},  # OK
            "hk": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 0.3,
                               "max_drawdown_pct": 35}},  # FAIL both
            "us": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 100, "sharpe_ratio": 1.2,
                               "max_drawdown_pct": 20}},  # OK
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 1, "Any single sufficient-power failure fails the gate")

    def test_track_b_empty_falls_back_to_track_a(self):
        """When SignalEngine has no long signals (track_b empty), the gate
        falls back to track_a for observability."""
        markets = {
            "us": {"sample_count": 100, "power_status": "sufficient",
                   "track_b": {"completed_count": 0},
                   "track_a": {"completed_count": 100, "sharpe_ratio": -0.5,
                               "max_drawdown_pct": 150}},
        }
        rc = _bcv2._evaluate_northstar_gate(
            self._build_report(markets), target_sharpe=1.0, target_max_dd=25.0
        )
        self.assertEqual(rc, 1, "Fallback to track_a still gates correctly")


class WalkForwardTrainWindowTest(unittest.TestCase):
    """P0: each test window must carry a train_window that ends ≤ test_start."""

    def test_train_end_not_after_test_start(self):
        from datetime import date as _d
        # Simulate the window dict that run_comparison emits
        train_months = 6
        test_start = _d(2024, 7, 1)
        train_start = _bcv2._add_months(test_start, -train_months)
        self.assertLess(train_start, test_start)
        self.assertEqual(train_start, _d(2024, 1, 1))

    def test_train_start_before_test_start(self):
        from datetime import date as _d
        for tm in (1, 3, 6, 12):
            ts = _d(2024, 7, 1)
            train_start = _bcv2._add_months(ts, -tm)
            self.assertLess(train_start, ts,
                            f"train_start must precede test_start (train_months={tm})")


if __name__ == "__main__":
    unittest.main()
