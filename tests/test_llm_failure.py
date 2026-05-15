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
