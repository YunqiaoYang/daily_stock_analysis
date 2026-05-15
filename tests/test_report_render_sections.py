# -*- coding: utf-8 -*-
"""Tests for the new report render sections introduced after the audit.

Each helper takes structured input (dashboard sub-dict or AnalysisResult-like
object) and returns a list of markdown lines. The tests cover:
  - happy-path rendering (each indicator appears)
  - empty-input short-circuit (helpers return [])
  - partial-data tolerance (missing fields don't crash)
  - text fallbacks when structured data is absent
"""

from __future__ import annotations

import unittest
from typing import Any, Dict
from unittest.mock import MagicMock

from src.notification import NotificationService


class _FakeResult:
    """Minimal stand-in for AnalysisResult with the fields the helpers read."""

    def __init__(self, **kwargs):
        self.algorithm_signal = kwargs.get("algorithm_signal")
        self.signal_override = kwargs.get("signal_override")
        self.market_sentiment = kwargs.get("market_sentiment", "")
        self.fundamental_analysis = kwargs.get("fundamental_analysis", "")
        self.key_points = kwargs.get("key_points", "")
        self.short_term_outlook = kwargs.get("short_term_outlook", "")
        self.medium_term_outlook = kwargs.get("medium_term_outlook", "")


class EnhancedIndicatorsTest(unittest.TestCase):
    def test_full_block_renders_each_indicator(self):
        enhanced = {
            "macd_rsi": {
                "dif": 4.38, "dea": 2.68, "bar": 3.42,
                "macd_status": "多头排列",
                "rsi_12": 65.2,
                "rsi_status": "强势区域",
            },
            "adx": {
                "value": 30.05, "regime": "trending",
                "di_plus": 27.97, "di_minus": 10.57,
                "signal": "ADX confirmed",
            },
            "obv": {"divergence": "none", "signal": "OBV neutral"},
            "ichimoku": {"tenkan": 100, "kijun": 95, "cloud_top": 102, "cloud_bottom": 90, "signal": "above cloud"},
            "atr": {"atr": 5.39, "ratio": 14.35},
        }
        lines = NotificationService._format_enhanced_indicators_block(enhanced, "zh")
        joined = "\n".join(lines)
        self.assertIn("MACD", joined)
        self.assertIn("DIF=4.38", joined)
        self.assertIn("RSI", joined)
        self.assertIn("ADX=30.05", joined)
        self.assertIn("OBV", joined)
        self.assertIn("Ichimoku", joined)
        self.assertIn("ATR", joined)

    def test_empty_input_returns_empty_list(self):
        self.assertEqual(NotificationService._format_enhanced_indicators_block({}, "zh"), [])
        self.assertEqual(NotificationService._format_enhanced_indicators_block(None, "zh"), [])

    def test_partial_indicators(self):
        enhanced = {"adx": {"value": 25, "regime": "ranging"}}
        lines = NotificationService._format_enhanced_indicators_block(enhanced, "zh")
        joined = "\n".join(lines)
        self.assertIn("ADX=25", joined)
        self.assertNotIn("MACD", joined)
        self.assertNotIn("ATR", joined)


class ChanTheoryTest(unittest.TestCase):
    def test_meaningful_chan_renders(self):
        chan = {
            "trend_status": "up",
            "current_position": "above_hub",
            "hub_count": 2,
            "divergence_count": 1,
            "buy_signals": ["1st-class buy", "2nd-class buy"],
            "sell_signals": [],
        }
        lines = NotificationService._format_chan_theory_block(chan, "zh")
        joined = "\n".join(lines)
        self.assertIn("缠论", joined)
        self.assertIn("趋势=up", joined)
        self.assertIn("中枢数=2", joined)
        self.assertIn("1st-class buy", joined)

    def test_default_unknown_chan_skipped(self):
        chan = {
            "trend_status": "unknown",
            "current_position": "no_hub",
            "hub_count": 0,
            "divergence_count": 0,
            "buy_signals": [],
            "sell_signals": [],
        }
        self.assertEqual(NotificationService._format_chan_theory_block(chan, "zh"), [])

    def test_none_chan_safe(self):
        self.assertEqual(NotificationService._format_chan_theory_block(None, "zh"), [])


class AlgorithmSignalTest(unittest.TestCase):
    def test_full_algo_signal(self):
        result = _FakeResult(algorithm_signal={
            "direction": "long",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "take_profit": 110.0,
            "confidence": 0.72,
            "signal_source": "algorithm",
            "triggered_rules": [
                {"name": "OBV_BEARISH_DIVERGENCE", "category": "momentum", "evidence": "OBV 顶背离"},
                {"name": "MA_BULLISH_ALIGNMENT", "category": "trend"},
            ],
        })
        lines = NotificationService._format_algorithm_signal_block(result, "zh")
        joined = "\n".join(lines)
        self.assertIn("算法方向", joined)
        self.assertIn("long", joined)
        self.assertIn("0.72", joined)
        self.assertIn("entry=100.0", joined)
        self.assertIn("OBV_BEARISH_DIVERGENCE", joined)
        self.assertIn("MA_BULLISH_ALIGNMENT", joined)

    def test_override_request_rendered(self):
        result = _FakeResult(
            algorithm_signal={"direction": "cash", "confidence": 0.0, "signal_source": "algorithm"},
            signal_override={"reason": "新闻强催化", "divergence_pct": 4.2},
        )
        lines = NotificationService._format_algorithm_signal_block(result, "zh")
        joined = "\n".join(lines)
        self.assertIn("LLM override", joined)
        self.assertIn("新闻强催化", joined)
        self.assertIn("4.2", joined)

    def test_empty_algo_returns_empty(self):
        result = _FakeResult(algorithm_signal=None)
        self.assertEqual(NotificationService._format_algorithm_signal_block(result, "zh"), [])


