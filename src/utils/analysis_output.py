# -*- coding: utf-8 -*-
"""Helpers for compact analysis payloads and strategy extraction."""

from __future__ import annotations

import math
import re
from decimal import Decimal, ROUND_HALF_UP
from numbers import Real
from typing import Any, Dict, List, Mapping, Optional

_POINT_FIELDS = ("ideal_buy", "secondary_buy", "stop_loss", "take_profit")
_REASON_FIELDS = {
    "ideal_buy": "ideal_buy_reason",
    "secondary_buy": "secondary_buy_reason",
    "stop_loss": "stop_loss_reason",
    "take_profit": "take_profit_reason",
}
_LABEL_PREFIXES = (
    "理想买入点：",
    "理想买入点:",
    "理想入场位：",
    "理想入场位:",
    "次优买入点：",
    "次优买入点:",
    "突破买点：",
    "突破买点:",
    "回踩买点：",
    "回踩买点:",
    "止损位：",
    "止损位:",
    "目标位：",
    "目标位:",
    "Ideal Entry:",
    "Secondary Entry:",
    "Breakout Entry:",
    "Pullback Entry:",
    "Stop Loss:",
    "Target:",
)
_TRAILING_REASON_RE = re.compile(r"^(?P<value>.*?)(?:\s*[（(](?P<reason>[^()（）]+)[)）]\s*)$")
_NUMERIC_STRING_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_POINT_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?")
_NUMERIC_STRING_EXCLUDED_KEYS = {
    "code",
    "stock_code",
    "raw_code",
    "query_id",
    "task_id",
    "id",
    "name",
    "stock_name",
    "date",
    "created_at",
    "updated_at",
    "report_date",
    "report_time",
    "report_language",
    "report_type",
    "market",
    "source",
    "model",
    "model_used",
    "status",
    "type",
    "url",
}
_NUMERIC_STRING_ALLOWED_KEY_PARTS = (
    "amount",
    "atr",
    "avg",
    "bias",
    "cash",
    "close",
    "concentration",
    "cost",
    "debt",
    "dividend",
    "ema",
    "high",
    "income",
    "kdj",
    "level",
    "low",
    "ma",
    "market_value",
    "middle",
    "mv",
    "open",
    "pb",
    "pct",
    "pe",
    "price",
    "profit",
    "rate",
    "ratio",
    "resistance",
    "revenue",
    "rsi",
    "score",
    "sma",
    "support",
    "turnover",
    "value",
    "volume",
    "vwap",
    "width",
    "yield",
)
_PLACEHOLDER_TEXTS = {
    "",
    "-",
    "—",
    "n/a",
    "na",
    "none",
    "null",
    "未知",
    "待补充",
    "数据缺失",
    "数据缺失，无法判断",
    "data unavailable",
    "unknown",
    "tbd",
}


def _round_real(value: Real, digits: int = 2) -> float:
    quant = Decimal("1").scaleb(-digits)
    return float(Decimal(str(float(value))).quantize(quant, rounding=ROUND_HALF_UP))


def _should_coerce_numeric_string(key: Optional[str]) -> bool:
    if not key:
        return False
    normalized = str(key).strip().lower()
    if normalized in _NUMERIC_STRING_EXCLUDED_KEYS:
        return False
    if normalized.endswith(("_id", "_code", "_codes", "_name", "_date", "_time", "_url")):
        return False
    return any(part in normalized for part in _NUMERIC_STRING_ALLOWED_KEY_PARTS)


