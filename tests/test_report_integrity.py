# -*- coding: utf-8 -*-
"""
===================================
Report Engine - Content integrity tests
===================================

Tests for check_content_integrity, apply_placeholder_fill, and retry/placeholder behavior.
"""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from src.analyzer import (
    AnalysisResult,
    GeminiAnalyzer,
    apply_placeholder_fill,
    check_content_integrity,
    fill_price_position_if_needed,
)


class TestCheckContentIntegrity(unittest.TestCase):
    """Content integrity check tests."""

    def test_pass_when_all_required_present(self) -> None:
        """Integrity passes when all mandatory fields are present."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="稳健",
            decision_type="hold",
            dashboard={
                "core_conclusion": {"one_sentence": "持有观望"},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {"stop_loss": "110元"}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertTrue(ok)
        self.assertEqual(missing, [])

    def test_fail_when_analysis_summary_empty(self) -> None:
        """Integrity fails when analysis_summary is empty."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="",
            decision_type="hold",
            dashboard={
                "core_conclusion": {"one_sentence": "持有"},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {"stop_loss": "110"}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertFalse(ok)
        self.assertIn("analysis_summary", missing)

    def test_fail_when_one_sentence_missing(self) -> None:
        """Integrity fails when core_conclusion.one_sentence is missing."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="稳健",
            decision_type="hold",
            dashboard={
                "core_conclusion": {},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {"stop_loss": "110"}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertFalse(ok)
        self.assertIn("dashboard.core_conclusion.one_sentence", missing)

    def test_fail_when_stop_loss_missing_for_buy(self) -> None:
        """Integrity fails when stop_loss missing and decision_type is buy."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="买入",
            analysis_summary="稳健",
            decision_type="buy",
            dashboard={
                "core_conclusion": {"one_sentence": "可买入"},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertFalse(ok)
        self.assertIn("dashboard.battle_plan.sniper_points.stop_loss", missing)

    def test_pass_when_stop_loss_missing_for_sell(self) -> None:
        """Integrity passes when stop_loss missing and decision_type is sell."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看空",
            sentiment_score=35,
            operation_advice="卖出",
            analysis_summary="弱势",
            decision_type="sell",
            dashboard={
                "core_conclusion": {"one_sentence": "建议卖出"},
                "intelligence": {"risk_alerts": []},
                "battle_plan": {"sniper_points": {}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertTrue(ok)
        self.assertEqual(missing, [])

    def test_fail_when_risk_alerts_missing(self) -> None:
        """Integrity fails when intelligence.risk_alerts field is missing."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="稳健",
            decision_type="hold",
            dashboard={
                "core_conclusion": {"one_sentence": "持有"},
                "intelligence": {},
                "battle_plan": {"sniper_points": {"stop_loss": "110"}},
            },
        )
        ok, missing = check_content_integrity(result)
        self.assertFalse(ok)
        self.assertIn("dashboard.intelligence.risk_alerts", missing)


class TestApplyPlaceholderFill(unittest.TestCase):
    """Placeholder fill tests."""

    def test_fills_missing_analysis_summary(self) -> None:
        """Placeholder fills analysis_summary when missing."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="",
            decision_type="hold",
            dashboard={},
        )
        apply_placeholder_fill(result, ["analysis_summary"])
        self.assertEqual(result.analysis_summary, "待补充")

    def test_fills_missing_stop_loss(self) -> None:
        """Placeholder fills stop_loss when missing."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="买入",
            analysis_summary="稳健",
            decision_type="buy",
            dashboard={"battle_plan": {"sniper_points": {}}},
        )
        apply_placeholder_fill(result, ["dashboard.battle_plan.sniper_points.stop_loss"])
        self.assertEqual(
            result.dashboard["battle_plan"]["sniper_points"]["stop_loss"],
            "待补充",
        )

    def test_fills_risk_alerts_empty_list(self) -> None:
        """Placeholder fills risk_alerts with empty list when missing."""
        result = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=70,
            operation_advice="持有",
            analysis_summary="稳健",
            decision_type="hold",
            dashboard={"intelligence": {}},
        )
        apply_placeholder_fill(result, ["dashboard.intelligence.risk_alerts"])
        self.assertEqual(result.dashboard["intelligence"]["risk_alerts"], [])


class TestPricePositionConsistency(unittest.TestCase):
    """Price-position fallback should correct materially stale LLM values."""

    def test_overrides_current_price_when_realtime_quote_conflicts_materially(self) -> None:
        result = AnalysisResult(
            code="SNDK",
            name="SanDisk",
            trend_prediction="看多",
            sentiment_score=72,
            operation_advice="买入",
            analysis_summary="偏强",
            dashboard={
                "data_perspective": {
                    "price_position": {
                        "current_price": 927.01,
                        "ema8": 931.32,
                    }
                }
            },
        )
        realtime_quote = SimpleNamespace(price=995.19)

        fill_price_position_if_needed(result, trend_result=None, realtime_quote=realtime_quote)

        price_position = result.dashboard["data_perspective"]["price_position"]
        self.assertEqual(price_position["current_price"], 995.19)
        self.assertIn("price_consistency_warning", price_position)


