# -*- coding: utf-8 -*-
"""M3 — Validator unit tests.

Three failure-mode guardrails:
1. Hallucinated trade_id stripped.
2. Empty / placeholder dissent rewritten + flagged.
3. Revenge-trade cool-down forced when measured gap < 24h.
"""

from __future__ import annotations

import unittest

from src.services.trader_review_validator import (
    REVENGE_COOL_DOWN_HOURS,
    validate_review,
)


def _base_review() -> dict:
    return {
        "verdict_one_line": "整体偏多头但短期需消化",
        "current_portfolio_review": "持仓集中在科技股",
        "per_stock_reviews": [
            {"code": "MU", "review": "强势多头", "agreement_level": "agree"},
        ],
        "recent_trades_review": [
            {"trade_id": 1, "comment": "买入时机不错", "label": "good"},
        ],
        "style_summary_this_period": "执行偏纪律",
        "advice": "持仓观望，等待回踩",
        "dissent": "我不同意你说半导体板块短期还能继续上涨",
        "cool_down_mode": False,
        "new_observations": [],
    }


class TestHallucinatedTrades(unittest.TestCase):
    def test_valid_trade_kept(self):
        review = _base_review()
        out = validate_review(
            review=review, valid_trade_ids=[1, 2],
        )
        self.assertTrue(out.is_valid)
        self.assertEqual(len(out.cleaned["recent_trades_review"]), 1)
        self.assertEqual(out.stripped_trade_ids, [])

    def test_unknown_trade_id_stripped(self):
        review = _base_review()
        # 99 doesn't belong to this account
        review["recent_trades_review"].append(
            {"trade_id": 99, "comment": "hallucinated", "label": "good"}
        )
        out = validate_review(
            review=review, valid_trade_ids=[1, 2],
        )
        self.assertFalse(out.is_valid)
        self.assertEqual(out.stripped_trade_ids, [99])
        self.assertEqual(len(out.cleaned["recent_trades_review"]), 1)
        self.assertEqual(out.cleaned["recent_trades_review"][0]["trade_id"], 1)
        self.assertIn("unknown trade_id", out.violations[0])

    def test_missing_trade_id_stripped(self):
        review = _base_review()
        review["recent_trades_review"] = [
            {"comment": "no id at all", "label": "good"},
        ]
        out = validate_review(
            review=review, valid_trade_ids=[1, 2],
        )
        self.assertFalse(out.is_valid)
        self.assertEqual(len(out.cleaned["recent_trades_review"]), 0)

    def test_non_int_trade_id_stripped(self):
        review = _base_review()
        review["recent_trades_review"] = [
            {"trade_id": "abc", "comment": "broken", "label": "good"},
        ]
        out = validate_review(
            review=review, valid_trade_ids=[1, 2],
        )
        self.assertFalse(out.is_valid)


class TestDissentQuota(unittest.TestCase):
    def test_substantive_dissent_passes(self):
        review = _base_review()
        out = validate_review(
            review=review, valid_trade_ids=[1],
        )
        self.assertTrue(out.is_valid)
        self.assertIn("我不同意", out.cleaned["dissent"])

    def test_empty_dissent_flagged_and_rewritten(self):
        review = _base_review()
        review["dissent"] = ""
        out = validate_review(
            review=review, valid_trade_ids=[1],
        )
        self.assertFalse(out.is_valid)
        self.assertTrue(
            any("dissent field empty" in v for v in out.violations)
        )
        self.assertIn("系统标记", out.cleaned["dissent"])

    def test_placeholder_dissent_flagged(self):
        review = _base_review()
        review["dissent"] = "待补充"  # P0-1 placeholder
        out = validate_review(
            review=review, valid_trade_ids=[1],
        )
        self.assertFalse(out.is_valid)


class TestRevengeCoolDown(unittest.TestCase):
    def test_below_threshold_forces_cool_down(self):
        review = _base_review()
        out = validate_review(
            review=review, valid_trade_ids=[1],
            revenge_gap_hours=4.0,
        )
        self.assertTrue(out.forced_cool_down)
        self.assertTrue(out.cleaned["cool_down_mode"])
        self.assertIn("冷静期", out.cleaned["advice"])
        self.assertFalse(out.is_valid)

    def test_already_cool_down_no_violation(self):
        review = _base_review()
        review["cool_down_mode"] = True
        out = validate_review(
            review=review, valid_trade_ids=[1],
            revenge_gap_hours=4.0,
        )
        # advice still overwritten to remove any open-new-position language,
        # but cool_down_mode was already true so no forced flip violation.
        self.assertFalse(out.forced_cool_down)
        self.assertTrue(out.cleaned["cool_down_mode"])
        self.assertIn("冷静期", out.cleaned["advice"])

    def test_above_threshold_no_effect(self):
        review = _base_review()
        out = validate_review(
            review=review, valid_trade_ids=[1],
            revenge_gap_hours=72.0,
        )
        self.assertFalse(out.forced_cool_down)
        self.assertFalse(out.cleaned["cool_down_mode"])
        self.assertEqual(out.cleaned["advice"], "持仓观望，等待回踩")

    def test_no_metric_does_not_force(self):
        review = _base_review()
        out = validate_review(
            review=review, valid_trade_ids=[1],
            revenge_gap_hours=None,
        )
        self.assertFalse(out.forced_cool_down)


class TestForbiddenOverride(unittest.TestCase):
    """M4 — defence in depth: persona must never override algorithm_signal."""

    def test_algorithm_signal_field_dropped(self):
        review = _base_review()
        review["algorithm_signal"] = {"direction": "long"}  # forbidden
        out = validate_review(review=review, valid_trade_ids=[1])
        self.assertFalse(out.is_valid)
        self.assertNotIn("algorithm_signal", out.cleaned)
        self.assertTrue(any("reserved field" in v for v in out.violations))

    def test_signal_override_field_dropped(self):
        review = _base_review()
        review["signal_override"] = {"reason": "I disagree"}
        out = validate_review(review=review, valid_trade_ids=[1])
        self.assertFalse(out.is_valid)
        self.assertNotIn("signal_override", out.cleaned)

    def test_decision_type_field_dropped(self):
        # decision_type belongs on AnalysisResult, not the persona payload
        review = _base_review()
        review["decision_type"] = "buy"
        out = validate_review(review=review, valid_trade_ids=[1])
        self.assertNotIn("decision_type", out.cleaned)

    def test_prefixed_algorithm_field_dropped(self):
        review = _base_review()
        review["algorithm_score_override"] = 99
        out = validate_review(review=review, valid_trade_ids=[1])
        self.assertNotIn("algorithm_score_override", out.cleaned)


class TestNonDictReview(unittest.TestCase):
    def test_returns_empty_cleaned(self):
        out = validate_review(
            review="not a dict", valid_trade_ids=[1],  # type: ignore[arg-type]
        )
        self.assertEqual(out.cleaned, {"dissent": "（系统标记：本次未生成异议项；建议复跑或人工补充。）"})
        self.assertFalse(out.is_valid)


if __name__ == "__main__":
    unittest.main()
