# -*- coding: utf-8 -*-
"""P3 单元测试: 市场分层规则权重 (market_profile).

验证：
- 同一 SignalContext，仅 market 不同时，SignalEngine 评分应不同
- yaml 配置正确加载 market_profile 段
- 不配置 market_profile 时，行为与 P2 完全一致（向后兼容）
"""

from __future__ import annotations

import unittest

from src.analysis_config import (
    MarketProfileConfig,
    SignalEngineConfig,
    SignalEngineRuleConfig,
    load_signal_engine_config,
)
from src.services.fundamental_signal_service import FundamentalSignal
from src.services.signal_engine import SignalContext, SignalEngine


def _make_config_with_overrides(
    cn_weights=None, us_weights=None, hk_weights=None
) -> SignalEngineConfig:
    """Construct a SignalEngineConfig with per-market overrides for test isolation."""
    cfg = SignalEngineConfig()
    cfg.long_threshold = 1.5
    cfg.cash_threshold = -1.5

    def _overrides(weights):
        if not weights:
            return {}
        return {
            name: SignalEngineRuleConfig(weight=w, enabled=True)
            for name, w in weights.items()
        }

    cfg.market_profiles = {
        "cn": MarketProfileConfig(rule_overrides=_overrides(cn_weights)),
        "us": MarketProfileConfig(rule_overrides=_overrides(us_weights)),
        "hk": MarketProfileConfig(rule_overrides=_overrides(hk_weights)),
    }
    return cfg


def _ctx_low_valuation(market: str) -> SignalContext:
    """SignalContext where only FUND_VALUATION_LOW fires (one rule, deterministic)."""
    fs = FundamentalSignal(code="X", market=market, valuation_zscore=-2.0)
    return SignalContext(code="X", market=market, fundamental_signal=fs)


class MarketProfileWeightTest(unittest.TestCase):
    def test_yaml_loads_three_market_profiles(self):
        cfg = load_signal_engine_config()
        self.assertIn("cn", cfg.market_profiles)
        self.assertIn("us", cfg.market_profiles)
        self.assertIn("hk", cfg.market_profiles)
        # CN should have at least the 5 listed overrides
        self.assertGreaterEqual(len(cfg.market_profiles["cn"].rule_overrides), 5)

    def test_market_override_changes_weight(self):
        """Same firing rule, different market weights → different signal scores."""
        cfg = _make_config_with_overrides(
            cn_weights={"FUND_VALUATION_LOW": 1.6},  # cn pushes to long alone
            us_weights={"FUND_VALUATION_LOW": 0.4},  # us is below threshold
        )
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("X", _ctx_low_valuation("cn"))
        us_signal = engine.generate_signal("X", _ctx_low_valuation("us"))

        # CN: weight 1.6 > long_threshold 1.5 → long
        self.assertEqual(cn_signal.direction, "long",
                         "CN with override weight 1.6 should fire long")
        # US: weight 0.4 < 1.5 → cash
        self.assertEqual(us_signal.direction, "cash",
                         "US with override weight 0.4 should remain cash")

    def test_disabled_per_market(self):
        """Setting enabled=False per market should suppress the rule there."""
        cfg = _make_config_with_overrides()
        # Manually disable FUND_VALUATION_LOW in CN
        cfg.market_profiles["cn"].rule_overrides["FUND_VALUATION_LOW"] = (
            SignalEngineRuleConfig(weight=0.5, enabled=False)
        )
        # Leave US default (enabled, weight 0.5 from baseline rule)
        # But we need top-level rules.FUND_VALUATION_LOW configured too, since
        # _is_rule_enabled and weight fall through to rule.weight by default.
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("X", _ctx_low_valuation("cn"))
        us_signal = engine.generate_signal("X", _ctx_low_valuation("us"))
        cn_names = {r["name"] for r in (cn_signal.triggered_rules or [])}
        us_names = {r["name"] for r in (us_signal.triggered_rules or [])}
        self.assertNotIn("FUND_VALUATION_LOW", cn_names,
                         "Rule disabled per CN must not fire")
        self.assertIn("FUND_VALUATION_LOW", us_names,
                      "Rule still enabled in US (no override) should fire")

    def test_no_market_profile_falls_back_to_defaults(self):
        """When market_profiles is empty, behavior matches P2 (rule.weight)."""
        cfg = SignalEngineConfig()
        # No market_profiles, no rules dict — pure SignalRule defaults
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("X", _ctx_low_valuation("cn"))
        us_signal = engine.generate_signal("X", _ctx_low_valuation("us"))
        # Both should fire FUND_VALUATION_LOW (weight 0.5 default) — neither
        # reaches long_threshold alone but both must trigger the rule.
        cn_names = {r["name"] for r in (cn_signal.triggered_rules or [])}
        us_names = {r["name"] for r in (us_signal.triggered_rules or [])}
        self.assertIn("FUND_VALUATION_LOW", cn_names)
        self.assertIn("FUND_VALUATION_LOW", us_names)
        # Same signal direction in absence of any override
        self.assertEqual(cn_signal.direction, us_signal.direction)

    def test_market_profile_yaml_diverges_per_market(self):
        """Live yaml config — same rule has different weights across markets."""
        cfg = load_signal_engine_config()
        cn_w = cfg.market_profiles["cn"].rule_overrides.get("FUND_EARNINGS_BEAT")
        us_w = cfg.market_profiles["us"].rule_overrides.get("FUND_EARNINGS_BEAT")
        self.assertIsNotNone(cn_w)
        self.assertIsNotNone(us_w)
        # US should weight earnings higher than CN
        self.assertGreater(us_w.weight, cn_w.weight,
                           "US earnings rule weight must exceed CN per P3 design")