class TestIntegrityRetryPrompt(unittest.TestCase):
    """Retry prompt construction tests."""

    def test_retry_prompt_includes_previous_response(self) -> None:
        """Retry prompt should carry previous response so补全是增量的。"""
        with patch.object(GeminiAnalyzer, "_init_litellm", return_value=None):
            analyzer = GeminiAnalyzer()
        prompt = analyzer._build_integrity_retry_prompt(
            "原始提示",
            '{"analysis_summary": "已有内容"}',
            ["dashboard.core_conclusion.one_sentence"],
        )
        self.assertIn("原始提示", prompt)
        self.assertIn('{"analysis_summary": "已有内容"}', prompt)
        self.assertIn("dashboard.core_conclusion.one_sentence", prompt)


class TestAnalyzeRetryOnError(unittest.TestCase):
    """Transient LLM failure retry coverage."""

    def _make_config(self, **overrides):
        base = {
            "report_language": "zh",
            "llm_temperature": 0.7,
            "litellm_model": "gemini/test-model",
            "report_integrity_enabled": False,
            "report_integrity_retry": 1,
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_retries_once_when_llm_call_fails_then_recovers(self) -> None:
        config = self._make_config()
        expected = AnalysisResult(
            code="600519",
            name="贵州茅台",
            trend_prediction="看多",
            sentiment_score=72,
            operation_advice="持有",
            analysis_summary="重试后成功",
        )

        with patch.object(GeminiAnalyzer, "_init_litellm", return_value=None):
            analyzer = GeminiAnalyzer(config=config)

        with (
            patch.object(analyzer, "is_available", return_value=True),
            patch.object(analyzer, "_get_analysis_system_prompt", return_value="sys"),
            patch.object(analyzer, "_format_prompt", return_value="prompt"),
            patch.object(analyzer, "_compact_prompt_text", side_effect=lambda text: text),
            patch.object(analyzer, "_build_market_snapshot", return_value={"close": "100.00"}),
            patch.object(analyzer, "_parse_response", return_value=expected),
            patch.object(GeminiAnalyzer, "_resolve_request_delay", return_value=0.0),
            patch("src.analyzer.persist_llm_usage") as persist_usage,
            patch("src.analyzer.time.sleep") as sleep_mock,
        ):
            call_mock = MagicMock(
                side_effect=[
                    RuntimeError("temporary llm error"),
                    ('{"analysis_summary":"ok"}', "gemini/test-model", {"total_tokens": 42}),
                ]
            )
            with patch.object(analyzer, "_call_litellm", call_mock):
                result = analyzer.analyze({"code": "600519", "stock_name": "贵州茅台"})

        self.assertTrue(result.success)
        self.assertEqual(result.analysis_summary, "重试后成功")
        self.assertEqual(call_mock.call_count, 2)
        sleep_mock.assert_called_once_with(1.0)
        persist_usage.assert_called_once_with(
            {"total_tokens": 42},
            "gemini/test-model",
            call_type="analysis",
            stock_code="600519",
        )

    def test_returns_failure_result_after_retry_budget_exhausted(self) -> None:
        config = self._make_config()

        with patch.object(GeminiAnalyzer, "_init_litellm", return_value=None):
            analyzer = GeminiAnalyzer(config=config)

        with (
            patch.object(analyzer, "is_available", return_value=True),
            patch.object(analyzer, "_get_analysis_system_prompt", return_value="sys"),
            patch.object(analyzer, "_format_prompt", return_value="prompt"),
            patch.object(analyzer, "_compact_prompt_text", side_effect=lambda text: text),
            patch.object(GeminiAnalyzer, "_resolve_request_delay", return_value=0.0),
            patch("src.analyzer.persist_llm_usage") as persist_usage,
            patch("src.analyzer.time.sleep") as sleep_mock,
        ):
            call_mock = MagicMock(
                side_effect=[
                    RuntimeError("temporary llm error"),
                    RuntimeError("still broken"),
                ]
            )
            with patch.object(analyzer, "_call_litellm", call_mock):
                result = analyzer.analyze({"code": "600519", "stock_name": "贵州茅台"})

        self.assertFalse(result.success)
        self.assertIn("still broken", result.error_message)
        self.assertEqual(call_mock.call_count, 2)
        sleep_mock.assert_called_once_with(1.0)
        persist_usage.assert_not_called()
