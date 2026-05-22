# -*- coding: utf-8 -*-
"""Unit tests for MarketSentimentService (offline, no network)."""

import unittest
from unittest.mock import MagicMock, patch

from src.services.market_sentiment_service import (
    MarketSentiment,
    MarketSentimentService,
)


class MarketSentimentDataclassTest(unittest.TestCase):
    def test_default_sentiment_is_unavailable(self):
        s = MarketSentiment(market="cn", temperature="neutral")
        self.assertFalse(s.is_available)
        self.assertEqual(s.market, "cn")

    def test_sentiment_with_notes_is_available(self):
        s = MarketSentiment(market="us", temperature="risk_on", source_notes=["yfinance:VIX"])
        self.assertTrue(s.is_available)

    def test_all_fields_default_none(self):
        s = MarketSentiment(market="hk", temperature="neutral")
        self.assertIsNone(s.fear_greed_score)
        self.assertIsNone(s.breadth_health)
        self.assertIsNone(s.regime)
        self.assertIsNone(s.advance_decline_ratio)
        self.assertIsNone(s.new_high_new_low_ratio)
        self.assertIsNone(s.vix_or_equivalent)
        self.assertIsNone(s.put_call_ratio)

    def test_t018_new_fields_default_none(self):
        s = MarketSentiment(market="cn", temperature="neutral")
        self.assertIsNone(s.temperature_score)
        self.assertIsNone(s.fear_greed_z)
        self.assertIsNone(s.fear_greed_percentile_1y)
        self.assertIsNone(s.fear_greed_percentile_3y)


class MarketSentimentServiceTest(unittest.TestCase):
    def test_disabled_service_returns_neutral(self):
        svc = MarketSentimentService(enabled=False)
        result = svc.get_sentiment("us")
        self.assertEqual(result.market, "us")
        self.assertEqual(result.temperature, "neutral")
        self.assertFalse(result.is_available)

    def test_enabled_service_returns_sentiment_for_unknown_market(self):
        svc = MarketSentimentService(enabled=True)
        result = svc.get_sentiment("jp")
        self.assertEqual(result.market, "jp")
        self.assertEqual(result.temperature, "neutral")

    def test_cache_returns_cached_value(self):
        svc = MarketSentimentService(enabled=True, cache_ttl=9999)
        first = svc.get_sentiment("cn")
        second = svc.get_sentiment("cn")
        self.assertIs(first, second)

    def test_cache_separated_by_market(self):
        svc = MarketSentimentService(enabled=True, cache_ttl=9999)
        cn = svc.get_sentiment("cn")
        us = svc.get_sentiment("us")
        self.assertIsNot(cn, us)


