# -*- coding: utf-8 -*-
"""Northstar #3 tests: OverrideGate — LLM is demoted to explain-only when its
historical override-track P&L is worse than the algorithm baseline.

Scenarios:
- No paired data → fail-open (allow override)
- Insufficient samples → allow override
- Override beats algorithm → allow override
- Override underperforms algorithm → demote (block override)
- Tolerance band → boundary
- Integration: align_result_with_algorithm respects gate decision
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock

from src.services.override_gate import OverrideGate, OverrideGateDecision


class _FakeAnalysisHistory:
    def __init__(self, id_, code, signal_override=None, algorithm_signal='{"direction":"long"}'):
        self.id = id_
        self.code = code
        self.signal_override = signal_override
        self.algorithm_signal = algorithm_signal
        self.created_at = datetime.now()


class _FakeBacktestResult:
    def __init__(self, ah_id, signal_source, net_return_pct, engine_version="v2"):
        self.analysis_history_id = ah_id
        self.signal_source = signal_source
        self.net_return_pct = net_return_pct
        self.engine_version = engine_version


def _build_db_with_pairs(pairs, code="TEST"):
    """Construct a MagicMock db_manager whose get_session yields histories
    and backtest_results aligned to the given (algo_ret, override_ret) tuples."""
    histories = []
    results = []
    for i, (algo_r, override_r) in enumerate(pairs):
        ah_id = i + 1
        histories.append(_FakeAnalysisHistory(
            ah_id, code,
            signal_override=json.dumps({"reason": "test"}),
        ))
        results.append(_FakeBacktestResult(ah_id, "algorithm", algo_r))
        results.append(_FakeBacktestResult(ah_id, "llm_override", override_r))

    db = MagicMock()

    session = MagicMock()
    # First execute call (histories), second (backtest results)
    history_scalars = MagicMock()
    history_scalars.all.return_value = histories
    br_scalars = MagicMock()
    br_scalars.all.return_value = results

    session.execute.side_effect = [
        MagicMock(scalars=MagicMock(return_value=history_scalars)),
        MagicMock(scalars=MagicMock(return_value=br_scalars)),
    ]

    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=session)
    cm.__exit__ = MagicMock(return_value=None)
    db.get_session.return_value = cm
    return db


class OverrideGateBranchTest(unittest.TestCase):
    def test_empty_code_fail_open(self):
        gate = OverrideGate(db_manager=MagicMock())
        d = gate.should_allow_override("")
        self.assertTrue(d.allow_override)
        self.assertEqual(d.reason, "empty_code_fail_open")

    def test_no_db_returns_fail_open(self):
        # When db_manager is None and no instance, just use MagicMock that
        # returns no rows on either query
        empty_scalars = MagicMock()
        empty_scalars.all.return_value = []
        empty_session = MagicMock()
        empty_session.execute.side_effect = [
            MagicMock(scalars=MagicMock(return_value=empty_scalars)),
            MagicMock(scalars=MagicMock(return_value=empty_scalars)),
        ]
        cm = MagicMock(); cm.__enter__ = MagicMock(return_value=empty_session); cm.__exit__ = MagicMock(return_value=None)
        db = MagicMock(); db.get_session.return_value = cm
        gate = OverrideGate(db_manager=db, min_samples=5)
        d = gate.should_allow_override("AAPL")
        self.assertTrue(d.allow_override)
        self.assertIn("insufficient_samples", d.reason)

    def test_insufficient_samples_allows_override(self):
        # 3 paired records, min_samples=5 → still allow override
        db = _build_db_with_pairs([(1.0, 1.5), (-2.0, -1.0), (0.5, 0.2)])
        gate = OverrideGate(db_manager=db, min_samples=5)
        d = gate.should_allow_override("TEST")
        self.assertTrue(d.allow_override)
        self.assertIn("insufficient", d.reason)
        self.assertEqual(d.sample_count, 3)

    def test_override_beats_algorithm_allows(self):
        # override outperforms algorithm → allow
        pairs = [
            (-1.0, 2.0),
            (-0.5, 3.0),
            (1.0, 4.0),
            (-2.0, 1.0),
            (0.0, 2.5),
        ]
        db = _build_db_with_pairs(pairs)
        gate = OverrideGate(db_manager=db, min_samples=5)
        d = gate.should_allow_override("TEST")
        self.assertTrue(d.allow_override)
        self.assertGreater(d.override_avg_return, d.algorithm_avg_return)

    def test_override_underperforms_demotes(self):
        # algorithm avg = 2.0, override avg = -1.0 → demote
        pairs = [
            (3.0, -2.0),
            (1.0, -1.5),
            (2.0, 0.0),
            (4.0, -1.0),
            (0.0, -0.5),
        ]
        db = _build_db_with_pairs(pairs)
        gate = OverrideGate(db_manager=db, min_samples=5)
        d = gate.should_allow_override("TEST")
        self.assertFalse(d.allow_override)
        self.assertIn("underperforms", d.reason)
        self.assertGreater(d.algorithm_avg_return, d.override_avg_return)
        self.assertEqual(d.sample_count, 5)

    def test_tolerance_band_allows_marginal_underperformance(self):
        # Algorithm avg = 1.0, override avg = 0.5; tolerance 1.0 pp → allow
        pairs = [(1.0, 0.5)] * 5
        db = _build_db_with_pairs(pairs)
        gate = OverrideGate(db_manager=db, min_samples=5, tolerance_pct=1.0)
        d = gate.should_allow_override("TEST")
        self.assertTrue(d.allow_override)

    def test_collection_error_fail_open(self):
        broken_db = MagicMock()
        broken_db.get_session.side_effect = RuntimeError("db down")
        gate = OverrideGate(db_manager=broken_db, min_samples=5)
        d = gate.should_allow_override("TEST")
        self.assertTrue(d.allow_override)
        self.assertEqual(d.reason, "collection_error_fail_open")


# ---------------------------------------------------------------------------
# Integration with align_result_with_algorithm
# ---------------------------------------------------------------------------

class AlignmentRespectGateTest(unittest.TestCase):
    """When gate demotes, signal_override must be cleared on the result."""

    def _make_result_with_override(self):
        from src.analyzer import AnalysisResult
        return AnalysisResult(
            code="TEST",
            name="Test",
            sentiment_score=50,
            trend_prediction="震荡",
            operation_advice="买入",
            decision_type="buy",
            algorithm_signal={"direction": "long", "entry_price": 100.0},
            signal_override={"reason": "LLM 看到强基本面，覆盖算法 entry"},
        )

    def test_gate_demote_clears_signal_override(self):
        from src.analyzer import align_result_with_algorithm

        demoting_gate = MagicMock()
        demoting_gate.should_allow_override.return_value = OverrideGateDecision(
            allow_override=False,
            reason="override_underperforms (test)",
            sample_count=5,
        )

        result = self._make_result_with_override()
        # algorithm direction=long, LLM also bullish → no override_entries written by
        # the alignment loop itself, but result starts with signal_override populated
        # to simulate an LLM-self-supplied disagreement.
        aligned = align_result_with_algorithm(
            result,
            algorithm_signal={"direction": "long", "entry_price": 100.0},
            override_gate=demoting_gate,
        )
        self.assertIsNone(aligned.signal_override,
                          "Gate demote MUST strip signal_override")

    def test_gate_allow_keeps_signal_override(self):
        from src.analyzer import align_result_with_algorithm

        allowing_gate = MagicMock()
        allowing_gate.should_allow_override.return_value = OverrideGateDecision(
            allow_override=True, reason="override_meets_baseline", sample_count=5,
        )

        result = self._make_result_with_override()
        aligned = align_result_with_algorithm(
            result,
            algorithm_signal={"direction": "long", "entry_price": 100.0},
            override_gate=allowing_gate,
        )
        # signal_override may be augmented but not erased
        self.assertIsNotNone(aligned.signal_override,
                             "Gate allow must NOT strip signal_override")

    def test_no_gate_passthrough_legacy(self):
        """When override_gate=None (existing callers), behavior unchanged."""
        from src.analyzer import align_result_with_algorithm

        result = self._make_result_with_override()
        aligned = align_result_with_algorithm(
            result,
            algorithm_signal={"direction": "long", "entry_price": 100.0},
            override_gate=None,
        )
        self.assertIsNotNone(aligned.signal_override)

    def test_gate_exception_fail_open(self):
        from src.analyzer import align_result_with_algorithm

        flaky_gate = MagicMock()
        flaky_gate.should_allow_override.side_effect = RuntimeError("boom")

        result = self._make_result_with_override()
        # Should not raise; override remains intact
        aligned = align_result_with_algorithm(
            result,
            algorithm_signal={"direction": "long", "entry_price": 100.0},
            override_gate=flaky_gate,
        )
        self.assertIsNotNone(aligned.signal_override,
                             "Gate exception must fail-open: keep override")


if __name__ == "__main__":
    unittest.main()
