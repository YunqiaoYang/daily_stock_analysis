# -*- coding: utf-8 -*-
"""Unit tests for SectorSentimentService (T-018, no network)."""

import unittest

from src.services.sector_sentiment_service import (
    SectorSentiment,
    SectorSentimentService,
    _safe_float,
)


class SectorSentimentDataclassTest(unittest.TestCase):
    def test_default_sector(self):
        s = SectorSentiment(sector="technology")
        self.assertEqual(s.sector, "technology")
        self.assertIsNone(s.strength_z)
        self.assertIsNone(s.breadth_ratio)
        self.assertIsNone(s.volume_ratio_vs_20d)
        self.assertEqual(s.leading_stocks, [])
        self.assertEqual(s.heat, "neutral")
        self.assertEqual(s.source_notes, [])


class SectorSentimentServiceTest(unittest.TestCase):
    def test_disabled_service_returns_empty(self):
        svc = SectorSentimentService(enabled=False)
        result = svc.get_sector_sentiment("cn")
        self.assertEqual(len(result), 4)
        for s in result.values():
            self.assertEqual(s.heat, "neutral")

    def test_enabled_service_unknown_market_returns_empty(self):
        svc = SectorSentimentService(enabled=True)
        result = svc.get_sector_sentiment("jp")
        self.assertEqual(len(result), 4)
        for s in result.values():
            self.assertEqual(s.heat, "neutral")

    def test_cache_works(self):
        svc = SectorSentimentService(enabled=True)
        first = svc.get_sector_sentiment("cn")
        second = svc.get_sector_sentiment("cn")
        self.assertIs(first, second)

    def test_empty_result_has_all_sectors(self):
        result = SectorSentimentService._empty_result()
        self.assertIn("technology", result)
        self.assertIn("finance", result)
        self.assertIn("energy", result)
        self.assertIn("consumer", result)


class ApplyFundFlowTest(unittest.TestCase):
    """Test the fund flow → sector mapping logic."""

    def test_tech_sector_heat_from_fund_flow(self):
        from src.services.sector_sentiment_service import SectorSentimentService

        sectors = SectorSentimentService._empty_result()
        fund_flow = {
            "半导体": {"net_flow": 5000, "pct_change": 2.5},
            "计算机": {"net_flow": 3000, "pct_change": 1.8},
            "电子": {"net_flow": 2000, "pct_change": 1.2},
        }
        SectorSentimentService._apply_fund_flow_to_sectors(sectors, fund_flow)

        tech = sectors["technology"]
        self.assertIsNotNone(tech.strength_z)
        self.assertGreater(tech.strength_z, 0.5)
        self.assertEqual(tech.heat, "leading")
        self.assertIn("akshare:板块资金流向", tech.source_notes)

    def test_finance_outflow_negative_z(self):
        from src.services.sector_sentiment_service import SectorSentimentService

        sectors = SectorSentimentService._empty_result()
        fund_flow = {
            "银行": {"net_flow": -3000, "pct_change": -1.5},
            "证券": {"net_flow": -2000, "pct_change": -1.2},
            "保险": {"net_flow": -1500, "pct_change": -0.8},
            "金融": {"net_flow": -1000, "pct_change": -0.5},
        }
        SectorSentimentService._apply_fund_flow_to_sectors(sectors, fund_flow)

        finance = sectors["finance"]
        self.assertLess(finance.strength_z, -1.0)
        self.assertEqual(finance.heat, "lagging")

    def test_unknown_sector_not_mapped(self):
        from src.services.sector_sentiment_service import SectorSentimentService

        sectors = SectorSentimentService._empty_result()
        fund_flow = {"钢铁": {"net_flow": 1000, "pct_change": 1.0}}
        SectorSentimentService._apply_fund_flow_to_sectors(sectors, fund_flow)

        for s in sectors.values():
            self.assertEqual(s.heat, "neutral")


class SafeFloatTest(unittest.TestCase):
    def test_valid_float(self):
        self.assertEqual(_safe_float(3.14), 3.14)

    def test_int(self):
        self.assertEqual(_safe_float(42), 42.0)

    def test_string(self):
        self.assertEqual(_safe_float("5.5"), 5.5)

    def test_none(self):
        self.assertIsNone(_safe_float(None))

    def test_invalid(self):
        self.assertIsNone(_safe_float("abc"))


class AsMarketSignalDictTest(unittest.TestCase):
    """P1③ — 市场级板块聚合 dict（喂给 SECTOR_LEADING/ROTATING_OUT 规则）.

    市场级语义：个股→板块映射不可靠（港/美股无 belong_boards），故聚合为
    「该市场是否存在领涨/轮出板块」，而非个股所属板块是否领先。
    """

    def _sectors(self, **heats):
        """Build a {key: SectorSentiment} dict with given heat per sector."""
        out = {}
        for key in ("technology", "finance", "energy", "consumer"):
            heat = heats.get(key, "neutral")
            strength = {"leading": 1.5, "rotating_out": -0.8}.get(heat)
            notes = ["akshare:sector"] if heat != "neutral" else []
            out[key] = SectorSentiment(
                sector=key, heat=heat, strength_z=strength, source_notes=notes)
        return out

    def test_counts_leading_sectors(self):
        d = SectorSentimentService.as_market_signal_dict(
            self._sectors(technology="leading", energy="leading"))
        self.assertEqual(d["leading_count"], 2)

    def test_counts_rotating_out_sectors(self):
        d = SectorSentimentService.as_market_signal_dict(
            self._sectors(finance="rotating_out"))
        self.assertEqual(d["rotating_out_count"], 1)

    def test_max_strength_z(self):
        d = SectorSentimentService.as_market_signal_dict(
            self._sectors(technology="leading"))
        self.assertEqual(d["max_strength_z"], 1.5)

    def test_available_true_when_any_source_note(self):
        d = SectorSentimentService.as_market_signal_dict(
            self._sectors(technology="leading"))
        self.assertTrue(d["available"])

    def test_available_false_when_all_empty(self):
        d = SectorSentimentService.as_market_signal_dict(
            SectorSentimentService._empty_result())
        self.assertFalse(d["available"])
        self.assertEqual(d["leading_count"], 0)

    def test_none_input_is_empty_payload(self):
        d = SectorSentimentService.as_market_signal_dict(None)
        self.assertFalse(d["available"])
        self.assertEqual(d["leading_count"], 0)
        self.assertIsNone(d["max_strength_z"])


if __name__ == '__main__':
    unittest.main()
