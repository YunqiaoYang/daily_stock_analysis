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


def _round_real(value: Real, digits: int = 2) -> float:
    quant = Decimal("1").scaleb(-digits)
    return float(Decimal(str(float(value))).quantize(quant, rounding=ROUND_HALF_UP))


def round_numeric_payload(value: Any, digits: int = 2) -> Any:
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
    if isinstance(value, dict):
        return {key: round_numeric_payload(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [round_numeric_payload(item, digits) for item in value]
    if isinstance(value, tuple):
        return tuple(round_numeric_payload(item, digits) for item in value)
    return value


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _clean_point_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, Real) and not isinstance(value, bool):
        return f"{round_numeric_payload(value):.2f}"

    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "None"}:
        return None

    for prefix in _LABEL_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break

    match = _TRAILING_REASON_RE.match(text)
    if match:
        text = match.group("value").strip()

    return text or None


def _extract_reason_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "None"}:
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
        "ideal_buy": strategy.get("ideal_buy") or sniper.get("ideal_buy") or sniper.get("breakout_buy"),
        "secondary_buy": strategy.get("secondary_buy") or sniper.get("secondary_buy") or sniper.get("pullback_buy"),
        "stop_loss": strategy.get("stop_loss") or sniper.get("stop_loss"),
        "take_profit": strategy.get("take_profit") or sniper.get("take_profit"),
    }

    extracted: Dict[str, Optional[str]] = {}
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

    decision_reason = (
        strategy.get("decision_reason")
        or battle.get("decision_reason")
        or payload.get("buy_reason")
        or position_strategy.get("entry_plan")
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
    )
    extracted["action_checklist"] = (
        _clean_text_list(strategy.get("action_checklist"))
        or _clean_text_list(battle.get("action_checklist"))
    )

    return extracted
