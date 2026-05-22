# -*- coding: utf-8 -*-
"""P0-c — _analyze_weekly_confirm 直测 + 3 技术债回归.

照搬 broker_queue / capital_flow 的「字段 + 行为」直测结构，但聚焦 analyzer
内部的周线确认逻辑（Part B 技术债修复）：

- ≥20 周多头 → weekly_trend_confirmed True；
- <20 周 → 「数据不可用」、confirmed False；
- enable_weekly_confirm=False → 跳过且 signal 文案正确（空开关补齐）；
- 入参 weekly_df **不被 mutate**（传入前后列数相同）；
- TrendAnalysisResult.to_dict() 含 weekly_trend_signal（dataclass field + to_dict）。

降级不阻断 + 不可变（AGENTS.md §7 / coding-style）。
"""

from __future__ import annotations

import unittest

import pandas as pd

from src.analysis_config import AnalysisConfig
from src.stock_analyzer import StockTrendAnalyzer, TrendAnalysisResult, TrendStatus


# ── helpers ─────────────────────────────────────────────────────────────────


def _weekly_df(closes: list[float]) -> pd.DataFrame:
    """构造一个周线 DataFrame（仅 'close' 列，analyzer 只读 close + iloc[-1]）。"""
    return pd.DataFrame({"close": closes})


def _bullish_weekly(n: int = 25) -> pd.DataFrame:
    """单调上升的 n 周收盘 → MA5 > MA10 > MA20 且 price > MA5（多头确认）。"""
    return _weekly_df([10.0 + i for i in range(n)])


def _bearish_weekly(n: int = 25) -> pd.DataFrame:
    """单调下降的 n 周收盘 → MA5 < MA10 < MA20（下降趋势）。"""
    return _weekly_df([10.0 + (n - i) for i in range(n)])


# ── _analyze_weekly_confirm 行为 ────────────────────────────────────────────


class AnalyzeWeeklyConfirmTest(unittest.TestCase):
    def setUp(self):
        self.analyzer = StockTrendAnalyzer()

    def test_bullish_20plus_weeks_confirms(self):
        result = TrendAnalysisResult(code="600519")
        self.analyzer._analyze_weekly_confirm(_bullish_weekly(25), result)
        self.assertTrue(result.weekly_trend_confirmed)
        self.assertIn(result.weekly_trend_status,
                      (TrendStatus.STRONG_BULL, TrendStatus.BULL))
        self.assertNotEqual(result.weekly_trend_signal, "")

    def test_fewer_than_20_weeks_unavailable(self):
        result = TrendAnalysisResult(code="600519")
        self.analyzer._analyze_weekly_confirm(_bullish_weekly(12), result)
        self.assertFalse(result.weekly_trend_confirmed)
        self.assertEqual(result.weekly_trend_signal, "周线数据不可用")

    def test_none_weekly_df_unavailable(self):
        result = TrendAnalysisResult(code="600519")
        self.analyzer._analyze_weekly_confirm(None, result)
        self.assertFalse(result.weekly_trend_confirmed)
        self.assertEqual(result.weekly_trend_signal, "周线数据不可用")

    def test_bearish_weekly_not_confirmed(self):
        result = TrendAnalysisResult(code="600519")
        self.analyzer._analyze_weekly_confirm(_bearish_weekly(25), result)
        self.assertFalse(result.weekly_trend_confirmed)
        self.assertEqual(result.weekly_trend_status, TrendStatus.BEAR)


# ── 技术债 (c): enable_weekly_confirm 空开关补齐 ─────────────────────────────


class WeeklyConfirmDisabledTest(unittest.TestCase):
    def test_disabled_skips_and_sets_signal(self):
        config = AnalysisConfig()
        config.enable_weekly_confirm = False
        analyzer = StockTrendAnalyzer(config=config)

        result = TrendAnalysisResult(code="600519")
        analyzer._analyze_weekly_confirm(_bullish_weekly(25), result)

        # 禁用时应跳过评分逻辑：不确认且有明确文案。
        self.assertFalse(result.weekly_trend_confirmed)
        self.assertEqual(result.weekly_trend_signal, "周线确认已禁用")

    def test_enabled_default_still_runs(self):
        """默认 enable_weekly_confirm=True 时正常评分（向后兼容）。"""
        analyzer = StockTrendAnalyzer()
        result = TrendAnalysisResult(code="600519")
        analyzer._analyze_weekly_confirm(_bullish_weekly(25), result)
        self.assertTrue(result.weekly_trend_confirmed)


# ── 技术债 (b): 不可变 — 入参 weekly_df 不被 mutate ─────────────────────────


class WeeklyConfirmImmutabilityTest(unittest.TestCase):
    def test_input_weekly_df_not_mutated(self):
        analyzer = StockTrendAnalyzer()
        weekly_df = _bullish_weekly(25)
        cols_before = list(weekly_df.columns)

        result = TrendAnalysisResult(code="600519")
        analyzer._analyze_weekly_confirm(weekly_df, result)

        cols_after = list(weekly_df.columns)
        # 入口 copy 防 mutate：MA5/MA10/MA20 不应被写回入参。
        self.assertEqual(cols_before, cols_after)
        self.assertNotIn("MA5", weekly_df.columns)
        self.assertNotIn("MA10", weekly_df.columns)
        self.assertNotIn("MA20", weekly_df.columns)


# ── 技术债 (a): to_dict 含 weekly_trend_signal ──────────────────────────────


class WeeklyTrendSignalToDictTest(unittest.TestCase):
    def test_dataclass_default_weekly_trend_signal_is_empty_str(self):
        result = TrendAnalysisResult(code="600519")
        self.assertEqual(result.weekly_trend_signal, "")

    def test_to_dict_contains_weekly_trend_signal(self):
        result = TrendAnalysisResult(code="600519")
        result.weekly_trend_signal = "✅ 周线多头确认"
        d = result.to_dict()
        self.assertIn("weekly_trend_signal", d)
        self.assertEqual(d["weekly_trend_signal"], "✅ 周线多头确认")

    def test_to_dict_weekly_trend_signal_after_confirm(self):
        analyzer = StockTrendAnalyzer()
        result = TrendAnalysisResult(code="600519")
        analyzer._analyze_weekly_confirm(_bullish_weekly(25), result)
        d = result.to_dict()
        self.assertIn("weekly_trend_signal", d)
        self.assertTrue(d["weekly_trend_confirmed"])


if __name__ == "__main__":
    unittest.main()
