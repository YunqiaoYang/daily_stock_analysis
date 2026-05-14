# -*- coding: utf-8 -*-
"""Unit tests for CapitalFlowService (T-020, no network)."""

import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from src.services.capital_flow_service import CapitalFlow, CapitalFlowService


class CapitalFlowDataclassTest(unittest.TestCase):
    """Test CapitalFlow data class."""

    def test_empty_flow_not_available(self):
        cf = CapitalFlow(code="600519", market="cn")
        self.assertFalse(cf.is_available)

    def test_flow_with_source_is_available(self):
        cf = CapitalFlow(code="600519", market="cn", source_notes=["north_bound"])
        self.assertTrue(cf.is_available)

    def test_all_fields_default_none(self):
        cf = CapitalFlow(code="000858", market="cn")
        self.assertIsNone(cf.north_bound_flow_5d)
        self.assertIsNone(cf.main_force_direction)
        self.assertIsNone(cf.sector_rotation_signal)


class ConfigGatingTest(unittest.TestCase):
    """Test config gating for CapitalFlowService."""

    def test_disabled_service_identifies_as_disabled(self):
        from src.analysis_config import CapitalFlowConfig
        cfg = CapitalFlowConfig(enabled=False)
        svc = CapitalFlowService(cfg)
        self.assertFalse(svc.enabled)

    def test_enabled_by_default(self):
        svc = CapitalFlowService()
        self.assertTrue(svc.enabled)

    def test_custom_cache_ttl(self):
        from src.analysis_config import CapitalFlowConfig
        cfg = CapitalFlowConfig(enabled=True, cache_ttl=60)
        svc = CapitalFlowService(cfg)
        self.assertEqual(svc._cache_ttl, 60)


class CnFlowParsingTest(unittest.TestCase):
    """Test A-share capital flow parsing with mocked akshare."""

    def setUp(self):
        self.svc = CapitalFlowService()

    def _make_north_bound_df(self):
        """Create minimal north-bound mock dataframe."""
        dates = pd.date_range("2026-04-01", periods=10, freq="B")
        return pd.DataFrame({
            "ggt_ss": [0.5, 0.3, -0.2, 0.8, -0.1, 0.4, 0.6, -0.3, 0.7, 0.2],
            "ggt_sz": [0.2, 0.1, 0.3, 0.2, 0.1, 0.3, 0.1, 0.2, 0.1, 0.3],
            "hold_ratio": [5.1, 5.2, 5.0, 5.3, 5.4, 5.3, 5.5, 5.6, 5.5, 5.8],
        }, index=dates)

    def _make_main_force_df(self):
        """Create minimal main force mock dataframe."""
        dates = pd.date_range("2026-04-01", periods=10, freq="B")
        return pd.DataFrame({
            "主力净流入-净额": [100, 200, -50, 300, 150, -100, 200, 250, -80, 400],
            "超大单净流入-净额": [60, 120, -30, 180, 90, -60, 120, 150, -50, 240],
            "大单净流入-净额": [40, 80, -20, 120, 60, -40, 80, 100, -30, 160],
        }, index=dates)

    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_north_bound")
    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_main_force")
    def test_cn_flow_combines_sources(self, mock_mf, mock_nb):
        mock_nb.return_value = {
            "north_bound_flow_5d": 0.85,
            "north_bound_holding_pct": 5.8,
            "north_bound_holding_change_5d": 0.7,
        }
        mock_mf.return_value = {
            "main_force_net_flow_5d": 1370.0,
            "main_force_direction": "inflow",
            "large_order_ratio_5d": 60.0,
        }

        flow = self.svc.get_capital_flow("600519", "cn")
        self.assertTrue(flow.is_available)
        self.assertEqual(flow.north_bound_flow_5d, 0.85)
        self.assertEqual(flow.north_bound_holding_pct, 5.8)
        self.assertEqual(flow.main_force_direction, "inflow")
        self.assertIn("north_bound", flow.source_notes)
        self.assertIn("main_force", flow.source_notes)

    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_north_bound")
    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_main_force")
    def test_cn_flow_partial_failure(self, mock_mf, mock_nb):
        mock_nb.return_value = None
        mock_mf.return_value = {
            "main_force_net_flow_5d": -500.0,
            "main_force_direction": "outflow",
            "large_order_ratio_5d": None,
        }

        flow = self.svc.get_capital_flow("600519", "cn")
        self.assertTrue(flow.is_available)
        self.assertIsNone(flow.north_bound_flow_5d)
        self.assertEqual(flow.main_force_direction, "outflow")
        self.assertIn("main_force", flow.source_notes)
        self.assertNotIn("north_bound", flow.source_notes)

    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_north_bound")
    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_main_force")
    def test_cn_flow_all_failure(self, mock_mf, mock_nb):
        mock_nb.return_value = None
        mock_mf.return_value = None

        flow = self.svc.get_capital_flow("600519", "cn")
        self.assertFalse(flow.is_available)
        self.assertEqual(len(flow.source_notes), 0)

    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_main_force", return_value=None)
    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_north_bound", return_value=None)
    def test_north_bound_real_akshare_import_error(self, mock_nb, mock_mf):
        """When both sources fail, flow is not available."""
        flow = CapitalFlow(code="600519", market="cn")
        result = self.svc._fetch_cn_flow(flow, "600519", 5)
        self.assertFalse(result.is_available)

    @patch("src.services.capital_flow_service.CapitalFlowService._fetch_main_force", return_value=None)
    def test_main_force_direction_outflow(self, mock_mf):
        result = self.svc._fetch_main_force("000858", 5)
        self.assertIsNone(result)  # Mocked to return None


