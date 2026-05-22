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


def _ctx_capital_inflow(market: str) -> SignalContext:
    """SignalContext where only CAPITAL_INFLOW_STRONG fires (single-rule deterministic)."""
    return SignalContext(
        code="600519",
        market=market,
        capital_flow={"main_force_direction": "inflow"},
    )


class CapitalFlowMarketOverrideTest(unittest.TestCase):
    """P0-b — per-market rule_overrides for CAPITAL_INFLOW_STRONG / CAPITAL_OUTFLOW.

    CN is the authoritative source (政策市重资金流, weight 0.4); US is a weak
    yfinance volume proxy → de-weighted (0.15); HK has no main_force_direction →
    disabled so the rule never becomes a dead rule in the scorecard.
    """

    _INFLOW = "CAPITAL_INFLOW_STRONG"
    _OUTFLOW = "CAPITAL_OUTFLOW"

    def test_cn_inflow_fires_and_drives_long(self):
        """CN authoritative: a loose threshold lets the inflow rule fire long."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    self._INFLOW: SignalEngineRuleConfig(weight=0.4, enabled=True),
                },
                long_threshold=0.3,  # below CN weight 0.4 → long
            ),
        }
        engine = SignalEngine(config=cfg)
        signal = engine.generate_signal("600519", _ctx_capital_inflow("cn"))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn(self._INFLOW, names, "CN capital inflow rule must fire")
        self.assertEqual(signal.direction, "long",
                         "CN weight 0.4 > threshold 0.3 should be long")

    def test_hk_disabled_does_not_go_long_on_inflow(self):
        """HK: enabled=false → rule never fires even with a loose threshold."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 0.1  # very loose — only suppression keeps it cash
        cfg.market_profiles = {
            "hk": MarketProfileConfig(
                rule_overrides={
                    self._INFLOW: SignalEngineRuleConfig(weight=0.4, enabled=False),
                },
            ),
        }
        engine = SignalEngine(config=cfg)
        signal = engine.generate_signal("hk00700", _ctx_capital_inflow("hk"))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn(self._INFLOW, names,
                         "HK capital inflow rule disabled per profile must not fire")
        self.assertNotEqual(signal.direction, "long",
                            "With the only rule disabled, HK must not go long")

    def test_us_de_weighted_below_cn(self):
        """US weight 0.15 (yfinance proxy) < CN 0.4. Same threshold ⇒ US cash, CN long."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        shared_threshold = 0.3
        cfg.market_profiles = {
            "us": MarketProfileConfig(
                rule_overrides={
                    self._INFLOW: SignalEngineRuleConfig(weight=0.15, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
            "cn": MarketProfileConfig(
                rule_overrides={
                    self._INFLOW: SignalEngineRuleConfig(weight=0.4, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
        }
        engine = SignalEngine(config=cfg)
        us_signal = engine.generate_signal("AAPL", _ctx_capital_inflow("us"))
        cn_signal = engine.generate_signal("600519", _ctx_capital_inflow("cn"))
        us_names = {r["name"] for r in (us_signal.triggered_rules or [])}
        self.assertIn(self._INFLOW, us_names, "US capital inflow rule still fires (enabled)")
        self.assertEqual(us_signal.direction, "cash",
                         "US weight 0.15 < threshold 0.3 should stay cash")
        self.assertEqual(cn_signal.direction, "long",
                         "CN weight 0.4 > threshold 0.3 should be long")

    def test_live_yaml_capital_flow_overrides_per_market(self):
        """Live repo YAML — CN authoritative > US de-weighted; HK disabled."""
        cfg = load_signal_engine_config()
        cn = cfg.market_profiles["cn"].rule_overrides.get(self._INFLOW)
        us = cfg.market_profiles["us"].rule_overrides.get(self._INFLOW)
        hk = cfg.market_profiles["hk"].rule_overrides.get(self._INFLOW)
        self.assertIsNotNone(cn, "CN must declare a CAPITAL_INFLOW_STRONG override")
        self.assertIsNotNone(us, "US must declare a CAPITAL_INFLOW_STRONG override")
        self.assertIsNotNone(hk, "HK must declare a CAPITAL_INFLOW_STRONG override")
        self.assertTrue(cn.enabled)
        self.assertTrue(us.enabled)
        self.assertFalse(hk.enabled, "HK must disable CAPITAL_INFLOW_STRONG")
        # CN (authoritative) must weight the rule above US (proxy).
        self.assertGreater(cn.weight, us.weight,
                           "CN authoritative capital weight must exceed US proxy weight")

    def test_live_yaml_top_level_rule_defaults(self):
        """signal_engine.rules must carry both capital-flow rule defaults."""
        cfg = load_signal_engine_config()
        inflow = cfg.rules.get(self._INFLOW)
        outflow = cfg.rules.get(self._OUTFLOW)
        self.assertIsNotNone(inflow, "top-level rules must define CAPITAL_INFLOW_STRONG")
        self.assertIsNotNone(outflow, "top-level rules must define CAPITAL_OUTFLOW")
        self.assertTrue(inflow.enabled)
        self.assertGreater(inflow.weight, 0)
        self.assertLess(outflow.weight, 0, "CAPITAL_OUTFLOW must carry a negative weight")


def _ctx_weekly_confirmed(market: str) -> SignalContext:
    """SignalContext where only WEEKLY_TREND_CONFIRMED fires (single-rule deterministic)."""
    return SignalContext(
        code="600519",
        market=market,
        trend_analysis={"weekly_trend_confirmed": True},
    )


class WeeklyTrendMarketOverrideTest(unittest.TestCase):
    """P0-c — per-market rule_override for WEEKLY_TREND_CONFIRMED.

    周线 resample 不分市场（全市场适用），但 A 股政策市趋势延续性较强，CN 覆盖到
    0.5（高于 0.4 默认）；us/hk 继承默认 0.4。
    """

    _RULE = "WEEKLY_TREND_CONFIRMED"

    def test_cn_override_drives_long(self):
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    self._RULE: SignalEngineRuleConfig(weight=0.5, enabled=True),
                },
                long_threshold=0.3,  # below CN weight 0.5 → long
            ),
        }
        engine = SignalEngine(config=cfg)
        signal = engine.generate_signal("600519", _ctx_weekly_confirmed("cn"))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn(self._RULE, names, "CN weekly confirm rule must fire")
        self.assertEqual(signal.direction, "long")

    def test_live_yaml_cn_override_exceeds_default(self):
        cfg = load_signal_engine_config()
        default_rc = cfg.rules.get(self._RULE)
        self.assertIsNotNone(default_rc, "top-level rules must define WEEKLY_TREND_CONFIRMED")
        self.assertTrue(default_rc.enabled)
        self.assertGreater(default_rc.weight, 0)

        cn = cfg.market_profiles["cn"].rule_overrides.get(self._RULE)
        self.assertIsNotNone(cn, "CN must declare a WEEKLY_TREND_CONFIRMED override")
        self.assertTrue(cn.enabled)
        self.assertGreaterEqual(cn.weight, default_rc.weight,
                                "CN weekly confirm weight must be >= default")


def _ctx_sector_leading(market: str) -> SignalContext:
    """SignalContext where only SECTOR_LEADING fires (single-rule deterministic)."""
    return SignalContext(
        code="hk00700",
        market=market,
        sector_sentiment={"leading_count": 1, "rotating_out_count": 0,
                          "max_strength_z": 1.5, "available": True},
    )


class SectorMarketOverrideTest(unittest.TestCase):
    """P1③ — per-market rule_overrides for SECTOR_LEADING / SECTOR_ROTATING_OUT.

    Market-level semantics. HK/US use clean sector index/ETF data → authoritative
    weight (0.25); CN uses akshare fund-flow keyword mapping (approximate) →
    de-weighted (0.20).
    """

    _LEADING = "SECTOR_LEADING"
    _ROTATING = "SECTOR_ROTATING_OUT"

    def test_live_yaml_top_level_rule_default(self):
        """signal_engine.rules must carry the SECTOR_LEADING / ROTATING_OUT defaults."""
        cfg = load_signal_engine_config()
        lead = cfg.rules.get(self._LEADING)
        rot = cfg.rules.get(self._ROTATING)
        self.assertIsNotNone(lead, "top-level rules must define SECTOR_LEADING")
        self.assertIsNotNone(rot, "top-level rules must define SECTOR_ROTATING_OUT")
        self.assertTrue(lead.enabled)
        self.assertAlmostEqual(lead.weight, 0.25)
        self.assertTrue(rot.enabled)
        self.assertAlmostEqual(rot.weight, -0.3)

    def test_live_yaml_sector_overrides_per_market(self):
        """Live repo YAML — HK/US authoritative 0.25, CN de-weighted 0.20."""
        cfg = load_signal_engine_config()
        for mkt in ("cn", "us", "hk"):
            lead = cfg.market_profiles[mkt].rule_overrides.get(self._LEADING)
            self.assertIsNotNone(lead, f"{mkt} must declare a SECTOR_LEADING override")
            self.assertTrue(lead.enabled)
        hk = cfg.market_profiles["hk"].rule_overrides[self._LEADING]
        us = cfg.market_profiles["us"].rule_overrides[self._LEADING]
        cn = cfg.market_profiles["cn"].rule_overrides[self._LEADING]
        self.assertAlmostEqual(hk.weight, 0.25)
        self.assertAlmostEqual(us.weight, 0.25)
        self.assertAlmostEqual(cn.weight, 0.20)
        # CN keyword-mapped fund-flow is approximate → must be ≤ HK/US clean data.
        self.assertLessEqual(cn.weight, hk.weight,
                             "CN approximate sector weight must be <= HK clean data")

    def test_cn_de_weighted_vs_hk(self):
        """Same threshold: CN (0.20) below it stays cash; HK (0.25) above goes long."""
        cfg = SignalEngineConfig()
        cfg.long_threshold = 1.5
        shared_threshold = 0.22
        cfg.market_profiles = {
            "cn": MarketProfileConfig(
                rule_overrides={
                    self._LEADING: SignalEngineRuleConfig(weight=0.20, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
            "hk": MarketProfileConfig(
                rule_overrides={
                    self._LEADING: SignalEngineRuleConfig(weight=0.25, enabled=True),
                },
                long_threshold=shared_threshold,
            ),
        }
        engine = SignalEngine(config=cfg)
        cn_signal = engine.generate_signal("600519", _ctx_sector_leading("cn"))
        hk_signal = engine.generate_signal("hk00700", _ctx_sector_leading("hk"))
        cn_names = {r["name"] for r in (cn_signal.triggered_rules or [])}
        self.assertIn(self._LEADING, cn_names, "CN sector rule still fires (enabled)")
        self.assertEqual(cn_signal.direction, "cash",
                         "CN weight 0.20 < threshold 0.22 should stay cash")
        self.assertEqual(hk_signal.direction, "long",
                         "HK weight 0.25 > threshold 0.22 should be long")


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
