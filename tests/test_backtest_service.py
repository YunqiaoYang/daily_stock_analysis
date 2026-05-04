# -*- coding: utf-8 -*-
"""Integration tests for backtest service and repository.

These tests run against a temporary SQLite DB (same approach as other tests)
and validate idempotency/force semantics, result field correctness,
summary creation, and query methods.
"""

import os
import tempfile
import unittest
from datetime import date, datetime
from types import SimpleNamespace

from src.config import Config
from src.core.backtest_engine import OVERALL_SENTINEL_CODE
from src.services.backtest_service import BacktestService
from src.storage import AnalysisHistory, BacktestResult, BacktestSummary, DatabaseManager, StockDaily


class BacktestServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "test_backtest_service.db")
        os.environ["DATABASE_PATH"] = self._db_path
        os.environ["BACKTEST_EVAL_WINDOW_DAYS"] = "3"

        Config._instance = None
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

        # Ensure analysis is old enough for default min_age_days=14
        old_created_at = datetime(2024, 1, 1, 0, 0, 0)

        with self.db.get_session() as session:
            session.add(
                AnalysisHistory(
                    query_id="q1",
                    code="600519",
                    name="贵州茅台",
                    report_type="simple",
                    sentiment_score=80,
                    operation_advice="买入",
                    trend_prediction="看多",
                    analysis_summary="test",
                    stop_loss=95.0,
                    take_profit=110.0,
                    created_at=old_created_at,
                    context_snapshot='{"enhanced_context": {"date": "2024-01-01"}}',
                )
            )

            # Analysis day close
            session.add(
                StockDaily(
                    code="600519",
                    date=date(2024, 1, 1),
                    open=100.0,
                    high=101.0,
                    low=99.0,
                    close=100.0,
                )
            )

            # Forward bars (3 days) that hit take-profit on day1
            session.add_all(
                [
                    StockDaily(code="600519", date=date(2024, 1, 2), high=111.0, low=100.0, close=105.0),
                    StockDaily(code="600519", date=date(2024, 1, 3), high=108.0, low=103.0, close=106.0),
                    StockDaily(code="600519", date=date(2024, 1, 4), high=109.0, low=104.0, close=107.0),
                ]
            )
            session.commit()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()

    def _count_results(self) -> int:
        with self.db.get_session() as session:
            return session.query(BacktestResult).count()

    def test_force_semantics(self) -> None:
        service = BacktestService(self.db)

        stats1 = service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)
        self.assertEqual(stats1["saved"], 1)
        self.assertEqual(self._count_results(), 1)

        # Non-force should be idempotent
        stats2 = service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)
        self.assertEqual(stats2["saved"], 0)
        self.assertEqual(self._count_results(), 1)

        # Force should replace existing result without unique constraint errors
        stats3 = service.run_backtest(code="600519", force=True, eval_window_days=3, min_age_days=0, limit=10)
        self.assertEqual(stats3["saved"], 1)
        self.assertEqual(self._count_results(), 1)

    def _run_and_get_result(self) -> BacktestResult:
        """Helper: run backtest and return the single BacktestResult row."""
        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)
        with self.db.get_session() as session:
            return session.query(BacktestResult).one()

    def test_result_fields_correct(self) -> None:
        """Verify BacktestResult row contains correct evaluation values."""
        result = self._run_and_get_result()

        self.assertEqual(result.eval_status, "completed")
        self.assertEqual(result.code, "600519")
        self.assertEqual(result.analysis_date, date(2024, 1, 1))
        self.assertEqual(result.operation_advice, "买入")
        self.assertEqual(result.position_recommendation, "long")
        self.assertEqual(result.direction_expected, "up")

        # Prices
        self.assertAlmostEqual(result.start_price, 100.0)
        self.assertAlmostEqual(result.end_close, 107.0)
        self.assertAlmostEqual(result.stock_return_pct, 7.0)

        # Direction & outcome
        self.assertEqual(result.outcome, "win")
        self.assertTrue(result.direction_correct)

        # Target hits -- day2 high=111 >= take_profit=110
        self.assertTrue(result.hit_take_profit)
        self.assertFalse(result.hit_stop_loss)
        self.assertEqual(result.first_hit, "take_profit")
        self.assertEqual(result.first_hit_trading_days, 1)
        self.assertEqual(result.first_hit_date, date(2024, 1, 2))

        # Simulated execution
        self.assertAlmostEqual(result.simulated_entry_price, 100.0)
        self.assertAlmostEqual(result.simulated_exit_price, 110.0)
        self.assertEqual(result.simulated_exit_reason, "take_profit")
        self.assertAlmostEqual(result.simulated_return_pct, 10.0)

    def test_summaries_created_after_run(self) -> None:
        """Verify both overall and per-stock BacktestSummary rows are created."""
        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)

        with self.db.get_session() as session:
            # Overall summary uses sentinel code
            overall = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "overall",
                BacktestSummary.code == OVERALL_SENTINEL_CODE,
            ).first()
            self.assertIsNotNone(overall)
            self.assertEqual(overall.total_evaluations, 1)
            self.assertEqual(overall.completed_count, 1)
            self.assertEqual(overall.win_count, 1)
            self.assertEqual(overall.loss_count, 0)
            self.assertAlmostEqual(overall.win_rate_pct, 100.0)

            # Stock-level summary
            stock = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "stock",
                BacktestSummary.code == "600519",
            ).first()
            self.assertIsNotNone(stock)
            self.assertEqual(stock.total_evaluations, 1)
            self.assertEqual(stock.completed_count, 1)
            self.assertEqual(stock.win_count, 1)

    def test_get_summary_overall_returns_sentinel_as_none(self) -> None:
        """Verify get_summary translates __overall__ sentinel back to None."""
        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)

        summary = service.get_summary(scope="overall", code=None)
        self.assertIsNotNone(summary)
        self.assertIsNone(summary["code"])
        self.assertEqual(summary["scope"], "overall")
        self.assertEqual(summary["win_count"], 1)

    def test_agent_learning_summary_helpers_keep_skill_rollups_neutral_until_supported(self) -> None:
        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)

        global_summary = service.get_global_summary(eval_window_days=3)
        stock_summary = service.get_stock_summary("600519", eval_window_days=3)
        skill_summary = service.get_skill_summary("bull_trend", eval_window_days=3)
        strategy_summary = service.get_strategy_summary("bull_trend", eval_window_days=3)

        self.assertIsNotNone(global_summary)
        self.assertEqual(global_summary["total_evaluations"], 1)
        self.assertAlmostEqual(global_summary["win_rate"], 1.0)
        self.assertAlmostEqual(global_summary["direction_accuracy"], 1.0)
        self.assertAlmostEqual(global_summary["avg_return"], 0.10)

        self.assertIsNotNone(stock_summary)
        self.assertEqual(stock_summary["code"], "600519")
        self.assertAlmostEqual(stock_summary["win_rate"], 1.0)

        self.assertIsNone(skill_summary)
        self.assertIsNone(strategy_summary)

    def test_save_analysis_history_persists_skill_attribution_from_snapshot(self) -> None:
        fake_result = SimpleNamespace(
            code="AAPL",
            name="Apple",
            sentiment_score=75,
            operation_advice="buy",
            trend_prediction="bullish",
            analysis_summary="agent summary",
            data_sources="agent:test",
            raw_response=None,
            dashboard={},
            to_dict=lambda: {},
            get_sniper_points=lambda: {},
        )

        saved = self.db.save_analysis_history(
            result=fake_result,
            query_id="agent-q1",
            report_type="simple",
            news_content=None,
            context_snapshot={
                "analysis_mode": "agent",
                "skills": ["bull_trend", "risk_guard"],
                "primary_skill_id": "bull_trend",
                "skill_consensus": {"signal": "buy", "confidence": 0.8},
                "skill_opinions": [{"skill_id": "risk_guard", "signal": "hold"}],
            },
        )

        self.assertEqual(saved, 1)
        with self.db.get_session() as session:
            row = session.query(AnalysisHistory).filter(AnalysisHistory.query_id == "agent-q1").one()
            self.assertEqual(row.analysis_mode, "agent")
            self.assertEqual(row.primary_skill_id, "bull_trend")
            self.assertEqual(row.skill_ids_json, '["bull_trend", "risk_guard"]')
            self.assertIn("skill_consensus", row.skill_snapshot_json)

    def test_run_backtest_copies_skill_attribution_and_builds_skill_summary(self) -> None:
        with self.db.get_session() as session:
            analysis = session.query(AnalysisHistory).filter(AnalysisHistory.query_id == "q1").one()
            analysis.analysis_mode = "agent"
            analysis.primary_skill_id = "bull_trend"
            analysis.skill_ids_json = '["bull_trend", "risk_guard"]'
            analysis.skill_snapshot_json = '{"skill_consensus": {"signal": "buy"}}'
            session.commit()

        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)

        with self.db.get_session() as session:
            result = session.query(BacktestResult).one()
            self.assertEqual(result.analysis_mode, "agent")
            self.assertEqual(result.primary_skill_id, "bull_trend")
            self.assertEqual(result.skill_ids_json, '["bull_trend", "risk_guard"]')
            self.assertEqual(result.evaluation_mode, "signal_close")
            self.assertEqual(result.data_fill_status, "not_needed")
            self.assertEqual(result.eval_reason, "completed")

            skill = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "skill",
                BacktestSummary.code == "bull_trend",
            ).one()
            self.assertEqual(skill.total_evaluations, 1)
            self.assertEqual(skill.completed_count, 1)
            self.assertEqual(skill.win_count, 1)

        skill_summary = service.get_skill_summary("bull_trend", eval_window_days=3)
        self.assertIsNotNone(skill_summary)
        self.assertEqual(skill_summary["scope"], "skill")
        self.assertEqual(skill_summary["skill_id"], "bull_trend")
        self.assertAlmostEqual(skill_summary["win_rate"], 1.0)

    def test_old_analysis_without_skill_attribution_remains_unattributed(self) -> None:
        result = self._run_and_get_result()

        self.assertIsNone(result.analysis_mode)
        self.assertIsNone(result.primary_skill_id)
        self.assertIsNone(result.skill_ids_json)

    def test_get_recent_evaluations(self) -> None:
        """Verify get_recent_evaluations returns correct paginated results."""
        service = BacktestService(self.db)
        service.run_backtest(code="600519", force=False, eval_window_days=3, min_age_days=0, limit=10)

        data = service.get_recent_evaluations(code="600519", limit=10, page=1)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["limit"], 10)
        self.assertEqual(len(data["items"]), 1)

        item = data["items"][0]
        self.assertEqual(item["code"], "600519")
        self.assertEqual(item["outcome"], "win")
        self.assertEqual(item["direction_expected"], "up")
        self.assertTrue(item["direction_correct"])

    def test_get_recent_evaluations_filters_status_outcome_skill_and_days(self) -> None:
        service = BacktestService(self.db)
        with self.db.get_session() as session:
            session.add_all(
                [
                    BacktestResult(
                        analysis_history_id=1,
                        code="600519",
                        eval_window_days=3,
                        engine_version="v1",
                        eval_status="completed",
                        outcome="win",
                        primary_skill_id="bull_trend",
                        skill_ids_json='["bull_trend", "risk_guard"]',
                        evaluated_at=datetime.now(),
                    ),
                    BacktestResult(
                        analysis_history_id=2,
                        code="600519",
                        eval_window_days=3,
                        engine_version="v1",
                        eval_status="insufficient_data",
                        outcome=None,
                        primary_skill_id=None,
                        skill_ids_json=None,
                        evaluated_at=datetime.now(),
                    ),
                ]
            )
            session.commit()

        data = service.get_recent_evaluations(
            code="600519",
            eval_window_days=3,
            eval_status="completed",
            outcome="win",
            skill_id="risk_guard",
            days=7,
            limit=10,
            page=1,
        )

        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["primary_skill_id"], "bull_trend")
        self.assertEqual(data["items"][0]["skill_ids"], ["bull_trend", "risk_guard"])

    def test_multi_stock_summaries(self) -> None:
        """Verify separate summaries for multiple stocks + correct overall aggregate."""
        old_created_at = datetime(2024, 1, 1, 0, 0, 0)

        with self.db.get_session() as session:
            # Second stock with sell advice -- price drops (win for cash/down)
            session.add(
                AnalysisHistory(
                    query_id="q2",
                    code="000001",
                    name="平安银行",
                    report_type="simple",
                    sentiment_score=30,
                    operation_advice="卖出",
                    trend_prediction="看空",
                    analysis_summary="test2",
                    stop_loss=None,
                    take_profit=None,
                    created_at=old_created_at,
                    context_snapshot='{"enhanced_context": {"date": "2024-01-01"}}',
                )
            )
            session.add(
                StockDaily(code="000001", date=date(2024, 1, 1), open=10.0, high=10.2, low=9.8, close=10.0)
            )
            session.add_all([
                StockDaily(code="000001", date=date(2024, 1, 2), high=10.0, low=9.5, close=9.6),
                StockDaily(code="000001", date=date(2024, 1, 3), high=9.7, low=9.3, close=9.4),
                StockDaily(code="000001", date=date(2024, 1, 4), high=9.5, low=9.0, close=9.1),
            ])
            session.commit()

        service = BacktestService(self.db)
        stats = service.run_backtest(code=None, force=False, eval_window_days=3, min_age_days=0, limit=10)
        self.assertEqual(stats["saved"], 2)
        self.assertEqual(stats["completed"], 2)

        with self.db.get_session() as session:
            # Each stock has its own summary
            s1 = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "stock", BacktestSummary.code == "600519"
            ).first()
            s2 = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "stock", BacktestSummary.code == "000001"
            ).first()
            self.assertIsNotNone(s1)
            self.assertIsNotNone(s2)
            self.assertEqual(s1.win_count, 1)
            self.assertEqual(s2.win_count, 1)

            # Overall aggregates both
            overall = session.query(BacktestSummary).filter(
                BacktestSummary.scope == "overall",
                BacktestSummary.code == OVERALL_SENTINEL_CODE,
            ).first()
            self.assertIsNotNone(overall)
            self.assertEqual(overall.total_evaluations, 2)
            self.assertEqual(overall.completed_count, 2)
            self.assertEqual(overall.win_count, 2)

    def test_run_backtest_reports_progress_updates(self) -> None:
        service = BacktestService(self.db)
        progress_events = []

        stats = service.run_backtest(
            code="600519",
            force=False,
            eval_window_days=3,
            min_age_days=0,
            limit=10,
            progress_callback=lambda progress, message: progress_events.append((progress, message)),
        )

        self.assertEqual(stats["processed"], 1)
        self.assertTrue(progress_events)
        self.assertEqual(progress_events[0][0], 8)
        self.assertGreaterEqual(progress_events[-1][0], 98)
        self.assertTrue(any("回测" in (message or "") for _, message in progress_events))


if __name__ == "__main__":
    unittest.main()