def round_numeric_payload(
    value: Any,
    digits: int = 2,
    *,
    coerce_numeric_strings: bool = False,
    _key: Optional[str] = None,
) -> Any:
    """Recursively round floating-point payload values to the target precision."""
    if isinstance(value, bool):
        return value
    if isinstance(value, Real) and not isinstance(value, int):
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return value
        if not math.isfinite(numeric):
            return value
        return _round_real(numeric, digits)
    if isinstance(value, Decimal):
        if not value.is_finite():
            return value
        return _round_real(value, digits)
    if coerce_numeric_strings and isinstance(value, str) and _should_coerce_numeric_string(_key):
        text = value.strip().replace(",", "")
        if _NUMERIC_STRING_RE.fullmatch(text):
            try:
                numeric = float(text)
            except (TypeError, ValueError):
                return value
            if math.isfinite(numeric):
                return _round_real(numeric, digits)
    if isinstance(value, dict):
        return {
            key: round_numeric_payload(
                item,
                digits,
                coerce_numeric_strings=coerce_numeric_strings,
                _key=str(key),
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            round_numeric_payload(
                item,
                digits,
                coerce_numeric_strings=coerce_numeric_strings,
                _key=_key,
            )
            for item in value
        ]
    if isinstance(value, tuple):
        return tuple(
            round_numeric_payload(
                item,
                digits,
                coerce_numeric_strings=coerce_numeric_strings,
                _key=_key,
            )
            for item in value
        )
    return value


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _is_placeholder_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, Real):
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return True
        return not math.isfinite(numeric) or numeric <= 0
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    text = str(value).strip()
    return text.lower() in _PLACEHOLDER_TEXTS


def _first_non_placeholder(*values: Any) -> Any:
    for value in values:
        if not _is_placeholder_value(value):
            return value
    return None


def _round_numbers_in_point_text(text: str, digits: int = 2) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        try:
            return f"{_round_real(float(token), digits):.{digits}f}"
        except (TypeError, ValueError):
            return token

    return _POINT_NUMBER_RE.sub(replace, text)


def _clean_point_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, Real) and not isinstance(value, bool):
        return f"{round_numeric_payload(value):.2f}"

    text = str(value).strip()
    if text.lower() in _PLACEHOLDER_TEXTS:
        return None

    for prefix in _LABEL_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break

    match = _TRAILING_REASON_RE.match(text)
    if match:
        text = match.group("value").strip()

    text = _round_numbers_in_point_text(text)
    return text or None


def normalize_strategy_point_value(value: Any) -> Optional[str]:
    """Normalize a single strategy point for API/display payloads."""
    return _clean_point_text(value)


def _extract_reason_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _PLACEHOLDER_TEXTS:
        return None

    match = _TRAILING_REASON_RE.match(text)
    if match:
        reason = (match.group("reason") or "").strip()
        return reason or None
    return None


def _clean_text_mapping(value: Any) -> Optional[Dict[str, str]]:
    mapping = _as_mapping(value)
    cleaned = {
        str(key): str(item).strip()
        for key, item in mapping.items()
        if item not in (None, "", [], {})
    }
    return cleaned or None


def _clean_text_list(value: Any) -> Optional[List[str]]:
    if not isinstance(value, list):
        return None
    cleaned = [str(item).strip() for item in value if str(item).strip()]
    return cleaned or None


def _clean_decision_process(value: Any) -> Optional[List[str]]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text and text.lower() not in _PLACEHOLDER_TEXTS else None
    if not isinstance(value, list):
        return None

    cleaned: List[str] = []
    for item in value:
        if isinstance(item, Mapping):
            text = str(
                item.get("description")
                or item.get("text")
                or item.get("reason")
                or item.get("title")
                or ""
            ).strip()
        else:
            text = str(item).strip()
        if text and text.lower() not in _PLACEHOLDER_TEXTS and text not in cleaned:
            cleaned.append(text)
    return cleaned or None


def _extract_price_position(payload: Mapping[str, Any], dashboard: Mapping[str, Any]) -> Mapping[str, Any]:
    candidates: List[Any] = []
    for source in (dashboard, payload):
        data_perspective = _as_mapping(source.get("data_perspective"))
        candidates.append(data_perspective.get("price_position"))
        candidates.append(source.get("price_position"))

    for candidate in candidates:
        mapping = _as_mapping(candidate)
        if mapping:
            return mapping
    return {}


