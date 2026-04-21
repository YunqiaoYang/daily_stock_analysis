# -*- coding: utf-8 -*-
"""Tests for stocks API extras used by the home dashboard."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    from fastapi.testclient import TestClient
    from api.app import create_app
except ModuleNotFoundError:
    TestClient = None
    create_app = None

import src.auth as auth


class StocksApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        auth._auth_enabled = False
        self._temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def _make_client(self):
        if TestClient is None or create_app is None:
            self.skipTest("fastapi is not installed in this test environment")
        static_dir = Path(self._temp_dir.name) / "empty-static"
        static_dir.mkdir(exist_ok=True)
        return TestClient(create_app(static_dir=static_dir))

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_futu_stock_list_api_prefers_live_watchlists(self, _mock_auth) -> None:
        client = self._make_client()
        fake_fetcher = MagicMock()
        fake_fetcher.get_watchlist_groups.return_value = [
            {"group_name": "All", "group_type": "SYSTEM"},
            {"group_name": "美股自选", "group_type": "user_group"},
        ]

        def _get_watchlist(group_name: str):
            if group_name == "All":
                return [
                    {"code": "US.AAPL", "name": "Apple"},
                    {"code": "HK.00700", "name": "腾讯控股"},
                ]
            if group_name == "美股自选":
                return [
                    {"code": "US.AAPL", "name": "Apple"},
                    {"code": "US.NVDA", "name": "NVIDIA"},
                ]
            return []

        fake_fetcher.get_watchlist.side_effect = _get_watchlist

        config = SimpleNamespace(
            stock_list=[],
            futu_host="127.0.0.1",
            futu_port=11111,
            futu_trade_pwd="secret",
            futu_market="HK",
        )

        with patch("src.services.futu_stock_list_service.FUTU_AVAILABLE", True), \
             patch("src.services.futu_stock_list_service.get_futu_fetcher", return_value=fake_fetcher), \
             patch("src.services.futu_stock_list_service.get_config", return_value=config):
            response = client.get("/api/v1/stocks/futu/list")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["source"], "futu_watchlist")
        self.assertTrue(payload["connected"])
        self.assertEqual(
            [item["stock_code"] for item in payload["items"]],
            ["AAPL", "00700.HK", "NVDA"],
        )
        self.assertEqual(payload["groups"][0]["group_name"], "美股自选")
        self.assertEqual(payload["groups"][0]["group_type"], "CUSTOM")
        self.assertEqual(
            [item["stock_code"] for item in payload["groups"][0]["items"]],
            ["AAPL", "NVDA"],
        )
        fake_fetcher.close.assert_called_once_with()

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_futu_stock_list_api_falls_back_to_config_stock_list(self, _mock_auth) -> None:
        client = self._make_client()
        fake_fetcher = MagicMock()
        fake_fetcher.get_watchlist_groups.return_value = []

        config = SimpleNamespace(
            stock_list=["600519", "AAPL"],
            futu_host="127.0.0.1",
            futu_port=11111,
            futu_trade_pwd="secret",
            futu_market="CN",
        )

        with patch("src.services.futu_stock_list_service.FUTU_AVAILABLE", True), \
             patch("src.services.futu_stock_list_service.get_futu_fetcher", return_value=fake_fetcher), \
             patch("src.services.futu_stock_list_service.get_config", return_value=config):
            response = client.get("/api/v1/stocks/futu/list")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["source"], "config_stock_list")
        self.assertTrue(payload["connected"])
        self.assertEqual(
            [item["stock_code"] for item in payload["items"]],
            ["600519", "AAPL"],
        )
        self.assertEqual(payload["groups"], [])
        fake_fetcher.close.assert_called_once_with()

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_futu_stock_list_api_only_reads_supported_watchlist_groups(self, _mock_auth) -> None:
        client = self._make_client()
        fake_fetcher = MagicMock()
        fake_fetcher.get_watchlist_groups.return_value = [
            {"group_name": "All", "group_type": "SYSTEM"},
            {"group_name": "美股自选", "group_type": "user_group"},
            {"group_name": "港股自选", "group_type": "user_group"},
            {"group_name": "MY", "group_type": "SYSTEM"},
            {"group_name": "AU", "group_type": "SYSTEM"},
            {"group_name": "CA", "group_type": "SYSTEM"},
            {"group_name": "Index", "group_type": "SYSTEM"},
            {"group_name": "Crypto", "group_type": "SYSTEM"},
            {"group_name": "Bonds", "group_type": "SYSTEM"},
            {"group_name": "Notes", "group_type": "SYSTEM"},
        ]

        requested_groups = []

        def _get_watchlist(group_name: str):
            requested_groups.append(group_name)
            if group_name == "All":
                return [
                    {"code": "US.AAPL", "name": "Apple"},
                    {"code": "HK.00700", "name": "腾讯控股"},
                ]
            if group_name == "美股自选":
                return [{"code": "US.NVDA", "name": "NVIDIA"}]
            if group_name == "港股自选":
                return [{"code": "HK.00941", "name": "中国移动"}]
            raise AssertionError(f"unexpected group read: {group_name}")

        fake_fetcher.get_watchlist.side_effect = _get_watchlist

        config = SimpleNamespace(
            stock_list=[],
            futu_host="127.0.0.1",
            futu_port=11111,
            futu_trade_pwd="secret",
            futu_market="HK",
        )

        with patch("src.services.futu_stock_list_service.FUTU_AVAILABLE", True), \
             patch("src.services.futu_stock_list_service.get_futu_fetcher", return_value=fake_fetcher), \
             patch("src.services.futu_stock_list_service.get_config", return_value=config):
            response = client.get("/api/v1/stocks/futu/list")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(requested_groups, ["All", "美股自选", "港股自选"])
        self.assertEqual([group["group_name"] for group in payload["groups"]], ["美股自选", "港股自选"])
        self.assertEqual(
            [item["stock_code"] for item in payload["items"]],
            ["AAPL", "00700.HK", "NVDA", "00941.HK"],
        )
        fake_fetcher.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
