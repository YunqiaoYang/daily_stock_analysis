# -*- coding: utf-8 -*-
"""Resolve homepage stock lists from Futu watchlists with config fallback."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

from data_provider.base import canonical_stock_code
from data_provider.futu_fetcher import FUTU_AVAILABLE, get_futu_fetcher
from src.config import get_config

logger = logging.getLogger(__name__)

_SYSTEM_ALL_GROUP_NAMES = {"ALL", "全部"}
_SUPPORTED_ROOT_GROUP_NAMES = {"自选股", "WATCHLIST"}
_SUPPORTED_MARKET_GROUP_NAMES = {
    "美股",
    "美股自选",
    "港股",
    "港股自选",
    "US",
    "HK",
    "US WATCHLIST",
    "HK WATCHLIST",
}


def _normalize_config_codes(codes: List[str]) -> List[Dict[str, Any]]:
    seen = set()
    items: List[Dict[str, Any]] = []
    for raw_code in codes:
        normalized = canonical_stock_code(str(raw_code or "").strip())
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        items.append(
            {
                "stock_code": normalized,
                "stock_name": None,
                "market": _detect_market_from_code(normalized),
                "raw_code": normalized,
            }
        )
    return items


def _detect_market_from_code(code: str) -> str:
    upper = str(code or "").strip().upper()
    if upper.endswith(".HK") or upper.startswith("HK"):
        return "HK"
    if upper.endswith((".SH", ".SZ", ".BJ")) or upper[:2] in {"SH", "SZ", "BJ"} or (upper.isdigit() and len(upper) == 6):
        return "CN"
    return "US"


def _normalize_futu_code(raw_code: str) -> str:
    text = canonical_stock_code(str(raw_code or "").strip())
    if not text:
        return ""

    if "." not in text:
        return text

    market, symbol = text.split(".", 1)
    if market == "HK" and symbol.isdigit():
        return f"{symbol.zfill(5)}.HK"
    if market in {"SH", "SZ", "BJ"} and symbol.isdigit():
        return symbol
    if market == "US":
        return canonical_stock_code(symbol)
    return canonical_stock_code(symbol or text)


def _normalize_market_label(market: str, code: str) -> str:
    upper = str(market or "").strip().upper()
    if upper in {"SH", "SZ", "BJ", "CN"}:
        return "CN"
    if upper in {"HK", "US"}:
        return upper
    return _detect_market_from_code(code)


def _is_all_group_name(value: str) -> bool:
    normalized = str(value or "").strip().upper()
    return normalized in _SYSTEM_ALL_GROUP_NAMES


def _should_load_group_name(value: str) -> bool:
    name = str(value or "").strip()
    if not name:
        return False

    upper = name.upper()
    if _is_all_group_name(name):
        return True
    if name in _SUPPORTED_ROOT_GROUP_NAMES or upper in _SUPPORTED_ROOT_GROUP_NAMES:
        return True
    if name in _SUPPORTED_MARKET_GROUP_NAMES or upper in _SUPPORTED_MARKET_GROUP_NAMES:
        return True

    has_watchlist_marker = "自选" in name or "WATCHLIST" in upper
    if not has_watchlist_marker:
        return False

    return any(marker in name for marker in ("美股", "港股")) or any(
        marker in upper for marker in ("US", "HK")
    )


def _normalize_group_type(value: Any) -> str:
    upper = str(value or "").strip().upper()
    if upper in {"CUSTOM", "SYSTEM"}:
        return upper
    if any(marker in upper for marker in ("CUSTOM", "USER", "SELF")):
        return "CUSTOM"
    if any(marker in upper for marker in ("SYSTEM", "DEFAULT", "ALL")):
        return "SYSTEM"
    return "UNKNOWN"


def _normalize_watchlist_items(raw_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    items: List[Dict[str, Any]] = []
    for item in raw_items:
        normalized_code = _normalize_futu_code(item.get("code", ""))
        if not normalized_code or normalized_code in seen:
            continue
        seen.add(normalized_code)
        items.append(
            {
                "stock_code": normalized_code,
                "stock_name": str(item.get("name", "") or "").strip() or None,
                "market": _normalize_market_label(item.get("market", ""), normalized_code),
                "raw_code": str(item.get("code", "") or "").strip() or normalized_code,
            }
        )
    return items


def _load_group_payload(fetcher, group_name: str, group_type: str) -> Dict[str, Any] | None:
    raw_items = fetcher.get_watchlist(group_name)
    if raw_items is None:
        return None
    items = _normalize_watchlist_items(raw_items)
    if not items:
        return None
    return {
        "group_name": group_name,
        "group_type": _normalize_group_type(group_type),
        "items": items,
    }


def _merge_unique_items(groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    merged: List[Dict[str, Any]] = []
    for group in groups:
        for item in group.get("items", []):
            code = item.get("stock_code")
            if not code or code in seen:
                continue
            seen.add(code)
            merged.append(item)
    return merged


def _load_watchlist_payload(fetcher) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    groups_meta = fetcher.get_watchlist_groups()
    if groups_meta is None:
        raise RuntimeError("无法读取富途自选分组")
    if not groups_meta:
        return [], []

    loaded_groups: List[Dict[str, Any]] = []
    all_group_payload: Dict[str, Any] | None = None

    for group in groups_meta:
        group_name = str(group.get("group_name", "") or "").strip()
        if not group_name:
            continue
        if not _should_load_group_name(group_name):
            logger.debug("跳过不支持的富途分组: %s", group_name)
            continue

        payload = _load_group_payload(fetcher, group_name, group.get("group_type", "UNKNOWN"))
        if payload is None:
            continue

        if _is_all_group_name(group_name):
            all_group_payload = payload
            continue

        loaded_groups.append(payload)

    union_groups = [all_group_payload] if all_group_payload is not None else []
    union_groups.extend(loaded_groups)
    return loaded_groups, _merge_unique_items(union_groups)


def get_futu_stock_list_snapshot(config=None) -> Dict[str, Any]:
    """Return the effective homepage stock lists, preferring Futu watchlists."""
    config = config or get_config()
    fallback_items = _normalize_config_codes(list(getattr(config, "stock_list", []) or []))
    fallback_message = "已回退到后端 STOCK_LIST。"

    if not FUTU_AVAILABLE:
        return {
            "source": "config_stock_list" if fallback_items else "none",
            "available": False,
            "connected": False,
            "message": "futu-api 未安装，无法读取富途自选股。" + (f" {fallback_message}" if fallback_items else ""),
            "items": fallback_items,
            "groups": [],
        }

    fetcher = get_futu_fetcher(
        host=getattr(config, "futu_host", None),
        port=getattr(config, "futu_port", None),
        trade_password=getattr(config, "futu_trade_pwd", None),
        market=getattr(config, "futu_market", None),
    )
    if fetcher is None:
        return {
            "source": "config_stock_list" if fallback_items else "none",
            "available": False,
            "connected": False,
            "message": "未能初始化富途连接。" + (f" {fallback_message}" if fallback_items else ""),
            "items": fallback_items,
            "groups": [],
        }

    try:
        custom_groups, items = _load_watchlist_payload(fetcher)
        if items:
            return {
                "source": "futu_watchlist",
                "available": True,
                "connected": True,
                "message": f"已读取富途自选股，共 {len(items)} 只股票，{len(custom_groups)} 个自定义分组。",
                "items": items,
                "groups": custom_groups,
            }

        return {
            "source": "config_stock_list" if fallback_items else "futu_watchlist",
            "available": True,
            "connected": True,
            "message": "富途连接成功，但当前自选股为空。" + (f" {fallback_message}" if fallback_items else ""),
            "items": fallback_items,
            "groups": custom_groups,
        }
    except Exception as exc:
        logger.warning("读取富途股票列表失败: %s", exc, exc_info=True)
        return {
            "source": "config_stock_list" if fallback_items else "none",
            "available": True,
            "connected": False,
            "message": "读取富途股票列表失败。" + (f" {fallback_message}" if fallback_items else ""),
            "items": fallback_items,
            "groups": [],
        }
    finally:
        try:
            fetcher.close()
        except Exception:  # pragma: no cover - defensive cleanup
            logger.debug("关闭富途连接失败", exc_info=True)
