# -*- coding: utf-8 -*-
"""Q2.* — FundamentalProvider + History store + News stub tests.

Mocked at provider boundary; no network required.
"""

from __future__ import annotations

import math
import unittest
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

from src.services.fundamental_providers import (
    AkshareFundamentalProvider,
    CompositeFundamentalProvider,
    FundamentalProvider,
    YFinanceFundamentalProvider,
    _quality_score,
    _safe_float,
    build_default_composite_provider,
)
from src.services.fundamental_signal_service import (
    FundamentalSignal,
    FundamentalSignalService,
)
from src.services.news_providers import NewsProvider, NullNewsProvider


# ── helpers ──────────────────────────────────────────────────────────────────


class _MockHistoryStore:
    """Fake FundamentalHistoryStore that returns a fixed PE list."""

    def __init__(self, pe_series: Optional[List[float]] = None):
        self._pe = pe_series or []

    def recent_pe(self, code: str, market: str, lookback_days: int = 365) -> List[float]:
        return list(self._pe)


# ── _quality_score helper ───────────────────────────────────────────────────


class QualityScoreTest(unittest.TestCase):
    def test_returns_none_when_no_input(self):
        self.assertIsNone(_quality_score(None, None, None))

    def test_high_roe_low_leverage_scores_high(self):
        # 25% ROE → 100; profit margin 30% → 60; gross margin 50% → 50; D/E=20 → 80
        score = _quality_score(0.25, 0.30, 20.0, 50.0)
        self.assertIsNotNone(score)
        self.assertGreater(score, 60.0)

    def test_negative_roe_yields_low_score(self):
        score = _quality_score(-0.10, None, None, None)
        self.assertEqual(score, 0.0)

    def test_partial_input_still_scores(self):
        # Only ROE
        score = _quality_score(0.20, None, None, None)
        self.assertIsNotNone(score)


class SafeFloatTest(unittest.TestCase):
    def test_handles_strings(self):
        self.assertEqual(_safe_float("12.5"), 12.5)
        self.assertEqual(_safe_float("12.5%"), 12.5)
        self.assertEqual(_safe_float("1,234.5"), 1234.5)

    def test_handles_invalid(self):
        self.assertIsNone(_safe_float(None))
        self.assertIsNone(_safe_float("abc"))
        self.assertIsNone(_safe_float(float("nan")))


# ── YFinanceFundamentalProvider ─────────────────────────────────────────────


class YFinanceProviderTest(unittest.TestCase):
    def test_symbol_translation(self):
        p = YFinanceFundamentalProvider()
        self.assertEqual(p._to_yf_symbol("AAPL", "us"), "AAPL")
        self.assertEqual(p._to_yf_symbol("00700.HK", "hk"), "0700.HK")
        self.assertEqual(p._to_yf_symbol("HK00700", "hk"), "0700.HK")
        self.assertEqual(p._to_yf_symbol("600519", "cn"), "600519.SS")
        self.assertEqual(p._to_yf_symbol("000858", "cn"), "000858.SZ")

    @patch("yfinance.Ticker")
    def test_fetch_returns_normalised_dict(self, mock_ticker):
        mock_inst = MagicMock()
        mock_inst.info = {
            "trailingPE": 36.1,
            "priceToBook": 41.0,
            "returnOnEquity": 1.41,
            "profitMargins": 0.27,
            "earningsQuarterlyGrowth": 0.194,
            "revenueGrowth": 0.166,
            "debtToEquity": 79.5,
        }
        mock_ticker.return_value = mock_inst
        p = YFinanceFundamentalProvider()
        out = p.fetch("AAPL", "us")
        self.assertIsNotNone(out)
        self.assertIsNone(out["valuation_zscore"])  # no history store
        self.assertAlmostEqual(out["earnings_surprise"], 19.4, places=1)
        self.assertAlmostEqual(out["revision_momentum"], 16.6, places=1)
        self.assertIsNotNone(out["quality_score"])
        self.assertIn("yfinance:", out["source_notes"])

    @patch("yfinance.Ticker", side_effect=Exception("network"))
    def test_fail_open_on_exception(self, _):
        p = YFinanceFundamentalProvider()
        self.assertIsNone(p.fetch("AAPL", "us"))

    @patch("yfinance.Ticker")
    def test_zscore_via_history_store(self, mock_ticker):
        # PE history mean 20, std ~2; current 30 → z ~5
        history = _MockHistoryStore(pe_series=[20.0 + (i % 5 - 2) for i in range(60)])
        mock_inst = MagicMock()
        mock_inst.info = {
            "trailingPE": 30.0,
            "priceToBook": 5.0,
            "returnOnEquity": 0.15,
        }
        mock_ticker.return_value = mock_inst
        p = YFinanceFundamentalProvider(history_store=history)
        out = p.fetch("AAPL", "us")
        self.assertIsNotNone(out["valuation_zscore"])
        self.assertGreater(out["valuation_zscore"], 2.0)


