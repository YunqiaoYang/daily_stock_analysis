# -*- coding: utf-8 -*-
"""API contract tests for the stock screener endpoints."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    from fastapi.testclient import TestClient
    from api.app import create_app
except ModuleNotFoundError:  # pragma: no cover - optional dependency envs
    TestClient = None
    create_app = None

import src.auth as auth
from src.services.operation_task_queue import OperationTaskInfo, OperationTaskStatus, OperationTaskType


class ScreenerApiTestCase(unittest.TestCase):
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
    def test_run_screener_returns_service_payload(self, _mock_auth) -> None:
        client = self._make_client()

        fake_payload = {
            "strategy": "short_term",
            "strategy_description": "desc",
            "market": "cn",
            "generated_at": "2026-04-21T12:00:00",
            "universe": {
                "requested_type": "custom",
                "resolved_type": "custom",
                "pool_size": 1,
                "message": "ok",
                "watchlist_group": None,
            },
            "summary": {
                "evaluated_count": 1,
                "returned_count": 1,
                "include_news": True,
                "news_enriched_count": 1,
                "market_breakdown": {"CN": 1},
            },
            "items": [
                {
                    "rank": 1,
                    "stock_code": "600519",
                    "stock_name": "贵州茅台",
                    "market": "CN",
                    "strategy": "short_term",
                    "signal": "BUY",
                    "data_score": 81.0,
                    "news_score": 74.0,
                    "total_score": 79.0,
                    "tags": ["趋势延续"],
                    "rationale": ["均线多头排列，且近期有正面催化。"],
                    "risks": ["短线波动较高。"],
                    "coverage": {"history": "ok", "quote": "ok", "fundamental": "partial", "news": "ok"},
                    "metrics": {
                        "current_price": 1650.0,
                        "change_pct": 2.1,
                        "volume_ratio": 1.8,
                        "turnover_rate": 1.2,
                        "amplitude": 2.5,
                        "return_5d_pct": 6.2,
                        "return_20d_pct": 11.5,
                        "return_60d_pct": 18.4,
                        "distance_to_20d_high_pct": -1.3,
                        "distance_to_52w_high_pct": -4.8,
                        "ma_gap_5_pct": 1.4,
                        "ma_gap_10_pct": 2.1,
                        "ma_gap_20_pct": 4.2,
                        "atr_ratio": 2.7,
                        "technical_signal_score": 83.0,
                        "pe_ratio": 26.1,
                        "pb_ratio": 8.5,
                        "dividend_yield_pct": 2.8,
                        "revenue_yoy": 13.5,
                        "net_profit_yoy": 12.1,
                        "roe": 28.2,
                        "main_net_inflow": 120000000.0,
                    },
                    "news_support": [
                        {
                            "title": "茅台回购预期升温",
                            "source": "Example",
                            "url": "https://example.com/news",
                            "published_date": "2026-04-21",
                            "snippet": "公司回购预期与行业景气改善。",
                        }
                    ],
                }
            ],
        }

        with patch("api.v1.endpoints.screener.StockScreenerService.run_screener", return_value=fake_payload):
            response = client.post(
                "/api/v1/screener/run",
                json={
                    "strategy": "short_term",
                    "market": "cn",
                    "universe_type": "custom",
                    "codes": ["600519"],
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["strategy"], "short_term")
        self.assertEqual(payload["items"][0]["stock_code"], "600519")
        self.assertEqual(payload["items"][0]["metrics"]["current_price"], 1650.0)

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_run_screener_surfaces_bad_request(self, _mock_auth) -> None:
        client = self._make_client()

        with patch(
            "api.v1.endpoints.screener.StockScreenerService.run_screener",
            side_effect=ValueError("未提供任何可筛选股票"),
        ):
            response = client.post(
                "/api/v1/screener/run",
                json={
                    "strategy": "short_term",
                    "market": "all",
                    "universe_type": "custom",
                    "codes": [],
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "bad_request")

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_run_screener_accepts_async_background_task(self, _mock_auth) -> None:
        client = self._make_client()
        mock_queue = MagicMock()
        mock_queue.submit_task.return_value = OperationTaskInfo(
            task_id="task-screener-1",
            task_type=OperationTaskType.SCREENER,
            title="选股任务 · hot_theme · CN",
            status=OperationTaskStatus.PENDING,
            progress=0,
            message="任务已加入后台队列",
            metadata={
                "strategy": "hot_theme",
                "market": "cn",
                "universe_type": "custom",
                "candidate_limit": 30,
                "result_limit": 10,
            },
            created_at=datetime(2026, 4, 22, 10, 0, 0),
        )

        with patch("api.v1.endpoints.screener.get_operation_task_queue", return_value=mock_queue):
            response = client.post(
                "/api/v1/screener/run",
                json={
                    "strategy": "hot_theme",
                    "market": "cn",
                    "universe_type": "custom",
                    "codes": ["600519", "AAPL"],
                    "async_mode": True,
                },
            )

        self.assertEqual(response.status_code, 202)
        payload = response.json()
        self.assertEqual(payload["task_type"], "screener")
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["metadata"]["strategy"], "hot_theme")
        mock_queue.submit_task.assert_called_once()


if __name__ == "__main__":
    unittest.main()
