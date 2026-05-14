# -*- coding: utf-8 -*-
"""API contract tests for backtest endpoints."""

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


class BacktestApiTestCase(unittest.TestCase):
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
    def test_run_backtest_accepts_async_background_task(self, _mock_auth) -> None:
        client = self._make_client()
        mock_queue = MagicMock()
        mock_queue.submit_task.return_value = OperationTaskInfo(
            task_id="task-backtest-1",
            task_type=OperationTaskType.BACKTEST,
            title="回测任务 · TSLA",
            status=OperationTaskStatus.PENDING,
            progress=0,
            message="任务已加入后台队列",
            metadata={
                "code": "TSLA",
                "eval_window_days": 15,
                "limit": 200,
            },
            created_at=datetime(2026, 4, 22, 10, 0, 0),
        )

        with patch("api.v1.endpoints.backtest.get_operation_task_queue", return_value=mock_queue):
            response = client.post(
                "/api/v1/backtest/run",
                json={
                    "code": "TSLA",
                    "eval_window_days": 15,
                    "async_mode": True,
                },
            )

        self.assertEqual(response.status_code, 202)
        payload = response.json()
        self.assertEqual(payload["task_type"], "backtest")
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["metadata"]["code"], "TSLA")
        mock_queue.submit_task.assert_called_once()

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_results_endpoint_passes_extended_filters_to_service(self, _mock_auth) -> None:
        client = self._make_client()
        service = MagicMock()
        service.get_recent_evaluations.return_value = {
            "total": 1,
            "page": 2,
            "limit": 5,
            "items": [
                {
                    "analysis_history_id": 123,
                    "code": "AAPL",
                    "eval_window_days": 15,
                    "engine_version": "v1",
                    "eval_status": "completed",
                    "outcome": "win",
                    "primary_skill_id": "bull_trend",
                    "skill_ids": ["bull_trend"],
                }
            ],
        }

        with patch("api.v1.endpoints.backtest.BacktestService", return_value=service):
            response = client.get(
                "/api/v1/backtest/results",
                params={
                    "code": "AAPL",
                    "eval_window_days": 15,
                    "eval_status": "completed",
                    "outcome": "win",
                    "skill_id": "bull_trend",
                    "days": 30,
                    "page": 2,
                    "limit": 5,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["primary_skill_id"], "bull_trend")
        service.get_recent_evaluations.assert_called_once_with(
            code="AAPL",
            eval_window_days=15,
            eval_status="completed",
            outcome="win",
            skill_id="bull_trend",
            days=30,
            limit=5,
            page=2,
            analysis_date_from=None,
            analysis_date_to=None,
        )

    @patch("src.auth.is_auth_enabled", return_value=False)
    def test_skill_performance_endpoint_returns_real_skill_summary_or_404(self, _mock_auth) -> None:
        client = self._make_client()
        service = MagicMock()
        service.get_skill_summary.return_value = {
            "scope": "skill",
            "skill_id": "bull_trend",
            "eval_window_days": 10,
            "engine_version": "v1",
            "total_evaluations": 2,
            "completed_count": 2,
            "insufficient_count": 0,
            "long_count": 2,
            "cash_count": 0,
            "win_count": 1,
            "loss_count": 1,
            "neutral_count": 0,
            "advice_breakdown": {},
            "diagnostics": {},
            "coverage": {"completed_rate_pct": 100.0},
        }

        with patch("api.v1.endpoints.backtest.BacktestService", return_value=service):
            response = client.get("/api/v1/backtest/performance/skills/bull_trend")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["skill_id"], "bull_trend")

        service.get_skill_summary.return_value = None
        with patch("api.v1.endpoints.backtest.BacktestService", return_value=service):
            missing = client.get("/api/v1/backtest/performance/skills/missing")

        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