def _build_fallback_points(
    payload: Mapping[str, Any],
    price_position: Mapping[str, Any],
) -> Dict[str, Any]:
    support = _first_non_placeholder(
        price_position.get("support_level"),
        price_position.get("ma10"),
        price_position.get("ema21"),
        price_position.get("ma5"),
        price_position.get("ema8"),
        price_position.get("sma50"),
    )
    current_price = _first_non_placeholder(
        price_position.get("current_price"),
        payload.get("current_price"),
    )
    resistance = _first_non_placeholder(
        price_position.get("resistance_level"),
        price_position.get("breakout_level"),
    )
    stop_loss = _first_non_placeholder(
        price_position.get("atr_stop_loss"),
        support,
    )
    return {
        "ideal_buy": support or current_price,
        "secondary_buy": current_price,
        "stop_loss": stop_loss,
        "take_profit": resistance,
    }


def _fallback_reason_text(
    report_language: str,
    reason_key: str,
    point_value: Optional[str],
) -> Optional[str]:
    if not point_value:
        return None
    if report_language == "en":
        messages = {
            "ideal_buy_reason": f"Uses the nearest support area at {point_value} to avoid chasing extended moves.",
            "secondary_buy_reason": f"Uses the current-price area at {point_value} as a confirmation entry reference.",
            "stop_loss_reason": f"Uses {point_value} as the first invalidation reference.",
            "take_profit_reason": f"Uses the nearest resistance area at {point_value} as the first profit-taking reference.",
        }
    else:
        messages = {
            "ideal_buy_reason": f"参考当前关键支撑位 {point_value}，等待更好的风险收益比，避免直接追价。",
            "secondary_buy_reason": f"参考当前价 {point_value}，仅在走势继续确认时作为备选执行位。",
            "stop_loss_reason": f"参考关键支撑位 {point_value}，跌破后说明当前判断失效，应先退出再重新评估。",
            "take_profit_reason": f"参考当前压力位 {point_value}，接近该区域时适合分批兑现。",
        }
    return messages.get(reason_key)


def _fallback_position_strategy(
    report_language: str,
    stop_loss: Optional[str],
) -> Dict[str, str]:
    if report_language == "en":
        risk_control = (
            f"Use {stop_loss} as the first stop reference and reassess on breakdown."
            if stop_loss
            else "Use the nearest support area as the first stop reference and reassess on breakdown."
        )
        return {
            "suggested_position": "Keep position size modest",
            "entry_plan": "Enter only after confirmation; avoid chasing extended moves.",
            "risk_control": risk_control,
        }
    risk_control = (
        f"以 {stop_loss} 作为第一止损参考，跌破后重新评估。"
        if stop_loss
        else "以关键支撑位作为第一止损参考，跌破后重新评估。"
    )
    return {
        "suggested_position": "轻仓或按原计划持有",
        "entry_plan": "仅在触发条件明确后行动，避免情绪化追涨杀跌。",
        "risk_control": risk_control,
    }


