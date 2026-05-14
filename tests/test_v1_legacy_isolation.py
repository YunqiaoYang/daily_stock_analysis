# -*- coding: utf-8 -*-
"""Northstar #4 enforcement: v1 keyword direction-accuracy must NOT enter
Kelly inputs nor any "new strategy learning" path. Only v2 P&L data is allowed.

This file pins the invariant with regression tests, so any future change that
re-routes v1 metrics into Kelly / learning paths will fail CI.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from src.config import Config


class V1LegacyIsolationTest(unittest.TestCase):
    """Direct config-default checks: Kelly + strategy learning default to v2."""

    def test_config_default_backtest_engine_is_v2(self):
        """Default config.backtest_engine_version must remain 'v2'."""
        # Inspect the @dataclass default — independent of env vars
        from dataclasses import fields
        f = {ff.name: ff for ff in fields(Config)}
        self.assertIn("backtest_engine_version", f,
                      "Config must expose backtest_engine_version field")
        self.assertEqual(f["backtest_engine_version"].default, "v2",
                         "Default backtest_engine_version must be 'v2' per "
                         "GOAL.md northstar #4")

    def test_backtest_service_get_summary_forces_v2(self):
        """BacktestService.get_summary must pass engine_version='v2' to the repo
        when config default is in effect."""
        from src.services.backtest_service import BacktestService
        repo = MagicMock()
        repo.get_summary = MagicMock(return_value=None)
        svc = BacktestService(db_manager=MagicMock())
        svc.repo = repo
        svc.get_summary(scope="stock", code="600519")
        repo.get_summary.assert_called_once()
        kwargs = repo.get_summary.call_args.kwargs
        self.assertEqual(kwargs.get("engine_version"), "v2",
                         "Per-stock Kelly summary path must request v2 data")

    def test_get_stock_summary_used_by_pipeline_is_v2(self):
        """The Kelly input path (pipeline → bt_svc.get_stock_summary) must use v2."""
        from src.services.backtest_service import BacktestService
        repo = MagicMock()
        repo.get_summary = MagicMock(return_value=None)
        svc = BacktestService(db_manager=MagicMock())
        svc.repo = repo
        svc.get_stock_summary("AAPL")
        kwargs = repo.get_summary.call_args.kwargs
        self.assertEqual(kwargs.get("engine_version"), "v2",
                         "Kelly resolve_kelly_inputs path must use v2 only")

    def test_get_skill_summary_returns_none_blocks_v1_leak(self):
        """get_skill_summary intentionally returns None until real
        skill-tagged v2 summaries exist. This blocks the agent memory path
        from accidentally consuming v1 win_rate. Re-enabling it MUST come
        with v2-only filtering."""
        from src.services.backtest_service import BacktestService
        svc = BacktestService(db_manager=MagicMock())
        result = svc.get_skill_summary("any-skill-id")
        self.assertIsNone(result,
                          "get_skill_summary must remain None until v2-tagged "
                          "skill summaries are implemented")

    def test_get_strategy_summary_inherits_skill_none(self):
        from src.services.backtest_service import BacktestService
        svc = BacktestService(db_manager=MagicMock())
        result = svc.get_strategy_summary("any-strategy")
        self.assertIsNone(result)


class V1ColumnsExistButNotUsedForLearningTest(unittest.TestCase):
    """The v1 win_rate / direction_correct columns may persist in DB for
    legacy reporting, but no production code path may feed them into
    PositionSizer.resolve_kelly_inputs."""

    def test_position_sizer_only_consumes_v2_summary_shape(self):
        """PositionSizer.resolve_kelly_inputs reads keys that BacktestService
        returns AFTER v2 normalization. Sanity: feeding a 'v1-shape' summary
        (direction_correct/win_rate only, no v2 P&L) yields cold-start defaults."""
        from src.services.position_sizer import PositionSizer
        # Simulate a v1-only payload (no avg_win_pct/avg_loss_pct from P&L)
        v1_only = {
            "win_rate": 65.0,      # v1 reports as 0-100
            "direction_correct": True,
            "total_evaluations": 50,
            # NO avg_win_pct / avg_loss_pct because v1 didn't compute them
        }
        out = PositionSizer.resolve_kelly_inputs(
            v1_only,
            default_win_rate=0.5,
            default_avg_win_pct=3.0,
            default_avg_loss_pct=2.0,
            min_samples=20,
        )
        # avg_win_pct / avg_loss_pct must come from defaults (v1 has no P&L)
        self.assertAlmostEqual(out["avg_win_pct"], 3.0, places=2,
                               msg="When summary lacks v2 P&L fields, must fall back to defaults — never invent numbers from v1 win_rate")
        self.assertAlmostEqual(out["avg_loss_pct"], 2.0, places=2)


if __name__ == "__main__":
    unittest.main()
