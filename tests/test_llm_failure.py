# -*- coding: utf-8 -*-
"""Tests for src/utils/llm_failure.py — Python twin of llmFailure.ts."""

from __future__ import annotations

from src.utils.llm_failure import (
    REPORT_FAILURE_LABEL_EN,
    REPORT_FAILURE_LABEL_ZH,
    get_failure_label,
    is_llm_failure_value,
    is_report_llm_failure,
)


def test_is_llm_failure_value_empty_and_none() -> None:
    assert is_llm_failure_value(None) is True
    assert is_llm_failure_value("") is True
    assert is_llm_failure_value("   ") is True
    assert is_llm_failure_value("—") is True
    assert is_llm_failure_value("--") is True


def test_is_llm_failure_value_chinese_tokens() -> None:
    assert is_llm_failure_value("待补充") is True
    assert is_llm_failure_value("操作建议：待补充") is True
    assert is_llm_failure_value("未知") is True
    assert is_llm_failure_value("尚未形成结论") is True
    assert is_llm_failure_value("请重新分析") is True


def test_long_analysis_text_with_placeholder_substring_is_not_failure() -> None:
    """Regression: report_20260516_0235 MRAM had a 232-char legitimate
    analysis_summary containing ``"调整尚未结束"``. The previous substring-
    based check incorrectly flagged it as a placeholder, hiding the
    actionable battle plan from a real, complete report.
    """
    long_text_with_shangwei = (
        "MRAM近期受AI概念驱动，股价从$12区域暴力拉升至$51.5高点，短期涨幅巨大。"
        "目前处于高位回调阶段，最新收盘价$38.17已跌破MA5（$40.83），显示短线由强转弱。"
        "技术指标上，RSI严重超买，MACD红柱缩短，表明调整尚未结束。然而，中长期均线"
        "（MA10/MA20）仍保持陡峭上行，构成强力支撑。当前策略应以观望为主，等待股价"
        "回踩关键均线并出现明确的止跌信号后，再寻找低吸机会。"
    )
    assert is_llm_failure_value(long_text_with_shangwei) is False

    long_text_with_unknown_inside = (
        "Apple's Q4 outlook remains constructive: iPhone shipments topped "
        "expectations, services margins expanded, and any unknown impact from "
        "Vision Pro is small relative to consensus. We see continued multi-year "
        "compounding from the install base and pricing power. Bullish bias."
    )
    assert is_llm_failure_value(long_text_with_unknown_inside) is False


def test_long_string_that_is_just_the_placeholder_is_still_failure() -> None:
    """An LLM that emits ``"   待补充   "`` (padded) should still trip the
    check even though the trimmed value is short — the trimmed length
    matters, not the raw length.
    """
    # Pure placeholder with whitespace padding — trim is 3 chars, still flagged.
    assert is_llm_failure_value("   待补充   ") is True
    # Even with 100 chars of trailing whitespace, the trimmed value is the
    # token itself.
    assert is_llm_failure_value("待补充" + " " * 100) is True


def test_is_llm_failure_value_english_tokens() -> None:
    assert is_llm_failure_value("TBD") is True
    assert is_llm_failure_value("Unknown") is True
    assert is_llm_failure_value("N/A") is True
    assert is_llm_failure_value("not available right now") is True


def test_is_llm_failure_value_accepts_real_content() -> None:
    assert is_llm_failure_value("买入") is False
    assert is_llm_failure_value("观察 178 附近回踩") is False
    assert is_llm_failure_value("Hold position, watch RSI") is False


def test_is_llm_failure_value_non_string() -> None:
    assert is_llm_failure_value(0) is False
    assert is_llm_failure_value(1.5) is False
    assert is_llm_failure_value(True) is False


def test_is_report_llm_failure_any_field_triggers() -> None:
    assert is_report_llm_failure(
        analysis_summary="趋势强势",
        operation_advice="待补充",
        trend_prediction="震荡偏强",
        one_sentence="可分批买入",
    ) is True
    assert is_report_llm_failure(
        analysis_summary="",
        operation_advice="买入",
        trend_prediction="上涨",
        one_sentence="follow EMA8",
    ) is True
    # all populated → False
    assert is_report_llm_failure(
        analysis_summary="趋势强势",
        operation_advice="建议持有",
        trend_prediction="震荡偏强",
        one_sentence="按计划执行",
    ) is False


def test_get_failure_label() -> None:
    assert get_failure_label("zh") == REPORT_FAILURE_LABEL_ZH
    assert get_failure_label("en") == REPORT_FAILURE_LABEL_EN
    assert get_failure_label(None) == REPORT_FAILURE_LABEL_ZH
    assert get_failure_label("") == REPORT_FAILURE_LABEL_ZH
    assert get_failure_label("EN") == REPORT_FAILURE_LABEL_EN