class FearGreedComputationTest(unittest.TestCase):
    def setUp(self):
        self.svc = MarketSentimentService(enabled=True)

    def test_score_to_temperature_risk_on(self):
        self.assertEqual(MarketSentimentService._score_to_temperature(75.0), "risk_on")
        self.assertEqual(MarketSentimentService._score_to_temperature(60.1), "risk_on")

    def test_score_to_temperature_risk_off(self):
        self.assertEqual(MarketSentimentService._score_to_temperature(25.0), "risk_off")
        self.assertEqual(MarketSentimentService._score_to_temperature(39.9), "risk_off")

    def test_score_to_temperature_neutral(self):
        self.assertEqual(MarketSentimentService._score_to_temperature(50.0), "neutral")
        self.assertEqual(MarketSentimentService._score_to_temperature(60.0), "neutral")
        self.assertEqual(MarketSentimentService._score_to_temperature(40.0), "neutral")

    def test_score_to_temperature_none(self):
        self.assertEqual(MarketSentimentService._score_to_temperature(None), "neutral")

    def test_compute_fear_greed_all_available(self):
        score = self.svc._compute_fear_greed(
            ad_ratio=2.0, vix=15.0, is_us=True
        )
        self.assertIsNotNone(score)
        self.assertGreater(score, 60)  # Strong AD + low VIX = greed

    def test_compute_fear_greed_high_vix(self):
        score = self.svc._compute_fear_greed(
            ad_ratio=0.5, vix=35.0, is_us=True
        )
        self.assertIsNotNone(score)
        self.assertLess(score, 40)  # Weak AD + high VIX = fear

    def test_compute_fear_greed_no_data(self):
        score = self.svc._compute_fear_greed()
        self.assertIsNone(score)

    def test_compute_fear_greed_with_put_call(self):
        score = self.svc._compute_fear_greed(
            ad_ratio=1.0, vix=15.0, put_call=1.5, is_us=True
        )
        self.assertIsNotNone(score)
        # High put/call should push score down
        score2 = self.svc._compute_fear_greed(
            ad_ratio=1.0, vix=15.0, put_call=0.5, is_us=True
        )
        self.assertIsNotNone(score2)
        self.assertLess(score, score2)

    def test_compute_fear_greed_cn_with_nhnl(self):
        score = self.svc._compute_fear_greed(
            ad_ratio=1.5, nhnl_ratio=2.0, vix=18.0
        )
        self.assertIsNotNone(score)
        self.assertGreater(score, 60)

    def test_compute_breadth_health_expanding(self):
        self.assertEqual(
            MarketSentimentService._compute_breadth_health(2.0), "expanding"
        )

    def test_compute_breadth_health_contracting(self):
        self.assertEqual(
            MarketSentimentService._compute_breadth_health(0.5), "contracting"
        )

    def test_compute_breadth_health_neutral(self):
        self.assertEqual(
            MarketSentimentService._compute_breadth_health(1.0), "neutral"
        )

    def test_compute_breadth_health_none(self):
        self.assertIsNone(MarketSentimentService._compute_breadth_health(None))

    def test_compute_regime_us_crash(self):
        self.assertEqual(MarketSentimentService._compute_regime_us(35.0), "crash")

    def test_compute_regime_us_correction(self):
        self.assertEqual(MarketSentimentService._compute_regime_us(28.0), "correction")

    def test_compute_regime_us_ranging(self):
        self.assertEqual(MarketSentimentService._compute_regime_us(20.0), "ranging")

    def test_compute_regime_us_trending(self):
        self.assertEqual(MarketSentimentService._compute_regime_us(12.0), "trending_up")

    def test_compute_regime_us_none(self):
        self.assertIsNone(MarketSentimentService._compute_regime_us(None))

    def test_compute_regime_cn_correction(self):
        self.assertEqual(MarketSentimentService._compute_regime_cn(35.0), "correction")

    def test_compute_regime_cn_ranging(self):
        self.assertEqual(MarketSentimentService._compute_regime_cn(28.0), "ranging")

    def test_compute_regime_cn_trending(self):
        self.assertEqual(MarketSentimentService._compute_regime_cn(18.0), "trending_up")


class ZScorePercentileTest(unittest.TestCase):
    """T-018: z-score and percentile computation."""

    def test_compute_z_normal(self):
        history = list(range(1, 101))  # 1..100, mean=50.5
        z = MarketSentimentService._compute_z(80.0, history)
        self.assertIsNotNone(z)
        self.assertGreater(z, 1.0)  # 80 is well above mean

    def test_compute_z_below_mean(self):
        history = list(range(1, 101))
        z = MarketSentimentService._compute_z(20.0, history)
        self.assertIsNotNone(z)
        self.assertLess(z, -1.0)

    def test_compute_z_at_mean(self):
        history = list(range(1, 101))
        z = MarketSentimentService._compute_z(50.5, history)
        self.assertIsNotNone(z)
        self.assertAlmostEqual(z, 0.0, delta=0.1)

    def test_compute_z_too_few_samples(self):
        self.assertIsNone(MarketSentimentService._compute_z(10.0, [1.0, 2.0, 3.0]))

    def test_compute_z_zero_variance(self):
        history = [5.0] * 50
        z = MarketSentimentService._compute_z(5.0, history)
        self.assertEqual(z, 0.0)

    def test_compute_percentile_high(self):
        history = list(range(1, 101))  # 1..100
        pctl = MarketSentimentService._compute_percentile(95.0, history)
        self.assertIsNotNone(pctl)
        self.assertGreater(pctl, 90.0)

    def test_compute_percentile_low(self):
        history = list(range(1, 101))
        pctl = MarketSentimentService._compute_percentile(5.0, history)
        self.assertIsNotNone(pctl)
        self.assertLess(pctl, 10.0)

    def test_compute_percentile_median(self):
        history = list(range(1, 101))
        pctl = MarketSentimentService._compute_percentile(50.0, history)
        self.assertIsNotNone(pctl)
        self.assertAlmostEqual(pctl, 50.0, delta=5.0)

    def test_compute_percentile_too_few(self):
        self.assertIsNone(MarketSentimentService._compute_percentile(5.0, [1.0, 2.0]))

    def test_us_vix_percentile_is_inverted_to_greed_percentile(self):
        svc = MarketSentimentService(enabled=True)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=30.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=list(range(1, 31))):
            sentiment = svc._fetch_us_sentiment()

        self.assertIsNotNone(sentiment.fear_greed_percentile_1y)
        self.assertIsNotNone(sentiment.fear_greed_percentile_3y)
        self.assertLess(sentiment.fear_greed_percentile_1y, 10.0)
        self.assertLess(sentiment.fear_greed_percentile_3y, 10.0)


