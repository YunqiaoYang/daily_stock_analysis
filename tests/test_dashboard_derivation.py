# -*- coding: utf-8 -*-
"""Tests for pipeline.StockAnalysisPipeline dashboard-derivation helpers.

These pure-function helpers cover the bug where LLM responses put their
real verdict under `dashboard.decision.{direction, verdict, sentiment_interpretation}`
or `dashboard.recommendation`, leaving the legacy top-level keys empty.
The dashboard renderer then printed "未知 / 观望 / 待补充" for every stock
even though the LLM had produced concrete judgement.

The helpers should:
  * Honor explicit top-level keys when present.
  * Fall back to decision.direction / decision.verdict / recommendation
    for trend + operation.
  * Promote sentiment_interpretation / verdict / recommendation into
    core_conclusion.one_sentence.
  * Synthesize analysis_summary from the same structures when missing.
"""

from __future__ import annotations

import unittest

from src.core.pipeline import StockAnalysisPipeline


class TrendPredictionDerivationTest(unittest.TestCase):
    def test_explicit_top_level_wins(self):
        dash = {
            "trend_prediction": "看多",
            "decision": {"direction": "震荡"},
        }
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction(dash, "zh"),
            "看多",
        )

    def test_falls_back_to_decision_direction(self):
        dash = {"decision": {"direction": "偏多但需等待回踩"}}
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction(dash, "zh"),
            "偏多但需等待回踩",
        )

    def test_falls_back_to_short_verdict_label(self):
        dash = {"decision": {"verdict": "OBSERVE_LIGHT_LONG"}}
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction(dash, "zh"),
            "OBSERVE_LIGHT_LONG",
        )

    def test_skips_long_verdict_sentence(self):
        long_verdict = "中长期强势不改，但短期超买严重且有负面消息，建议等待回调至关键支撑区域"
        dash = {"decision": {"verdict": long_verdict}}
        # Sentence longer than 32 chars → fall through to momentum/default
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction(dash, "zh"),
            "未知",
        )

    def test_momentum_summary_label(self):
        dash = {"momentum_summary": {"label": "强势上行"}}
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction(dash, "zh"),
            "强势上行",
        )

    def test_english_default(self):
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction({}, "en"),
            "Unknown",
        )

    def test_chinese_default(self):
        self.assertEqual(
            StockAnalysisPipeline._derive_trend_prediction({}, "zh"),
            "未知",
        )


class OperationAdviceDerivationTest(unittest.TestCase):
    def test_observe_light_long_token_maps_to_label(self):
        dash = {"decision": {"verdict": "OBSERVE_LIGHT_LONG"}}
        result = StockAnalysisPipeline._derive_operation_advice(dash, "zh")
        # Token mapping should localize to a real action label.
        self.assertIn(result, {"轻仓观察", "观望"})

    def test_buy_token(self):
        dash = {"decision": {"verdict": "BUY"}}
        self.assertEqual(
            StockAnalysisPipeline._derive_operation_advice(dash, "zh"),
            "买入",
        )

    def test_recommendation_dict_passthrough(self):
        dash = {"recommendation": {"recommendation": "等待回踩", "verdict": "obs"}}
        self.assertEqual(
            StockAnalysisPipeline._derive_operation_advice(dash, "zh"),
            "等待回踩",
        )

    def test_recommendation_string_passthrough(self):
        dash = {"recommendation": "不追高，等待回踩"}
        self.assertEqual(
            StockAnalysisPipeline._derive_operation_advice(dash, "zh"),
            "不追高，等待回踩",
        )

    def test_free_form_verdict_truncated(self):
        long_verdict = "中长期强势不改，但短期超买严重且有负面消息，建议等待回调至关键支撑区域"
        dash = {"decision": {"verdict": long_verdict}}
        result = StockAnalysisPipeline._derive_operation_advice(dash, "zh")
        self.assertTrue(len(result) <= 32)
        self.assertTrue(result.startswith("中长期"))

    def test_default(self):
        self.assertEqual(
            StockAnalysisPipeline._derive_operation_advice({}, "zh"),
            "观望",
        )
        self.assertEqual(
            StockAnalysisPipeline._derive_operation_advice({}, "en"),
            "Watch",
        )


