# -*- coding: utf-8 -*-
"""Regression tests for Web serve mode shutdown behavior."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

import main
from src.config import Config


class _DummyConfig(SimpleNamespace):
    def validate(self):
        return []


class MainServeModeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.env_path.write_text("STOCK_LIST=600519\n", encoding="utf-8")
        self.env_patch = patch.dict(os.environ, {"ENV_FILE": str(self.env_path)}, clear=False)
        self.env_patch.start()
        Config.reset_instance()

    def tearDown(self) -> None:
        Config.reset_instance()
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def _make_args(self, **overrides):
        defaults = {
            "debug": False,
            "stocks": None,
            "webui": False,
            "webui_only": False,
            "serve": False,
            "serve_only": False,
            "host": "127.0.0.1",
            "port": 8000,
            "backtest": False,
            "market_review": False,
            "schedule": False,
            "price_monitor_only": False,
            "no_run_immediately": False,
            "no_notify": False,
            "no_market_review": False,
            "dry_run": False,
            "workers": 1,
            "force_run": False,
            "single_notify": False,
            "no_context_snapshot": False,
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def _make_config(self, **overrides):
        defaults = {
            "log_dir": self.temp_dir.name,
            "webui_enabled": False,
            "dingtalk_stream_enabled": False,
            "feishu_stream_enabled": False,
            "schedule_enabled": False,
            "schedule_time": "18:00",
            "run_immediately": True,
        }
        defaults.update(overrides)
        return _DummyConfig(**defaults)

    def test_serve_only_ctrl_c_stops_background_services(self) -> None:
        args = self._make_args(serve_only=True)
        config = self._make_config()
        events = []
        fake_server_handle = MagicMock()
        fake_server_handle.stop.side_effect = lambda: events.append("api")

        def stop_bot():
            events.append("bot")

        with patch("main.parse_arguments", return_value=args), \
             patch("main.get_config", return_value=config), \
             patch("main.setup_logging"), \
             patch("main.prepare_webui_frontend_assets", return_value=True), \
             patch("main.start_api_server", return_value=fake_server_handle), \
             patch("main.start_bot_stream_clients", return_value=[stop_bot]), \
             patch("main.time.sleep", side_effect=KeyboardInterrupt):
            exit_code = main.main()

        self.assertEqual(exit_code, 0)
        self.assertEqual(events, ["bot", "api"])

    def test_serve_mode_ctrl_c_stops_api_server_after_analysis(self) -> None:
        args = self._make_args(serve=True)
        config = self._make_config(run_immediately=False)
        fake_server_handle = MagicMock()

        with patch("main.parse_arguments", return_value=args), \
             patch("main.get_config", return_value=config), \
             patch("main.setup_logging"), \
             patch("main.prepare_webui_frontend_assets", return_value=True), \
             patch("main.start_api_server", return_value=fake_server_handle), \
             patch("main.start_bot_stream_clients", return_value=[]), \
             patch("main.time.sleep", side_effect=KeyboardInterrupt), \
             patch("main.run_full_analysis") as run_full_analysis:
            exit_code = main.main()

        self.assertEqual(exit_code, 0)
        run_full_analysis.assert_not_called()
        fake_server_handle.stop.assert_called_once_with()

    def test_market_review_uses_litellm_runtime_model_without_gemini_gate(self) -> None:
        args = self._make_args(market_review=True)
        config = self._make_config(
            litellm_model="deepseek/deepseek-chat",
            gemini_api_key=None,
            openai_api_key=None,
            has_search_capability_enabled=lambda: False,
            trading_day_check_enabled=False,
        )
        analyzer = MagicMock()
        analyzer.is_available.return_value = True

        with patch("main.parse_arguments", return_value=args), \
             patch("main.get_config", return_value=config), \
             patch("main.setup_logging"), \
             patch("src.notification.NotificationService"), \
             patch("src.analyzer.GeminiAnalyzer", return_value=analyzer) as analyzer_cls, \
             patch("src.core.market_review.run_market_review") as run_market_review:
            exit_code = main.main()

        self.assertEqual(exit_code, 0)
        analyzer_cls.assert_called_once_with(config=config)
        run_market_review.assert_called_once()
        self.assertIs(run_market_review.call_args.kwargs["analyzer"], analyzer)

    def test_background_api_server_stop_escalates_force_exit_after_timeout(self) -> None:
        server = SimpleNamespace(should_exit=False, force_exit=False)
        loop = MagicMock()
        loop.is_running.return_value = True

        thread = MagicMock()
        alive_states = iter([True, True, False])
        thread.is_alive.side_effect = lambda: next(alive_states)

        handle = main.BackgroundApiServer(server, thread, loop_getter=lambda: loop)

        handle.stop(timeout_seconds=3.0)

        self.assertTrue(server.should_exit)
        self.assertTrue(server.force_exit)
        self.assertEqual(thread.join.call_count, 2)
        self.assertEqual(thread.join.call_args_list[0].kwargs["timeout"], 3.0)
        self.assertGreater(thread.join.call_args_list[1].kwargs["timeout"], 0.0)
        self.assertEqual(loop.call_soon_threadsafe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
