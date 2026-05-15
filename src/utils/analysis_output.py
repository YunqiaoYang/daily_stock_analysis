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

# Patterns for extracting trading levels from free-form text
_PRICE_IN_PARENS_RE = re.compile(r"[（(]\s*(\d+(?:\.\d+)?)\s*[)）]")
_PRICE_AFTER_KEYWORD_RE = re.compile(
    r"(?:看|至|到|位|约|在|价|为|价看)\s*(\d+(?:\.\d+)?)",
)
# Section markers in Chinese trading plan text — match only at section-header positions
# (start of line, optionally preceded by bullet markers)
_SECTION_HEADER_PREFIX = r"(?:^|\n)\s*(?:[-•·*]?\s*)*"
_BUY_SECTION_RE = re.compile(
    _SECTION_HEADER_PREFIX + r"(?:买入条件|买入点|买入区间|买入价|入场条件|入场点|入场区间|建仓条件|建仓建议|买点)[：:]?"
    r"((?:[\s\S]{0,800}?)(?=\n\s*(?:止损|离场|卖出|风险提示|风险|\Z)))",
)
_STOP_SECTION_RE = re.compile(
    _SECTION_HEADER_PREFIX + r"(?:止损参考|止损位|止损价|止损条件|止损建议|止损|跌破位)[：:]?"
    r"((?:[\s\S]{0,800}?)(?=\n\s*(?:离场|卖出|买入条件|入场|风险提示|风险|\Z)))",
)
_EXIT_SECTION_RE = re.compile(
    _SECTION_HEADER_PREFIX + r"(?:离场参考|离场条件|离场策略|离场建议|离场|止盈|卖出点|卖出建议)[：:]?"
    r"((?:[\s\S]{0,800}?)(?=\n\s*(?:买入条件|止损|风险提示|风险|入场|\Z)))",
)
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


def _extract_trading_levels_from_text(
    *texts: Optional[str],
    current_price: Optional[Any] = None,
) -> Dict[str, Optional[str]]:
    """Extract trading point prices from free-form Chinese text when structured sniper_points is missing.

    Searches for section markers (买入条件, 止损参考, 离场参考, 目标位) and extracts
    the first plausible price from each section. Falls back to scanning the full text
    for buy/stop/target keywords with nearby prices.
    """
    combined = " ".join(t for t in texts if t and str(t).strip())
    if not combined:
        return {}

    cp_val: Optional[float] = None
    if current_price is not None:
        try:
            cp_val = float(current_price)
        except (TypeError, ValueError):
            pass

    def _extract_price_from_segment(segment: str, prefer_low: bool = False) -> Optional[str]:
        """Extract the most relevant price from a text segment."""
        if not segment:
            return None
        prices = _PRICE_IN_PARENS_RE.findall(segment)
        if not prices:
            prices = _PRICE_AFTER_KEYWORD_RE.findall(segment)
        if not prices:
            return None

        floats = []
        for p in prices:
            try:
                f = float(p)
                if 0.01 < f < 1000000:
                    floats.append(f)
            except ValueError:
                continue
        if not floats:
            return None

        # Filter out numbers that are clearly not prices (e.g. position sizes like "1-2成")
        if cp_val is not None and cp_val > 0:
            floats = [f for f in floats if f >= cp_val * 0.05]
        if not floats:
            return None

        if cp_val is not None:
            if prefer_low:
                candidates = [f for f in floats if f < cp_val]
                if candidates:
                    return f"{min(candidates):.2f}"
                return f"{min(floats):.2f}"
            # prefer_high for target/exit
            candidates = [f for f in floats if f > cp_val]
            if candidates:
                return f"{min(candidates):.2f}"
            return f"{max(floats):.2f}"

        return f"{min(floats) if prefer_low else max(floats):.2f}"

    result: Dict[str, Optional[str]] = {}

    # Try section-based extraction first
    buy_match = _BUY_SECTION_RE.search(combined)
    if buy_match:
        result["ideal_buy"] = _extract_price_from_segment(buy_match.group(1), prefer_low=True)
        # secondary buy: pick second price or the non-lowest
        segment = buy_match.group(1)
        prices = _PRICE_IN_PARENS_RE.findall(segment) or _PRICE_AFTER_KEYWORD_RE.findall(segment)
        floats = []
        for p in prices:
            try:
                f = float(p)
                if 0.01 < f < 1000000:
                    floats.append(f)
            except ValueError:
                continue
        if len(floats) >= 2:
            result["secondary_buy"] = f"{sorted(floats)[1]:.2f}"

    stop_match = _STOP_SECTION_RE.search(combined)
    if stop_match:
        result["stop_loss"] = _extract_price_from_segment(stop_match.group(1), prefer_low=True)

    exit_match = _EXIT_SECTION_RE.search(combined)
    if exit_match:
        result["take_profit"] = _extract_price_from_segment(exit_match.group(1), prefer_low=False)

    # Fallback: scan full text for keywords if sections not found
    if not result.get("stop_loss"):
        # Look for "跌破" or "止损" followed by a price in parentheses (most reliable)
        stop_fb = re.search(r"(?:跌破|止损)[^（(]*[（(]?\s*(\d+(?:\.\d+)?)\s*[)）]", combined)
        if stop_fb:
            result["stop_loss"] = stop_fb.group(1)
        else:
            # Try bare number after stop keywords, excluding MA indicators
            stop_fb = re.search(r"(?:跌破价|止损价|止损位|止损)[^\d]*?(?<![A-Za-z])(\d+(?:\.\d+)?)", combined)
            if stop_fb:
                val = float(stop_fb.group(1))
                if cp_val is None or cp_val <= 0 or (cp_val * 0.05 < val < cp_val * 3):
                    result["stop_loss"] = stop_fb.group(1)

    if not result.get("take_profit"):
        # Look for target-like patterns (avoid bare "目标" which is too generic)
        target_fb = re.search(r"(?:目标位|目标价|止盈位|止盈价|看至|上看|目标看)[^\d]*(\d+(?:\.\d+)?)", combined)
        if target_fb:
            result["take_profit"] = target_fb.group(1)

    if not result.get("ideal_buy"):
        # Look for first buy/entry recommendation price, filtering out tiny non-price numbers
        for m in re.finditer(r"(?:买入|入场|建仓|低吸)[^\d]*(\d+(?:\.\d+)?)", combined):
            try:
                val = float(m.group(1))
                if cp_val and cp_val > 0 and val < cp_val * 0.05:
                    continue
                if val > 0.5:
                    result["ideal_buy"] = m.group(1)
                    break
            except ValueError:
                continue

    return result


