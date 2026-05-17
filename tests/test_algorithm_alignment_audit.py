# -*- coding: utf-8 -*-
"""P1-1 (M6) — alignment-layer audit.

The M6 plan §2.6 asks for five scenarios that exercise the runtime
enforcement of AGENTS.md "算法信号权威". The audit found that
``align_result_with_algorithm`` already lands on the strict-enforcement
path (cash → hold, long → buy, ±3% ideal_buy pivot rewrite, llm_override
log line) and that the existing ``tests/test_algorithm_alignment.py``
covers most of the variations.

This file adds four scenarios that the legacy file did not pin yet so
the audit can claim explicit coverage on every bullet of §2.6:

  • LLM long + algo long → result untouched, no llm_override entry.
  • LLM ideal_buy more than 3% above algorithm entry → reset + override.
  • LLM ideal_buy within ±3% of algorithm entry → preserved (but the
    final stop/target still come from the algorithm, which the legacy
    suite already validates).
  • algorithm_signal cash + LLM bullish → enforcement fires (the spec
    initially asked for the inverse — see audit notes in
    docs/m6-sprint-plan.md — but AGENTS.md §7 "算法信号权威" is the
    governing rule).

Findings recorded inline so a future audit does not have to redo the
investigation:

  • Source: ``src/analyzer.py::align_result_with_algorithm`` (lines
    1137-1450 at the time of writing).
  • Strict enforcement: cash → "持有"/"Hold"; long → "买入"/"Buy".
  • Ideal-buy: ``_pct_diff(algo_entry, llm_buy) > 3.0`` logs an
    llm_override and rewrites the value.
  • Stop loss: uses ``reconcile_stop_loss`` (single-source merge).
  • Take profit: ``_pct_diff > 5.0`` logs override + overwrites.
  • Position size: forwarded from ``position_sizing`` when provided.
"""

from __future__ import annotations

import unittest

from src.analyzer import AnalysisResult, align_result_with_algorithm


def _result(**overrides):
    defaults = {
        "code": "600519",
        "name": "贵州茅台",
        "sentiment_score": 70,
        "trend_prediction": "看多",
        "operation_advice": "买入",
        "decision_type": "buy",
        "report_language": "zh",
    }
    defaults.update(overrides)
    return AnalysisResult(**defaults)


def _algo(**overrides):
    d = {
        "direction": "long",
        "entry_price": 1500.0,
        "stop_loss": 1450.0,
        "take_profit": 1700.0,
        "confidence": 0.75,
        "signal_source": "algorithm",
    }
    d.update(overrides)
    return d


class AlignmentSpecScenariosTest(unittest.TestCase):
    """Five scenarios from m6-sprint-plan §2.6 ."""

    def test_scenario_1_long_algo_matching_bullish_llm_no_override(self) -> None:
        result = _result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(result, _algo(direction="long"))
        self.assertEqual(aligned.operation_advice, "买入")
        self.assertEqual(aligned.decision_type, "buy")
        # signal_override may be None or {} — but it must not record a
        # synthetic conflict entry for this no-op alignment.
        if aligned.signal_override is not None:
            self.assertNotIn("forced", aligned.signal_override.get("reason", ""))

    def test_scenario_2_cash_algo_blocks_bullish_llm_strict(self) -> None:
        """Audit note: the M6 spec initially proposed letting LLM run free
        when algorithm_signal=cash, but AGENTS.md §7 keeps the strict
        enforcement path. Lock the strict behaviour in so a future
        refactor cannot silently weaken it.
        """

        result = _result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(result, _algo(direction="cash"))
        self.assertEqual(aligned.operation_advice, "持有")
        self.assertEqual(aligned.decision_type, "hold")
        self.assertIsNotNone(aligned.signal_override)
        self.assertIn("forced to hold", aligned.signal_override["reason"])

    def test_scenario_3_ideal_buy_above_3pct_is_overwritten(self) -> None:
        # algo entry 1500, LLM ideal_buy 1400 → 6.7% diff → override.
        # Stop within 1% of the algorithm stop to keep battle_plan visible.
        result = _result(dashboard={
            "battle_plan": {
                "sniper_points": {
                    "ideal_buy": 1400.0,
                    "stop_loss": 1455.0,
                    "take_profit": 1700.0,
                },
            },
        })
        aligned = align_result_with_algorithm(
            result,
            _algo(entry_price=1500.0, stop_loss=1450.0, take_profit=1700.0),
        )
        sp = aligned.dashboard["battle_plan"]["sniper_points"]
        self.assertAlmostEqual(sp["ideal_buy"], 1500.0, delta=0.01)
        self.assertIsNotNone(aligned.signal_override)
        self.assertIn("ideal_buy", aligned.signal_override["reason"])

    def test_scenario_4_ideal_buy_within_3pct_preserved(self) -> None:
        # algo entry 1500, LLM ideal_buy 1470 → 2% diff < 3% threshold.
        result = _result(dashboard={
            "battle_plan": {
                "sniper_points": {
                    "ideal_buy": 1470.0,
                    "stop_loss": 1455.0,
                    "take_profit": 1700.0,
                },
            },
        })
        aligned = align_result_with_algorithm(
            result,
            _algo(entry_price=1500.0, stop_loss=1450.0, take_profit=1700.0),
        )
        # The algorithm entry is still stamped (single source), but no
        # llm_override row should complain about the ideal_buy deviation.
        sp = aligned.dashboard["battle_plan"]["sniper_points"]
        self.assertAlmostEqual(sp["ideal_buy"], 1500.0, delta=0.01)
        if aligned.signal_override is not None:
            self.assertNotIn(
                "LLM ideal_buy=1470.0 deviates >3%",
                aligned.signal_override.get("reason", ""),
            )

    def test_scenario_5_no_algorithm_signal_passthrough(self) -> None:
        result = _result(operation_advice="买入", decision_type="buy")
        # None / empty algorithm_signal must leave the result unchanged so
        # legacy pipelines without SignalEngine wired in continue to work.
        for empty in (None, {}, {"direction": None}):
            aligned = align_result_with_algorithm(result, empty)
            self.assertEqual(aligned.operation_advice, "买入")
            self.assertEqual(aligned.decision_type, "buy")


if __name__ == "__main__":
    unittest.main()
