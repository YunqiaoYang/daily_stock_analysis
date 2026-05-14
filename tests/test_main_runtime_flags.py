# -*- coding: utf-8 -*-
"""Regression tests for CLI runtime defaults and auto-run side effects."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

import main
from src.config import Config


class _DummyConfig(SimpleNamespace):
    def validate(self):
        return []


class MainRuntimeFlagsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.env_path.write_text("STOCK_LIST=AAPL\n", encoding="utf-8")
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
            "no_notify": True,
            "no_market_review": False,
            "dry_run": True,
            "workers": None,
            "force_run": False,
            "single_notify": False,
            "no_context_snapshot": False,
            "futu": False,
            "futu_market": "US",
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def _make_config(self, **overrides):
        defaults = {
            "stock_list": ["AAPL"],
            "refresh_stock_list": lambda: None,
            "single_stock_notify": False,
            "market_review_enabled": False,
            "merge_email_notification": False,
            "analysis_delay": 0,
            "report_type": "simple",
            "save_context_snapshot": True,
            "futu_enabled": False,
            "futu_context_auto_load": False,
            "backtest_enabled": False,
            "backtest_auto_run": False,
            "trading_day_check_enabled": False,
        }
        defaults.update(overrides)
        return _DummyConfig(**defaults)

    def test_parse_arguments_workers_default_to_none(self) -> None:
        with patch.object(sys, "argv", ["main.py"]):
            args = main.parse_arguments()

        self.assertIsNone(args.workers)

    def test_run_full_analysis_does_not_auto_load_futu_context(self) -> None:
        args = self._make_args()
        config = self._make_config(futu_enabled=True, futu_context_auto_load=False)
        pipeline = MagicMock()
        pipeline.run.return_value = []

        futu_module = ModuleType("data_provider.futu_fetcher")
        futu_module.FUTU_AVAILABLE = True
        futu_module.get_futu_fetcher = MagicMock(side_effect=AssertionError("should not auto load futu"))
        tracker_module = ModuleType("src.position_tracker")
        tracker_module.get_position_tracker = MagicMock(side_effect=AssertionError("should not build tracker"))

        with patch("src.core.pipeline.StockAnalysisPipeline", return_value=pipeline), \
             patch.dict(sys.modules, {"data_provider.futu_fetcher": futu_module, "src.position_tracker": tracker_module}):
            main.run_full_analysis(config, args, ["AAPL"])

        pipeline.run.assert_called_once()
        self.assertIsNone(pipeline.run.call_args.kwargs["futu_positions_context"])

    def test_run_full_analysis_does_not_auto_backtest_without_opt_in(self) -> None:
        args = self._make_args()
        config = self._make_config(backtest_enabled=True, backtest_auto_run=False)
        pipeline = MagicMock()
        pipeline.run.return_value = []

        backtest_module = ModuleType("src.services.backtest_service")
        backtest_module.BacktestService = MagicMock(side_effect=AssertionError("should not auto run backtest"))

        with patch("src.core.pipeline.StockAnalysisPipeline", return_value=pipeline), \
             patch.dict(sys.modules, {"src.services.backtest_service": backtest_module}):
            main.run_full_analysis(config, args, ["AAPL"])

        pipeline.run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