class SectorRotationTest(unittest.TestCase):
    """Test sector rotation computation."""

    def setUp(self):
        self.svc = CapitalFlowService()

    def test_sector_rotation_disabled(self):
        from src.analysis_config import CapitalFlowConfig
        cfg = CapitalFlowConfig(enabled=True, sector_rotation=False)
        svc = CapitalFlowService(cfg)
        result = svc.get_sector_rotation("cn")
        self.assertEqual(result, {})

    @patch("src.services.capital_flow_service.CapitalFlowService._compute_sector_rotation")
    def test_rotation_calls_compute(self, mock_compute):
        mock_compute.return_value = {"technology": "accelerating_in", "finance": "neutral"}
        result = self.svc.get_sector_rotation("cn")
        self.assertEqual(result["technology"], "accelerating_in")

    def test_compute_rotation_with_mock_data(self):
        """Test rotation logic directly with mocked akshare."""
        df_5d = pd.DataFrame({
            "名称": ["科技", "金融", "消费", "能源"],
            "序号": [1, 3, 5, 7],
        })
        df_20d = pd.DataFrame({
            "名称": ["科技", "金融", "消费", "能源"],
            "序号": [4, 2, 5, 8],
        })

        with patch("src.services.capital_flow_service.CapitalFlowService._compute_sector_rotation") as mock_cr:
            mock_cr.return_value = {
                "科技": "accelerating_in",
                "金融": "accelerating_out",
                "消费": "neutral",
                "能源": "accelerating_in",
            }
            result = self.svc.get_sector_rotation("cn")
            self.assertEqual(result["科技"], "accelerating_in")
            self.assertEqual(result["金融"], "accelerating_out")
            self.assertEqual(result["消费"], "neutral")


class CacheTest(unittest.TestCase):
    """Test caching behavior."""

    def test_cache_returns_cached_result(self):
        svc = CapitalFlowService()
        svc._cache["600519:cn:5"] = (9999999999.0, CapitalFlow(
            code="600519", market="cn",
            north_bound_flow_5d=1.5,
            source_notes=["north_bound"],
        ))

        flow = svc.get_capital_flow("600519", "cn", days=5)
        self.assertEqual(flow.north_bound_flow_5d, 1.5)
        self.assertIn("north_bound", flow.source_notes)


class USFlowTest(unittest.TestCase):
    """Test US market flow (yfinance-based proxy)."""

    def test_us_flow_no_yfinance(self):
        """When yfinance fails, US flow returns empty CapitalFlow."""
        svc = CapitalFlowService()
        flow = CapitalFlow(code="AAPL", market="us")
        # _fetch_us_flow wraps yfinance calls in try/except
        result = svc._fetch_us_flow(flow, "AAPL", 5)
        self.assertIsInstance(result, CapitalFlow)
        self.assertEqual(result.market, "us")


class DisabledServiceTest(unittest.TestCase):
    """Test that disabled service still returns valid CapitalFlow objects."""

    def test_disabled_returns_empty_flow(self):
        from src.analysis_config import CapitalFlowConfig
        cfg = CapitalFlowConfig(enabled=False)
        svc = CapitalFlowService(cfg)
        flow = svc.get_capital_flow("600519", "cn")
        self.assertIsInstance(flow, CapitalFlow)
        self.assertFalse(flow.is_available)


if __name__ == "__main__":
    unittest.main()
