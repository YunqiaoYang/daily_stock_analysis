# -*- coding: utf-8 -*-
"""P0-b — SignalContext.capital_flow + CAPITAL_INFLOW_STRONG / CAPITAL_OUTFLOW 规则单测.

照搬 tests/test_broker_queue_signal_rule.py 的「新字段 + 新规则」端到端结构:
- SignalContext 追加 capital_flow 字段，append-only，缺失/空安全。
- CAPITAL_INFLOW_STRONG / CAPITAL_OUTFLOW 规则属 volume 类，只贡献权重，不碰价位。
- 降级不阻断: capital_flow=None / {} / 字段缺失时规则不 fire 且不抛。
- CapitalFlow.as_dict() 暴露规则要读的字段形状。
"""

from __future__ import annotations

import unittest

from src.analysis_config import SignalEngineConfig, SignalEngineRuleConfig
from src.services.capital_flow_service import CapitalFlow
from src.services.signal_engine import SignalContext, SignalEngine


# ── helpers ───────────────────────────────────────────────────────────────────

def _ctx_with_capital_flow(capital_flow=None) -> SignalContext:
    return SignalContext(code="600519", market="cn", capital_flow=capital_flow)


def _engine_with_rule_weight(name: str, weight: float, long_threshold: float = 1.0) -> SignalEngine:
    """Configure a single capital-flow rule to a tipping weight."""
    config = SignalEngineConfig(
        enabled=True,
        long_threshold=long_threshold,
        rules={name: SignalEngineRuleConfig(weight=weight, enabled=True)},
    )
    return SignalEngine(config)


# ── CapitalFlow.as_dict ─────────────────────────────────────────────────────

class CapitalFlowAsDictTest(unittest.TestCase):
    def test_as_dict_exposes_rule_fields(self):
        cf = CapitalFlow(
            code="600519",
            market="cn",
            main_force_direction="inflow",
            main_force_net_flow_5d=12.3,
            north_bound_flow_5d=4.5,
            large_order_ratio_5d=33.3,
            sector_rotation_signal="accelerating_in",
            source_notes=["main_force"],
        )
        d = cf.as_dict()
        self.assertEqual(d["main_force_direction"], "inflow")
        self.assertEqual(d["main_force_net_flow_5d"], 12.3)
        self.assertEqual(d["north_bound_flow_5d"], 4.5)
        self.assertEqual(d["large_order_ratio_5d"], 33.3)
        self.assertEqual(d["sector_rotation_signal"], "accelerating_in")

    def test_as_dict_handles_missing_optional_fields(self):
        cf = CapitalFlow(code="AAPL", market="us")
        d = cf.as_dict()
        # Keys present even when values are None (append-only contract).
        self.assertIn("main_force_direction", d)
        self.assertIsNone(d["main_force_direction"])


# ── SignalContext field ─────────────────────────────────────────────────────

class SignalContextCapitalFlowFieldTest(unittest.TestCase):
    def test_construct_with_capital_flow_does_not_raise(self):
        """__slots__ 正确性: 构造带 capital_flow 不抛 AttributeError."""
        ctx = SignalContext(
            code="600519",
            market="cn",
            capital_flow={"main_force_direction": "inflow"},
        )
        self.assertEqual(ctx.capital_flow["main_force_direction"], "inflow")

    def test_default_capital_flow_is_empty_dict(self):
        ctx = SignalContext(code="600519", market="cn")
        self.assertEqual(ctx.capital_flow, {})

    def test_none_capital_flow_normalized_to_empty_dict(self):
        ctx = SignalContext(code="600519", market="cn", capital_flow=None)
        self.assertEqual(ctx.capital_flow, {})

    def test_legacy_construction_unaffected(self):
        ctx = SignalContext(code="X", market="cn", trend_analysis={"ma5": 10.0})
        self.assertEqual(ctx.capital_flow, {})

    def test_broker_queue_and_capital_flow_coexist(self):
        """两个新字段并存（__slots__ 同步无遗漏）."""
        ctx = SignalContext(
            code="600519",
            market="cn",
            broker_queue={"broker_status": "NEUTRAL"},
            capital_flow={"main_force_direction": "inflow"},
        )
        self.assertEqual(ctx.broker_queue["broker_status"], "NEUTRAL")
        self.assertEqual(ctx.capital_flow["main_force_direction"], "inflow")