class PerMarketLongThresholdTest(unittest.TestCase):
    """Q0.5 — per-market long_threshold."""

    def test_yaml_loads_long_threshold_per_market(self):
        cfg = load_signal_engine_config()
        # Q0.5 data-driven: cn (cold, prior=1.5) > us (1.0) > hk (0.65 by p95).
        self.assertIsNotNone(cfg.market_profiles["us"].long_threshold)
        self.assertIsNotNone(cfg.market_profiles["hk"].long_threshold)
        self.assertIsNotNone(cfg.market_profiles["cn"].long_threshold)
        # cn (cold start, no data) should keep the strictest threshold
        self.assertGreater(
            cfg.market_profiles["cn"].long_threshold,
            cfg.market_profiles["us"].long_threshold,
            "CN long_threshold should be higher than US (no calibration data)",
        )
        # hk has the most dispersed score distribution → lowest threshold
        self.assertLess(
            cfg.market_profiles["hk"].long_threshold,
            cfg.market_profiles["us"].long_threshold,
            "HK long_threshold tuned down to hit ≥5% trigger rate per Q0",
        )

    def test_market_threshold_overrides_config_threshold(self):
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        # CN profile sets long_threshold=0.4 (very loose), only fires CN to long
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    "FUND_VALUATION_LOW": SignalEngineRuleConfig(weight=0.5, enabled=True),
                },
                long_threshold=0.4,
            ),
            "us": MarketProfileConfig(
                rule_overrides={
                    "FUND_VALUATION_LOW": SignalEngineRuleConfig(weight=0.5, enabled=True),
                },
                long_threshold=2.0,
            ),
        }
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("X", _ctx_low_valuation("cn"))
        us_signal = engine.generate_signal("X", _ctx_low_valuation("us"))
        # CN: weight 0.5 > threshold 0.4 → long
        self.assertEqual(cn_signal.direction, "long")
        # US: weight 0.5 < threshold 2.0 → cash
        self.assertEqual(us_signal.direction, "cash")

    def test_missing_per_market_threshold_falls_back(self):
        cfg = SignalEngineConfig()
        cfg.long_threshold = 0.4
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    "FUND_VALUATION_LOW": SignalEngineRuleConfig(weight=0.5, enabled=True),
                },
                long_threshold=None,  # fall back to top-level 0.4
            ),
        }
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("X", _ctx_low_valuation("cn"))
        # 0.5 > 0.4 → long
        self.assertEqual(cn_signal.direction, "long")


class BackwardCompatTest(unittest.TestCase):
    def test_signal_engine_with_no_config(self):
        """Constructing SignalEngine without any config must still work."""
        engine = SignalEngine()
        ctx = _ctx_low_valuation("cn")
        signal = engine.generate_signal("X", ctx)
        self.assertIsNotNone(signal)
        # Rule should fire at default weight
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_VALUATION_LOW", names)


if __name__ == "__main__":
    unittest.main()
