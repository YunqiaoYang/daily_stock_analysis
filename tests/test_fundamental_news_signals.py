# -*- coding: utf-8 -*-
"""P2 单元测试: FundamentalSignalService / NewsSignalService 及 SignalEngine 新规则."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from src.services.fundamental_signal_service import (
    FundamentalSignal,
    FundamentalSignalService,
)
from src.services.news_signal_service import NewsSignal, NewsSignalService
from src.services.signal_engine import SignalContext, SignalEngine


# ---------------------------------------------------------------------------
# FundamentalSignalService
# ---------------------------------------------------------------------------

class FundamentalSignalServiceTest(unittest.TestCase):
    def test_no_provider_returns_empty(self):
        svc = FundamentalSignalService()
        sig = svc.get_fundamental_signal("AAPL", "us")
        self.assertFalse(sig.is_available)
        self.assertEqual(sig.source_notes, "no_provider")

    def test_disabled_returns_empty(self):
        cfg = type("C", (), {"enabled": False})()
        svc = FundamentalSignalService(cfg)
        sig = svc.get_fundamental_signal("AAPL")
        self.assertFalse(sig.is_available)
        self.assertEqual(sig.source_notes, "disabled")

    def test_provider_error_fail_open(self):
        class Bad:
            def fetch(self, code, market):
                raise RuntimeError("boom")
        svc = FundamentalSignalService(provider=Bad())
        sig = svc.get_fundamental_signal("AAPL")
        self.assertFalse(sig.is_available)
        self.assertEqual(sig.source_notes, "provider_error")

    def test_provider_coerces_floats(self):
        class P:
            def fetch(self, code, market):
                return {
                    "valuation_zscore": -1.5,
                    "earnings_surprise": "8.4",  # string ok
                    "revision_momentum": 0.2,
                    "quality_score": 80,  # int ok
                }
        svc = FundamentalSignalService(provider=P())
        sig = svc.get_fundamental_signal("AAPL", "us")
        self.assertTrue(sig.is_available)
        self.assertAlmostEqual(sig.valuation_zscore, -1.5)
        self.assertAlmostEqual(sig.earnings_surprise, 8.4)
        self.assertAlmostEqual(sig.quality_score, 80.0)

    def test_bad_provider_output_ignored(self):
        class P:
            def fetch(self, code, market):
                return "not a dict"
        svc = FundamentalSignalService(provider=P())
        sig = svc.get_fundamental_signal("AAPL")
        self.assertFalse(sig.is_available)


# ---------------------------------------------------------------------------
# NewsSignalService
# ---------------------------------------------------------------------------

class NewsSignalServiceTest(unittest.TestCase):
    def test_no_provider_returns_empty(self):
        svc = NewsSignalService()
        sig = svc.get_news_signal("AAPL")
        self.assertFalse(sig.is_available)

    def test_no_events_returns_empty(self):
        class P:
            def fetch(self, code, market, as_of=None):
                return []
        svc = NewsSignalService(provider=P())
        sig = svc.get_news_signal("AAPL")
        self.assertFalse(sig.is_available)
        self.assertEqual(sig.source_notes, "no_events")

    def test_provider_error_fail_open(self):
        class P:
            def fetch(self, code, market, as_of=None):
                raise IOError("net")
        svc = NewsSignalService(provider=P())
        sig = svc.get_news_signal("AAPL")
        self.assertFalse(sig.is_available)

    def test_collapses_to_most_material_event(self):
        now = datetime(2026, 5, 15)
        events = [
            # Old strongly-positive event (45 days ago) — should be dominated by recency
            {"polarity": 0.9, "timestamp": (now - timedelta(days=45)).isoformat(),
             "catalyst": "earnings"},
            # Recent moderate-positive (3 days) — wins because of recency
            {"polarity": 0.6, "timestamp": (now - timedelta(days=3)).isoformat(),
             "catalyst": "guidance"},
        ]
        class P:
            def fetch(self, code, market, as_of=None):
                return events
        svc = NewsSignalService(provider=P())
        sig = svc.get_news_signal("AAPL", as_of=now)
        self.assertTrue(sig.is_available)
        self.assertAlmostEqual(sig.event_polarity, 0.6, places=3)
        self.assertEqual(sig.catalyst_type, "guidance")

    def test_unknown_catalyst_normalized(self):
        events = [{"polarity": 0.8, "timestamp": datetime.now().isoformat(),
                   "catalyst": "weird_string"}]
        class P:
            def fetch(self, code, market, as_of=None):
                return events
        svc = NewsSignalService(provider=P())
        sig = svc.get_news_signal("AAPL")
        self.assertEqual(sig.catalyst_type, "unknown")


# ---------------------------------------------------------------------------
# SignalEngine — new P2 rules
# ---------------------------------------------------------------------------

def _ctx_with_fundamental(**overrides) -> SignalContext:
    fs = FundamentalSignal(code="X", market="cn", **overrides)
    return SignalContext(code="X", market="cn", fundamental_signal=fs)


def _ctx_with_news(**overrides) -> SignalContext:
    ns = NewsSignal(code="X", market="cn", **overrides)
    return SignalContext(code="X", market="cn", news_signal=ns)


class SignalEngineFundamentalRulesTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_no_fundamental_signal_no_fund_rules(self):
        """Without fundamental_signal, no fundamental rules should fire."""
        ctx = SignalContext(code="X", market="cn")
        signal = self.engine.generate_signal("X", ctx)
        rules = signal.triggered_rules or []
        fund_rules = [r for r in rules if r.get("category") == "fundamental"]
        self.assertEqual(len(fund_rules), 0)

    def test_valuation_low_fires_long(self):
        ctx = _ctx_with_fundamental(valuation_zscore=-1.5)
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_VALUATION_LOW", names)

    def test_valuation_high_fires_short_bias(self):
        ctx = _ctx_with_fundamental(valuation_zscore=2.0)
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_VALUATION_HIGH", names)

    def test_earnings_beat_fires(self):
        ctx = _ctx_with_fundamental(earnings_surprise=10.0)
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_EARNINGS_BEAT", names)

    def test_quality_high_fires(self):
        ctx = _ctx_with_fundamental(quality_score=85.0)
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_QUALITY_HIGH", names)

    def test_combined_fundamental_rules_all_fire(self):
        """All three bullish fundamental rules must fire; direction is cash because
        +0.5 + 0.5 + 0.3 = 1.3 < long_threshold(1.5). This documents the
        intentional design: fundamental alone cannot tip into long, must combine
        with trend/momentum signals."""
        ctx = _ctx_with_fundamental(
            valuation_zscore=-1.5,
            earnings_surprise=10.0,
            quality_score=85.0,
        )
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("FUND_VALUATION_LOW", names)
        self.assertIn("FUND_EARNINGS_BEAT", names)
        self.assertIn("FUND_QUALITY_HIGH", names)
        # 1.3 < 1.5 → still cash
        self.assertEqual(signal.direction, "cash")


class SignalEngineNewsRulesTest(unittest.TestCase):
    def setUp(self):
        self.engine = SignalEngine()

    def test_positive_recent_news_fires(self):
        ctx = _ctx_with_news(event_polarity=0.7, event_recency=5.0,
                             catalyst_type="earnings")
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("NEWS_POSITIVE_RECENT", names)

    def test_negative_catalyst_fires(self):
        ctx = _ctx_with_news(event_polarity=-0.8, event_recency=10.0,
                             catalyst_type="regulation")
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertIn("NEWS_NEGATIVE_CATALYST", names)

    def test_old_news_does_not_fire(self):
        ctx = _ctx_with_news(event_polarity=0.7, event_recency=60.0,
                             catalyst_type="earnings")
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("NEWS_POSITIVE_RECENT", names)

    def test_weak_polarity_does_not_fire(self):
        ctx = _ctx_with_news(event_polarity=0.3, event_recency=5.0,
                             catalyst_type="earnings")
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("NEWS_POSITIVE_RECENT", names)

    def test_partial_news_data_fail_open(self):
        """Missing event_recency must not raise; rule simply doesn't fire."""
        ctx = _ctx_with_news(event_polarity=0.8)  # no recency
        # Should NOT raise
        signal = self.engine.generate_signal("X", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}
        self.assertNotIn("NEWS_POSITIVE_RECENT", names)


# ---------------------------------------------------------------------------
# SignalContext backward compatibility
# ---------------------------------------------------------------------------

class SignalContextBackwardCompatTest(unittest.TestCase):
    def test_construct_without_p2_fields_works(self):
        """Existing callers passing only legacy fields must continue to work."""
        ctx = SignalContext(code="X", market="cn",
                            trend_analysis={"ma5": 10.0, "ma10": 9.0})
        # P2 fields default to None — no AttributeError
        self.assertIsNone(ctx.fundamental_signal)
        self.assertIsNone(ctx.news_signal)


if __name__ == "__main__":
    unittest.main()
