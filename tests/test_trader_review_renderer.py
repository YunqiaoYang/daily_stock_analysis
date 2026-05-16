# -*- coding: utf-8 -*-
"""M4 — Markdown renderer for the Senior Trader Persona output."""

from __future__ import annotations

import unittest
from dataclasses import dataclass, field
from typing import Any, Dict

from src.services.trader_review_renderer import (
    render_aggregate_block,
    render_per_stock_block,
)


@dataclass
class _StubResult:
    review: Dict[str, Any] = field(default_factory=dict)
    validation: Dict[str, Any] = field(default_factory=dict)
    cool_down_required: bool = False


def _full_review():
    return {
        "verdict_one_line": "整体偏多头但需消化",
        "current_portfolio_review": "持仓集中在科技股。",
        "per_stock_reviews": [
            {"code": "MU", "review": "MU 短期承压", "agreement_level": "neutral"},
            {"code": "SNDK", "review": "SNDK 强势", "agreement_level": "agree"},
            {"code": "NVDA", "review": "NVDA 高位风险", "agreement_level": "dissent"},
        ],
        "recent_trades_review": [
            {"trade_id": 9, "comment": "AMD 买点贴近", "label": "good"},
            {"trade_id": 12, "comment": "HK01810 缺分析", "label": "bad"},
        ],
        "style_summary_this_period": "FOMO 偏高，仓位金额波动较大。",
        "advice": "下次新仓前定预算上限。",
        "dissent": "我不同意港股不分析就买的做法。",
        "cool_down_mode": False,
        "new_observations": [],
    }


class TestRenderAggregate(unittest.TestCase):
    def test_none_input_returns_empty(self):
        self.assertEqual(render_aggregate_block(None), [])

    def test_empty_review_returns_empty(self):
        self.assertEqual(
            render_aggregate_block(_StubResult(review={})), []
        )

    def test_full_review_emits_sections(self):
        out = render_aggregate_block(_StubResult(
            review=_full_review(),
            validation={"violations": []},
        ))
        md = "\n".join(out)
        self.assertIn("👨‍💼 资深交易员总评", md)
        self.assertIn("一句话总评", md)
        self.assertIn("持仓集中在科技股", md)
        self.assertIn("FOMO 偏高", md)
        self.assertIn("下次新仓前", md)
        self.assertIn("⚠️ 异议", md)
        self.assertIn("📜 近期交易复盘", md)
        self.assertIn("trade #9", md)
        self.assertIn("---", md)

    def test_cool_down_banner_emitted(self):
        out = render_aggregate_block(_StubResult(
            review=_full_review(),
            cool_down_required=True,
        ))
        md = "\n".join(out)
        self.assertIn("冷静期提示", md)
        self.assertIn("⛔", md)

    def test_violations_in_details(self):
        out = render_aggregate_block(_StubResult(
            review=_full_review(),
            validation={"violations": ["test violation"]},
        ))
        md = "\n".join(out)
        self.assertIn("校验日志", md)
        self.assertIn("test violation", md)

    def test_placeholder_fields_dropped(self):
        # If a section is "待补充" / empty, it's skipped from the markdown
        review = _full_review()
        review["current_portfolio_review"] = "待补充"
        review["style_summary_this_period"] = ""
        out = render_aggregate_block(_StubResult(review=review))
        md = "\n".join(out)
        self.assertNotIn("当前持仓", md)
        self.assertNotIn("本期风格", md)

    def test_accepts_raw_dict_shape(self):
        # The weekly script / API may hand us TraderReviewResult.to_dict()
        out = render_aggregate_block({
            "review": _full_review(),
            "validation": {"violations": []},
            "cool_down_required": False,
        })
        md = "\n".join(out)
        self.assertIn("👨‍💼 资深交易员总评", md)


class TestRenderPerStock(unittest.TestCase):
    def test_none_input_returns_empty(self):
        self.assertEqual(render_per_stock_block(None, code="MU"), [])

    def test_no_match_returns_empty(self):
        out = render_per_stock_block(
            _StubResult(review=_full_review()), code="AAPL",
        )
        self.assertEqual(out, [])

    def test_match_emits_block(self):
        out = render_per_stock_block(
            _StubResult(review=_full_review()), code="MU",
        )
        md = "\n".join(out)
        self.assertIn("👨‍💼 资深交易员锐评", md)
        self.assertIn("MU 短期承压", md)
        self.assertIn("⚖️", md)  # neutral emoji

    def test_dissent_uses_warning_emoji(self):
        out = render_per_stock_block(
            _StubResult(review=_full_review()), code="NVDA",
        )
        md = "\n".join(out)
        self.assertIn("⚠️", md)
        self.assertIn("NVDA 高位风险", md)

    def test_agree_uses_check_emoji(self):
        out = render_per_stock_block(
            _StubResult(review=_full_review()), code="SNDK",
        )
        md = "\n".join(out)
        self.assertIn("✅", md)

    def test_case_insensitive_code_match(self):
        out = render_per_stock_block(
            _StubResult(review=_full_review()), code="mu",
        )
        md = "\n".join(out)
        self.assertIn("MU 短期承压", md)

    def test_placeholder_review_skipped(self):
        review = _full_review()
        review["per_stock_reviews"][0]["review"] = "待补充"
        out = render_per_stock_block(_StubResult(review=review), code="MU")
        self.assertEqual(out, [])


class TestNotificationIntegration(unittest.TestCase):
    """End-to-end: ensure generate_dashboard_report wires persona without
    breaking when persona_result is None (zero regression on existing flow).
    """

    def setUp(self):
        # Import locally to avoid pulling in NotificationService at module
        # load time for the cheaper render tests above.
        from src.notification import NotificationService
        from src.analyzer import AnalysisResult
        self.svc = NotificationService()
        self.result = AnalysisResult(
            code="MU", name="Micron", sentiment_score=72,
            trend_prediction="看多", operation_advice="买入",
            analysis_summary="趋势完好",
            dashboard={
                "core_conclusion": {"one_sentence": "回踩 MA20 后可分批"},
            },
        )

    def test_persona_none_keeps_existing_output(self):
        # Default kwarg means existing callers see no change.
        out_default = self.svc.generate_dashboard_report([self.result])
        self.assertNotIn("👨‍💼 资深交易员", out_default)

    def test_persona_provided_injects_aggregate_and_per_stock(self):
        persona = _StubResult(
            review=_full_review(),
            validation={"violations": []},
        )
        out = self.svc.generate_dashboard_report(
            [self.result], persona_result=persona,
        )
        self.assertIn("👨‍💼 资深交易员总评", out)
        self.assertIn("👨‍💼 资深交易员锐评", out)
        # Per-stock block sits within the MU section
        # (between body and the final `---`).
        self.assertIn("MU 短期承压", out)


if __name__ == "__main__":
    unittest.main()