def _build_fallback_points(
    payload: Mapping[str, Any],
    price_position: Mapping[str, Any],
) -> Dict[str, Any]:
    """Build fallback sniper points, trying text extraction first then price_position data.

    P0-4 — Refuses to fabricate matching ideal_buy / stop_loss out of the same
    support level. When the only available stop reference is the support level
    that would also drive ideal_buy, ``stop_loss`` is emitted as ``None`` so
    the renderer surfaces a 待补充 placeholder instead of a misleading
    breakout_price == stop_loss pair (see report_20260515_2356 regression).
    """
    # First, try to extract from free-form text (operation_advice, analysis_summary)
    text_fields = [
        payload.get("operation_advice"),
        payload.get("analysis_summary"),
        payload.get("buy_reason"),
    ]
    current_price = _first_non_placeholder(
        price_position.get("current_price"),
        payload.get("current_price"),
    )
    text_levels = _extract_trading_levels_from_text(*text_fields, current_price=current_price)

    support = _first_non_placeholder(
        price_position.get("support_level"),
        price_position.get("ma10"),
        price_position.get("ema21"),
        price_position.get("ma5"),
        price_position.get("ema8"),
        price_position.get("sma50"),
    )
    resistance = _first_non_placeholder(
        price_position.get("resistance_level"),
        price_position.get("breakout_level"),
    )
    # P0-4 — Prefer an independent ATR-based stop reference. When unavailable,
    # we deliberately drop back to None rather than reusing `support` (which
    # would make stop_loss == ideal_buy whenever the latter also collapsed to
    # the support level).
    atr_stop = _first_non_placeholder(price_position.get("atr_stop_loss"))

    ideal_buy = text_levels.get("ideal_buy") or support or current_price
    # P0-4 — Resolve stop_loss with collision guard.
    candidate_stop = text_levels.get("stop_loss") or atr_stop
    if candidate_stop is None:
        # Last resort: only use `support` as stop when it would NOT clash with
        # ideal_buy. Otherwise leave stop_loss empty so the renderer surfaces
        # 待补充 / "—" instead of fabricating breakout==stop.
        if support is not None and str(support) != str(ideal_buy):
            candidate_stop = support

    return {
        "ideal_buy": ideal_buy,
        "secondary_buy": (
            text_levels.get("secondary_buy")
            or current_price
        ),
        "stop_loss": candidate_stop,
        "take_profit": (
            text_levels.get("take_profit")
            or resistance
        ),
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

    # P0-4 — Cross-cutting guard: if ideal_buy collapses to stop_loss after the
    # 3-tier resolution, refuse to emit the colliding fields. Suppresses both
    # ideal_buy and stop_loss so the renderer surfaces 待补充 instead of a
    # misleading breakout_price == stop_loss pair (root cause of
    # report_20260515_2356 regression).
    if (
        point_values.get("ideal_buy") is not None
        and point_values.get("stop_loss") is not None
        and str(point_values["ideal_buy"]).strip() == str(point_values["stop_loss"]).strip()
    ):
        point_values["ideal_buy"] = None
        point_values["stop_loss"] = None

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
