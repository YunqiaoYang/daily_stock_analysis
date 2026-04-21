# -*- coding: utf-8 -*-
"""Tests for FastAPI app lifecycle cleanup."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api.app import create_app


class AppLifecycleTestCase(unittest.TestCase):
    def test_lifespan_shuts_down_task_queue_and_releases_services(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        app = create_app(static_dir=Path(temp_dir.name))

        async def _exercise_lifespan() -> None:
            with patch("api.app.shutdown_task_queue_if_initialized") as shutdown_queue:
                async with app.router.lifespan_context(app):
                    self.assertTrue(hasattr(app.state, "system_config_service"))

                shutdown_queue.assert_called_once_with(wait=False, cancel_futures=True)
                self.assertFalse(hasattr(app.state, "system_config_service"))

        asyncio.run(_exercise_lifespan())


if __name__ == "__main__":
    unittest.main()
