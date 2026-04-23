# -*- coding: utf-8 -*-
"""Tests for FastAPI app lifecycle cleanup."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.app import create_app


class AppLifecycleTestCase(unittest.TestCase):
    def test_lifespan_shuts_down_task_queue_and_releases_services(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        app = create_app(static_dir=Path(temp_dir.name))

        async def _exercise_lifespan() -> None:
            with patch("api.app.shutdown_task_queue_if_initialized") as shutdown_queue, patch(
                "api.app.shutdown_operation_task_queue_if_initialized"
            ) as shutdown_operation_queue:
                async with app.router.lifespan_context(app):
                    self.assertTrue(hasattr(app.state, "system_config_service"))

                shutdown_queue.assert_called_once_with(wait=False, cancel_futures=True)
                shutdown_operation_queue.assert_called_once_with(wait=False, cancel_futures=True)
                self.assertFalse(hasattr(app.state, "system_config_service"))

        asyncio.run(_exercise_lifespan())

    def test_auth_short_circuit_keeps_request_id_header_and_body(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        app = create_app(static_dir=Path(temp_dir.name))
        client = TestClient(app)

        with patch("api.middlewares.auth.is_auth_enabled", return_value=True):
            response = client.get("/api/v1/protected-check")

        self.assertEqual(response.status_code, 401)
        payload = response.json()
        self.assertEqual(payload["error"], "unauthorized")
        self.assertIn("request_id", payload)
        self.assertTrue(payload["request_id"])
        self.assertEqual(response.headers.get("X-Request-ID"), payload["request_id"])


if __name__ == "__main__":
    unittest.main()
