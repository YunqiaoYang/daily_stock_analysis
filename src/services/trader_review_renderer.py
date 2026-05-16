# -*- coding: utf-8 -*-
"""M4 — Senior Trader Persona markdown render helpers.

Two render entrypoints:

- ``render_aggregate_block(result)`` — renders the cross-stock '👨‍💼 资深
  交易员总评' block that goes at the top of the daily report (after the
  summary table, before the per-stock loop).
- ``render_per_stock_block(result, code)`` — renders the per-stock
  锐评 block inserted after each stock's 作战计划. Pulls the matching
  entry from ``review["per_stock_reviews"]`` if present.

Both return a list of markdown lines (or ``[]`` when there is nothing
to render). Renderers MUST NOT raise — callers add the lines to a
report; the wider 'fail soft' contract means an exception here would
silently break the daily report for unrelated stocks.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from src.utils.llm_failure import is_llm_failure_value

logger = logging.getLogger(__name__)


_AGREEMENT_EMOJI = {
    "agree": "✅",
    "neutral": "⚖️",
    "dissent": "⚠️",
}


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    s = str(value).strip()
    return s if s else fallback


def render_aggregate_block(
    persona_result: Optional[Any],
) -> List[str]:
    """Render the cross-stock 总评 section.

    Accepts either:
    - a ``TraderReviewResult`` instance (preferred — has ``.review`` and
      ``.validation``);
    - a raw dict shaped like ``TraderReviewResult.to_dict()`` (used by
      tests).
    - ``None`` — returns ``[]``.
    """
    if persona_result is None:
        return []
    try:
        review, validation, cool_down = _unpack(persona_result)
    except Exception as exc:
        logger.warning("aggregate render unpack failed: %s", exc)
        return []
    if not review:
        return []

    lines: List[str] = ["", "## 👨‍💼 资深交易员总评", ""]

    cool_down_flag = bool(cool_down or review.get("cool_down_mode"))
    if cool_down_flag:
        lines.append(
            "> ⛔ **冷静期提示**：系统检测到最近一次亏损落地未满 24 小时，"
            "本次锐评切换到冷静期文案，建议暂停开新仓。"
        )
        lines.append("")

    verdict = _safe_str(review.get("verdict_one_line"))
    if verdict and not is_llm_failure_value(verdict):
        lines.append(f"**一句话总评**：{verdict}")
        lines.append("")

    portfolio = _safe_str(review.get("current_portfolio_review"))
    if portfolio and not is_llm_failure_value(portfolio):
        lines.append("**当前持仓**")
        lines.append("")
        lines.append(f"> {portfolio}")
        lines.append("")

    style_summary = _safe_str(review.get("style_summary_this_period"))
    if style_summary and not is_llm_failure_value(style_summary):
        lines.append("**本期风格**")
        lines.append("")
        lines.append(f"> {style_summary}")
        lines.append("")

    advice = _safe_str(review.get("advice"))
    if advice and not is_llm_failure_value(advice):
        lines.append("**建议**")
        lines.append("")
        lines.append(f"> {advice}")
        lines.append("")

    dissent = _safe_str(review.get("dissent"))
    if dissent and not is_llm_failure_value(dissent):
        lines.append(f"**⚠️ 异议**：{dissent}")
        lines.append("")

    recent = review.get("recent_trades_review") or []
    if isinstance(recent, list) and recent:
        lines.append("**📜 近期交易复盘**")
        lines.append("")
        for entry in recent[:6]:
            if not isinstance(entry, dict):
                continue
            tid = entry.get("trade_id")
            label = (entry.get("label") or "neutral").lower()
            emoji = _AGREEMENT_EMOJI.get(
                {"good": "agree", "bad": "dissent", "neutral": "neutral"}.get(label, "neutral"),
                "⚖️",
            )
            comment = _safe_str(entry.get("comment"))
            if not comment:
                continue
            lines.append(f"- {emoji} trade #{tid}：{comment}")
        lines.append("")

    # Surface validation violations as a footer (we hide them most of the
    # time, but the operator should be able to see why a cool-down was
    # forced or which trade_ids were rejected).
    violations = (validation or {}).get("violations") or []
    if violations:
        lines.append("<details><summary>校验日志</summary>")
        lines.append("")
        for v in violations:
            lines.append(f"- {v}")
        lines.append("")
        lines.append("</details>")
        lines.append("")

    # Closing separator
    lines.append("---")
    lines.append("")
    return lines


def render_per_stock_block(
    persona_result: Optional[Any],
    *,
    code: str,
) -> List[str]:
    """Render the per-stock 锐评 block for one symbol.

    Picks ``per_stock_reviews[].code == code`` from the persona payload.
    Returns ``[]`` when there is no entry for this stock.
    """
    if persona_result is None or not code:
        return []
    try:
        review, _validation, _cool_down = _unpack(persona_result)
    except Exception as exc:
        logger.warning("per-stock render unpack failed: %s", exc)
        return []
    entries = review.get("per_stock_reviews") if isinstance(review, dict) else None
    if not isinstance(entries, list):
        return []
    match: Optional[Dict[str, Any]] = None
    code_u = code.upper()
    for entry in entries:
        if isinstance(entry, dict) and _safe_str(entry.get("code")).upper() == code_u:
            match = entry
            break
    if match is None:
        return []
    text = _safe_str(match.get("review"))
    if not text or is_llm_failure_value(text):
        return []
    level = (_safe_str(match.get("agreement_level"), "neutral")).lower()
    emoji = _AGREEMENT_EMOJI.get(level, "⚖️")
    lines = [
        "",
        f"### 👨‍💼 资深交易员锐评 {emoji}",
        "",
        f"> {text}",
        "",
    ]
    return lines


def _unpack(persona_result: Any):
    """Normalize the result shape returned by the service to dicts."""
    # TraderReviewResult dataclass
    review_attr = getattr(persona_result, "review", None)
    validation_attr = getattr(persona_result, "validation", None)
    cool_down_attr = getattr(persona_result, "cool_down_required", None)
    if review_attr is not None or validation_attr is not None:
        return (review_attr or {}, validation_attr or {}, bool(cool_down_attr))
    # raw dict (test fixtures / weekly-script rehydration)
    if isinstance(persona_result, dict):
        review = persona_result.get("review") or {}
        validation = persona_result.get("validation") or {}
        cool_down = bool(persona_result.get("cool_down_required"))
        return (review, validation, cool_down)
    return ({}, {}, False)