class MarketSentimentTest(unittest.TestCase):
    def test_structured_thermometer(self):
        dashboard = {
            "market_sentiment": {
                "temperature": "risk_on",
                "score": 72,
                "percentile_1y": 0.85,
                "components": {"advance_decline": 0.6, "vix": 18.2},
                "sector_sentiment": {"sector_name": "tech", "strength": 0.9, "signal": "rotation_in"},
            },
        }
        result = _FakeResult()
        lines = NotificationService._format_market_sentiment_block(dashboard, result)
        joined = "\n".join(lines)
        self.assertIn("市场情绪", joined)
        self.assertIn("risk_on", joined)
        self.assertIn("score=72", joined)
        self.assertIn("板块=tech", joined)

    def test_fallback_to_text(self):
        result = _FakeResult(market_sentiment="今日大盘情绪偏暖")
        lines = NotificationService._format_market_sentiment_block({}, result)
        self.assertEqual(len(lines), 1)
        self.assertIn("今日大盘情绪偏暖", lines[0])

    def test_empty_returns_empty(self):
        result = _FakeResult()
        self.assertEqual(NotificationService._format_market_sentiment_block({}, result), [])


class FundamentalSignalTest(unittest.TestCase):
    def test_full_signal(self):
        dashboard = {
            "fundamental_signal": {
                "valuation_zscore": -1.2,
                "earnings_surprise": 7.5,
                "revision_momentum": 3.1,
                "quality_score": 78,
                "raw_pe": 22.4,
                "raw_pb": 5.1,
                "raw_roe": 0.18,
                "source_notes": "yfinance:AAPL",
            },
        }
        result = _FakeResult()
        lines = NotificationService._format_fundamental_signal_block(dashboard, result)
        joined = "\n".join(lines)
        self.assertIn("PE=22.4", joined)
        self.assertIn("估值z=-1.2", joined)
        self.assertIn("EPS surprise=7.5", joined)
        self.assertIn("质量分=78", joined)
        self.assertIn("yfinance:AAPL", joined)

    def test_fallback_to_text(self):
        result = _FakeResult(fundamental_analysis="行业龙头，估值合理")
        lines = NotificationService._format_fundamental_signal_block({}, result)
        self.assertEqual(len(lines), 1)
        self.assertIn("行业龙头", lines[0])

    def test_empty_returns_empty(self):
        result = _FakeResult()
        self.assertEqual(NotificationService._format_fundamental_signal_block({}, result), [])


class KeyPointsTest(unittest.TestCase):
    def test_newline_separated_points(self):
        result = _FakeResult(
            key_points="主升浪强势\n量能放大\n板块联动\n基本面稳定",
            short_term_outlook="3-5日震荡偏多",
            medium_term_outlook="2 周内看新高",
        )
        lines = NotificationService._format_key_points_block(result, "zh")
        joined = "\n".join(lines)
        self.assertIn("主升浪强势", joined)
        self.assertIn("板块联动", joined)
        self.assertIn("3-5日震荡偏多", joined)
        self.assertIn("2 周内看新高", joined)

    def test_semicolon_separated_points(self):
        result = _FakeResult(key_points="主升浪强势; 量能放大; 板块联动")
        lines = NotificationService._format_key_points_block(result, "zh")
        joined = "\n".join(lines)
        self.assertIn("主升浪强势", joined)
        self.assertIn("板块联动", joined)

    def test_placeholder_skipped(self):
        result = _FakeResult(key_points="待补充")
        self.assertEqual(NotificationService._format_key_points_block(result, "zh"), [])

    def test_empty_returns_empty(self):
        self.assertEqual(NotificationService._format_key_points_block(_FakeResult(), "zh"), [])


class RiskManagementBlockTest(unittest.TestCase):
    def test_full_risk_block(self):
        dashboard = {
            "risk_management": {"建议仓位": "轻仓", "盈亏比目标": ">2:1"},
            "entry_signals": {
                "理想入场点": {"价格范围": "$28-$31", "条件": "回踩MA5"},
            },
            "exit_signals": {"止损位": "$23.70", "止损条件": "跌破MA20"},
            "avoid_signals": ["RSI > 80", "持仓过周末"],
        }
        lines = NotificationService._format_risk_management_block(dashboard)
        joined = "\n".join(lines)
        self.assertIn("风险管理", joined)
        self.assertIn("轻仓", joined)
        self.assertIn("LLM 入场信号", joined)
        self.assertIn("$28-$31", joined)
        self.assertIn("LLM 出场信号", joined)
        self.assertIn("应避免", joined)
        self.assertIn("RSI > 80", joined)

    def test_empty_returns_empty(self):
        self.assertEqual(NotificationService._format_risk_management_block({}), [])


if __name__ == "__main__":
    unittest.main()
