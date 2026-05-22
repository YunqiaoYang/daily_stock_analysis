# -*- coding: utf-8 -*-
"""P0 broker queue Phase 3 — SignalContext.broker_queue + BROKER_INSTITUTIONAL_BUY 规则单测.

照搬 tests/test_fundamental_news_signals.py 的「新字段 + 新规则」端到端结构:
- SignalContext 追加 broker_queue 字段，append-only，缺失/空安全。
- BROKER_INSTITUTIONAL_BUY 规则属 volume 类，仅贡献看多权重，不碰价位。
- 降级不阻断: broker_queue=None / {} / 字段缺失时规则不 fire 且不抛。
"""

from __future__ import annotations

import unittest

from src.analysis_config import SignalEngineConfig, SignalEngineRuleConfig
from src.services.signal_engine import SignalContext, SignalEngine


# ── helpers ───────────────────────────────────────────────────────────────────

def _ctx_with_broker(broker_queue=None) -> SignalContext:
    return SignalContext(code="00700", market="hk", broker_queue=broker_queue)


def _engine_with_broker_weight(weight: float, long_threshold: float = 1.0) -> SignalEngine:
    """Configure BROKER_INSTITUTIONAL_BUY to a high weight so a single fire tips long."""
    config = SignalEngineConfig(
        enabled=True,
        long_threshold=long_threshold,
        rules={
            "BROKER_INSTITUTIONAL_BUY": SignalEngineRuleConfig(
                weight=weight, enabled=True
            )
        },
    )
    return SignalEngine(config)


# ── SignalContext field ─────────────────────────────────────────────────────

class SignalContextBrokerQueueFieldTest(unittest.TestCase):
    def test_construct_with_broker_queue_does_not_raise(self):
        """__slots__ 正确性: 构造带 broker_queue 不抛 AttributeError."""
        ctx = SignalContext(
            code="00700",
            market="hk",
            broker_queue={"broker_status": "INSTITUTIONAL_BUY", "imbalance": 0.5},
        )
        self.assertEqual(ctx.broker_queue["broker_status"], "INSTITUTIONAL_BUY")

    def test_default_broker_queue_is_empty_dict(self):
        """缺省 broker_queue → 空 dict（append-only，向后兼容）."""
        ctx = SignalContext(code="00700", market="hk")
        self.assertEqual(ctx.broker_queue, {})

    def test_none_broker_queue_normalized_to_empty_dict(self):
        ctx = SignalContext(code="00700", market="hk", broker_queue=None)
        self.assertEqual(ctx.broker_queue, {})

    def test_legacy_construction_unaffected(self):
        """旧调用（不传 broker_queue）仍工作，且 broker_queue 默认空."""
        ctx = SignalContext(code="X", market="cn", trend_analysis={"ma5": 10.0})
        self.assertEqual(ctx.broker_queue, {})


# ── BROKER_INSTITUTIONAL_BUY rule ───────────────────────────────────────────

class BrokerInstitutionalBuyRuleTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_no_broker_queue_rule_does_not_fire(self):
        """无 broker_queue 时规则不 fire，不抛."""
        ctx = SignalContext(code="00700", market="hk")
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_empty_broker_queue_rule_does_not_fire(self):
        ctx = _ctx_with_broker({})
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_institutional_buy_status_fires(self):
        ctx = _ctx_with_broker({"broker_status": "INSTITUTIONAL_BUY"})
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_high_imbalance_fires(self):
        """imbalance=0.5 > 0.3 阈值 → fire."""
        ctx = _ctx_with_broker({"broker_status": "NEUTRAL", "imbalance": 0.5})
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_low_imbalance_does_not_fire(self):
        """imbalance=0.1 < 0.3 阈值 且非机构买入状态 → 不 fire."""
        ctx = _ctx_with_broker({"broker_status": "NEUTRAL", "imbalance": 0.1})
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_missing_imbalance_fail_open(self):
        """broker_status 非机构买入且 imbalance 缺失 → 不 fire，不抛."""
        ctx = _ctx_with_broker({"broker_status": "NEUTRAL"})
        signal = self.engine.generate_signal("00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("BROKER_INSTITUTIONAL_BUY", names)

    def test_rule_is_volume_category(self):
        """规则归类为 volume."""
        ctx = _ctx_with_broker({"broker_status": "INSTITUTIONAL_BUY"})
        signal = self.engine.generate_signal("00700", ctx)
        triggered = signal.triggered_rules or []
        broker = [r for r in triggered if r["name"] == "BROKER_INSTITUTIONAL_BUY"]
        self.assertEqual(len(broker), 1)
        self.assertEqual(broker[0]["category"], "volume")

    def test_institutional_buy_tips_long_with_high_weight(self):
        """配高权重 + INSTITUTIONAL_BUY → direction long（规则参与算法看多打分）."""
        engine = _engine_with_broker_weight(weight=1.5, long_threshold=1.0)
        ctx = _ctx_with_broker({"broker_status": "INSTITUTIONAL_BUY"})
        signal = engine.generate_signal("00700", ctx)
        self.assertEqual(signal.direction, "long")

    def test_imbalance_tips_long_with_high_weight(self):
        """配高权重 + imbalance 0.5 → direction long."""
        engine = _engine_with_broker_weight(weight=1.5, long_threshold=1.0)
        ctx = _ctx_with_broker({"imbalance": 0.5})
        signal = engine.generate_signal("00700", ctx)
        self.assertEqual(signal.direction, "long")


if __name__ == "__main__":
    unittest.main()
