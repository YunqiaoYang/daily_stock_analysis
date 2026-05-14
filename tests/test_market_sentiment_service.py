# -*- coding: utf-8 -*-
"""Unit tests for MarketSentimentService (offline, no network)."""

import unittest
from unittest.mock import patch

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


if __name__ == '__main__':
    unittest.main()