# ── AkshareFundamentalProvider ──────────────────────────────────────────────


class AkshareProviderTest(unittest.TestCase):
    def test_fetch_normalises_bundle(self):
        fake_adapter = MagicMock()
        fake_adapter.get_fundamental_bundle.return_value = {
            "growth": {"roe": 25.0, "gross_margin": 60.0, "revenue_yoy": 12.0, "net_profit_yoy": 18.0},
            "earnings": {},
            "institution": {},
            "source_chain": ["growth:stock_financial_em"],
        }
        p = AkshareFundamentalProvider(adapter=fake_adapter)
        out = p.fetch("600519", "cn")
        self.assertIsNotNone(out)
        self.assertEqual(out["earnings_surprise"], 18.0)
        self.assertEqual(out["revision_momentum"], 12.0)
        self.assertIsNotNone(out["quality_score"])
        self.assertIsNone(out["valuation_zscore"])  # no history store

    def test_fail_open_on_adapter_exception(self):
        fake_adapter = MagicMock()
        fake_adapter.get_fundamental_bundle.side_effect = Exception("network")
        p = AkshareFundamentalProvider(adapter=fake_adapter)
        self.assertIsNone(p.fetch("600519", "cn"))

    def test_empty_bundle_returns_none(self):
        fake_adapter = MagicMock()
        fake_adapter.get_fundamental_bundle.return_value = None
        p = AkshareFundamentalProvider(adapter=fake_adapter)
        self.assertIsNone(p.fetch("600519", "cn"))


# ── CompositeFundamentalProvider ────────────────────────────────────────────


class CompositeProviderTest(unittest.TestCase):
    def test_dispatches_by_market(self):
        cn = MagicMock(spec=FundamentalProvider)
        us = MagicMock(spec=FundamentalProvider)
        hk = MagicMock(spec=FundamentalProvider)
        cn.fetch.return_value = {"quality_score": 50, "source_notes": "cn"}
        us.fetch.return_value = {"quality_score": 80, "source_notes": "us"}
        hk.fetch.return_value = {"quality_score": 60, "source_notes": "hk"}
        composite = CompositeFundamentalProvider(cn_provider=cn, us_provider=us, hk_provider=hk)
        self.assertEqual(composite.fetch("600519", "cn")["source_notes"], "cn")
        self.assertEqual(composite.fetch("AAPL", "us")["source_notes"], "us")
        self.assertEqual(composite.fetch("00700.HK", "hk")["source_notes"], "hk")

    def test_falls_over_when_primary_returns_none(self):
        cn = MagicMock(spec=FundamentalProvider)
        us = MagicMock(spec=FundamentalProvider)
        cn.fetch.return_value = None
        us.fetch.return_value = {"quality_score": 75, "source_notes": "us_fallback"}
        composite = CompositeFundamentalProvider(cn_provider=cn, us_provider=us)
        result = composite.fetch("600519", "cn")
        self.assertIsNotNone(result)
        self.assertEqual(result["source_notes"], "us_fallback")

    def test_falls_over_when_primary_returns_empty_fields(self):
        """New semantic: primary returning dict with all-None fields is treated as fallback trigger."""
        cn = MagicMock(spec=FundamentalProvider)
        us = MagicMock(spec=FundamentalProvider)
        cn.fetch.return_value = {"source_notes": "cn_no_data"}  # no useful fields
        us.fetch.return_value = {"quality_score": 80, "source_notes": "us_fallback"}
        composite = CompositeFundamentalProvider(cn_provider=cn, us_provider=us)
        result = composite.fetch("600519", "cn")
        self.assertEqual(result["source_notes"], "us_fallback")

    def test_all_failing_returns_none(self):
        cn = MagicMock(spec=FundamentalProvider)
        cn.fetch.return_value = None
        composite = CompositeFundamentalProvider(cn_provider=cn)
        self.assertIsNone(composite.fetch("600519", "cn"))