def _fallback_decision_process(
    payload: Mapping[str, Any],
    dashboard: Mapping[str, Any],
    extracted: Mapping[str, Any],
    report_language: str,
) -> Optional[List[str]]:
    data_perspective = _as_mapping(dashboard.get("data_perspective"))
    trend_status = _as_mapping(data_perspective.get("trend_status"))
    price_position = _extract_price_position(payload, dashboard)
    volume_analysis = _as_mapping(data_perspective.get("volume_analysis"))
    intelligence = _as_mapping(dashboard.get("intelligence"))

    steps: List[str] = []

    if report_language == "en":
        tech_parts = []
        if trend_status.get("ma_alignment") or trend_status.get("trend_score") is not None:
            tech_parts.append(
                f"trend {trend_status.get('ma_alignment', 'N/A')}, score {trend_status.get('trend_score', 'N/A')}"
            )
        if price_position:
            tech_parts.append(
                "price/support/resistance "
                f"{price_position.get('current_price', 'N/A')}/"
                f"{price_position.get('support_level', 'N/A')}/"
                f"{price_position.get('resistance_level', 'N/A')}"
            )
        if volume_analysis.get("volume_status") or volume_analysis.get("volume_ratio"):
            tech_parts.append(
                f"volume {volume_analysis.get('volume_status', 'N/A')}, ratio {volume_analysis.get('volume_ratio', 'N/A')}"
            )
        if tech_parts:
            steps.append("Technical: " + "; ".join(tech_parts))

        news_parts = []
        if intelligence.get("sentiment_summary"):
            news_parts.append(str(intelligence["sentiment_summary"]))
        if intelligence.get("latest_news"):
            news_parts.append(str(intelligence["latest_news"]))
        risk_alerts = _clean_decision_process(intelligence.get("risk_alerts")) or []
        catalysts = _clean_decision_process(intelligence.get("positive_catalysts")) or []
        if catalysts:
            news_parts.append("catalysts: " + "; ".join(catalysts[:2]))
        if risk_alerts:
            news_parts.append("risks: " + "; ".join(risk_alerts[:2]))
        if news_parts:
            steps.append("News: " + " | ".join(news_parts[:4]))

        point_parts = []
        for label, key in (
            ("entry", "ideal_buy"),
            ("secondary", "secondary_buy"),
            ("stop", "stop_loss"),
            ("target", "take_profit"),
        ):
            if extracted.get(key):
                point_parts.append(f"{label} {extracted[key]}")
        if point_parts:
            steps.append("Plan: " + "; ".join(point_parts))
        if extracted.get("decision_reason"):
            steps.append("Synthesis: " + str(extracted["decision_reason"]))
    else:
        tech_parts = []
        if trend_status.get("ma_alignment") or trend_status.get("trend_score") is not None:
            tech_parts.append(
                f"趋势 {trend_status.get('ma_alignment', 'N/A')}，评分 {trend_status.get('trend_score', 'N/A')}"
            )
        if price_position:
            tech_parts.append(
                "当前价/支撑/压力 "
                f"{price_position.get('current_price', 'N/A')}/"
                f"{price_position.get('support_level', 'N/A')}/"
                f"{price_position.get('resistance_level', 'N/A')}"
            )
        if volume_analysis.get("volume_status") or volume_analysis.get("volume_ratio"):
            tech_parts.append(
                f"量能 {volume_analysis.get('volume_status', 'N/A')}，量比 {volume_analysis.get('volume_ratio', 'N/A')}"
            )
        if tech_parts:
            steps.append("技术面：" + "；".join(tech_parts))

        news_parts = []
        if intelligence.get("sentiment_summary"):
            news_parts.append(str(intelligence["sentiment_summary"]))
        if intelligence.get("latest_news"):
            news_parts.append(str(intelligence["latest_news"]))
        risk_alerts = _clean_decision_process(intelligence.get("risk_alerts")) or []
        catalysts = _clean_decision_process(intelligence.get("positive_catalysts")) or []
        if catalysts:
            news_parts.append("利好：" + "；".join(catalysts[:2]))
        if risk_alerts:
            news_parts.append("风险：" + "；".join(risk_alerts[:2]))
        if news_parts:
            steps.append("消息面：" + " | ".join(news_parts[:4]))

        point_parts = []
        for label, key in (
            ("买点", "ideal_buy"),
            ("次优买点", "secondary_buy"),
            ("止损", "stop_loss"),
            ("止盈", "take_profit"),
        ):
            if extracted.get(key):
                point_parts.append(f"{label} {extracted[key]}")
        if point_parts:
            steps.append("点位计划：" + "；".join(point_parts))
        if extracted.get("decision_reason"):
            steps.append("综合决策：" + str(extracted["decision_reason"]))

    deduped: List[str] = []
    for step in steps:
        text = str(step).strip()
        if text and text not in deduped:
            deduped.append(text)
    return deduped[:5] or None


