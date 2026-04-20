# -*- coding: utf-8 -*-
"""Background price monitor built from the latest analysis sniper points."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, List, Optional

from src.agent.events import AlertRule, AlertStatus, EventMonitor, PriceAlert, TriggeredAlert
from src.config import get_config
from src.notification import NotificationBuilder, NotificationService
from src.storage import DatabaseManager
from src.utils.data_processing import parse_json_field

logger = logging.getLogger(__name__)

_PRICE_LABELS = {
    "breakout_buy": "突破买点",
    "pullback_buy": "回踩买点",
    "ideal_buy": "理想买点",
    "secondary_buy": "次优买点",
    "stop_loss": "止损位",
    "take_profit": "止盈位",
}

_PRICE_MONITOR_RUNTIME_LOCK = Lock()
_PRICE_MONITOR_RUNTIME_STATE: Dict[str, Any] = {
    "runtime_active": False,
    "runtime_mode": "",
    "interval_seconds": None,
    "last_refresh_at": "",
    "last_check_at": "",
    "last_triggered_at": "",
    "last_triggered_count": 0,
    "last_rule_count": 0,
    "last_error": "",
}
_PRICE_MONITOR_RUNTIME_MONITOR: Optional[EventMonitor] = None


def _normalize_stock_codes(raw_codes: str, fallback_codes: List[str]) -> List[str]:
    if raw_codes and raw_codes.strip():
        values = raw_codes
    else:
        values = ",".join(fallback_codes or [])
    seen = set()
    normalized: List[str] = []
    for item in values.split(","):
        code = (item or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        normalized.append(code)
    return normalized


def _parse_numeric(value: Any) -> Optional[float]:
    return DatabaseManager._parse_sniper_value(value)


def _extract_reference_price(raw_result: Any) -> Optional[float]:
    if not isinstance(raw_result, dict):
        return None

    candidates = [
        raw_result.get("current_price"),
        raw_result.get("price"),
    ]

    dashboard = raw_result.get("dashboard")
    if isinstance(dashboard, dict):
        data_perspective = dashboard.get("data_perspective")
        if isinstance(data_perspective, dict):
            price_position = data_perspective.get("price_position")
            if isinstance(price_position, dict):
                candidates.append(price_position.get("current_price"))

    for candidate in candidates:
        parsed = _parse_numeric(candidate)
        if parsed is not None and parsed > 0:
            return parsed
    return None


def _extract_monitor_points(record: Any, raw_result: Any) -> Dict[str, Optional[float]]:
    raw_points: Dict[str, Any] = {}
    if isinstance(raw_result, dict):
        raw_points = DatabaseManager._find_sniper_in_dashboard(raw_result) or {}

    for field in ("ideal_buy", "secondary_buy", "stop_loss", "take_profit"):
        if raw_points.get(field) is None:
            raw_points[field] = getattr(record, field, None)

    return {
        "breakout_buy": _parse_numeric(raw_points.get("breakout_buy")),
        "pullback_buy": _parse_numeric(raw_points.get("pullback_buy")),
        "ideal_buy": _parse_numeric(raw_points.get("ideal_buy")),
        "secondary_buy": _parse_numeric(raw_points.get("secondary_buy")),
        "stop_loss": _parse_numeric(raw_points.get("stop_loss")),
        "take_profit": _parse_numeric(raw_points.get("take_profit")),
    }


def _make_price_rule(
    *,
    stock_code: str,
    direction: str,
    price: float,
    point_key: str,
    signal_type: str,
    analysis_time: Optional[datetime],
    reference_price: Optional[float],
    query_id: Optional[str],
) -> PriceAlert:
    description = f"{stock_code} {_PRICE_LABELS.get(point_key, point_key)} {direction} {price}"
    metadata = {
        "source": "latest_analysis",
        "point_key": point_key,
        "signal_type": signal_type,
        "analysis_time": analysis_time.isoformat() if analysis_time else "",
        "reference_price": reference_price,
        "query_id": query_id or "",
        "stock_code": stock_code,
    }
    return PriceAlert(
        stock_code=stock_code,
        direction=direction,
        price=price,
        description=description,
        metadata=metadata,
    )


def _infer_buy_direction(price: Optional[float], reference_price: Optional[float]) -> str:
    if price is None:
        return "below"
    if reference_price is None:
        return "below"
    return "above" if price > reference_price else "below"


def _build_rules_for_record(record: Any, raw_result: Any) -> List[PriceAlert]:
    stock_code = str(getattr(record, "code", "") or "").strip().upper()
    if not stock_code:
        return []

    reference_price = _extract_reference_price(raw_result)
    points = _extract_monitor_points(record, raw_result)
    rules: List[PriceAlert] = []
    seen = set()

    def _append(point_key: str, value: Optional[float], direction: str, signal_type: str) -> None:
        if value is None or value <= 0:
            return
        signature = (point_key, round(float(value), 6), direction)
        if signature in seen:
            return
        seen.add(signature)
        rules.append(
            _make_price_rule(
                stock_code=stock_code,
                direction=direction,
                price=float(value),
                point_key=point_key,
                signal_type=signal_type,
                analysis_time=getattr(record, "created_at", None),
                reference_price=reference_price,
                query_id=getattr(record, "query_id", None),
            )
        )

    _append("breakout_buy", points.get("breakout_buy"), "above", "buy")
    _append("pullback_buy", points.get("pullback_buy"), "below", "buy")
    _append("ideal_buy", points.get("ideal_buy"), _infer_buy_direction(points["ideal_buy"], reference_price), "buy")
    _append("secondary_buy", points.get("secondary_buy"), _infer_buy_direction(points["secondary_buy"], reference_price), "buy")
    _append("stop_loss", points.get("stop_loss"), "below", "stop_loss")
    _append("take_profit", points.get("take_profit"), "above", "take_profit")
    return rules


def build_price_monitor_rules_from_latest_analysis(config=None, db_manager=None) -> List[PriceAlert]:
    """Build price-cross rules from the latest saved analysis result of each stock."""
    config = config or get_config()
    if not getattr(config, "price_monitor_enabled", False):
        return []

    stock_codes = _normalize_stock_codes(
        getattr(config, "price_monitor_stocks", ""),
        getattr(config, "stock_list", []) or [],
    )
    if not stock_codes:
        return []

    db = db_manager or DatabaseManager.get_instance()
    max_age_hours = max(1, int(getattr(config, "price_monitor_max_analysis_age_hours", 24) or 24))
    oldest_allowed = datetime.now() - timedelta(hours=max_age_hours)
    history_days = max(1, math.ceil(max_age_hours / 24) + 1)

    rules: List[PriceAlert] = []
    for stock_code in stock_codes:
        records = db.get_analysis_history(code=stock_code, days=history_days, limit=1)
        if not records:
            continue
        record = records[0]
        created_at = getattr(record, "created_at", None)
        if created_at is None or created_at < oldest_allowed:
            continue
        raw_result = parse_json_field(getattr(record, "raw_result", None))
        rules.extend(_build_rules_for_record(record, raw_result))

    return rules


def _build_triggered_alert_text(triggered: TriggeredAlert) -> tuple[str, str, str]:
    rule = triggered.rule
    metadata = rule.metadata or {}
    stock_code = rule.stock_code
    point_key = metadata.get("point_key") or "price_point"
    signal_type = metadata.get("signal_type") or "buy"
    point_label = _PRICE_LABELS.get(point_key, point_key)
    current_price = triggered.current_value
    analysis_time = metadata.get("analysis_time") or ""

    if signal_type == "stop_loss":
        title = f"Price Signal | {stock_code}"
        alert_type = "warning"
        content = (
            f"触发{point_label}：`{rule.price}`\n"
            f"当前价格：`{current_price}`\n"
            "这属于退出/风控提醒，若你已持仓，应优先重新评估。"
        )
    elif signal_type == "take_profit":
        title = f"Price Signal | {stock_code}"
        alert_type = "success"
        content = (
            f"触发{point_label}：`{rule.price}`\n"
            f"当前价格：`{current_price}`\n"
            "这属于止盈/兑现提醒，若你已持仓，可考虑分批落袋。"
        )
    else:
        title = f"Price Signal | {stock_code}"
        alert_type = "info"
        direction_text = "向上突破" if rule.direction == "above" else "回落触达"
        content = (
            f"{direction_text}{point_label}：`{rule.price}`\n"
            f"当前价格：`{current_price}`\n"
            "这属于买入观察信号，请结合仓位和风险偏好自行确认。"
        )

    if analysis_time:
        content += f"\n分析时间：`{analysis_time}`"
    return title, content, alert_type


def build_price_signal_monitor(config=None, notifier=None, db_manager=None) -> Optional[EventMonitor]:
    """Build a reusable EventMonitor for price-signal notifications."""
    config = config or get_config()
    if not getattr(config, "price_monitor_enabled", False):
        return None

    monitor = EventMonitor()
    notification_service = notifier

    def _notify(triggered: TriggeredAlert) -> None:
        title, content, alert_type = _build_triggered_alert_text(triggered)
        alert_text = NotificationBuilder.build_simple_alert(title=title, content=content, alert_type=alert_type)
        service = notification_service or NotificationService()
        sent = service.send(alert_text)
        if not sent:
            logger.info("[PriceMonitor] No notification channel available for alert: %s", title)

    monitor.on_trigger(_notify)
    refresh_price_signal_monitor(monitor, config=config, db_manager=db_manager)
    return monitor


def refresh_price_signal_monitor(monitor: EventMonitor, config=None, db_manager=None) -> int:
    """Reload latest-analysis rules into an existing monitor."""
    rules = build_price_monitor_rules_from_latest_analysis(config=config, db_manager=db_manager)
    monitor.sync_rules(rules)
    return len(rules)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _direction_label(direction: str) -> str:
    return "向上突破" if direction == "above" else "向下触达"


def _serialize_price_rule(rule: AlertRule) -> Dict[str, Any]:
    metadata = rule.metadata or {}
    if isinstance(rule, PriceAlert):
        return {
            "stock_code": rule.stock_code,
            "point_key": metadata.get("point_key") or "",
            "point_label": _PRICE_LABELS.get(metadata.get("point_key") or "", metadata.get("point_key") or ""),
            "signal_type": metadata.get("signal_type") or "",
            "direction": rule.direction,
            "direction_label": _direction_label(rule.direction),
            "price": float(rule.price),
            "status": rule.status.value if isinstance(rule.status, AlertStatus) else str(rule.status),
            "description": rule.description,
            "analysis_time": metadata.get("analysis_time") or "",
            "reference_price": metadata.get("reference_price"),
            "query_id": metadata.get("query_id") or "",
        }
    return {
        "stock_code": rule.stock_code,
        "point_key": "",
        "point_label": "",
        "signal_type": "",
        "direction": "",
        "direction_label": "",
        "price": 0.0,
        "status": rule.status.value if isinstance(rule.status, AlertStatus) else str(rule.status),
        "description": rule.description,
        "analysis_time": "",
        "reference_price": None,
        "query_id": "",
    }


def reset_price_monitor_runtime_state() -> None:
    """Reset process-local runtime snapshot. Useful for tests."""
    global _PRICE_MONITOR_RUNTIME_MONITOR
    with _PRICE_MONITOR_RUNTIME_LOCK:
        _PRICE_MONITOR_RUNTIME_MONITOR = None
        _PRICE_MONITOR_RUNTIME_STATE.update(
            {
                "runtime_active": False,
                "runtime_mode": "",
                "interval_seconds": None,
                "last_refresh_at": "",
                "last_check_at": "",
                "last_triggered_at": "",
                "last_triggered_count": 0,
                "last_rule_count": 0,
                "last_error": "",
            }
        )


def register_price_monitor_runtime(monitor: EventMonitor, *, interval_seconds: int, runtime_mode: str) -> None:
    """Register one live EventMonitor instance for runtime status inspection."""
    global _PRICE_MONITOR_RUNTIME_MONITOR
    with _PRICE_MONITOR_RUNTIME_LOCK:
        _PRICE_MONITOR_RUNTIME_MONITOR = monitor
        _PRICE_MONITOR_RUNTIME_STATE.update(
            {
                "runtime_active": True,
                "runtime_mode": runtime_mode,
                "interval_seconds": int(interval_seconds),
                "last_error": "",
            }
        )


def mark_price_monitor_cycle_started() -> None:
    with _PRICE_MONITOR_RUNTIME_LOCK:
        _PRICE_MONITOR_RUNTIME_STATE["last_check_at"] = _now_iso()
        _PRICE_MONITOR_RUNTIME_STATE["last_error"] = ""


def mark_price_monitor_cycle_finished(*, rule_count: int, triggered_count: int) -> None:
    now_iso = _now_iso()
    with _PRICE_MONITOR_RUNTIME_LOCK:
        _PRICE_MONITOR_RUNTIME_STATE["last_refresh_at"] = now_iso
        _PRICE_MONITOR_RUNTIME_STATE["last_check_at"] = now_iso
        _PRICE_MONITOR_RUNTIME_STATE["last_rule_count"] = int(rule_count)
        _PRICE_MONITOR_RUNTIME_STATE["last_triggered_count"] = int(triggered_count)
        if triggered_count > 0:
            _PRICE_MONITOR_RUNTIME_STATE["last_triggered_at"] = now_iso
        _PRICE_MONITOR_RUNTIME_STATE["last_error"] = ""


def mark_price_monitor_cycle_failed(message: str) -> None:
    with _PRICE_MONITOR_RUNTIME_LOCK:
        _PRICE_MONITOR_RUNTIME_STATE["last_check_at"] = _now_iso()
        _PRICE_MONITOR_RUNTIME_STATE["last_error"] = str(message or "").strip()


def get_price_monitor_status(config=None, db_manager=None) -> Dict[str, Any]:
    """Return config + runtime snapshot for frontend/status APIs."""
    config = config or get_config()
    monitored_stocks = _normalize_stock_codes(
        getattr(config, "price_monitor_stocks", ""),
        getattr(config, "stock_list", []) or [],
    )
    uses_stock_list_fallback = not bool((getattr(config, "price_monitor_stocks", "") or "").strip())

    with _PRICE_MONITOR_RUNTIME_LOCK:
        runtime_snapshot = dict(_PRICE_MONITOR_RUNTIME_STATE)
        runtime_monitor = _PRICE_MONITOR_RUNTIME_MONITOR

    rules_source = "preview"
    runtime_rules = list(getattr(runtime_monitor, "rules", []) or []) if runtime_monitor is not None else []
    if runtime_rules:
        rules = runtime_rules
        rules_source = "runtime"
    else:
        rules = build_price_monitor_rules_from_latest_analysis(config=config, db_manager=db_manager)

    serialized_rules = [_serialize_price_rule(rule) for rule in rules]
    active_rule_count = sum(1 for rule in serialized_rules if rule["status"] == AlertStatus.ACTIVE.value)
    triggered_rule_count = sum(1 for rule in serialized_rules if rule["status"] == AlertStatus.TRIGGERED.value)

    if not getattr(config, "price_monitor_enabled", False):
        message = "价格监控已关闭。"
    elif runtime_snapshot.get("runtime_active"):
        message = "当前进程正在运行后台价格监控。"
    else:
        message = "价格监控已启用，但当前进程未运行后台监控任务；请使用 --schedule 或 --price-monitor-only 启动。"

    if not serialized_rules:
        message += " 当前暂无可用规则，请先生成最近一次分析结果。"

    if runtime_snapshot.get("last_error"):
        message += f" 最近一次轮询报错：{runtime_snapshot['last_error']}"

    interval_seconds = runtime_snapshot.get("interval_seconds")
    if interval_seconds in (None, 0):
        interval_seconds = max(30, int(getattr(config, "price_monitor_interval_seconds", 60) or 60))

    return {
        "enabled": bool(getattr(config, "price_monitor_enabled", False)),
        "schedule_enabled": bool(getattr(config, "schedule_enabled", False)),
        "runtime_active": bool(runtime_snapshot.get("runtime_active")),
        "runtime_mode": str(runtime_snapshot.get("runtime_mode") or ""),
        "interval_seconds": int(interval_seconds),
        "max_analysis_age_hours": max(1, int(getattr(config, "price_monitor_max_analysis_age_hours", 24) or 24)),
        "monitored_stocks": monitored_stocks,
        "uses_stock_list_fallback": uses_stock_list_fallback,
        "rule_source": rules_source,
        "rule_count": len(serialized_rules),
        "active_rule_count": active_rule_count,
        "triggered_rule_count": triggered_rule_count,
        "last_refresh_at": str(runtime_snapshot.get("last_refresh_at") or ""),
        "last_check_at": str(runtime_snapshot.get("last_check_at") or ""),
        "last_triggered_at": str(runtime_snapshot.get("last_triggered_at") or ""),
        "last_triggered_count": int(runtime_snapshot.get("last_triggered_count") or 0),
        "last_error": str(runtime_snapshot.get("last_error") or ""),
        "message": message,
        "rules": serialized_rules,
    }
