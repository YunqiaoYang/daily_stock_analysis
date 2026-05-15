# -*- coding: utf-8 -*-
"""Q3.* — BacktestPersistenceService + Kelly input adapter tests.

Uses an in-memory SQLite DB. Verifies:
  - persist_range writes BacktestResult rows.
  - Re-running on the same range upserts rather than duplicating.
  - kelly_inputs_from_summary returns None when sample count is low,
    populated dict otherwise.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from src.services.backtest_persistence_service import (
    BacktestPersistenceService,
    kelly_inputs_from_summary,
)
from src.storage import (
    AnalysisHistory,
    Base,
    BacktestResult,
    BacktestSummary,
)


class _FakeDBManager:
    """Minimal db_manager façade backed by an in-memory SQLite."""

    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)

    def get_session(self):
        return self.Session()


def _seed_analysis(db: _FakeDBManager, n: int = 5) -> list:
    out = []
    with db.get_session() as s:
        for i in range(n):
            r = AnalysisHistory(
                code="AAPL" if i % 2 == 0 else "MSFT",
                operation_advice="买入",
                created_at=datetime.now() - timedelta(days=i),
                raw_result='{"operation_advice":"买入"}',
                algorithm_signal=(
                    '{"direction":"long","entry_price":100,"stop_loss":95,'
                    '"take_profit":110,"confidence":0.7}'
                ),
            )
            s.add(r)
        s.commit()
        out = list(s.execute(select(AnalysisHistory)).scalars().all())
    return out


def _fake_evaluate(_db, record, _window):
    """Return a deterministic evaluation result."""
    return {
        "record_id": record.id,
        "code": record.code,
        "analysis_date": record.created_at.date().isoformat(),
        "track_a": None,
        "track_b": {
            "eval_status": "completed",
            "net_return_pct": 2.5 if record.id % 2 == 0 else -1.5,
            "total_cost_pct": 0.1,
            "exit_reason": "time_exit",
            "signal_source": "algorithm",
        },
        "untestable": False,
    }


class PersistenceServiceTest(unittest.TestCase):
    def setUp(self):
        self.db = _FakeDBManager()
        _seed_analysis(self.db, n=4)
        self.svc = BacktestPersistenceService(self.db)

    @patch("scripts.backtest_compare_v2.evaluate_both_tracks", side_effect=_fake_evaluate)
    def test_persist_range_writes_results(self, _):
        result = self.svc.persist_range(
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=1),
            eval_window_days=10,
        )
        self.assertEqual(result["scanned"], 4)
        self.assertEqual(result["persisted"], 4)
        with self.db.get_session() as s:
            rows = list(s.execute(select(BacktestResult)).scalars().all())
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(r.engine_version == "v2" for r in rows))
            self.assertTrue(all(r.eval_window_days == 10 for r in rows))

    @patch("scripts.backtest_compare_v2.evaluate_both_tracks", side_effect=_fake_evaluate)
    def test_idempotent_rerun(self, _):
        self.svc.persist_range(
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=1),
        )
        result = self.svc.persist_range(
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=1),
        )
        with self.db.get_session() as s:
            rows = list(s.execute(select(BacktestResult)).scalars().all())
        # Same number of rows — upsert, not duplicate
        self.assertEqual(len(rows), 4)
        self.assertEqual(result["inserted"], 0)
        self.assertEqual(result["upserted"], 4)

    @patch("scripts.backtest_compare_v2.evaluate_both_tracks", side_effect=_fake_evaluate)
    def test_summary_rows_written(self, _):
        self.svc.persist_range(
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=1),
        )
        with self.db.get_session() as s:
            summaries = list(s.execute(select(BacktestSummary)).scalars().all())
        # Should have at least overall + 2 stock summaries
        scopes = {sm.scope for sm in summaries}
        self.assertIn("overall", scopes)
        self.assertIn("stock", scopes)

    @patch("scripts.backtest_compare_v2.evaluate_both_tracks", return_value=None)
    def test_untestable_records_skipped(self, _):
        result = self.svc.persist_range(
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=1),
        )
        self.assertEqual(result["persisted"], 0)
        self.assertEqual(result["skipped"], 4)


class KellyInputsAdapterTest(unittest.TestCase):
    def setUp(self):
        self.db = _FakeDBManager()

    def _seed_summary(self, completed: int, win_rate: float):
        with self.db.get_session() as s:
            s.add(BacktestSummary(
                scope="overall",
                code=None,
                eval_window_days=10,
                engine_version="v2",
                total_evaluations=completed,
                completed_count=completed,
                win_count=int(completed * win_rate / 100),
                loss_count=int(completed * (100 - win_rate) / 100),
                win_rate_pct=win_rate,
                avg_win_pct=3.0,
                avg_loss_pct=2.0,
            ))
            s.commit()

    def test_returns_none_below_min_samples(self):
        self._seed_summary(completed=5, win_rate=60.0)
        out = kelly_inputs_from_summary(self.db, min_samples=20)
        self.assertIsNone(out)

    def test_returns_dict_above_min_samples(self):
        self._seed_summary(completed=30, win_rate=60.0)
        out = kelly_inputs_from_summary(self.db, min_samples=20)
        self.assertIsNotNone(out)
        self.assertAlmostEqual(out["win_rate"], 0.6, places=2)
        self.assertEqual(out["avg_win_pct"], 3.0)
        self.assertEqual(out["avg_loss_pct"], 2.0)
        self.assertEqual(out["n_samples"], 30)

    def test_no_summary_returns_none(self):
        out = kelly_inputs_from_summary(self.db)
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