def extract_strategy_payload(payload: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """
    Extract strategy points plus human-readable rationales from a payload.

    Supports both normalized API response payloads (`strategy`) and raw analyzer
    payloads (`dashboard.battle_plan`).
    """
    payload = _as_mapping(payload)
    strategy = dict(_as_mapping(payload.get("strategy")))
    dashboard = _as_mapping(payload.get("dashboard"))
    battle = _as_mapping(dashboard.get("battle_plan")) or _as_mapping(payload.get("battle_plan"))
    sniper = _as_mapping(battle.get("sniper_points"))
    position_strategy = _as_mapping(battle.get("position_strategy"))
    price_position = _extract_price_position(payload, dashboard)
    fallback_points = _build_fallback_points(payload, price_position)
    report_language = str(payload.get("report_language") or dashboard.get("report_language") or "zh").strip().lower()
    if report_language != "en":
        report_language = "zh"

    explicit_reason_maps = [
        _as_mapping(battle.get("point_reasons")),
        _as_mapping(battle.get("sniper_reasons")),
        _as_mapping(battle.get("action_reasons")),
        _as_mapping(strategy),
    ]
    fallback_reason_maps = [
        _as_mapping(battle.get("point_reasons")),
        _as_mapping(battle.get("sniper_reasons")),
        _as_mapping(battle.get("action_reasons")),
    ]

    point_values = {
        "ideal_buy": _first_non_placeholder(
            strategy.get("ideal_buy"),
            sniper.get("ideal_buy"),
            sniper.get("breakout_buy"),
            fallback_points.get("ideal_buy"),
        ),
        "secondary_buy": _first_non_placeholder(
            strategy.get("secondary_buy"),
            sniper.get("secondary_buy"),
            sniper.get("pullback_buy"),
            fallback_points.get("secondary_buy"),
        ),
        "stop_loss": _first_non_placeholder(
            strategy.get("stop_loss"),
            sniper.get("stop_loss"),
            fallback_points.get("stop_loss"),
        ),
        "take_profit": _first_non_placeholder(
            strategy.get("take_profit"),
            sniper.get("take_profit"),
            fallback_points.get("take_profit"),
        ),
    }

    extracted: Dict[str, Any] = {}
    for point_key, raw_value in point_values.items():
        extracted[point_key] = _clean_point_text(raw_value)

        reason_key = _REASON_FIELDS[point_key]
        explicit_reason = None
        for reason_map in explicit_reason_maps:
            explicit_reason = reason_map.get(reason_key)
            if explicit_reason not in (None, "", [], {}):
                break
        if explicit_reason in (None, "", [], {}):
            for reason_map in fallback_reason_maps:
                explicit_reason = reason_map.get(point_key)
                if explicit_reason not in (None, "", [], {}):
                    break
        if explicit_reason not in (None, "", [], {}):
            explicit_reason = _extract_reason_text(explicit_reason) or str(explicit_reason).strip()

        if explicit_reason not in (None, "", [], {}):
            extracted[reason_key] = explicit_reason
        else:
            extracted[reason_key] = _extract_reason_text(raw_value)
        if extracted[reason_key] is None:
            extracted[reason_key] = _fallback_reason_text(
                report_language,
                reason_key,
                extracted[point_key],
            )

    core_conclusion = _as_mapping(dashboard.get("core_conclusion"))
    decision_reason = (
        strategy.get("decision_reason")
        or battle.get("decision_reason")
        or payload.get("buy_reason")
        or position_strategy.get("entry_plan")
        or core_conclusion.get("one_sentence")
    )
    extracted["decision_reason"] = str(decision_reason).strip() if decision_reason not in (None, "", [], {}) else None

    # If we still have no explicit stop-loss rationale, risk control is the best fallback.
    if extracted["stop_loss_reason"] is None:
        risk_control = position_strategy.get("risk_control")
        if risk_control not in (None, "", [], {}):
            extracted["stop_loss_reason"] = str(risk_control).strip()

    if extracted["ideal_buy_reason"] is None:
        entry_plan = position_strategy.get("entry_plan")
        if entry_plan not in (None, "", [], {}):
            extracted["ideal_buy_reason"] = str(entry_plan).strip()

    extracted["position_strategy"] = (
        _clean_text_mapping(strategy.get("position_strategy"))
        or _clean_text_mapping(position_strategy)
        or (
            _fallback_position_strategy(report_language, extracted.get("stop_loss"))
            if price_position
            else None
        )
    )
    extracted["action_checklist"] = (
        _clean_text_list(strategy.get("action_checklist"))
        or _clean_text_list(battle.get("action_checklist"))
    )
    extracted["decision_process"] = (
        _clean_decision_process(strategy.get("decision_process"))
        or _clean_decision_process(battle.get("decision_process"))
        or _fallback_decision_process(payload, dashboard, extracted, report_language)
    )

    return extracted
