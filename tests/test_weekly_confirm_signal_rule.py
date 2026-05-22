# -*- coding: utf-8 -*-
"""P0-c — WEEKLY_TREND_CONFIRMED 规则单测.

照搬 tests/test_capital_flow_signal_rule.py 的「新规则」端到端结构：
- 规则从 trend_analysis dict 读 weekly_trend_confirmed（复用 trend_dict 注入链，
  无需新 SignalContext 字段）。
- 规则属 trend 类，仅贡献看多权重，不碰价位。
- 降级不阻断：weekly_trend_confirmed 缺失/False 时不 fire 且不抛。
"""

from __future__ import annotations

import unittest

from src.analysis_config import SignalEngineConfig, SignalEngineRuleConfig
from src.services.signal_engine import SignalContext, SignalEngine


# ── helpers ─────────────────────────────────────────────────────────────────


def _ctx_with_trend(trend_analysis=None) -> SignalContext:
    return SignalContext(code="600519", market="cn", trend_analysis=trend_analysis)


def _engine_with_rule_weight(name: str, weight: float, long_threshold: float = 1.0) -> SignalEngine:
    """Configure a single rule to a tipping weight (isolated scorecard)."""
    config = SignalEngineConfig(
        enabled=True,
        long_threshold=long_threshold,
        rules={name: SignalEngineRuleConfig(weight=weight, enabled=True)},
    )
    return SignalEngine(config)


# ── WEEKLY_TREND_CONFIRMED rule ─────────────────────────────────────────────


class WeeklyTrendConfirmedRuleTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_confirmed_true_fires(self):
        ctx = _ctx_with_trend({"weekly_trend_confirmed": True})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("WEEKLY_TREND_CONFIRMED", names)

    def test_confirmed_false_does_not_fire(self):
        ctx = _ctx_with_trend({"weekly_trend_confirmed": False})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("WEEKLY_TREND_CONFIRMED", names)

    def test_missing_key_does_not_fire(self):
        ctx = _ctx_with_trend({"ma5": 10.0})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("WEEKLY_TREND_CONFIRMED", names)

    def test_empty_trend_does_not_fire(self):
        ctx = _ctx_with_trend({})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("WEEKLY_TREND_CONFIRMED", names)

    def test_none_trend_does_not_raise(self):
        ctx = SignalContext(code="600519", market="cn")
        signal = self.engine.generate_signal("600519", ctx)  # must not raise
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("WEEKLY_TREND_CONFIRMED", names)

    def test_rule_is_trend_category(self):
        ctx = _ctx_with_trend({"weekly_trend_confirmed": True})
        signal = self.engine.generate_signal("600519", ctx)
        triggered = [r for r in (signal.triggered_rules or [])
                     if r["name"] == "WEEKLY_TREND_CONFIRMED"]
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0]["category"], "trend")

    def test_confirmed_tips_long_with_high_weight(self):
        engine = _engine_with_rule_weight("WEEKLY_TREND_CONFIRMED", weight=1.5,
                                          long_threshold=1.0)
        ctx = _ctx_with_trend({"weekly_trend_confirmed": True})
        signal = engine.generate_signal("600519", ctx)
        self.assertEqual(signal.direction, "long")


# ── trend_result.to_dict() drives the rule end-to-end ───────────────────────


class WeeklyTrendDictDrivesRuleTest(unittest.TestCase):
    def test_trend_result_to_dict_drives_rule(self):
        """复用红利：TrendAnalysisResult.to_dict() → trend_analysis → 规则命中。"""
        from src.stock_analyzer import TrendAnalysisResult

        result = TrendAnalysisResult(code="600519")
        result.weekly_trend_confirmed = True
        result.weekly_trend_signal = "✅ 周线多头确认"
        trend_dict = result.to_dict()

        ctx = SignalContext(code="600519", market="cn", trend_analysis=trend_dict)
        signal = SignalEngine().generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("WEEKLY_TREND_CONFIRMED", names)


if __name__ == "__main__":
    unittest.main()