class ConfigurableWeightsTest(unittest.TestCase):
    """T-018: configurable fear_greed weights."""

    def test_custom_weights_affect_score(self):
        svc_default = MarketSentimentService(enabled=True)
        svc_heavy_vix = MarketSentimentService(
            enabled=True,
            weights={"advance_decline": 0.1, "new_high_new_low": 0.1, "vix": 0.8},
        )

        # With heavy VIX weight, high VIX should depress score more
        score_default = svc_default._compute_fear_greed(ad_ratio=1.0, vix=30, is_us=True)
        score_heavy = svc_heavy_vix._compute_fear_greed(ad_ratio=1.0, vix=30, is_us=True)
        self.assertIsNotNone(score_default)
        self.assertIsNotNone(score_heavy)
        self.assertLess(score_heavy, score_default)


class FutuOptionIvPutCallTest(unittest.TestCase):
    """P1 — Futu option IV + OI put/call feeding temperature.

    Integration mode:
      (a) Futu OI put/call replaces the unreliable yfinance ^PCE feed.
      (b) Futu ATM IV is a VIX-equivalent fallback when VIX is unavailable.

    All gated behind ``futu_iv_enabled`` (default OFF — behavior unchanged
    unless explicitly enabled). Fail-soft: any Futu error degrades back to
    yfinance/akshare without interrupting the sentiment computation.
    """

    @staticmethod
    def _service_with_manager(manager, *, futu_iv_enabled=True):
        return MarketSentimentService(
            enabled=True,
            fetcher_manager=manager,
            futu_iv_enabled=futu_iv_enabled,
        )

    # ── (a) US: Futu pcr replaces ^PCE ──────────────────────────────────

    def test_us_futu_put_call_replaces_pce(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 18.0, "put_call_ratio": 0.85}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=20.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(
                 MarketSentimentService, "_fetch_us_put_call_ratio", return_value=1.99
             ) as pce_mock:
            sentiment = svc._fetch_us_sentiment()

        # Futu pcr wins; the unreliable ^PCE source is NOT consulted.
        self.assertEqual(sentiment.put_call_ratio, 0.85)
        pce_mock.assert_not_called()
        self.assertIn("futu:US_PutCall", sentiment.source_notes)
        # VIX present → Futu IV must NOT override it as the volatility input.
        self.assertEqual(sentiment.vix_or_equivalent, 20.0)
        self.assertNotIn("futu:US_IV", sentiment.source_notes)

    def test_us_falls_back_to_pce_when_futu_pcr_missing(self):
        manager = MagicMock()
        # Futu returns IV but no put/call → fall back to ^PCE for pcr.
        manager.get_option_iv_pc.return_value = {"atm_iv": 18.0, "put_call_ratio": None}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=20.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(
                 MarketSentimentService, "_fetch_us_put_call_ratio", return_value=1.10
             ) as pce_mock:
            sentiment = svc._fetch_us_sentiment()

        pce_mock.assert_called_once()
        self.assertEqual(sentiment.put_call_ratio, 1.10)
        self.assertIn("yfinance:Put/Call", sentiment.source_notes)
        self.assertNotIn("futu:US_PutCall", sentiment.source_notes)

    # ── (b) US: Futu IV as VIX fallback when VIX is None ────────────────

    def test_us_futu_iv_used_as_vix_fallback_when_vix_none(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 26.5, "put_call_ratio": 0.9}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=None):
            sentiment = svc._fetch_us_sentiment()

        # IV stands in for the missing VIX as the volatility input.
        self.assertEqual(sentiment.vix_or_equivalent, 26.5)
        self.assertIn("futu:US_IV", sentiment.source_notes)
        self.assertNotIn("yfinance:VIX", sentiment.source_notes)

    def test_us_futu_iv_does_not_override_present_vix(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 99.0, "put_call_ratio": None}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=15.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=None):
            sentiment = svc._fetch_us_sentiment()

        self.assertEqual(sentiment.vix_or_equivalent, 15.0)
        self.assertNotIn("futu:US_IV", sentiment.source_notes)

    # ── (c) HK: Futu pcr feeds put_call (new path) ──────────────────────

    def test_hk_futu_put_call_feeds_temperature(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 21.0, "put_call_ratio": 0.75}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_hk_volatility", return_value=19.0), \
             patch.object(MarketSentimentService, "_fetch_hk_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_hk_vix_history", return_value=[]):
            sentiment = svc._fetch_hk_sentiment()

        self.assertEqual(sentiment.put_call_ratio, 0.75)
        self.assertIn("futu:HK_PutCall", sentiment.source_notes)
        self.assertEqual(sentiment.vix_or_equivalent, 19.0)

    def test_hk_futu_iv_used_as_vix_fallback_when_vix_none(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 23.5, "put_call_ratio": None}
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_hk_volatility", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_hk_advance_decline", return_value=None):
            sentiment = svc._fetch_hk_sentiment()

        self.assertEqual(sentiment.vix_or_equivalent, 23.5)
        self.assertIn("futu:HK_IV", sentiment.source_notes)
        self.assertNotIn("akshare:恒生波指", sentiment.source_notes)

    # ── (d) Fail-soft: Futu errors degrade to yfinance/akshare ──────────

    def test_us_fail_soft_when_futu_raises(self):
        manager = MagicMock()
        manager.get_option_iv_pc.side_effect = RuntimeError("OpenD down")
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=20.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=1.05):
            sentiment = svc._fetch_us_sentiment()

        # Did not crash; degraded to yfinance sources.
        self.assertEqual(sentiment.market, "us")
        self.assertEqual(sentiment.vix_or_equivalent, 20.0)
        self.assertEqual(sentiment.put_call_ratio, 1.05)
        self.assertIn("yfinance:Put/Call", sentiment.source_notes)
        self.assertNotIn("futu:US_PutCall", sentiment.source_notes)

    def test_hk_fail_soft_when_futu_raises(self):
        manager = MagicMock()
        manager.get_option_iv_pc.side_effect = RuntimeError("OpenD down")
        svc = self._service_with_manager(manager)

        with patch.object(MarketSentimentService, "_fetch_hk_volatility", return_value=18.0), \
             patch.object(MarketSentimentService, "_fetch_hk_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_hk_vix_history", return_value=[]):
            sentiment = svc._fetch_hk_sentiment()

        self.assertEqual(sentiment.market, "hk")
        self.assertEqual(sentiment.vix_or_equivalent, 18.0)
        self.assertIsNone(sentiment.put_call_ratio)

    # ── (e) Default OFF: Futu is NOT consulted ──────────────────────────

    def test_futu_not_consulted_when_disabled(self):
        manager = MagicMock()
        manager.get_option_iv_pc.return_value = {"atm_iv": 18.0, "put_call_ratio": 0.85}
        svc = self._service_with_manager(manager, futu_iv_enabled=False)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=20.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=1.05):
            sentiment = svc._fetch_us_sentiment()

        manager.get_option_iv_pc.assert_not_called()
        self.assertEqual(sentiment.put_call_ratio, 1.05)
        self.assertNotIn("futu:US_PutCall", sentiment.source_notes)

    def test_futu_not_consulted_when_no_manager(self):
        # Even with futu_iv_enabled=True, absence of a manager must be inert.
        svc = MarketSentimentService(enabled=True, futu_iv_enabled=True, fetcher_manager=None)

        with patch.object(MarketSentimentService, "_fetch_us_vix", return_value=20.0), \
             patch.object(MarketSentimentService, "_fetch_us_advance_decline", return_value=None), \
             patch.object(MarketSentimentService, "_fetch_us_vix_history", return_value=[]), \
             patch.object(MarketSentimentService, "_fetch_us_put_call_ratio", return_value=1.05):
            sentiment = svc._fetch_us_sentiment()

        self.assertEqual(sentiment.put_call_ratio, 1.05)
        self.assertNotIn("futu:US_PutCall", sentiment.source_notes)


class MarketSentimentConfigFutuIvTest(unittest.TestCase):
    """P1 — config parsing for the new futu_iv_enabled switch + underlyings."""

    def test_config_defaults_futu_iv_disabled(self):
        from src.analysis_config import MarketSentimentConfig

        cfg = MarketSentimentConfig()
        self.assertFalse(cfg.futu_iv_enabled)
        self.assertEqual(cfg.futu_us_option_underlying, "US.SPY")
        self.assertEqual(cfg.futu_hk_option_underlying, "HK.800000")


if __name__ == '__main__':
    unittest.main()