# ── CAPITAL_INFLOW_STRONG rule ──────────────────────────────────────────────

class CapitalInflowStrongRuleTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_no_capital_flow_rule_does_not_fire(self):
        ctx = SignalContext(code="600519", market="cn")
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_INFLOW_STRONG", names)

    def test_empty_capital_flow_rule_does_not_fire(self):
        ctx = _ctx_with_capital_flow({})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_INFLOW_STRONG", names)

    def test_inflow_direction_fires(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "inflow"})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("CAPITAL_INFLOW_STRONG", names)

    def test_balanced_direction_does_not_fire(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "balanced"})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_INFLOW_STRONG", names)

    def test_none_direction_does_not_fire(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": None})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_INFLOW_STRONG", names)

    def test_rule_is_volume_category(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "inflow"})
        signal = self.engine.generate_signal("600519", ctx)
        triggered = [r for r in (signal.triggered_rules or [])
                     if r["name"] == "CAPITAL_INFLOW_STRONG"]
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0]["category"], "volume")

    def test_inflow_tips_long_with_high_weight(self):
        engine = _engine_with_rule_weight("CAPITAL_INFLOW_STRONG", weight=1.5,
                                          long_threshold=1.0)
        ctx = _ctx_with_capital_flow({"main_force_direction": "inflow"})
        signal = engine.generate_signal("600519", ctx)
        self.assertEqual(signal.direction, "long")


# ── CAPITAL_OUTFLOW rule ────────────────────────────────────────────────────

class CapitalOutflowRuleTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_outflow_direction_fires(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "outflow"})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("CAPITAL_OUTFLOW", names)

    def test_inflow_direction_does_not_fire_outflow(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "inflow"})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_OUTFLOW", names)

    def test_balanced_does_not_fire_outflow(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "balanced"})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_OUTFLOW", names)

    def test_empty_does_not_fire_outflow(self):
        ctx = _ctx_with_capital_flow({})
        signal = self.engine.generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("CAPITAL_OUTFLOW", names)

    def test_rule_is_volume_category(self):
        ctx = _ctx_with_capital_flow({"main_force_direction": "outflow"})
        signal = self.engine.generate_signal("600519", ctx)
        triggered = [r for r in (signal.triggered_rules or [])
                     if r["name"] == "CAPITAL_OUTFLOW"]
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0]["category"], "volume")

    def test_outflow_tips_cash_with_negative_weight(self):
        """负权重 + outflow → 看空贡献，不应 long."""
        engine = _engine_with_rule_weight("CAPITAL_OUTFLOW", weight=-1.5,
                                          long_threshold=1.0)
        ctx = _ctx_with_capital_flow({"main_force_direction": "outflow"})
        signal = engine.generate_signal("600519", ctx)
        self.assertNotEqual(signal.direction, "long")


# ── as_dict → rule end-to-end ───────────────────────────────────────────────

class CapitalFlowAsDictDrivesRuleTest(unittest.TestCase):
    def test_real_capital_flow_as_dict_drives_inflow_rule(self):
        cf = CapitalFlow(
            code="600519",
            market="cn",
            main_force_direction="inflow",
            main_force_net_flow_5d=10.0,
            source_notes=["main_force"],
        )
        ctx = SignalContext(code="600519", market="cn", capital_flow=cf.as_dict())
        signal = SignalEngine().generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("CAPITAL_INFLOW_STRONG", names)


if __name__ == "__main__":
    unittest.main()
