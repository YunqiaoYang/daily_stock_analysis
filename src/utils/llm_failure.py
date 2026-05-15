# -*- coding: utf-8 -*-
"""P0-1 follow-up — Markdown-side LLM failure detection.

Python twin of ``apps/dsa-web/src/utils/llmFailure.ts``. Used by
``src/notification.py`` to refuse rendering a 作战计划 / 核心结论 block
when the LLM left core decision fields as placeholders.
"""

from __future__ import annotations

from typing import Any, Optional

_FAILURE_TOKENS_ZH = (
    "待补充",
    "待定",
    "未知",
    "未生成",
    "暂无结论",
    "暂未给出",
    "无法判断",
    "无法给出",
    "尚未",
    "请重新",
    "请重跑",
)

_FAILURE_TOKENS_EN = (
    "tbd",
    "todo",
    "pending",
    "unknown",
    "not available",
    "n/a",
    "no data",
    "no conclusion",
)

REPORT_FAILURE_LABEL_ZH = "决策未生成 · 请重跑"
REPORT_FAILURE_LABEL_EN = "Decision missing · please rerun"


# Length cutoff for substring-based token matching. Short LLM fields like
# operation_advice ("观望") or one_sentence (≤ 30 chars) can be reliably
# diagnosed by simple substring match — placeholders dominate the whole
# string. Long fields like analysis_summary (≥ 80 chars) naturally contain
# words like "尚未" / "无法" in legitimate prose ("调整尚未结束"), so for
# those we only treat the value as a failure when the *entire string* is
# essentially a placeholder.
_SUBSTRING_MATCH_MAX_LEN = 24


def is_llm_failure_value(value: Any) -> bool:
    """Return True if ``value`` reads as an LLM "no result" placeholder.

    Rules:
    - ``None`` / empty / whitespace / "—" / "--" → ``True``.
    - Short strings (≤ 24 chars after strip) → substring match against the
      zh/en placeholder token lists. Catches things like ``"待补充"``,
      ``"操作建议：待补充"``, ``"未知"``, ``"TBD"``, ``"N/A"``.
    - Longer strings → only flagged when the *whole* trimmed string equals
      one of the placeholder tokens. This prevents false positives on
      legitimate long analyses that happen to contain tokens like
      ``"尚未"`` ("调整尚未结束") or ``"未知"`` ("基本面未知风险") inside
      a 100+ char paragraph. Empirical: MRAM 2026-05-16 02:35 trip.
    """
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    trimmed = value.strip()
    if not trimmed:
        return True
    if trimmed in ("—", "-", "--"):
        return True
    lowered = trimmed.lower()

    if len(trimmed) <= _SUBSTRING_MATCH_MAX_LEN:
        # Short field — substring scan is safe.
        if any(token in lowered for token in _FAILURE_TOKENS_EN):
            return True
        return any(token in trimmed for token in _FAILURE_TOKENS_ZH)

    # Long field — only flag when the whole string is a placeholder (e.g.,
    # the LLM emitted just "待补充" but the field has trailing whitespace
    # / punctuation that pushed the length past the cutoff). Use the same
    # token list but require equality with the trimmed value.
    if lowered in _FAILURE_TOKENS_EN:
        return True
    return trimmed in _FAILURE_TOKENS_ZH


def is_report_llm_failure(
    analysis_summary: Optional[str] = None,
    operation_advice: Optional[str] = None,
    trend_prediction: Optional[str] = None,
    one_sentence: Optional[str] = None,
) -> bool:
    """Whole-report failure check.

    Mirrors ``isReportLlmFailure`` on the frontend: any of the four core
    fields being a placeholder marks the entire result as a failure.
    """
    return any(
        is_llm_failure_value(v)
        for v in (analysis_summary, operation_advice, trend_prediction, one_sentence)
    )


def get_failure_label(report_language: Optional[str]) -> str:
    """Localized 'decision missing' banner text."""
    if (report_language or "").strip().lower() == "en":
        return REPORT_FAILURE_LABEL_EN
    return REPORT_FAILURE_LABEL_ZH
