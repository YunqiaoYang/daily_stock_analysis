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


def _ctx_broker_institutional_buy(market: str) -> SignalContext:
    """SignalContext where only BROKER_INSTITUTIONAL_BUY fires.

    imbalance 0.6 > 0.3 → INSTITUTIONAL_BUY; no trend_analysis so no other
    rule can fire — deterministic single-rule context.
    """
    return SignalContext(
        code="hk00700",
        market=market,
        broker_queue={"broker_status": "INSTITUTIONAL_BUY", "imbalance": 0.6},
    )


class BrokerInstitutionalBuyMarketOverrideTest(unittest.TestCase):
    """Phase 5 — per-market rule_overrides for BROKER_INSTITUTIONAL_BUY.

    HK is the only LV2 real-time / authoritative source (weight 0.3); US is
    delayed → de-weighted (0.15); CN does not support BROKER → disabled so the
    rule never becomes a dead rule in the scorecard.
    """

    _RULE = "BROKER_INSTITUTIONAL_BUY"

    def test_hk_override_fires_and_drives_long(self):
        """HK: weight 0.3 enabled. With a loose HK threshold the rule fires long."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        cfg.market_profiles = {
            "hk": MarketProfileConfig(
                rule_overrides={
                    self._RULE: SignalEngineRuleConfig(weight=0.3, enabled=True),
                },
                long_threshold=0.2,  # below HK weight 0.3 → long
            ),
        }
        engine = SignalEngine(config=cfg)
        signal = engine.generate_signal("hk00700", _ctx_broker_institutional_buy("hk"))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn(self._RULE, names, "HK broker rule must fire")
        self.assertEqual(signal.direction, "long",
                         "HK weight 0.3 > threshold 0.2 should be long")

    def test_cn_override_disables_rule(self):
        """CN: enabled=false → rule does not fire even when imbalance qualifies."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 0.1  # very loose — only suppression keeps it cash
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    self._RULE: SignalEngineRuleConfig(weight=0.3, enabled=False),
                },
            ),
        }
        engine = SignalEngine(config=cfg)
        signal = engine.generate_signal("600519", _ctx_broker_institutional_buy("cn"))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn(self._RULE, names,
                         "CN broker rule disabled per profile must not fire")
        self.assertEqual(signal.direction, "cash",
                         "With the only rule disabled, CN must not go long")

    def test_us_override_is_de_weighted(self):
        """US: weight 0.15 (delayed) < HK 0.3. Same threshold ⇒ US below, HK above."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        shared_threshold = 0.2
        cfg.market_profiles = {
            "us": MarketProfileConfig(
                rule_overrides={
                    self._RULE: SignalEngineRuleConfig(weight=0.15, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
            "hk": MarketProfileConfig(
                rule_overrides={
                    self._RULE: SignalEngineRuleConfig(weight=0.3, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
        }
        engine = SignalEngine(config=cfg)
        us_signal = engine.generate_signal("AAPL", _ctx_broker_institutional_buy("us"))
        hk_signal = engine.generate_signal("hk00700", _ctx_broker_institutional_buy("hk"))
        us_names = {r["name"] for r in (us_signal.triggered_rules or [])}
        self.assertIn(self._RULE, us_names, "US broker rule still fires (enabled)")
        # US weight 0.15 < 0.2 → cash; HK weight 0.3 > 0.2 → long. De-weighting bites.
        self.assertEqual(us_signal.direction, "cash",
                         "US weight 0.15 < threshold 0.2 should stay cash")
        self.assertEqual(hk_signal.direction, "long",
                         "HK weight 0.3 > threshold 0.2 should be long")

    def test_live_yaml_broker_overrides_per_market(self):
        """Live repo YAML — HK 0.3 enabled, US 0.15 enabled, CN disabled."""
        cfg = load_signal_engine_config()
        hk = cfg.market_profiles["hk"].rule_overrides.get(self._RULE)
        us = cfg.market_profiles["us"].rule_overrides.get(self._RULE)
        cn = cfg.market_profiles["cn"].rule_overrides.get(self._RULE)
        self.assertIsNotNone(hk, "HK must declare a BROKER_INSTITUTIONAL_BUY override")
        self.assertIsNotNone(us, "US must declare a BROKER_INSTITUTIONAL_BUY override")
        self.assertIsNotNone(cn, "CN must declare a BROKER_INSTITUTIONAL_BUY override")
        self.assertTrue(hk.enabled)
        self.assertAlmostEqual(hk.weight, 0.3)
        self.assertTrue(us.enabled)
        self.assertAlmostEqual(us.weight, 0.15)
        self.assertFalse(cn.enabled, "CN must disable BROKER_INSTITUTIONAL_BUY")
        # HK (authoritative LV2) must weight the rule above US (delayed).
        self.assertGreater(hk.weight, us.weight,
                           "HK LV2 broker weight must exceed US delayed weight")

    def test_live_yaml_top_level_rule_default(self):
        """signal_engine.rules must carry the BROKER_INSTITUTIONAL_BUY default."""
        cfg = load_signal_engine_config()
        rc = cfg.rules.get(self._RULE)
        self.assertIsNotNone(rc, "top-level rules must define BROKER_INSTITUTIONAL_BUY")
        self.assertTrue(rc.enabled)
        self.assertAlmostEqual(rc.weight, 0.3)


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