class CoreConclusionEnsureTest(unittest.TestCase):
    def test_existing_value_preserved(self):
        dashboard = {"core_conclusion": {"one_sentence": "已有结论"}}
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, {})
        self.assertEqual(dashboard["core_conclusion"]["one_sentence"], "已有结论")

    def test_placeholder_replaced(self):
        dashboard = {"core_conclusion": {"one_sentence": "待补充"}}
        outer = {
            "decision": {
                "sentiment_interpretation": "MA多头排列+趋势偏强，等待回踩MA20后再布局",
            }
        }
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, outer)
        self.assertIn("MA多头排列", dashboard["core_conclusion"]["one_sentence"])

    def test_picks_longest_candidate(self):
        dashboard = {"core_conclusion": {}}
        outer = {
            "decision": {"verdict": "BUY", "rationale": "短"},
            "recommendation": "不追高，等待回踩，分批介入",
        }
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, outer)
        self.assertEqual(
            dashboard["core_conclusion"]["one_sentence"],
            "不追高，等待回踩，分批介入",
        )

    def test_creates_core_block(self):
        dashboard = {}
        outer = {"decision": {"sentiment_interpretation": "结论"}}
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, outer)
        self.assertIn("core_conclusion", dashboard)
        self.assertEqual(dashboard["core_conclusion"]["one_sentence"], "结论")

    def test_no_candidates_leaves_empty(self):
        dashboard = {"core_conclusion": {"one_sentence": "待补充"}}
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, {})
        # No candidates → don't touch
        self.assertEqual(dashboard["core_conclusion"]["one_sentence"], "待补充")


class SummaryVerdictDerivationTest(unittest.TestCase):
    """RKLB-style dashboard.summary.verdict path (different LLM template)."""

    def test_summary_verdict_recommendation(self):
        dash = {
            "summary": {
                "verdict": {
                    "verdict": "减仓/观望",
                    "primary_signal": "多头趋势极强但短期超买严重",
                    "recommendation": "当前不建议追高买入，若持有可分批止盈",
                },
            },
        }
        # trend should pick primary_signal (most descriptive short label)
        trend = StockAnalysisPipeline._derive_trend_prediction(dash, "zh")
        self.assertIn(trend, {"多头趋势极强但短期超买严重", "减仓/观望"})
        op = StockAnalysisPipeline._derive_operation_advice(dash, "zh")
        self.assertTrue(op)
        self.assertNotEqual(op, "观望")

    def test_final_verdict_string(self):
        dash = {"final_verdict": "BUY"}
        op = StockAnalysisPipeline._derive_operation_advice(dash, "zh")
        self.assertEqual(op, "买入")

    def test_dict_not_dumped_as_repr_into_core_conclusion(self):
        """Regression: prior bug wrote `{'verdict':...}` literal into one_sentence."""
        dashboard = {}
        outer = {
            "summary": {
                "verdict": {
                    "verdict": "减仓/观望",
                    "primary_signal": "多头趋势极强但短期超买严重",
                    "recommendation": "当前不建议追高买入",
                },
            },
        }
        StockAnalysisPipeline._ensure_core_conclusion_one_sentence(dashboard, outer)
        one = dashboard["core_conclusion"]["one_sentence"]
        # Should be unwrapped text, never a dict-repr
        self.assertNotIn("{'verdict'", one)
        self.assertFalse(one.startswith("{"))
        self.assertTrue(one)


class CoerceTextCandidateTest(unittest.TestCase):
    def test_none_returns_none(self):
        self.assertIsNone(StockAnalysisPipeline._coerce_text_candidate(None))

    def test_empty_string_returns_none(self):
        self.assertIsNone(StockAnalysisPipeline._coerce_text_candidate(""))
        self.assertIsNone(StockAnalysisPipeline._coerce_text_candidate("   "))

    def test_plain_string_stripped(self):
        self.assertEqual(StockAnalysisPipeline._coerce_text_candidate("  hello  "), "hello")

    def test_dict_unwrap_priority(self):
        # recommendation > summary > verdict
        d = {"verdict": "x", "recommendation": "y"}
        self.assertEqual(StockAnalysisPipeline._coerce_text_candidate(d), "y")
        d = {"verdict": "x", "summary": "z"}
        self.assertEqual(StockAnalysisPipeline._coerce_text_candidate(d), "z")
        d = {"verdict": "x"}
        self.assertEqual(StockAnalysisPipeline._coerce_text_candidate(d), "x")

    def test_dict_without_known_keys_returns_none(self):
        self.assertIsNone(
            StockAnalysisPipeline._coerce_text_candidate({"foo": "bar", "baz": 1}),
        )


class AnalysisSummaryDerivationTest(unittest.TestCase):
    def test_includes_decision_rationale_and_risks(self):
        dash = {
            "decision": {
                "verdict": "OBSERVE",
                "sentiment_interpretation": "估值偏高，等待回调",
            },
            "risk_warnings": [
                {"risk": "极端超买", "description": "RSI=89"},
                {"risk": "量价背离", "description": "缩量上涨"},
            ],
        }
        summary = StockAnalysisPipeline._derive_analysis_summary(dash)
        self.assertIn("估值偏高", summary)
        self.assertIn("极端超买", summary)
        self.assertIn("RSI=89", summary)

    def test_handles_empty_dashboard(self):
        self.assertEqual(StockAnalysisPipeline._derive_analysis_summary({}), "")

    def test_truncates_at_400_chars(self):
        long_rationale = "X" * 800
        dash = {"decision": {"sentiment_interpretation": long_rationale}}
        summary = StockAnalysisPipeline._derive_analysis_summary(dash)
        self.assertLessEqual(len(summary), 400)


if __name__ == "__main__":
    unittest.main()