# ── FundamentalSignalService wired to providers ─────────────────────────────


class ServiceWiringTest(unittest.TestCase):
    def test_service_calls_composite_provider(self):
        fake_provider = MagicMock(spec=FundamentalProvider)
        fake_provider.fetch.return_value = {
            "valuation_zscore": -1.5,
            "earnings_surprise": 10.0,
            "revision_momentum": 5.0,
            "quality_score": 80.0,
            "source_notes": "test",
        }
        svc = FundamentalSignalService(provider=fake_provider)
        sig = svc.get_fundamental_signal("AAPL", "us")
        self.assertEqual(sig.valuation_zscore, -1.5)
        self.assertEqual(sig.quality_score, 80.0)
        self.assertTrue(sig.is_available)

    def test_service_fail_open_when_provider_fails(self):
        fake_provider = MagicMock(spec=FundamentalProvider)
        fake_provider.fetch.side_effect = RuntimeError("provider broken")
        svc = FundamentalSignalService(provider=fake_provider)
        sig = svc.get_fundamental_signal("AAPL", "us")
        self.assertFalse(sig.is_available)
        self.assertEqual(sig.source_notes, "provider_error")


# ── NewsProvider stub ───────────────────────────────────────────────────────


class NewsProviderTest(unittest.TestCase):
    def test_null_provider_returns_none(self):
        p = NullNewsProvider()
        self.assertIsNone(p.fetch_events("AAPL", "us"))

    def test_protocol_compliance(self):
        p = NullNewsProvider()
        self.assertIsInstance(p, NewsProvider)


# ── FundamentalHistoryStore ─────────────────────────────────────────────────


class HistoryStoreTest(unittest.TestCase):
    def test_write_pe_short_circuits_without_db(self):
        from src.services.fundamental_history import FundamentalHistoryStore
        store = FundamentalHistoryStore(db_manager=None)
        self.assertFalse(store.write_pe("AAPL", "us", 30.0))

    def test_recent_pe_empty_without_db(self):
        from src.services.fundamental_history import FundamentalHistoryStore
        store = FundamentalHistoryStore(db_manager=None)
        self.assertEqual(store.recent_pe("AAPL", "us"), [])

    def test_bulk_write_counts_skipped(self):
        from src.services.fundamental_history import FundamentalHistoryStore
        store = FundamentalHistoryStore(db_manager=None)
        result = store.bulk_write_pe([
            {"code": "AAPL", "market": "us", "pe": 30.0},
            {"code": "MSFT", "market": "us", "pe": None},  # skipped
        ])
        # All "written"=0 because db_manager=None, but counts must reflect attempts
        self.assertEqual(result["written"], 0)
        self.assertEqual(result["skipped"], 2)


# ── default composite factory ───────────────────────────────────────────────


class DefaultCompositeTest(unittest.TestCase):
    def test_factory_returns_composite(self):
        composite = build_default_composite_provider()
        self.assertIsInstance(composite, CompositeFundamentalProvider)


if __name__ == "__main__":
    unittest.main()
