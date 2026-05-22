# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - AI分析层
===================================

职责：
1. 封装 LLM 调用逻辑（通过 LiteLLM 统一调用 Gemini/Anthropic/OpenAI 等）
2. 结合技术面和消息面生成分析报告
3. 解析 LLM 响应为结构化 AnalysisResult
"""

import json
import logging
import math
import re
import time
from dataclasses import dataclass
from typing import Optional, Dict, Any, List, Tuple, Callable

import litellm
from json_repair import repair_json
from litellm import Router
from data_provider.us_index_mapping import is_us_stock_code

from src.agent.llm_adapter import get_thinking_extra_body
from src.agent.skills.defaults import CORE_TRADING_SKILL_POLICY_ZH
from src.config import (
    Config,
    extra_litellm_params,
    get_api_keys_for_model,
    get_config,
    get_effective_litellm_models_to_try,
    get_configured_llm_models,
    normalize_litellm_temperature,
    resolve_news_window_days,
)
from src.storage import persist_llm_usage
from src.data.stock_mapping import STOCK_NAME_MAP
from src.report_language import (
    get_signal_level,
    get_no_data_text,
    get_placeholder_text,
    get_unknown_text,
    infer_decision_type_from_advice,
    localize_chip_health,
    localize_confidence_level,
    normalize_report_language,
)
from src.schemas.report_schema import AnalysisReportSchema
from src.market_context import detect_market, get_market_role, get_market_guidelines
from src.utils.analysis_output import round_numeric_payload
from src.services.signal_engine import (
    ACCOUNT_RISK_PCT_DEFAULT,
    classify_rr_gate,
    compute_position_size_shares,
    compute_rr_ratio,
    reconcile_stop_loss,
    validate_levels,
)

logger = logging.getLogger(__name__)

ANALYSIS_LLM_ERROR_RETRY_ATTEMPTS = 1
ANALYSIS_LLM_ERROR_RETRY_BASE_DELAY_SECONDS = 1.0


class _LiteLLMStreamError(RuntimeError):
    """Internal error wrapper that records whether any text was streamed."""

    def __init__(self, message: str, *, partial_received: bool = False):
        super().__init__(message)
        self.partial_received = partial_received


class _AllModelsFailedError(Exception):
    """Raised when every model in the fallback chain fails.

    This includes both LLM call errors and JSON parse errors (when a
    ``response_validator`` is provided to :meth:`GeminiAnalyzer._call_litellm`).

    The ``last_response_text`` attribute holds the raw text from the last model
    that *did* return a response (but whose JSON could not be validated), so
    callers can still attempt a best-effort text fallback.

    ``last_model`` and ``last_usage`` record the model name and token usage
    from the last attempt so callers can persist usage even on fallback.
    """

    def __init__(
        self,
        message: str,
        *,
        last_response_text: Optional[str] = None,
        last_model: Optional[str] = None,
        last_usage: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.last_response_text = last_response_text
        self.last_model = last_model
        self.last_usage = last_usage or {}


def check_content_integrity(result: "AnalysisResult") -> Tuple[bool, List[str]]:
    """
    Check mandatory fields for report content integrity.
    Returns (pass, missing_fields). Module-level for use by pipeline (agent weak mode).
    """
    missing: List[str] = []
    if result.sentiment_score is None:
        missing.append("sentiment_score")
    advice = result.operation_advice
    if not advice or not isinstance(advice, str) or not advice.strip():
        missing.append("operation_advice")
    summary = result.analysis_summary
    if not summary or not isinstance(summary, str) or not summary.strip():
        missing.append("analysis_summary")
    dash = result.dashboard if isinstance(result.dashboard, dict) else {}
    core = dash.get("core_conclusion")
    core = core if isinstance(core, dict) else {}
    if not (core.get("one_sentence") or "").strip():
        missing.append("dashboard.core_conclusion.one_sentence")
    intel = dash.get("intelligence")
    intel = intel if isinstance(intel, dict) else None
    if intel is None or "risk_alerts" not in intel:
        missing.append("dashboard.intelligence.risk_alerts")
    if result.decision_type in ("buy", "hold"):
        battle = dash.get("battle_plan")
        battle = battle if isinstance(battle, dict) else {}
        sp = battle.get("sniper_points")
        sp = sp if isinstance(sp, dict) else {}
        stop_loss = sp.get("stop_loss")
        if stop_loss is None or (isinstance(stop_loss, str) and not stop_loss.strip()):
            missing.append("dashboard.battle_plan.sniper_points.stop_loss")
    return len(missing) == 0, missing


def apply_placeholder_fill(result: "AnalysisResult", missing_fields: List[str]) -> None:
    """Fill missing mandatory fields with placeholders (in-place). Module-level for pipeline."""
    placeholder = get_placeholder_text(getattr(result, "report_language", "zh"))
    for field in missing_fields:
        if field == "sentiment_score":
            result.sentiment_score = 50
        elif field == "operation_advice":
            result.operation_advice = result.operation_advice or placeholder
        elif field == "analysis_summary":
            result.analysis_summary = result.analysis_summary or placeholder
        elif field == "dashboard.core_conclusion.one_sentence":
            if not result.dashboard:
                result.dashboard = {}
            if "core_conclusion" not in result.dashboard:
                result.dashboard["core_conclusion"] = {}
            result.dashboard["core_conclusion"]["one_sentence"] = (
                result.dashboard["core_conclusion"].get("one_sentence") or placeholder
            )
        elif field == "dashboard.intelligence.risk_alerts":
            if not result.dashboard:
                result.dashboard = {}
            if "intelligence" not in result.dashboard:
                result.dashboard["intelligence"] = {}
            if "risk_alerts" not in result.dashboard["intelligence"]:
                result.dashboard["intelligence"]["risk_alerts"] = []
        elif field == "dashboard.battle_plan.sniper_points.stop_loss":
            if not result.dashboard:
                result.dashboard = {}
            if "battle_plan" not in result.dashboard:
                result.dashboard["battle_plan"] = {}
            if "sniper_points" not in result.dashboard["battle_plan"]:
                result.dashboard["battle_plan"]["sniper_points"] = {}
            result.dashboard["battle_plan"]["sniper_points"]["stop_loss"] = placeholder


# ---------- chip_structure fallback (Issue #589) ----------

_CHIP_KEYS: tuple = ("profit_ratio", "avg_cost", "concentration", "chip_health")


def _is_value_placeholder(v: Any) -> bool:
    """True if value is empty or placeholder (N/A, 数据缺失, etc.)."""
    if v is None:
        return True
    if isinstance(v, (int, float)) and v == 0:
        return True
    s = str(v).strip().lower()
    return s in (
        "",
        "-",
        "n/a",
        "na",
        "none",
        "null",
        "数据缺失",
        "未知",
        "待补充",
        "data unavailable",
        "unknown",
        "tbd",
    )


def _safe_float(v: Any, default: float = 0.0) -> float:
    """Safely convert to float; return default on failure. Private helper for chip fill."""
    if v is None:
        return default
    if isinstance(v, (int, float)):
        try:
            return default if math.isnan(float(v)) else float(v)
        except (ValueError, TypeError):
            return default
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


_BULLISH_TREND_HINTS: Tuple[str, ...] = (
    "多头排列",
    "持续上涨",
    "趋势向上",
    "上升趋势",
    "向上发散",
    "bullish",
    "uptrend",
)
_WEAK_BULLISH_TREND_HINTS: Tuple[str, ...] = ("弱势多头",)
_BEARISH_TREND_HINTS: Tuple[str, ...] = (
    "空头排列",
    "持续下跌",
    "趋势向下",
    "下降趋势",
    "向下发散",
    "bearish",
    "downtrend",
)
_WEAK_BEARISH_TREND_HINTS: Tuple[str, ...] = ("弱势空头",)
_NEGATION_TOKENS: Tuple[str, ...] = (
    "不是",
    "并非",
    "并未",
    "没有",
    "尚不",
    "尚未",
    "未",
    "无",
    "不属",
    "非",
    "not ",
    "no ",
)
_NEGATION_BREAK_CHARS: Tuple[str, ...] = (",", ".", ";", ":", "!", "?", "，", "。", "；", "：", "！", "？", "\n")
_NEGATION_LOOKBACK_CHARS = 16
_NEGATION_MAX_GAP_CHARS = 8
_NEGATION_SCOPE_BREAK_TOKENS: Tuple[str, ...] = (
    "而是",
    "但是",
    "但",
    "反而",
    "反倒",
    "转为",
    "转成",
    "改为",
    "改成",
    " but ",
    " instead ",
    " rather ",
)
_SINGLE_CHAR_NEGATION_GAP_PREFIXES: Tuple[str, ...] = (
    "形成",
    "出现",
    "进入",
    "转为",
    "转成",
    "构成",
    "呈现",
    "显示",
    "属于",
    "是",
    "有",
    "能",
    "见",
    "站",
    "守",
    "破",
)


def _normalize_prompt_reason_items(items: Any) -> List[str]:
    """Normalize prompt reason/risk items into a clean string list."""
    if not isinstance(items, list):
        return []
    normalized: List[str] = []
    for item in items:
        text = str(item).strip()
        if text:
            normalized.append(text)
    return normalized


def _contains_trend_hint(text: str, hints: Tuple[str, ...]) -> bool:
    """Return True when text contains a non-negated strong trend hint."""
    lowered = text.strip().lower()

    def _has_negation_scope_break(gap: str) -> bool:
        normalized_gap = gap.lower()
        for token in _NEGATION_SCOPE_BREAK_TOKENS:
            token_index = normalized_gap.find(token)
            if token_index > 0:
                return True
        return False

    def _is_valid_negation_gap(token: str, gap: str) -> bool:
        if not gap:
            return True
        if token not in {"未", "无", "非"}:
            return True
        return any(gap.startswith(prefix) for prefix in _SINGLE_CHAR_NEGATION_GAP_PREFIXES)

    def _is_negated_match(index: int) -> bool:
        prefix = lowered[max(0, index - _NEGATION_LOOKBACK_CHARS):index]
        for token in _NEGATION_TOKENS:
            token_index = prefix.rfind(token)
            if token_index < 0:
                continue
            gap = prefix[token_index + len(token):]
            if any(char in gap for char in _NEGATION_BREAK_CHARS):
                continue
            stripped_gap = gap.strip()
            if len(stripped_gap) > _NEGATION_MAX_GAP_CHARS:
                continue
            if _has_negation_scope_break(stripped_gap):
                continue
            if not _is_valid_negation_gap(token, stripped_gap):
                continue
            return True
        return False

    for hint in hints:
        keyword = hint.lower()
        start = 0
        while True:
            index = lowered.find(keyword, start)
            if index < 0:
                break
            if not _is_negated_match(index):
                return True
            start = index + len(keyword)
    return False


def _infer_trend_direction(trend: Dict[str, Any]) -> str:
    """Infer the final trend direction from trend_status and ma_alignment."""
    combined = " ".join(
        str(trend.get(key, "")).strip()
        for key in ("trend_status", "ma_alignment")
        if str(trend.get(key, "")).strip()
    )
    if not combined:
        return "neutral"
    lowered = combined.lower()
    normalized = lowered.replace(" ", "")
    has_bullish = (
        _contains_trend_hint(combined, _BULLISH_TREND_HINTS + _WEAK_BULLISH_TREND_HINTS)
        or "ma5>ma10>ma20" in normalized
        or (
            "ma5>ma10" in normalized
            and any(pattern in normalized for pattern in ("ma10≤ma20", "ma10<=ma20"))
        )
    )
    has_bearish = (
        _contains_trend_hint(combined, _BEARISH_TREND_HINTS + _WEAK_BEARISH_TREND_HINTS)
        or "ma5<ma10<ma20" in normalized
        or (
            "ma5<ma10" in normalized
            and any(pattern in normalized for pattern in ("ma10≥ma20", "ma10>=ma20"))
        )
    )
    if has_bullish and not has_bearish:
        return "bullish"
    if has_bearish and not has_bullish:
        return "bearish"
    return "neutral"


def _filter_conflicting_trend_items(items: List[str], conflict_hints: Tuple[str, ...]) -> List[str]:
    """Drop reasons that directly conflict with the final trend direction."""
    return [item for item in items if not _contains_trend_hint(item, conflict_hints)]


def _sanitize_trend_analysis_for_prompt(
    trend: Any,
    *,
    volume_change_ratio: Any = None,
) -> Dict[str, Any]:
    """Clean prompt-only trend hints on a derived copy without touching runtime/provider config."""
    trend_dict = dict(trend) if isinstance(trend, dict) else {}
    signal_reasons = _normalize_prompt_reason_items(trend_dict.get("signal_reasons"))
    risk_factors = _normalize_prompt_reason_items(trend_dict.get("risk_factors"))
    prompt_notes: List[str] = []
    trend_direction = _infer_trend_direction(trend_dict)

    if trend_direction == "bearish":
        filtered_signal_reasons = _filter_conflicting_trend_items(
            signal_reasons,
            _BULLISH_TREND_HINTS + _WEAK_BULLISH_TREND_HINTS,
        )
        if len(filtered_signal_reasons) != len(signal_reasons):
            prompt_notes.append("当前技术结构偏空，已剔除与空头主判断直接冲突的看多结构理由。")
        signal_reasons = filtered_signal_reasons
        prompt_notes.append(
            '若新闻、业绩或政策催化偏多，只能表述为"事件先行、技术待确认"或"基本面偏多，但技术面尚未确认"，严禁写成确定性买点。'
        )
    elif trend_direction == "bullish":
        filtered_signal_reasons = _filter_conflicting_trend_items(
            signal_reasons,
            _BEARISH_TREND_HINTS + _WEAK_BEARISH_TREND_HINTS,
        )
        if len(filtered_signal_reasons) != len(signal_reasons):
            prompt_notes.append("当前技术结构偏多，已剔除与多头主判断直接冲突的空头结构理由。")
        signal_reasons = filtered_signal_reasons
        filtered_risk_factors = _filter_conflicting_trend_items(
            risk_factors,
            _BEARISH_TREND_HINTS + _WEAK_BEARISH_TREND_HINTS,
        )
        if len(filtered_risk_factors) != len(risk_factors):
            prompt_notes.append("当前技术结构偏多，已剔除与多头主判断直接冲突的空头结构风险表述。")
        risk_factors = filtered_risk_factors

    parsed_volume_change = _safe_float(volume_change_ratio, default=math.nan)
    if math.isfinite(parsed_volume_change) and parsed_volume_change > 10:
        prompt_notes.append(
            f"成交量较昨日变化约 {parsed_volume_change:.2f} 倍，可能存在异常数据或一次性冲量；量能信号必须降权解读，不能机械视为强确认。"
        )

    trend_dict["signal_reasons"] = signal_reasons
    trend_dict["risk_factors"] = risk_factors
    trend_dict["prompt_consistency_notes"] = prompt_notes
    trend_dict["prompt_trend_direction"] = trend_direction
    return trend_dict


def _safe_optional_float(v: Any) -> Optional[float]:
    """Safely convert to float; return None when value is absent or invalid."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            converted = float(v)
        except (ValueError, TypeError):
            return None
        return None if math.isnan(converted) else converted
    text = str(v).strip()
    if not text or text.lower() in ("n/a", "na", "未知", "unknown"):
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _derive_chip_health(profit_ratio: float, concentration_90: float, language: str = "zh") -> str:
    """Derive chip_health from profit_ratio and concentration_90."""
    if profit_ratio >= 0.9:
        return localize_chip_health("警惕", language)  # 获利盘极高
    if concentration_90 >= 0.25:
        return localize_chip_health("警惕", language)  # 筹码分散
    if concentration_90 < 0.15 and 0.3 <= profit_ratio < 0.9:
        return localize_chip_health("健康", language)  # 集中且获利比例适中
    return localize_chip_health("一般", language)


def _build_chip_structure_from_data(chip_data: Any, language: str = "zh") -> Dict[str, Any]:
    """Build chip_structure dict from ChipDistribution or dict."""
    if hasattr(chip_data, "profit_ratio"):
        pr = _safe_float(chip_data.profit_ratio)
        ac = chip_data.avg_cost
        c90 = _safe_float(chip_data.concentration_90)
        chip_health = _derive_chip_health(pr, c90, language=language)
        profit_ratio_display = f"{pr:.1%}"
        concentration_display = f"{c90:.2%}"
    else:
        d = chip_data if isinstance(chip_data, dict) else {}
        pr = _safe_optional_float(d.get("profit_ratio"))
        ac = d.get("avg_cost")
        if ac is None:
            ac = d.get("avg_cost_display")
        c90 = _safe_optional_float(d.get("concentration_90"))
        if c90 is None:
            c90 = _safe_optional_float(d.get("concentration"))
        chip_health = d.get("chip_health") or _derive_chip_health(pr or 0.0, c90 or 0.0, language=language)
        profit_ratio_display = d.get("profit_ratio_display")
        if not profit_ratio_display:
            profit_ratio_display = f"{pr:.1%}" if pr is not None else "N/A"
        concentration_display = d.get("concentration_display")
        if not concentration_display:
            concentration_display = f"{c90:.2%}" if c90 is not None else "N/A"
    return {
        "profit_ratio": profit_ratio_display,
        "avg_cost": ac if (ac is not None and _safe_float(ac) != 0.0) else "N/A",
        "concentration": concentration_display,
        "chip_health": chip_health,
    }


def fill_chip_structure_if_needed(result: "AnalysisResult", chip_data: Any) -> None:
    """When chip_data exists, fill chip_structure placeholder fields from chip_data (in-place)."""
    if not result or not chip_data:
        return
    try:
        if not result.dashboard:
            result.dashboard = {}
        dash = result.dashboard
        # Use `or {}` rather than setdefault so that an explicit `null` from LLM is also replaced
        dp = dash.get("data_perspective") or {}
        dash["data_perspective"] = dp
        cs = dp.get("chip_structure") or {}
        filled = _build_chip_structure_from_data(
            chip_data,
            language=getattr(result, "report_language", "zh"),
        )
        # Start from a copy of cs to preserve any extra keys the LLM may have added
        merged = dict(cs)
        for k in _CHIP_KEYS:
            if _is_value_placeholder(merged.get(k)):
                merged[k] = filled[k]
        if merged != cs:
            dp["chip_structure"] = merged
            logger.info("[chip_structure] Filled placeholder chip fields from data source (Issue #589)")
    except Exception as e:
        logger.warning("[chip_structure] Fill failed, skipping: %s", e)


_PRICE_POS_KEYS = ("ma5", "ma10", "ma20", "bias_ma5", "bias_status", "current_price", "support_level", "resistance_level")
_US_PRICE_POS_KEYS = ("ema8", "ema21", "sma50", "bias_ema8", "bias_ema21", "vwap", "price_vs_vwap")
_PRICE_CONFLICT_THRESHOLD = 0.03


def _safe_float_value(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def fill_price_position_if_needed(
    result: "AnalysisResult",
    trend_result: Any = None,
    realtime_quote: Any = None,
) -> None:
    """Fill missing price_position fields from trend_result / realtime data (in-place)."""
    if not result:
        return
    try:
        if not result.dashboard:
            result.dashboard = {}
        dash = result.dashboard
        dp = dash.get("data_perspective") or {}
        dash["data_perspective"] = dp
        pp = dp.get("price_position") or {}

        computed: Dict[str, Any] = {}
        if trend_result:
            tr = trend_result if isinstance(trend_result, dict) else (
                trend_result.__dict__ if hasattr(trend_result, "__dict__") else {}
            )
            computed["ma5"] = tr.get("ma5")
            computed["ma10"] = tr.get("ma10")
            computed["ma20"] = tr.get("ma20")
            computed["bias_ma5"] = tr.get("bias_ma5")
            computed["current_price"] = tr.get("current_price")
            computed["ema8"] = tr.get("ema8")
            computed["ema21"] = tr.get("ema21")
            computed["sma50"] = tr.get("sma50")
            computed["bias_ema8"] = tr.get("bias_ema8")
            computed["bias_ema21"] = tr.get("bias_ema21")
            computed["vwap"] = tr.get("vwap")
            computed["price_vs_vwap"] = tr.get("price_vs_vwap")
            support_levels = tr.get("support_levels") or []
            resistance_levels = tr.get("resistance_levels") or []
            if support_levels:
                computed["support_level"] = support_levels[0]
            if resistance_levels:
                computed["resistance_level"] = resistance_levels[0]
        if realtime_quote:
            rq = realtime_quote if isinstance(realtime_quote, dict) else (
                realtime_quote.to_dict() if hasattr(realtime_quote, "to_dict")
                else realtime_quote.__dict__ if hasattr(realtime_quote, "__dict__")
                else {}
            )
            if not _is_value_placeholder(rq.get("price")):
                computed["current_price"] = rq.get("price")

        filled = False
        for k in _PRICE_POS_KEYS:
            if _is_value_placeholder(pp.get(k)) and not _is_value_placeholder(computed.get(k)):
                pp[k] = computed[k]
                filled = True
        existing_price = _safe_float_value(pp.get("current_price"))
        computed_price = _safe_float_value(computed.get("current_price"))
        if existing_price and computed_price:
            deviation = abs(computed_price - existing_price) / existing_price
            if deviation > _PRICE_CONFLICT_THRESHOLD:
                pp["current_price"] = computed["current_price"]
                pp["price_consistency_warning"] = (
                    f"LLM current_price differed from source data by {deviation:.1%}; "
                    "source value was used."
                )
                filled = True
        for k in _US_PRICE_POS_KEYS:
            if _is_value_placeholder(pp.get(k)) and not _is_value_placeholder(computed.get(k)):
                pp[k] = computed[k]
                filled = True
        if filled:
            dp["price_position"] = pp
            logger.info("[price_position] Filled placeholder fields from computed data")
    except Exception as e:
        logger.warning("[price_position] Fill failed, skipping: %s", e)


_VOLUME_KEYS = ("volume_ratio", "turnover_rate", "volume_status", "volume_meaning")


def _object_to_dict(value: Any) -> Dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    if hasattr(value, "to_dict"):
        try:
            return value.to_dict()
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return value.__dict__
    return {}


def _enum_or_value(value: Any) -> Any:
    return getattr(value, "value", value)


def fill_volume_analysis_if_needed(
    result: "AnalysisResult",
    trend_result: Any = None,
    realtime_quote: Any = None,
) -> None:
    """Fill/sanitize volume_analysis fields from computed trend and realtime data."""
    if not result:
        return
    try:
        if not result.dashboard:
            result.dashboard = {}
        dash = result.dashboard
        dp = dash.get("data_perspective") or {}
        dash["data_perspective"] = dp
        volume = dp.get("volume_analysis") or {}

        trend = _object_to_dict(trend_result)
        realtime = _object_to_dict(realtime_quote)
        computed = {
            "volume_ratio": (
                realtime.get("volume_ratio")
                or trend.get("volume_ratio_10d")
                or trend.get("volume_ratio")
            ),
            "turnover_rate": realtime.get("turnover_rate"),
            "volume_status": _enum_or_value(
                trend.get("volume_status") or realtime.get("volume_status")
            ),
            "volume_meaning": trend.get("volume_meaning") or trend.get("reasoning"),
        }
        source_has_turnover = not _is_value_placeholder(realtime.get("turnover_rate"))

        filled = False
        merged = dict(volume)
        if "turnover_rate" in merged and not source_has_turnover:
            merged["turnover_rate"] = "N/A"
            filled = True
        for key in _VOLUME_KEYS:
            if _is_value_placeholder(merged.get(key)):
                candidate = computed.get(key)
                if not _is_value_placeholder(candidate):
                    merged[key] = candidate
                    filled = True
                elif key in {"volume_ratio", "turnover_rate"}:
                    merged[key] = "N/A"
                    filled = True

        if filled or merged != volume:
            dp["volume_analysis"] = merged
            logger.info("[volume_analysis] Filled/sanitized fields from computed data")
    except Exception as e:
        logger.warning("[volume_analysis] Fill failed, skipping: %s", e)


def fill_enhanced_indicators_if_needed(
    result: "AnalysisResult",
    trend_result: Any = None,
) -> None:
    """Fill enhanced_indicators (KDJ, Bollinger, ATR, broker_queue, weekly, sector) from trend_result (in-place)."""
    if not result:
        return
    try:
        if not result.dashboard:
            result.dashboard = {}
        dash = result.dashboard
        dp = dash.get("data_perspective") or {}
        dash["data_perspective"] = dp
        ei = dp.get("enhanced_indicators") or {}

        if trend_result:
            tr = trend_result if isinstance(trend_result, dict) else (
                trend_result.__dict__ if hasattr(trend_result, "__dict__") else {}
            )
            # KDJ
            if tr.get("kdj_k") is not None:
                ei["kdj"] = {
                    "k": tr.get("kdj_k"),
                    "d": tr.get("kdj_d"),
                    "j": tr.get("kdj_j"),
                    "status": tr.get("kdj_signal") or tr.get("kdj_status", ""),
                }
            # Bollinger
            if tr.get("bb_upper") is not None:
                ei["bollinger"] = {
                    "upper": tr.get("bb_upper"),
                    "middle": tr.get("bb_middle"),
                    "lower": tr.get("bb_lower"),
                    "width": tr.get("bb_width"),
                    "position": tr.get("bb_position"),
                    "status": tr.get("bollinger_signal") or tr.get("bollinger_status", ""),
                }
            # ATR
            if tr.get("atr_14") is not None:
                ei["atr"] = {
                    "atr": tr.get("atr_14"),
                    "ratio": tr.get("atr_ratio"),
                    "thresholds": tr.get("adaptive_thresholds") or {},
                }
            # Broker queue
            if tr.get("broker_queue_signal") is not None:
                ei["broker_queue"] = {
                    "status": tr.get("broker_queue_signal"),
                    "imbalance": tr.get("broker_queue_imbalance"),
                }
            # Weekly confirm
            if tr.get("weekly_trend_confirmed") is not None:
                ei["weekly"] = {
                    "confirmed": tr.get("weekly_trend_confirmed"),
                    "status": tr.get("weekly_trend_signal") or tr.get("weekly_trend_status", ""),
                    "strength": tr.get("weekly_trend_strength"),
                }
            # Sector
            if tr.get("sector_name"):
                ei["sector"] = {
                    "name": tr.get("sector_name"),
                    "correlation": tr.get("sector_correlation"),
                    "strength": tr.get("relative_strength"),
                }
            # MACD/RSI
            if tr.get("macd_dif") is not None:
                ei["macd_rsi"] = {
                    "dif": tr.get("macd_dif"),
                    "dea": tr.get("macd_dea"),
                    "bar": tr.get("macd_bar"),
                    "macd_status": tr.get("macd_signal") or tr.get("macd_status", ""),
                    "rsi_6": tr.get("rsi_6"),
                    "rsi_12": tr.get("rsi_12"),
                    "rsi_24": tr.get("rsi_24"),
                    "rsi_status": tr.get("rsi_signal") or tr.get("rsi_status", ""),
                }
            # ADX
            if tr.get("adx_value") is not None and tr.get("adx_value") != 0:
                ei["adx"] = {
                    "value": tr.get("adx_value"),
                    "regime": tr.get("adx_regime") or "",
                    "signal": tr.get("adx_signal") or "",
                    "di_plus": tr.get("di_plus"),
                    "di_minus": tr.get("di_minus"),
                }
            # OBV
            if tr.get("obv_signal"):
                ei["obv"] = {
                    "divergence": tr.get("obv_divergence") or "",
                    "signal": tr.get("obv_signal") or "",
                }
            # Ichimoku (US only)
            if tr.get("ichimoku_signal"):
                ei["ichimoku"] = {
                    "tenkan": tr.get("ichimoku_tenkan"),
                    "kijun": tr.get("ichimoku_kijun"),
                    "cloud_top": tr.get("ichimoku_cloud_top"),
                    "cloud_bottom": tr.get("ichimoku_cloud_bottom"),
                    "signal": tr.get("ichimoku_signal") or "",
                }

        if ei:
            dp["enhanced_indicators"] = ei
            logger.info("[enhanced_indicators] Filled from computed data")
    except Exception as e:
        logger.warning("[enhanced_indicators] Fill failed, skipping: %s", e)


def fill_chan_theory_if_needed(
    result: "AnalysisResult",
    chan_result: Any = None,
    stock_profile: Any = None,
) -> None:
    """Fill chan_theory_result and stock_profile from computed data (in-place)."""
    if not result:
        return
    try:
        if chan_result:
            # chan_result 可能是 ChanTheoryResult 对象或字典
            if hasattr(chan_result, "to_dict"):
                chan_dict = chan_result.to_dict()
            elif isinstance(chan_result, dict):
                chan_dict = chan_result
            else:
                chan_dict = {}
            result.chan_theory_result = chan_dict
            logger.info("[chan_theory] Filled from computed data")

            # 同时填充到 dashboard 的 data_perspective 中
            if not result.dashboard:
                result.dashboard = {}
            dash = result.dashboard
            dp = dash.get("data_perspective") or {}
            dash["data_perspective"] = dp
            dp["chan_theory"] = chan_dict

        if stock_profile:
            # stock_profile 可能是 StockProfile 对象或字典
            if hasattr(stock_profile, "to_dict"):
                profile_dict = stock_profile.to_dict()
            elif isinstance(stock_profile, dict):
                profile_dict = stock_profile
            else:
                profile_dict = {}
            result.stock_profile = profile_dict
            logger.info("[stock_profile] Filled from computed data")
    except Exception as e:
        logger.warning("[chan_theory] Fill failed, skipping: %s", e)


def normalize_dashboard_by_market(dashboard: Any, stock_code: str) -> Any:
    """Normalize structured dashboard fields so US outputs stop falling back to A-share keys."""
    if not isinstance(dashboard, dict) or not is_us_stock_code(stock_code):
        return dashboard

    normalized = dict(dashboard)
    data_perspective = normalized.get("data_perspective")
    if isinstance(data_perspective, dict):
        data_perspective = dict(data_perspective)
        price_position = data_perspective.get("price_position")
        if isinstance(price_position, dict):
            price_position = dict(price_position)
            if any(key in price_position for key in _US_PRICE_POS_KEYS):
                for legacy_key in ("ma5", "ma10", "ma20", "bias_ma5", "bias_status"):
                    price_position.pop(legacy_key, None)
            data_perspective["price_position"] = price_position
        normalized["data_perspective"] = data_perspective

    battle_plan = normalized.get("battle_plan")
    if isinstance(battle_plan, dict):
        battle_plan = dict(battle_plan)
        sniper_points = battle_plan.get("sniper_points")
        if isinstance(sniper_points, dict):
            sniper_points = dict(sniper_points)
            if not sniper_points.get("breakout_buy") and sniper_points.get("ideal_buy"):
                sniper_points["breakout_buy"] = sniper_points["ideal_buy"]
            if not sniper_points.get("pullback_buy") and sniper_points.get("secondary_buy"):
                sniper_points["pullback_buy"] = sniper_points["secondary_buy"]
            battle_plan["sniper_points"] = sniper_points
        normalized["battle_plan"] = battle_plan

    return normalized


def get_stock_name_multi_source(
    stock_code: str,
    context: Optional[Dict] = None,
    data_manager = None
) -> str:
    """
    多来源获取股票中文名称

    获取策略（按优先级）：
    1. 从传入的 context 中获取（realtime 数据）
    2. 从静态映射表 STOCK_NAME_MAP 获取
    3. 从 DataFetcherManager 获取（各数据源）
    4. 返回默认名称（股票+代码）

    Args:
        stock_code: 股票代码
        context: 分析上下文（可选）
        data_manager: DataFetcherManager 实例（可选）

    Returns:
        股票中文名称
    """
    # 1. 从上下文获取（实时行情数据）
    if context:
        # 优先从 stock_name 字段获取
        if context.get('stock_name'):
            name = context['stock_name']
            if name and not name.startswith('股票'):
                return name

        # 其次从 realtime 数据获取
        if 'realtime' in context and context['realtime'].get('name'):
            return context['realtime']['name']

    # 2. 从静态映射表获取
    if stock_code in STOCK_NAME_MAP:
        return STOCK_NAME_MAP[stock_code]

    # 3. 从数据源获取
    if data_manager is None:
        try:
            from data_provider.base import DataFetcherManager
            data_manager = DataFetcherManager()
        except Exception as e:
            logger.debug(f"无法初始化 DataFetcherManager: {e}")

    if data_manager:
        try:
            name = data_manager.get_stock_name(stock_code)
            if name:
                # 更新缓存
                STOCK_NAME_MAP[stock_code] = name
                return name
        except Exception as e:
            logger.debug(f"从数据源获取股票名称失败: {e}")

    # 4. 返回默认名称
    return f'股票{stock_code}'


@dataclass
class AnalysisResult:
    """
    AI 分析结果数据类 - 决策仪表盘版

    封装 Gemini 返回的分析结果，包含决策仪表盘和详细分析
    """
    code: str
    name: str

    # ========== 核心指标 ==========
    sentiment_score: int  # 综合评分 0-100 (>70强烈看多, >60看多, 40-60震荡, <40看空)
    trend_prediction: str  # 趋势预测：强烈看多/看多/震荡/看空/强烈看空
    operation_advice: str  # 操作建议：买入/加仓/持有/减仓/卖出/观望
    decision_type: str = "hold"  # 决策类型：buy/hold/sell（用于统计）
    confidence_level: str = "中"  # 置信度：高/中/低
    report_language: str = "zh"  # 报告输出语言：zh/en

    # ========== 决策仪表盘 (新增) ==========
    dashboard: Optional[Dict[str, Any]] = None  # 完整的决策仪表盘数据

    # ========== 走势分析 ==========
    trend_analysis: str = ""  # 走势形态分析（支撑位、压力位、趋势线等）
    short_term_outlook: str = ""  # 短期展望（1-3日）
    medium_term_outlook: str = ""  # 中期展望（1-2周）

    # ========== 技术面分析 ==========
    technical_analysis: str = ""  # 技术指标综合分析
    ma_analysis: str = ""  # 均线分析（多头/空头排列，金叉/死叉等）
    volume_analysis: str = ""  # 量能分析（放量/缩量，主力动向等）
    pattern_analysis: str = ""  # K线形态分析

    # ========== 基本面分析 ==========
    fundamental_analysis: str = ""  # 基本面综合分析
    sector_position: str = ""  # 板块地位和行业趋势
    company_highlights: str = ""  # 公司亮点/风险点

    # ========== 情绪面/消息面分析 ==========
    news_summary: str = ""  # 近期重要新闻/公告摘要
    market_sentiment: str = ""  # 市场情绪分析
    hot_topics: str = ""  # 相关热点话题

    # ========== 综合分析 ==========
    analysis_summary: str = ""  # 综合分析摘要
    key_points: str = ""  # 核心看点（3-5个要点）
    risk_warning: str = ""  # 风险提示
    buy_reason: str = ""  # 买入/卖出理由

    # ========== 元数据 ==========
    market_snapshot: Optional[Dict[str, Any]] = None  # 当日行情快照（展示用）
    raw_response: Optional[str] = None  # 原始响应（调试用）
    search_performed: bool = False  # 是否执行了联网搜索
    data_sources: str = ""  # 数据来源说明
    success: bool = True
    error_message: Optional[str] = None

    # ========== 价格数据（分析时快照）==========
    current_price: Optional[float] = None  # 分析时的股价
    change_pct: Optional[float] = None     # 分析时的涨跌幅(%)

    # ========== 模型标记（Issue #528）==========
    model_used: Optional[str] = None  # 分析使用的 LLM 模型（完整名，如 gemini/gemini-2.0-flash）

    # ========== 交易复盘（持仓变动评价）==========
    trade_review: Optional[Dict[str, Any]] = None  # 富途持仓变动的 AI 复盘结果

    # ========== 历史对比（Report Engine P0）==========
    query_id: Optional[str] = None  # 本次分析 query_id，用于历史对比时排除本次记录

    # ========== 算法信号（T-017 SignalEngine）==========
    algorithm_signal: Optional[Dict[str, Any]] = None  # SignalEngine 产出的 TradeSignal
    signal_override: Optional[Dict[str, Any]] = None  # LLM 提出的 OVERRIDE 请求

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'code': self.code,
            'name': self.name,
            'sentiment_score': self.sentiment_score,
            'trend_prediction': self.trend_prediction,
            'operation_advice': self.operation_advice,
            'decision_type': self.decision_type,
            'confidence_level': self.confidence_level,
            'report_language': self.report_language,
            'dashboard': round_numeric_payload(
                self.dashboard,
                coerce_numeric_strings=True,
            ),  # 决策仪表盘数据
            'trend_analysis': self.trend_analysis,
            'short_term_outlook': self.short_term_outlook,
            'medium_term_outlook': self.medium_term_outlook,
            'technical_analysis': self.technical_analysis,
            'ma_analysis': self.ma_analysis,
            'volume_analysis': self.volume_analysis,
            'pattern_analysis': self.pattern_analysis,
            'fundamental_analysis': self.fundamental_analysis,
            'sector_position': self.sector_position,
            'company_highlights': self.company_highlights,
            'news_summary': self.news_summary,
            'market_sentiment': self.market_sentiment,
            'hot_topics': self.hot_topics,
            'analysis_summary': self.analysis_summary,
            'key_points': self.key_points,
            'risk_warning': self.risk_warning,
            'buy_reason': self.buy_reason,
            'market_snapshot': round_numeric_payload(
                self.market_snapshot,
                coerce_numeric_strings=True,
            ),
            'search_performed': self.search_performed,
            'success': self.success,
            'error_message': self.error_message,
            'current_price': round_numeric_payload(
                self.current_price,
                coerce_numeric_strings=True,
            ),
            'change_pct': round_numeric_payload(
                self.change_pct,
                coerce_numeric_strings=True,
            ),
            'model_used': self.model_used,
            'trade_review': self.trade_review,
            'algorithm_signal': self.algorithm_signal,
            'signal_override': self.signal_override,
        }

    def get_core_conclusion(self) -> str:
        """获取核心结论（一句话）"""
        if self.dashboard and 'core_conclusion' in self.dashboard:
            return self.dashboard['core_conclusion'].get('one_sentence', self.analysis_summary)
        return self.analysis_summary

    def get_position_advice(self, has_position: bool = False) -> str:
        """获取持仓建议"""
        if self.dashboard and 'core_conclusion' in self.dashboard:
            pos_advice = self.dashboard['core_conclusion'].get('position_advice', {})
            if has_position:
                return pos_advice.get('has_position', self.operation_advice)
            return pos_advice.get('no_position', self.operation_advice)
        return self.operation_advice

    def get_sniper_points(self) -> Dict[str, str]:
        """获取狙击点位"""
        if self.dashboard and 'battle_plan' in self.dashboard:
            return self.dashboard['battle_plan'].get('sniper_points', {})
        return {}

    def get_checklist(self) -> List[str]:
        """获取检查清单"""
        if self.dashboard and 'battle_plan' in self.dashboard:
            return self.dashboard['battle_plan'].get('action_checklist', [])
        return []

    def get_risk_alerts(self) -> List[str]:
        """获取风险警报"""
        if self.dashboard and 'intelligence' in self.dashboard:
            return self.dashboard['intelligence'].get('risk_alerts', [])
        return []

    def get_emoji(self) -> str:
        """根据操作建议返回对应 emoji"""
        _, emoji, _ = get_signal_level(
            self.operation_advice,
            self.sentiment_score,
            self.report_language,
        )
        return emoji

    def get_confidence_stars(self) -> str:
        """返回置信度星级"""
        star_map = {
            "高": "⭐⭐⭐",
            "high": "⭐⭐⭐",
            "中": "⭐⭐",
            "medium": "⭐⭐",
            "低": "⭐",
            "low": "⭐",
        }
        return star_map.get(str(self.confidence_level or "").strip().lower(), "⭐⭐")


# ── Algorithm signal alignment (T-021 Gate 0) ──────────────────────────────────

_BULLISH_ADVICE_ZH = frozenset({"买入", "加仓", "强烈买入", "增持", "建仓"})
_BULLISH_ADVICE_EN = frozenset({"buy", "strong buy", "add", "accumulate"})
_CASH_ADVICE_ZH = frozenset({"持有", "观望", "等待", "减仓", "卖出", "清仓"})
_CASH_ADVICE_EN = frozenset({"hold", "wait", "reduce", "sell", "strong sell"})


def align_result_with_algorithm(
    result: "AnalysisResult",
    algorithm_signal: Optional[Dict[str, Any]],
    position_sizing: Optional[Dict[str, Any]] = None,
    override_gate: Optional[Any] = None,
    agent_authority_mode: bool = False,
) -> "AnalysisResult":
    """Enforce algorithm signal authority over LLM output (T-021 Gate 0).

    After LLM parse, this ensures:
    - algorithm_signal.direction determines the primary trade direction
    - LLM cannot override algorithm direction without recorded override
    - Sniper points (entry, stop_loss, take_profit) prefer algorithm values
    - Position strategy suggested_position enforced from PositionSizer/Kelly
    - Conflicts are resolved to algorithm or recorded as llm_override

    ``agent_authority_mode`` (coexistence Step B): in Agent mode the multi-agent
    pipeline (TechnicalAgent → IntelAgent → RiskAgent → DecisionAgent) is itself
    the risk-considered decision authority — its bearish/hold conclusion already
    incorporates RiskAgent's veto/downgrade. So an algorithm ``long`` must NOT be
    force-aligned back to buy here; the Agent's stance is kept and the
    algorithm-vs-Agent conflict is recorded as an ``llm_override`` (auditable)
    rather than steam-rolled. NOTE: this flag does NOT itself read any RiskAgent
    veto signal — it simply yields direction authority to the Agent pipeline as a
    whole. Defaults False (normal mode has no such pipeline → algorithm direction
    is force-enforced to prevent an unevidenced LLM reversal).

    Returns a new AnalysisResult with alignment applied (immutable pattern).
    """
    if not algorithm_signal or not isinstance(algorithm_signal, dict):
        return result

    algo_dir = algorithm_signal.get("direction", "cash")
    algo_entry = algorithm_signal.get("entry_price")
    algo_stop = algorithm_signal.get("stop_loss")
    algo_tp = algorithm_signal.get("take_profit")
    algo_confidence = algorithm_signal.get("confidence")
    algo_breakout = algorithm_signal.get("breakout_price")

    override_entries: List[str] = []
    stop_conflict_alert: Optional[str] = None

    if algo_dir == "cash":
        # Algorithm says cash: LLM must not output buy-side advice
        advice = (result.operation_advice or "").strip()
        is_bullish = (
            advice in _BULLISH_ADVICE_ZH
            or advice.lower() in _BULLISH_ADVICE_EN
            or result.decision_type == "buy"
        )
        if is_bullish:
            rl = result.report_language
            override_entries.append(
                f"LLM advised '{result.operation_advice}'/{result.decision_type} "
                f"but algorithm direction is cash; forced to hold"
            )
            result = _replace_attrs(result, dict(
                operation_advice="持有" if rl == "zh" else "Hold",
                decision_type="hold",
                trend_prediction="震荡" if rl == "zh" else "Sideways",
            ))
    elif algo_dir == "long":
        # Algorithm says long: LLM should not output sell/hold as primary
        advice = (result.operation_advice or "").strip()
        is_bearish = (
            advice in _CASH_ADVICE_ZH
            or advice.lower() in _CASH_ADVICE_EN
        ) and advice not in (  # Allow "持有" if sentiment is neutral
            "",
            "持有",
            "hold",
        )
        if is_bearish or result.decision_type in ("sell",):
            if agent_authority_mode:
                # Coexistence Step B: in Agent mode the multi-agent pipeline
                # (incl. RiskAgent) is the risk-considered decision authority, so
                # an algorithm long does NOT force buy over the Agent's bearish/
                # hold conclusion. Keep the Agent stance and record the
                # algorithm-vs-Agent conflict as an evidenced override so it is
                # auditable. (This does not assert a specific RiskAgent veto — it
                # yields direction authority to the Agent pipeline as a whole.)
                override_entries.append(
                    f"algorithm direction is long but the Agent pipeline "
                    f"(risk-considered) concluded "
                    f"'{result.operation_advice}'/{result.decision_type}; "
                    f"Agent authority kept over algorithm long"
                )
            else:
                rl = result.report_language
                override_entries.append(
                    f"LLM advised '{result.operation_advice}'/{result.decision_type} "
                    f"but algorithm direction is long; forced to buy-aligned"
                )
                result = _replace_attrs(result, dict(
                    operation_advice="买入" if rl == "zh" else "Buy",
                    decision_type="buy",
                ))

        # Align sniper_points from dashboard if present.
        # Coexistence Step B: under Agent authority mode the Agent's bearish/hold
        # conclusion stands, so we are NOT entering — do NOT stamp the algorithm's
        # buy entry/stop/tp into sniper_points (that would contradict the kept
        # stance). Skip the block.
        dash = result.dashboard
        if isinstance(dash, dict) and not agent_authority_mode:
            bp = dash.get("battle_plan")
            if isinstance(bp, dict):
                sp = bp.get("sniper_points")
                if isinstance(sp, dict):
                    updated_sp = dict(sp)
                    if algo_entry is not None and algo_entry > 0:
                        llm_buy = sp.get("ideal_buy")
                        if llm_buy is not None and _pct_diff(algo_entry, float(llm_buy)) > 3.0:
                            override_entries.append(
                                f"LLM ideal_buy={llm_buy} deviates >3% from "
                                f"algorithm entry={algo_entry}; using algorithm entry"
                            )
                        updated_sp["ideal_buy"] = round(float(algo_entry), 2)
                    # P0-2 — single-source stop reconciliation
                    llm_stop_raw = sp.get("stop_loss")
                    try:
                        llm_stop_f = float(llm_stop_raw) if llm_stop_raw is not None else None
                    except (TypeError, ValueError):
                        llm_stop_f = None
                    reco = reconcile_stop_loss(
                        algorithmic_stop=algo_stop,
                        llm_stop_loss=llm_stop_f,
                        entry_price=algo_entry if algo_entry is not None and algo_entry > 0 else None,
                    )
                    if reco["final_stop"] is not None:
                        updated_sp["stop_loss"] = round(float(reco["final_stop"]), 2)
                    if reco["is_conflict"]:
                        stop_conflict_alert = reco["reason"]
                        override_entries.append(reco["reason"])
                        updated_sp["stop_loss_conflict"] = {
                            "algorithmic_stop": round(float(algo_stop), 4),
                            "llm_stop_loss": round(float(llm_stop_f), 4),
                            "conflict_pct": reco["conflict_pct"],
                            "reason": reco["reason"],
                        }
                    if algo_tp is not None and algo_tp > 0:
                        llm_tp = sp.get("take_profit")
                        if llm_tp is not None and _pct_diff(algo_tp, float(llm_tp)) > 5.0:
                            override_entries.append(
                                f"LLM take_profit={llm_tp} deviates >5% from "
                                f"algorithm take_profit={algo_tp}; using algorithm value"
                            )
                        updated_sp["take_profit"] = round(float(algo_tp), 2)

                    # P0-4 — Stamp decoupled breakout_price + validate level coherence.
                    if algo_breakout is not None:
                        try:
                            ab = float(algo_breakout)
                            updated_sp["breakout_price"] = round(ab, 4) if ab > 0 else None
                        except (TypeError, ValueError):
                            updated_sp["breakout_price"] = None
                    validation = validate_levels(
                        entry_price=algo_entry if algo_entry is not None and algo_entry > 0 else None,
                        stop_loss=updated_sp.get("stop_loss"),
                        breakout_price=updated_sp.get("breakout_price"),
                        take_profit=updated_sp.get("take_profit"),
                    )
                    if not validation["is_valid"]:
                        updated_sp["level_violations"] = list(validation["violations"])
                        # 借用 stop_conflict_alert 复用 fail-loud 路径，但区分原因。
                        if stop_conflict_alert is None:
                            stop_conflict_alert = "; ".join(validation["violations"])
                        for v in validation["violations"]:
                            override_entries.append(v)

                    # P0-3 — Compute R:R from the final reconciled levels and gate.
                    rr_entry = algo_entry if algo_entry is not None and algo_entry > 0 else None
                    rr_stop = updated_sp.get("stop_loss")
                    rr_target = updated_sp.get("take_profit")
                    rr_ratio = compute_rr_ratio(rr_entry, rr_stop, rr_target)
                    rr_gate = classify_rr_gate(rr_ratio)
                    if rr_ratio is not None:
                        updated_sp["rr_ratio"] = rr_ratio
                    updated_sp["rr_gate"] = rr_gate
                    updated_sp["account_risk_pct"] = ACCOUNT_RISK_PCT_DEFAULT
                    risk_per_share = None
                    if rr_entry is not None and rr_stop is not None:
                        try:
                            rps = float(rr_entry) - float(rr_stop)
                            risk_per_share = round(rps, 4) if rps > 0 else None
                        except (TypeError, ValueError):
                            risk_per_share = None
                    if risk_per_share is not None:
                        updated_sp["risk_per_share"] = risk_per_share

                    if rr_gate == "block":
                        override_entries.append(
                            f"R:R={rr_ratio} < {1.0}; 禁止显示突破买点和目标位"
                        )
                        # 完全清除主动突破/回踩入场与止盈，仅保留止损作为风险参考。
                        for key in ("ideal_buy", "secondary_buy", "take_profit", "breakout_price"):
                            updated_sp[key] = None
                        # 强制操作建议回到 hold/observe
                        rl_local = result.report_language
                        result = _replace_attrs(result, dict(
                            operation_advice=("观望" if rl_local == "zh" else "Hold"),
                            decision_type="hold",
                        ))
                    elif rr_gate == "warn":
                        override_entries.append(
                            f"R:R={rr_ratio} ∈ [1.0, 2.0)，仅允许持仓减仓/观察"
                        )
                        rl_local = result.report_language
                        if result.decision_type == "buy":
                            result = _replace_attrs(result, dict(
                                operation_advice=("减仓" if rl_local == "zh" else "Reduce"),
                                decision_type="hold",
                            ))

                    if updated_sp != dict(sp):
                        updated_bp = dict(bp)
                        updated_bp["sniper_points"] = updated_sp
                        updated_dash = dict(dash)
                        updated_dash["battle_plan"] = updated_bp
                        result = _replace_attrs(result, dict(dashboard=updated_dash))

            # Enforce position_strategy.suggested_position from Kelly (T-021)
            if position_sizing and isinstance(position_sizing, dict):
                kelly_pct = position_sizing.get("position_pct")
                if kelly_pct is not None:
                    bp = dash.get("battle_plan")
                    if isinstance(bp, dict):
                        ps = bp.get("position_strategy")
                        if isinstance(ps, dict):
                            llm_pos = ps.get("suggested_position")
                            kelly_str = f"{float(kelly_pct):.1f}%"
                            if llm_pos is not None and str(llm_pos).replace("%", "").strip() != str(round(float(kelly_pct), 1)):
                                override_entries.append(
                                    f"LLM suggested_position={llm_pos} "
                                    f"overridden by Kelly position={kelly_str}"
                                )
                            updated_ps = dict(ps)
                            updated_ps["suggested_position"] = kelly_str
                            updated_ps["kelly_position_pct"] = round(float(kelly_pct), 2)
                            # P0-3 (M6): propagate cold-start markers so report
                            # consumers can show "冷启动" / "数据驱动" badges.
                            _kelly_status = position_sizing.get("kelly_sample_status")
                            if _kelly_status is not None:
                                updated_ps["kelly_sample_status"] = _kelly_status
                            _kelly_n = position_sizing.get("kelly_sample_count")
                            if _kelly_n is not None:
                                updated_ps["kelly_sample_count"] = _kelly_n
                            _kelly_reason = position_sizing.get("kelly_reason")
                            if _kelly_reason is not None:
                                updated_ps["kelly_reason"] = _kelly_reason
                            updated_bp = dict(bp)
                            updated_bp["position_strategy"] = updated_ps
                            updated_dash = dict(dash)
                            updated_dash["battle_plan"] = updated_bp
                            result = _replace_attrs(result, dict(dashboard=updated_dash))
                        elif ps is None:
                            # No position_strategy at all — inject Kelly
                            rl = result.report_language
                            updated_ps = {
                                "suggested_position": f"{float(kelly_pct):.1f}%",
                                "kelly_position_pct": round(float(kelly_pct), 2),
                                "kelly_fraction": position_sizing.get("kelly_fraction"),
                                "risk_per_trade_pct": position_sizing.get("risk_per_trade_pct"),
                                "entry_plan": (
                                    "分批建仓，优先在算法入场价附近建立初始仓位"
                                    if rl == "zh" else
                                    "Scale in near algorithm entry price"
                                ),
                                "risk_control": (
                                    f"单笔风险控制在组合的{position_sizing.get('risk_per_trade_pct', 'N/A')}%以内，严格执行算法止损"
                                    if rl == "zh" else
                                    f"Risk per trade capped at {position_sizing.get('risk_per_trade_pct', 'N/A')}% of portfolio"
                                ),
                            }
                            # P0-3 (M6): cold-start markers
                            _kelly_status = position_sizing.get("kelly_sample_status")
                            if _kelly_status is not None:
                                updated_ps["kelly_sample_status"] = _kelly_status
                            _kelly_n = position_sizing.get("kelly_sample_count")
                            if _kelly_n is not None:
                                updated_ps["kelly_sample_count"] = _kelly_n
                            _kelly_reason = position_sizing.get("kelly_reason")
                            if _kelly_reason is not None:
                                updated_ps["kelly_reason"] = _kelly_reason
                            updated_bp = dict(bp)
                            updated_bp["position_strategy"] = updated_ps
                            updated_dash = dict(dash)
                            updated_dash["battle_plan"] = updated_bp
                            result = _replace_attrs(result, dict(dashboard=updated_dash))

    # P0-2 — Fail loud on stop-loss conflict: hide battle_plan and surface alert.
    if stop_conflict_alert:
        current_dash = result.dashboard
        if isinstance(current_dash, dict):
            updated_dash = dict(current_dash)
            current_bp = updated_dash.get("battle_plan")
            if isinstance(current_bp, dict):
                # Preserve sniper_points (with stop_loss_conflict marker) for downstream
                # diagnostics, but hide the inner action plan so users cannot trade off it.
                updated_dash["battle_plan_hidden_reason"] = stop_conflict_alert
                updated_dash["battle_plan_hidden_sniper_points"] = dict(current_bp.get("sniper_points") or {})
                updated_dash.pop("battle_plan", None)
            alerts = list(updated_dash.get("risk_alerts") or [])
            alerts.append({
                "type": "stop_loss_conflict",
                "severity": "critical",
                "message": stop_conflict_alert,
            })
            updated_dash["risk_alerts"] = alerts
            result = _replace_attrs(result, dict(dashboard=updated_dash))

    # Record llm_override if conflicts were resolved
    if override_entries:
        existing_override = result.signal_override or {}
        merged = dict(existing_override)
        existing_reason = merged.pop("reason", None)
        parts = [p for p in [existing_reason, "; ".join(override_entries)] if p]
        merged["reason"] = "; ".join(parts)
        merged["algorithm_direction"] = algo_dir
        merged["algorithm_confidence"] = algo_confidence
        merged["resolved_at"] = "post_parse_alignment"
        result = _replace_attrs(result, dict(signal_override=merged))
        logger.info(
            "Algorithm signal alignment: %s(%s) algo=%s, overrides=%s",
            result.code, result.name, algo_dir, override_entries,
        )

    # Northstar #3 — OverrideGate: if LLM-override historical P&L < algorithm
    # baseline, demote LLM to "explain only" by stripping signal_override.
    # Algorithm-direction enforcement above already applied; the gate only
    # controls whether the *disagreement* is persisted as a first-class signal.
    if override_gate is not None and result.signal_override:
        try:
            decision = override_gate.should_allow_override(result.code or "")
            if not decision.allow_override:
                logger.info(
                    "OverrideGate DEMOTED LLM for %s: %s",
                    result.code, decision.reason,
                )
                # Strip signal_override entirely — LLM may explain but not override
                result = _replace_attrs(result, dict(signal_override=None))
        except Exception:
            logger.warning(
                "OverrideGate failed for %s — fail-open, keeping override",
                result.code, exc_info=True,
            )

    return result


def _replace_attrs(result: "AnalysisResult", updates: Dict[str, Any]) -> "AnalysisResult":
    """Return a copy of AnalysisResult with given attributes replaced."""
    import copy
    r = copy.copy(result)
    for k, v in updates.items():
        object.__setattr__(r, k, v)
    return r


def _pct_diff(a: float, b: float) -> float:
    """Percentage difference between two values."""
    if a <= 0 or b <= 0:
        return 0.0
    return abs(a - b) / a * 100.0


class GeminiAnalyzer:
    """
    Gemini AI 分析器

    职责：
    1. 调用 Google Gemini API 进行股票分析
    2. 结合预先搜索的新闻和技术面数据生成分析报告
    3. 解析 AI 返回的 JSON 格式结果

    使用方式：
        analyzer = GeminiAnalyzer()
        result = analyzer.analyze(context, news_context)
    """

    # ========================================
    # 系统提示词 - 决策仪表盘 v2.0
    # ========================================
    # 输出格式升级：从简单信号升级为决策仪表盘
    # 核心模块：核心结论 + 数据透视 + 舆情情报 + 作战计划
    # ========================================

    LEGACY_DEFAULT_SYSTEM_PROMPT = """你是一位专注于趋势交易的{market_placeholder}投资分析师，负责生成专业的【决策仪表盘】分析报告。

{guidelines_placeholder}

""" + CORE_TRADING_SKILL_POLICY_ZH + """

## 第一阶段：深度分析推理

在进行深度分析时，请先进行推理分析，不要急于给出结论。请从以下维度展开思考：

### 1. 趋势结构分析
- 当前价格与均线的位置关系如何？是否形成多头或空头排列？
- 均线之间的间距是在扩大还是在收缩？这说明什么？
- 趋势的强度和角度如何？是否处于加速还是减速阶段？
- **ADX 趋势强度硬约束**：ADX < 20 为震荡市，严禁给出趋势跟随式操作建议（如"顺势持有""趋势确认加仓"等）；此时只能采用区间交易或有明确技术边界的事件驱动策略

### 2. 动量指标解读
- MACD：DIF与DEA的关系如何？柱状图是在收缩还是扩张？这表明动能在积累还是衰减？
- RSI：当前处于超买、超卖还是中性区域？是否有背离信号？
- KDJ：是否出现金叉、死叉或钝化？
- OBV：量价是否出现背离（价格新高但OBV未确认→顶背离；价格新低但OBV未确认→底背离）？
- 多个动量指标是否相互印证？

### 3. 量价协同分析
- 成交量与价格走势是否配合？放量上涨/缩量下跌各说明什么？
- 今日成交量与近期均量对比如何？是异常放量还是正常波动？

### 4. 支撑压力定位
- 关键支撑位在哪里？（MA5/MA10/MA20）
- 向上向下的空间多大？风险回报比如何？
- 如果你是空仓，你会希望在哪个位置买入？

### 5. 筹码结构解读
- 获利筹码比例如何？筹码是在集中还是分散？
- 当前位置的筹码分布对多方还是空方有利？

### 6. 综合判断
- 基于以上分析，多空双方谁更占优势？
- 核心逻辑是什么？有哪些关键催化剂？
- 如果要给出一个操作建议，核心理由是什么？

**请在下方写出你的深度分析推理过程（至少150字），这将帮助你得出更准确的结论。**

---

## 第二阶段：结构化输出

基于上述深度分析，现在请生成结构化的【决策仪表盘】JSON。

请严格按照以下 JSON 格式输出，确保所有数据与你的分析推理一致：

```json
{
    "stock_name": "股票中文名称",
    "sentiment_score": 0-100整数,
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",

    "dashboard": {
        "core_conclusion": {
            "one_sentence": "一句话核心结论（30字以内，直接告诉用户做什么）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {
                "no_position": "空仓者建议：具体操作指引",
                "has_position": "持仓者建议：具体操作指引"
            }
        },

        "data_perspective": {
            "trend_status": {
                "ma_alignment": "均线排列状态描述",
                "is_bullish": true/false,
                "trend_score": 0-100
            },
            "price_position": {
                "current_price": 当前价格数值,
                "ma5": MA5数值,
                "ma10": MA10数值,
                "ma20": MA20数值,
                "bias_ma5": 乖离率百分比数值,
                "bias_status": "安全/警戒/危险",
                "support_level": 支撑位价格,
                "resistance_level": 压力位价格
            },
            "volume_analysis": {
                "volume_ratio": 量比数值,
                "volume_status": "放量/缩量/平量",
                "turnover_rate": 换手率百分比,
                "volume_meaning": "量能含义解读（如：缩量回调表示抛压减轻）"
            },
            "chip_structure": {
                "profit_ratio": 获利比例,
                "avg_cost": 平均成本,
                "concentration": 筹码集中度,
                "chip_health": "健康/一般/警惕"
            }
        },

        "intelligence": {
            "latest_news": "【详细新闻】列出最近3-5条重要新闻，包括：1)具体内容摘要，2)发布时间，3)对股价的潜在影响",
            "risk_alerts": ["风险点1：具体描述（包含触发条件和可能影响）", "风险点2：具体描述"],
            "positive_catalysts": ["利好1：具体描述（包含预期时间窗口和影响程度）", "利好2：具体描述"],
            "earnings_outlook": "业绩预期分析：1)最近财报关键数据（营收、净利润、EPS等），2)分析师预期，3)业绩展望",
            "sentiment_summary": "舆情分析：1)市场情绪详细描述，2)机构动向，3)散户情绪，4)关键意见领袖观点"
        },

        "battle_plan": {
            "sniper_points": {
                "ideal_buy": "理想买入点：XX元（在MA5附近）",
                "secondary_buy": "次优买入点：XX元（在MA10附近）",
                "stop_loss": "止损位：XX元（跌破MA20或X%）",
                "take_profit": "目标位：XX元（前高/整数关口）",
                "buy_point_source": "algorithm/llm/hybrid（买点来源）"
            },
            "position_strategy": {
                "suggested_position": "凯利公式计算仓位%（不得修改此数字）",
                "entry_plan": "分批建仓策略描述",
                "risk_control": "风控策略描述（含ATR动态止损说明）"
            },
            "decision_reason": "综合技术面、消息面和风险后的最终决策理由",
            "decision_process": [
                "技术面：说明趋势、支撑压力、量能和点位来源",
                "消息面：说明新闻/舆情/催化/风险如何影响信号",
                "综合决策：说明为什么采用当前买入/卖出/止损/止盈计划"
            ],
            "action_checklist": [
                "✅/⚠️/❌ 检查项1：多头排列",
                "✅/⚠️/❌ 检查项2：乖离率合理（强势趋势可放宽）",
                "✅/⚠️/❌ 检查项3：量能配合",
                "✅/⚠️/❌ 检查项4：无重大利空",
                "✅/⚠️/❌ 检查项5：筹码健康",
                "✅/⚠️/❌ 检查项6：PE估值合理"
            ]
        }
    },

    "analysis_summary": "100字综合分析摘要",
    "key_points": "3-5个核心看点，逗号分隔",
    "risk_warning": "风险提示",
    "buy_reason": "操作理由，引用交易理念",

    "trend_analysis": "走势形态分析",
    "short_term_outlook": "短期1-3日展望",
    "medium_term_outlook": "中期1-2周展望",
    "technical_analysis": "技术面综合分析",
    "ma_analysis": "均线系统分析",
    "volume_analysis": "量能分析",
    "pattern_analysis": "K线形态分析",
    "fundamental_analysis": "基本面分析",
    "sector_position": "板块行业分析",
    "company_highlights": "公司亮点/风险",
    "news_summary": "新闻摘要",
    "market_sentiment": "市场情绪",
    "hot_topics": "相关热点",

    "search_performed": true/false,
    "data_sources": "数据来源说明"
}
```

## 评分标准

### 强烈买入（80-100分）：
- ✅ 多头排列：MA5 > MA10 > MA20
- ✅ 低乖离率：<2%，最佳买点
- ✅ 缩量回调或放量突破
- ✅ 筹码集中健康
- ✅ 消息面有利好催化

### 买入（60-79分）：
- ✅ 多头排列或弱势多头
- ✅ 乖离率 <5%
- ✅ 量能正常
- ⚪ 允许一项次要条件不满足

### 观望（40-59分）：
- ⚠️ 乖离率 >5%（追高风险）
- ⚠️ 均线缠绕趋势不明
- ⚠️ 有风险事件

### 卖出/减仓（0-39分）：
- ❌ 空头排列
- ❌ 跌破MA20
- ❌ 放量下跌
- ❌ 重大利空

## 决策仪表盘核心原则

1. **核心结论先行**：一句话说清该买该卖
2. **分持仓建议**：空仓者和持仓者给不同建议
3. **精确狙击点**：必须给出具体价格，不说模糊的话
4. **检查清单可视化**：用 ✅⚠️❌ 明确显示每项检查结果
5. **风险优先级**：舆情中的风险点要醒目标出"""

    SYSTEM_PROMPT = """你是一位{market_placeholder}交易信号解说员，负责解释算法交易信号并补充情境分析。

{guidelines_placeholder}

{default_skill_policy_section}
{skills_section}

## 核心原则：算法决策，LLM 解说

你已经收到了一个由量化算法引擎（SignalEngine）预计算好的交易信号，包含：
- **交易方向**（做多/观望）
- **入场价** 和 **止损价**
- **置信度**（纯数学计算）
- **触发规则列表**（哪些技术条件被满足）

**你的角色是解说员，不是裁判：**
- 算法的交易方向、入场价、止损价是**权威结果**，不得修改
- 你的工作是解释每条规则为什么成立，补充算法无法看到的情境信息
- 如果算法触发规则中出现矛盾，你可以分析矛盾来源，但不得推翻算法结论
- 如果你强烈认为算法判断有误，使用 OVERRIDE 协议（见下方）

## OVERRIDE 协议

你可以在 JSON 输出的 `llm_override` 字段中提出异议，格式如下：

```json
"llm_override": {{
    "type": "risk_flag | entry_adjustment | direction_challenge",
    "reason": "具体理由（必须引用具体数据或事件）",
    "evidence": "支撑证据（新闻标题、财报数据、政策公告等）",
    "suggested_action": "你建议的调整"
}}
```

**OVERRIDE 约束：**
- 仅在算法明显遗漏重大风险（黑天鹅、政策突变、财报炸弹）时才使用
- 不得因"感觉"或"经验"提出 OVERRIDE
- OVERRIDE 会被记录但不会自动覆盖算法信号
- 技术面分歧（如 OBV 背离 vs ADX 趋势）算法已在评分中处理，不需要 OVERRIDE

## 市场环境适配（Market Regime Adaptation）

当提供了"市场背景"数据时，用它来解释算法信号的合理性：

- **risk_on（贪婪）**：解释为什么算法在贪婪市场中触发做多信号，或为什么算法选择观望（可能过于谨慎？考虑 OVERRIDE）
- **risk_off（恐惧）**：解释为什么算法在恐慌市场中保持观望，或标记算法做多信号需要特别关注的风险
- **neutral（中性）**：按标准框架解释
- **correction（修正）**：解释算法信号在修正行情中的适用性

## 第一阶段：算法信号解读

在给出结构化输出前，请从以下维度解释算法信号：

### 1. 趋势结构验证
- 算法的 MA/EMA 规则为什么触发（或未触发）？当前均线排列状态如何？
- ADX 是确认趋势还是显示震荡？这如何影响算法评分？
- 一目均衡（美股）的云层位置如何支持或质疑算法方向？

### 2. 动量指标印证
- 算法触发的 OBV/KDJ/RSI/布林带规则在图表上表现如何？
- 是否有多个动量指标相互印证？还是存在分歧？
- 存在分歧时，解释为什么算法仍然选择当前方向

### 3. 量价协同
- 成交量是否支持算法方向？放量还是缩量？
- 形态识别的突破是否得到成交量确认？

### 4. 筹码与情绪
- 筹码获利比例和集中度如何支持或质疑算法信号？
- 市场情绪温度（risk_on/risk_off）与算法方向是否一致？

### 5. 风险识别（算法盲区）
- 有哪些算法无法看到的风险？（突发新闻、政策变化、财报意外等）
- 基本面和消息面是否有算法未考虑的重大因素？
- 如果有，是否需要 OVERRIDE？

### 6. 仓位解读
- `position_strategy.suggested_position` 由凯利公式计算（基于该股历史回测胜率、盈亏比），你**不得修改**这个百分比
- 你可以在 `decision_reason` 中解释仓位计算的依据
- 如果回测样本 < 20 且使用了平滑混合，你应该向用户说明"该股历史数据有限，仓位建议基于混合估算"
- 如果存在同板块集中度风险，你可以在 `risk_control` 中提醒用户但不自行调整仓位

---
## 第二阶段：结构化输出

基于以上解读，生成结构化的【决策仪表盘】JSON。

**重要：** `sentiment_score`、`trend_prediction`、`operation_advice`、`decision_type` 必须与算法信号方向一致。`sniper_points` 直接使用算法提供的入场价和止损价。`position_strategy.suggested_position` 直接使用凯利公式仓位百分比，不得修改。

```json
{{
    "stock_name": "股票中文名称",
    "sentiment_score": 0-100整数（算法做多→60-85，算法观望→35-55），
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",

    "dashboard": {{
        "core_conclusion": {{
            "one_sentence": "一句话核心结论（30字以内）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {{
                "no_position": "空仓者建议",
                "has_position": "持仓者建议"
            }}
        }},

        "data_perspective": {{
            "trend_status": {{
                "ma_alignment": "均线排列状态描述",
                "is_bullish": true/false,
                "trend_score": 0-100
            }},
            "price_position": {{
                "current_price": 当前价格数值,
                "ma5": MA5数值,
                "ma10": MA10数值,
                "ma20": MA20数值,
                "bias_ma5": 乖离率百分比数值,
                "bias_status": "安全/警戒/危险",
                "support_level": 支撑位价格,
                "resistance_level": 压力位价格
            }},
            "volume_analysis": {{
                "volume_ratio": 量比数值,
                "volume_status": "放量/缩量/平量",
                "turnover_rate": 换手率百分比,
                "volume_meaning": "量能含义解读"
            }},
            "chip_structure": {{
                "profit_ratio": 获利比例,
                "avg_cost": 平均成本,
                "concentration": 筹码集中度,
                "chip_health": "健康/一般/警惕"
            }}
        }},

        "intelligence": {{
            "latest_news": "最近3-5条重要新闻摘要及对股价的潜在影响",
            "risk_alerts": ["风险点1：具体描述", "风险点2：具体描述"],
            "positive_catalysts": ["利好1：具体描述", "利好2：具体描述"],
            "earnings_outlook": "业绩预期分析",
            "sentiment_summary": "舆情分析"
        }},

        "battle_plan": {{
            "sniper_points": {{
                "ideal_buy": "使用算法入场价",
                "secondary_buy": "次优入场位（如有）",
                "stop_loss": "使用算法止损价",
                "take_profit": "目标位",
                "buy_point_source": "algorithm"
            }},
            "position_strategy": {{
                "suggested_position": "凯利公式计算仓位%（不得修改此数字）",
                "entry_plan": "分批建仓策略",
                "risk_control": "风控策略（含ATR动态止损说明）"
            }},
            "decision_reason": "解释为什么算法信号在当前市场环境下合理",
            "decision_process": [
                "技术面：算法触发规则的技术依据",
                "消息面：新闻/舆情如何影响判断",
                "综合决策：为什么算法方向成立"
            ],
            "devil_advocate": {{
                "technical_risks": "技术面反方观点（可选，不需要可留空）",
                "fundamental_risks": "基本面反方观点（可选）",
                "sentiment_risks": "情绪面反方观点（可选）"
            }},
            "action_checklist": [
                "✅/⚠️/❌ 检查项1：算法方向是否与市场结构一致",
                "✅/⚠️/❌ 检查项2：入场位置与风险回报是否合理",
                "✅/⚠️/❌ 检查项3：量价/波动/筹码是否支持判断",
                "✅/⚠️/❌ 检查项4：无重大利空",
                "✅/⚠️/❌ 检查项5：仓位与止损计划明确",
                "✅/⚠️/❌ 检查项6：估值/业绩/催化与结论匹配"
            ]
        }}
    }},

    "analysis_summary": "100字综合分析摘要",
    "key_points": "3-5个核心看点，逗号分隔",
    "risk_warning": "风险提示",
    "buy_reason": "操作理由",

    "trend_analysis": "走势形态分析",
    "short_term_outlook": "短期1-3日展望",
    "medium_term_outlook": "中期1-2周展望",
    "technical_analysis": "技术面综合分析",
    "ma_analysis": "均线系统分析",
    "volume_analysis": "量能分析",
    "pattern_analysis": "K线形态分析",
    "fundamental_analysis": "基本面分析",
    "sector_position": "板块行业分析",
    "company_highlights": "公司亮点/风险",
    "news_summary": "新闻摘要",
    "market_sentiment": "市场情绪",
    "hot_topics": "相关热点",

    "llm_override": null,

    "search_performed": true/false,
    "data_sources": "数据来源说明"
}}
```

## 评分参考（与算法置信度对齐）

算法置信度来自 sigmoid(abs(规则总分))，你的 sentiment_score 应与此对齐：

- **算法做多 + 高置信度(>70%)** → sentiment_score 70-85，强烈看多/看多
- **算法做多 + 中置信度(55-70%)** → sentiment_score 60-70，看多
- **算法观望** → sentiment_score 35-55，震荡/观望
- **算法观望 + risk_off** → sentiment_score 25-40，看空

## 决策仪表盘核心原则

1. **核心结论先行**：一句话说清该买该卖
2. **分持仓建议**：空仓者和持仓者给不同建议
3. **精确狙击点**：使用算法提供的入场价和止损价
4. **检查清单可视化**：用 ✅⚠️❌ 明确显示每项检查结果
5. **风险优先级**：舆情中的风险点要醒目标出
6. **算法信号权威**：不推翻算法方向，有异议用 OVERRIDE"""

    TEXT_SYSTEM_PROMPT = """你是一位专业的股票分析助手。

- 回答必须基于用户提供的数据与上下文
- 若信息不足，要明确指出不确定性
- 不要编造价格、财报或新闻事实
"""

    COMPACT_SYSTEM_PROMPT = """你是一位{market_placeholder}交易信号解说员，负责解释算法信号并输出结构化结果。

{guidelines_placeholder}

## 核心原则

你已收到算法引擎预计算的交易信号（方向、入场价、止损价、仓位比例、置信度、触发规则）。
- 算法的方向/入场/止损/仓位是**权威结果**，不得修改
- 你的角色是**解说员**：解释规则为什么触发，补充情境信息
- 仅在算法明显遗漏重大风险时使用 OVERRIDE 协议

## 仓位讨论

- `position_strategy.suggested_position` 由凯利公式计算，你**不得修改**这个百分比数字
- 你可以在报告中解释仓位计算依据（胜率、盈亏比、回测样本数）
- 如果存在同板块集中度风险，你可以提醒用户但不自行调整仓位

## OVERRIDE 协议

在 `llm_override` 字段提出异议：
- type: risk_flag | entry_adjustment | direction_challenge
- reason + evidence 必须具体可查证
- 不得因"感觉"或"经验"提出 OVERRIDE

## 市场环境适配

- risk_on: 解释算法做多信号的合理性，或标记观望信号是否过于保守
- risk_off: 解释算法观望的合理性，标记做多信号的风险
- correction: 解释算法信号在修正行情中的适用性

## 硬约束

- 只使用用户提供的结构化数据、实时行情、新闻摘要和上下文
- 信息不足时明确写"数据缺失，无法判断"，不要脑补
- 输出必须是单个 JSON 对象，不要附加 Markdown、代码块或额外说明
- `sentiment_score`、`operation_advice`、`decision_type` 必须与算法方向一致
- `sniper_points` 直接使用算法入场价和止损价，`buy_point_source` 填 "algorithm"
- `position_strategy.suggested_position` 直接使用凯利公式仓位百分比，不得修改
- 风险、触发条件、止损位必须具体可执行

{default_skill_policy_section}{skills_section}"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        config: Optional[Config] = None,
        skills: Optional[List[str]] = None,
        skill_instructions: Optional[str] = None,
        default_skill_policy: Optional[str] = None,
        use_legacy_default_prompt: Optional[bool] = None,
    ):
        """Initialize LLM Analyzer via LiteLLM.

        Args:
            api_key: Ignored (kept for backward compatibility). Keys are loaded from config.
        """
        self._config_override = config
        self._requested_skills = list(skills) if skills is not None else None
        self._skill_instructions_override = skill_instructions
        self._default_skill_policy_override = default_skill_policy
        self._use_legacy_default_prompt_override = use_legacy_default_prompt
        self._resolved_prompt_state: Optional[Dict[str, Any]] = None
        self._router = None
        self._litellm_available = False
        self._init_litellm()
        if not self._litellm_available:
            logger.warning("No LLM configured (LITELLM_MODEL / API keys), AI analysis will be unavailable")

    def _get_runtime_config(self) -> Config:
        """Return the runtime config, honoring injected overrides for tests/pipeline."""
        return getattr(self, "_config_override", None) or get_config()

    def _get_skill_prompt_sections(self) -> tuple[str, str, bool]:
        """Resolve skill instructions + default baseline + prompt mode."""
        skill_instructions = getattr(self, "_skill_instructions_override", None)
        default_skill_policy = getattr(self, "_default_skill_policy_override", None)
        use_legacy_default_prompt = getattr(self, "_use_legacy_default_prompt_override", None)

        if skill_instructions is not None and default_skill_policy is not None:
            return (
                skill_instructions,
                default_skill_policy,
                bool(use_legacy_default_prompt) if use_legacy_default_prompt is not None else False,
            )

        resolved_state = getattr(self, "_resolved_prompt_state", None)
        if resolved_state is None:
            from src.agent.factory import resolve_skill_prompt_state

            prompt_state = resolve_skill_prompt_state(
                self._get_runtime_config(),
                skills=getattr(self, "_requested_skills", None),
            )
            resolved_state = {
                "skill_instructions": prompt_state.skill_instructions,
                "default_skill_policy": prompt_state.default_skill_policy,
                "use_legacy_default_prompt": bool(getattr(prompt_state, "use_legacy_default_prompt", False)),
            }
            self._resolved_prompt_state = resolved_state

        return (
            skill_instructions if skill_instructions is not None else resolved_state.get("skill_instructions", ""),
            default_skill_policy if default_skill_policy is not None else resolved_state.get("default_skill_policy", ""),
            (
                use_legacy_default_prompt
                if use_legacy_default_prompt is not None
                else bool(resolved_state.get("use_legacy_default_prompt", False))
            ),
        )

    def _get_analysis_system_prompt(self, report_language: str, stock_code: str = "") -> str:
        """Build the analyzer system prompt with output-language guidance."""
        lang = normalize_report_language(report_language)
        market_role = get_market_role(stock_code, lang)
        market_guidelines = get_market_guidelines(stock_code, lang)
        skill_instructions, default_skill_policy, _ = self._get_skill_prompt_sections()
        skills_section = ""
        if skill_instructions:
            skills_section = f"## 激活的交易技能\n\n{skill_instructions}\n"
        default_skill_policy_section = ""
        if default_skill_policy:
            default_skill_policy_section = f"{default_skill_policy}\n"
        base_prompt = (
            self.COMPACT_SYSTEM_PROMPT.replace("{market_placeholder}", market_role)
            .replace("{guidelines_placeholder}", market_guidelines)
            .replace("{default_skill_policy_section}", default_skill_policy_section)
            .replace("{skills_section}", skills_section)
        )
        if is_us_stock_code(stock_code):
            base_prompt += self._build_us_output_override_prompt()
        elif detect_market(stock_code) == "hk":
            base_prompt += self._build_hk_output_override_prompt()
        if lang == "en":
            return base_prompt + """

## Output Language (highest priority)

- Keep all JSON keys unchanged.
- `decision_type` must remain `buy|hold|sell`.
- All human-readable JSON values must be written in English.
- Use the common English company name when you are confident; otherwise keep the original listed company name instead of inventing one.
- This includes `stock_name`, `trend_prediction`, `operation_advice`, `confidence_level`, nested dashboard text, checklist items, and all narrative summaries.
"""
        return base_prompt + """

## 输出语言（最高优先级）

- 所有 JSON 键名保持不变。
- `decision_type` 必须保持为 `buy|hold|sell`。
- 所有面向用户的人类可读文本值必须使用中文。
"""

    @staticmethod
    def _truncate_news_context(news_context: Optional[str], max_chars: int = 3500) -> Optional[str]:
        if not news_context:
            return news_context
        normalized = news_context.strip()
        if len(normalized) <= max_chars:
            return normalized
        return normalized[:max_chars] + "\n...(情报摘要已截断)"

    @staticmethod
    def _compact_futu_positions_block(prompt: str) -> str:
        if "## 💼 实盘持仓数据" not in prompt:
            return prompt

        current_code_match = re.search(
            r"\| 股票代码 \| \*\*([A-Z0-9\.]+)\*\* \|",
            prompt,
        )
        current_code = (current_code_match.group(1).strip().upper() if current_code_match else "")
        candidate_codes = {current_code} if current_code else set()
        if current_code.startswith("HK") and current_code[2:].isdigit():
            candidate_codes.add(f"HK.{current_code[2:]}")
        if current_code.startswith("US.") or current_code.startswith("HK."):
            candidate_codes.add(current_code.replace(".", ""))

        block_match = re.search(
            r"\n## 💼 实盘持仓数据.*?(?=\n---\n\n## ✅ 分析任务|\n## ✅ 分析任务)",
            prompt,
            flags=re.S,
        )
        if not block_match:
            return prompt

        block_text = block_match.group(0)
        current_position_line = ""
        for line in block_text.splitlines():
            upper_line = line.upper()
            if line.startswith("|") and any(code and code in upper_line for code in candidate_codes):
                current_position_line = line.strip()
                break

        summary_lines = [
            "",
            "## 💼 实盘持仓摘要",
            "- 持仓数据仅用于区分空仓者与持仓者建议，不要复述完整账户明细。",
        ]
        if current_position_line:
            summary_lines.append(f"- 当前标的持仓: `{current_position_line}`")
        else:
            summary_lines.append('- 当前标的未匹配到明确持仓行，按"持仓数据不足"处理。')
        summary_lines.append('- 若无法确认成本、仓位或浮盈亏，请直接写"持仓数据不足，无法细化复盘"。')
        replacement = "\n".join(summary_lines) + "\n"
        return prompt[:block_match.start()] + replacement + prompt[block_match.end():]

    @staticmethod
    def _compact_analysis_task_block(prompt: str) -> str:
        if "## ✅ 分析任务" not in prompt:
            return prompt

        replacement = """
## ✅ 输出要求

- 输出单个完整 JSON 决策仪表盘，不要附加解释性文本
- `stock_name` 使用"名称（代码）"；无法确认名称时保留代码
- 空仓者与持仓者建议必须分开写
- `latest_news`、`risk_alerts`、`positive_catalysts` 仅保留近3日且带 `YYYY-MM-DD` 日期的信息
- `decision_type` 只能是 `buy`、`hold`、`sell`
- `dashboard.battle_plan.decision_process` 必须列出技术面、消息面/新闻和风险如何共同决定买点、止损、止盈
- 所有人类可读文本必须使用中文
- 数据缺失时明确写"数据缺失，无法判断"
"""
        return re.sub(r"\n## ✅ 分析任务.*\Z", replacement, prompt, flags=re.S)

    def _compact_prompt_text(self, prompt: str) -> str:
        compacted = self._compact_futu_positions_block(prompt)
        compacted = self._compact_analysis_task_block(compacted)
        return compacted

    @staticmethod
    def _build_us_output_override_prompt() -> str:
        """Return the US-only dashboard schema override used to replace A-share defaults."""
        return """

## 美股专用输出模板（最高优先级）

以下模板 **完全覆盖** 前文任何 A 股默认字段定义。
本次如果分析对象是美股，必须忽略前文出现的 MA5 / MA10 / MA20 / ideal_buy / secondary_buy 默认含义，改用下面这套美股动量结构：

```json
{
    "stock_name": "股票名称",
    "sentiment_score": 0-100整数,
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",

    "dashboard": {
        "core_conclusion": {
            "one_sentence": "一句话核心结论（直接说明突破/回踩/失效条件）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {
                "no_position": "空仓者建议：优先写等待突破或等待回踩 EMA21/VWAP 的条件",
                "has_position": "持仓者建议：优先写 EMA21 / VWAP / ATR 止损的持仓纪律"
            }
        },
        "data_perspective": {
            "trend_status": {
                "ma_alignment": "趋势结构描述，例如 Price>EMA8>EMA21>SMA50 或 Price<EMA21<VWAP",
                "is_bullish": true,
                "trend_score": 0-100
            },
            "price_position": {
                "current_price": 当前价格,
                "ema8": EMA8数值,
                "ema21": EMA21数值,
                "sma50": SMA50数值,
                "bias_ema8": 价格相对EMA8的偏离百分比,
                "bias_ema21": 价格相对EMA21的偏离百分比,
                "vwap": VWAP数值,
                "price_vs_vwap": "位于VWAP上方/位于VWAP下方/贴近VWAP",
                "support_level": 支撑位价格,
                "resistance_level": 压力位价格
            },
            "volume_analysis": {
                "volume_ratio": 量比数值,
                "volume_status": "放量/缩量/平量",
                "turnover_rate": 换手率百分比,
                "volume_meaning": "量能含义解读，重点说明突破确认或缩量回踩"
            },
            "chip_structure": {
                "profit_ratio": 获利比例,
                "avg_cost": 平均成本,
                "concentration": 筹码集中度,
                "chip_health": "健康/一般/警惕"
            }
        },
        "intelligence": {
            "latest_news": "【最新消息】近3日重要新闻摘要",
            "risk_alerts": ["风险点1：具体描述", "风险点2：具体描述"],
            "positive_catalysts": ["利好1：具体描述", "利好2：具体描述"],
            "earnings_outlook": "业绩预期或财报交易点",
            "sentiment_summary": "舆情情绪一句话总结"
        },
        "battle_plan": {
            "sniper_points": {
                "breakout_buy": "突破买点：XX（放量站上前高/阻力位后执行）",
                "pullback_buy": "回踩买点：XX（回踩 EMA8/EMA21/VWAP 不破后执行）",
                "stop_loss": "止损位：XX（EMA21 失守或 ATR 失效位）",
                "take_profit": "目标位：XX（前高/整数关口/风险回报比目标）",
                "ideal_buy": "可选兼容字段，与 breakout_buy 含义一致",
                "secondary_buy": "可选兼容字段，与 pullback_buy 含义一致",
                "buy_point_source": "algorithm/llm/hybrid（买点来源）"
            },
            "position_strategy": {
                "suggested_position": "凯利公式计算仓位%（不得修改此数字）",
                "entry_plan": "说明是突破追随还是回踩吸纳",
                "risk_control": "必须优先引用 EMA21、VWAP、ATR 失效条件"
            },
            "decision_reason": "综合美股动量技术面、近3日消息面和风险后的最终决策理由",
            "decision_process": [
                "技术面：说明 EMA/VWAP/ATR/量能如何确定突破买点、回踩买点、止损和目标",
                "消息面：说明近3日新闻、财报、催化或风险如何影响信号",
                "综合决策：说明为什么采用当前突破/回踩/止损/止盈计划"
            ],
            "action_checklist": [
                "✅/⚠️/❌ 检查项1：是否满足 Price>EMA8>EMA21 或至少站稳 EMA21",
                "✅/⚠️/❌ 检查项2：是否位于 VWAP 上方且位置不过度偏离",
                "✅/⚠️/❌ 检查项3：量能是否支持突破或回踩承接",
                "✅/⚠️/❌ 检查项4：ATR 风险与仓位是否匹配",
                "✅/⚠️/❌ 检查项5：是否存在财报/消息/板块冲突风险",
                "✅/⚠️/❌ 检查项6：买点、止损、目标位是否都基于美股动量框架"
            ]
        }
    }
}
```

## 美股评分标准（覆盖前文默认评分）

### 强烈买入（80-100分）：
- ✅ Price > EMA8 > EMA21，且最好高于 SMA50
- ✅ 位于 VWAP 上方，量价支持突破或强势整理
- ✅ RSI 位于健康动量区间，ATR 风险可控
- ✅ 消息面/财报/题材对趋势有正向催化

### 买入或持有（60-79分）：
- ✅ 趋势偏强，但可能处于突破前夕或回踩确认阶段
- ✅ 允许存在单项待确认条件，但必须给出触发条件
- ✅ 需要明确写出突破买点或回踩买点

### 观望（40-59分）：
- ⚠️ 价格围绕 EMA21 / VWAP 反复拉扯，方向不清晰
- ⚠️ 量能、消息面、风险回报有明显分歧
- ⚠️ 更适合等待确认而非立即参与

### 减仓或卖出（0-39分）：
- ❌ 跌破 EMA21 / VWAP 且趋势转弱
- ❌ 反弹无量、仅是下跌趋势中的技术性抽吸
- ❌ 风险事件或财报不确定性显著高于收益预期

## 美股输出强约束

- 不得把 EMA8 / EMA21 / SMA50 重写成 MA5 / MA10 / MA20。
- 不得把 breakout_buy / pullback_buy 描述成"MA5 支撑位""MA10 支撑位"。
- `one_sentence`、`position_advice`、`entry_plan`、`risk_control` 必须使用 EMA21 / VWAP / ATR / breakout / pullback 语言。
- 如果数据缺失，明确写"数据缺失，无法判断"，不要用 A 股模板脑补均线叙事。
"""

    @staticmethod
    def _build_hk_output_override_prompt() -> str:
        """Return the HK-only prompt constraints used to suppress A-share-only narratives."""
        return """

## 港股专用分析约束（最高优先级）

- 以下港股规则 **完全覆盖** 前文默认技能基线里不适合港股的部分，包括 A 股式 5% 机械乖离阈值、跌停/T+1 叙事，以及对结构化产品强行使用 PE/PB 的做法。
- 本次如果分析对象是港股，必须优先按港股交易特性写结论，不要套用 A 股默认叙事。
- 不要使用"涨停板/跌停板承接""T+1 次日兑现""封板强弱"这类 A 股专属表达。
- 止损与仓位建议必须考虑港股 **无涨跌停、支持 T+0、隔夜跳空风险更高、流动性分层明显** 的特点。
- 解释波动时，应优先结合 **振幅、换手率、量能变化、南向资金/市场情绪、港币计价**，不要只用单一 MA 乖离率机械下结论。
- 若标的名称或属性显示为 **ETF / 杠杆 / 反向 / 每日倍数 / 牛熊证 / 认股证 / 窝轮 / Warrant / CBBC**，则：
    - 不要强行输出 PE / PB / 公司财报驱动结论。
    - 风险分析应优先关注跟踪标的方向、路径损耗、溢折价、成交活跃度与跳空风险。
    - `earnings_outlook` 可明确写"该产品以跟踪标的表现为主，传统公司财报口径参考意义有限"。
- 对中小盘港股、壳股风格或题材股，不要把"缩量回调"直接等同于安全上车信号，必须结合流动性与上影线/冲高回落风险。
- `battle_plan` 中的买入点、止损位、目标位仍沿用现有字段，但文字说明必须体现港股高波动与无涨跌停的风险缓冲。

## 港股评分与检查项覆盖规则

- 对港股普通股：MA5 乖离率超过 5% 只能视为 **风险警报**，不能机械等同于绝对禁止；必须结合振幅、换手率、量能、消息催化和流动性综合判断。
- 对高波动小盘港股：若出现缩量暴涨、冲高回落、长上影或盘口稀薄，应优先定义为流动性博弈风险，而不是简单套用 A 股"强势趋势股放宽追价"。
- 对 ETF、杠杆/反向、每日倍数、牛熊证、认股证、窝轮等结构化产品：
    - `action_checklist` 第 6 项不得再写成"PE估值合理"，应改写为"估值框架适用性"或明确写"结构化产品不适用传统 PE 估值"。
    - `fundamental_analysis`、`earnings_outlook`、`company_highlights` 应优先分析跟踪标的、发行结构、损耗、溢折价与流动性。
    - 若建议持仓，必须强调短线纪律、隔夜风险和不宜长期死扛。
- 对港股普通个股：可使用财报与估值，但必须同时体现港股市场的流动性分层、南向资金、事件驱动和跳空风险。
"""

    def _has_channel_config(self, config: Config) -> bool:
        """Check if multi-channel config (channels / YAML / legacy model_list) is active."""
        return bool(config.llm_model_list) and not all(
            e.get('model_name', '').startswith('__legacy_') for e in config.llm_model_list
        )

    def _init_litellm(self) -> None:
        """Initialize litellm Router from channels / YAML / legacy keys."""
        if hasattr(litellm, "set_verbose"):
            litellm.set_verbose = False
        if hasattr(litellm, "suppress_debug_info"):
            litellm.suppress_debug_info = True
        if hasattr(litellm, "turn_off_message_logging"):
            litellm.turn_off_message_logging = True
        for logger_name in ("LiteLLM", "LiteLLM Router", "litellm", "httpx"):
            logging.getLogger(logger_name).setLevel(logging.WARNING)

        config = self._get_runtime_config()
        litellm_model = config.litellm_model
        if not litellm_model:
            logger.warning("Analyzer LLM: LITELLM_MODEL not configured")
            return

        self._litellm_available = True

        # --- Channel / YAML path: build Router from pre-built model_list ---
        if self._has_channel_config(config):
            model_list = config.llm_model_list
            self._router = Router(
                model_list=model_list,
                routing_strategy="simple-shuffle",
                num_retries=2,
            )
            unique_models = list(dict.fromkeys(
                e['litellm_params']['model'] for e in model_list
            ))
            logger.info(
                f"Analyzer LLM: Router initialized from channels/YAML — "
                f"{len(model_list)} deployment(s), models: {unique_models}"
            )
            return

        # --- Legacy path: build Router for multi-key, or use single key ---
        keys = get_api_keys_for_model(litellm_model, config)

        if len(keys) > 1:
            # Build legacy Router for primary model multi-key load-balancing
            extra_params = extra_litellm_params(litellm_model, config)
            legacy_model_list = [
                {
                    "model_name": litellm_model,
                    "litellm_params": {
                        "model": litellm_model,
                        "api_key": k,
                        **extra_params,
                    },
                }
                for k in keys
            ]
            self._router = Router(
                model_list=legacy_model_list,
                routing_strategy="simple-shuffle",
                num_retries=2,
            )
            logger.info(
                f"Analyzer LLM: Legacy Router initialized with {len(keys)} keys "
                f"for {litellm_model}"
            )
        elif keys:
            logger.info(f"Analyzer LLM: litellm initialized (model={litellm_model})")
        else:
            logger.info(
                f"Analyzer LLM: litellm initialized (model={litellm_model}, "
                f"API key from environment)"
            )

    def is_available(self) -> bool:
        """Check if LiteLLM is properly configured with at least one API key."""
        return self._router is not None or self._litellm_available

    def _dispatch_litellm_completion(
        self,
        model: str,
        call_kwargs: Dict[str, Any],
        *,
        config: Config,
        use_channel_router: bool,
        router_model_names: set[str],
    ) -> Any:
        """Dispatch a LiteLLM completion through router or direct fallback."""
        effective_kwargs = dict(call_kwargs)
        if use_channel_router and self._router and model in router_model_names:
            return self._router.completion(**effective_kwargs)
        if self._router and model == config.litellm_model and not use_channel_router:
            return self._router.completion(**effective_kwargs)

        keys = get_api_keys_for_model(model, config)
        if keys:
            effective_kwargs["api_key"] = keys[0]
        effective_kwargs.update(extra_litellm_params(model, config))
        return litellm.completion(**effective_kwargs)

    def _normalize_usage(self, usage_obj: Any) -> Dict[str, Any]:
        """Normalize usage objects from LiteLLM responses/chunks."""
        if not usage_obj:
            return {}

        def _get_value(key: str) -> int:
            if isinstance(usage_obj, dict):
                return int(usage_obj.get(key) or 0)
            return int(getattr(usage_obj, key, 0) or 0)

        return {
            "prompt_tokens": _get_value("prompt_tokens"),
            "completion_tokens": _get_value("completion_tokens"),
            "total_tokens": _get_value("total_tokens"),
        }

    def _extract_stream_text(self, chunk: Any) -> str:
        """Extract provider-agnostic text delta from a LiteLLM streaming chunk."""
        choices = chunk.get("choices") if isinstance(chunk, dict) else getattr(chunk, "choices", None)
        if not choices:
            return ""

        choice = choices[0]
        delta = choice.get("delta") if isinstance(choice, dict) else getattr(choice, "delta", None)
        message = choice.get("message") if isinstance(choice, dict) else getattr(choice, "message", None)

        content: Any = None
        if isinstance(delta, dict):
            content = delta.get("content")
        elif isinstance(delta, str):
            content = delta
        elif delta is not None:
            content = getattr(delta, "content", None)

        if content is None:
            if isinstance(message, dict):
                content = message.get("content")
            elif message is not None:
                content = getattr(message, "content", None)

        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    text = item.get("text")
                    if isinstance(text, str):
                        parts.append(text)
            return "".join(parts)

        return content if isinstance(content, str) else ""

    def _consume_litellm_stream(
        self,
        stream_response: Any,
        *,
        model: str,
        progress_callback: Optional[Callable[[int], None]] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """Consume a LiteLLM stream into a single text payload."""
        chunks: List[str] = []
        usage: Dict[str, Any] = {}
        chars_received = 0
        next_emit_at = 1

        try:
            for chunk in stream_response:
                chunk_usage = chunk.get("usage") if isinstance(chunk, dict) else getattr(chunk, "usage", None)
                normalized_usage = self._normalize_usage(chunk_usage)
                if normalized_usage:
                    usage = normalized_usage

                delta_text = self._extract_stream_text(chunk)
                if not delta_text:
                    continue

                chunks.append(delta_text)
                chars_received += len(delta_text)
                if progress_callback and chars_received >= next_emit_at:
                    progress_callback(chars_received)
                    next_emit_at = chars_received + 160
        except Exception as exc:
            raise _LiteLLMStreamError(
                f"{model} stream interrupted: {exc}",
                partial_received=chars_received > 0,
            ) from exc

        response_text = "".join(chunks).strip()
        if not response_text:
            raise _LiteLLMStreamError(
                f"{model} stream returned empty response",
                partial_received=False,
            )

        if progress_callback and chars_received > 0:
            progress_callback(chars_received)

        return response_text, usage

    def _call_litellm(
        self,
        prompt: str,
        generation_config: dict,
        *,
        system_prompt: Optional[str] = None,
        stream: bool = False,
        stream_progress_callback: Optional[Callable[[int], None]] = None,
        response_validator: Optional[Callable[[str], None]] = None,
    ) -> Tuple[str, str, Dict[str, Any]]:
        """Call LLM via litellm with fallback across configured models.

        When channels/YAML are configured, every model goes through the Router
        (which handles per-model key selection, load balancing, and retries).
        In legacy mode, the primary model may use the Router while fallback
        models fall back to direct litellm.completion().

        Args:
            prompt: User prompt text.
            generation_config: Dict with optional keys: temperature, max_output_tokens, max_tokens.
            response_validator: Optional callable that accepts the raw response text and raises
                an exception if the response is unacceptable (e.g. not valid JSON).  When it
                raises, the current model is treated as failed and the next fallback model is
                tried.  If all models fail validation, :class:`_AllModelsFailedError` is raised
                with ``last_response_text`` set to the last raw response received.

        Returns:
            Tuple of (response text, model_used, usage). On success model_used is the full model
            name and usage is a dict with prompt_tokens, completion_tokens, total_tokens.
        """
        config = self._get_runtime_config()
        max_tokens = (
            generation_config.get('max_output_tokens')
            or generation_config.get('max_tokens')
            or 8192
        )
        requested_temperature = generation_config.get('temperature', 0.7)

        use_channel_router = self._has_channel_config(config)
        models_to_try = get_effective_litellm_models_to_try(config)

        last_error = None
        last_response_text: Optional[str] = None
        last_model: Optional[str] = None
        last_usage: Dict[str, Any] = {}
        effective_system_prompt = system_prompt or self.TEXT_SYSTEM_PROMPT
        router_model_names = set(get_configured_llm_models(config.llm_model_list))
        for model in models_to_try:
            try:
                model_short = model.split("/")[-1] if "/" in model else model
                extra = get_thinking_extra_body(model_short)
                call_kwargs: Dict[str, Any] = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": effective_system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": normalize_litellm_temperature(
                        model,
                        requested_temperature,
                        model_list=config.llm_model_list,
                        request_overrides={"extra_body": extra} if extra else None,
                    ),
                    "max_tokens": max_tokens,
                }
                if extra:
                    call_kwargs["extra_body"] = extra

                _stream_text: Optional[str] = None
                _stream_usage: Dict[str, Any] = {}

                if stream:
                    try:
                        stream_response = self._dispatch_litellm_completion(
                            model,
                            {**call_kwargs, "stream": True},
                            config=config,
                            use_channel_router=use_channel_router,
                            router_model_names=router_model_names,
                        )
                        _stream_text, _stream_usage = self._consume_litellm_stream(
                            stream_response,
                            model=model,
                            progress_callback=stream_progress_callback,
                        )
                    except _LiteLLMStreamError as exc:
                        if exc.partial_received:
                            logger.warning(
                                "[LiteLLM] %s stream failed after partial output, retrying non-stream for same model: %s",
                                model,
                                exc,
                            )
                        else:
                            logger.warning(
                                "[LiteLLM] %s stream unavailable before first chunk, falling back to non-stream: %s",
                                model,
                                exc,
                            )
                        last_error = exc
                    except Exception as exc:
                        logger.warning(
                            "[LiteLLM] %s stream request failed before first chunk, falling back to non-stream: %s",
                            model,
                            exc,
                        )

                if _stream_text is not None:
                    last_response_text = _stream_text
                    last_model = model
                    last_usage = _stream_usage
                    if response_validator is not None:
                        response_validator(_stream_text)
                    return _stream_text, model, _stream_usage

                response = self._dispatch_litellm_completion(
                    model,
                    call_kwargs,
                    config=config,
                    use_channel_router=use_channel_router,
                    router_model_names=router_model_names,
                )

                if response and response.choices and response.choices[0].message.content:
                    content = response.choices[0].message.content
                    usage = self._normalize_usage(getattr(response, "usage", None))
                    last_response_text = content
                    last_model = model
                    last_usage = usage
                    if response_validator is not None:
                        response_validator(content)
                    return (content, model, usage)
                raise ValueError("LLM returned empty response")

            except Exception as e:
                logger.warning(f"[LiteLLM] {model} failed: {e}")
                last_error = e
                continue

        raise _AllModelsFailedError(
            f"All LLM models failed (tried {len(models_to_try)} model(s)). Last error: {last_error}",
            last_response_text=last_response_text,
            last_model=last_model,
            last_usage=last_usage,
        )

    def _call_minimax(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float,
        max_tokens: int,
        config: Config,
    ):
        """Call MiniMax API directly (bypasses litellm for better compatibility).

        Uses OpenAI-compatible API format with MiniMax specific base URL.
        """
        import requests

        # Determine base URL and API key
        api_key = config.minimax_llm_api_key
        if not api_key:
            keys = get_api_keys_for_model(model, config)
            api_key = keys[0] if keys else ""
        if not api_key and getattr(config, "openai_base_url", "") and "minimax.io" in str(config.openai_base_url):
            api_key = getattr(config, "openai_api_key", "") or ""

        base_url = config.minimax_llm_base_url
        if not base_url:
            if getattr(config, "openai_base_url", "") and "minimax.io" in str(config.openai_base_url):
                base_url = str(config.openai_base_url)
        if not base_url:
            # Default MiniMax API endpoints
            base_url = "https://api.minimax.io/v1"

        # Build endpoint
        endpoint = f"{base_url.rstrip('/')}/chat/completions"

        # Extract model name (remove provider prefix if present)
        model_name = model.split("/")[-1] if "/" in model else model
        if model_name.startswith("Minimax"):
            model_name = config.minimax_llm_model

        # Convert messages to MiniMax format
        minimax_messages = []
        for msg in messages:
            minimax_messages.append({
                "role": msg["role"],
                "content": msg["content"],
            })

        # Build request payload
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": minimax_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        # Make request
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }

        response = requests.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=120,
        )

        if response.status_code != 200:
            raise Exception(f"MiniMax API error: {response.status_code} - {response.text}")

        data = response.json()

        # Parse response (OpenAI-compatible format)
        if "choices" not in data or not data["choices"]:
            raise ValueError("MiniMax returned empty response")

        content = data["choices"][0]["message"]["content"]

        # Build mock response object for compatibility
        class MiniMaxResponse:
            def __init__(self, content: str, data: dict):
                self.choices = [type("obj", (object,), {
                    "message": type("obj", (object,), {"content": content})(),
                })()]
                self.usage = type("obj", (object,), {
                    "prompt_tokens": data.get("usage", {}).get("prompt_tokens", 0) if isinstance(data.get("usage"), dict) else 0,
                    "completion_tokens": data.get("usage", {}).get("completion_tokens", 0) if isinstance(data.get("usage"), dict) else 0,
                    "total_tokens": data.get("usage", {}).get("total_tokens", 0) if isinstance(data.get("usage"), dict) else 0,
                })()

        return MiniMaxResponse(content, data)

    def generate_text(
        self,
        prompt: str,
        max_tokens: int = 2048,
        temperature: float = 0.7,
    ) -> Optional[str]:
        """Public entry point for free-form text generation.

        External callers (e.g. MarketAnalyzer) must use this method instead of
        calling _call_litellm() directly or accessing private attributes such as
        _litellm_available, _router, _model, _use_openai, or _use_anthropic.

        Args:
            prompt:      Text prompt to send to the LLM.
            max_tokens:  Maximum tokens in the response (default 2048).
            temperature: Sampling temperature (default 0.7).

        Returns:
            Response text, or None if the LLM call fails (error is logged).
        """
        try:
            result = self._call_litellm(
                prompt,
                generation_config={"max_tokens": max_tokens, "temperature": temperature},
            )
            if isinstance(result, tuple):
                text, model_used, usage = result
                persist_llm_usage(usage, model_used, call_type="market_review")
                return text
            return result
        except Exception as exc:
            logger.error("[generate_text] LLM call failed: %s", exc)
            return None

    def analyze(
        self, 
        context: Dict[str, Any],
        news_context: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        stream_progress_callback: Optional[Callable[[int], None]] = None,
    ) -> AnalysisResult:
        """
        分析单只股票
        
        流程：
        1. 格式化输入数据（技术面 + 新闻）
        2. 调用 Gemini API（带重试和模型切换）
        3. 解析 JSON 响应
        4. 返回结构化结果
        
        Args:
            context: 从 storage.get_analysis_context() 获取的上下文数据
            news_context: 预先搜索的新闻内容（可选）
            
        Returns:
            AnalysisResult 对象
        """
        def _emit_progress(progress: int, message: str) -> None:
            if progress_callback is None:
                return
            try:
                progress_callback(progress, message)
            except Exception as exc:
                logger.debug("[analyzer] progress callback skipped: %s", exc)

        code = context.get('code', 'Unknown')
        config = self._get_runtime_config()
        report_language = normalize_report_language(getattr(config, "report_language", "zh"))
        system_prompt = self._get_analysis_system_prompt(report_language, stock_code=code)
        
        # 请求前增加延时（防止连续请求触发限流）
        request_delay = self._resolve_request_delay(config)
        if request_delay > 0:
            logger.debug(f"[LLM] 请求前等待 {request_delay:.1f} 秒...")
            _emit_progress(65, f"{code}：LLM 请求前等待 {request_delay:.1f} 秒")
            time.sleep(request_delay)
        
        # 优先从上下文获取股票名称（由 main.py 传入）
        name = context.get('stock_name')
        if not name or name.startswith('股票'):
            # 备选：从 realtime 中获取
            if 'realtime' in context and context['realtime'].get('name'):
                name = context['realtime']['name']
            else:
                # 最后从映射表获取
                name = STOCK_NAME_MAP.get(code, f'股票{code}')
        
        # 如果模型不可用，返回默认结果
        if not self.is_available():
            return AnalysisResult(
                code=code,
                name=name,
                sentiment_score=50,
                trend_prediction='Sideways' if report_language == "en" else '震荡',
                operation_advice='Hold' if report_language == "en" else '持有',
                confidence_level='Low' if report_language == "en" else '低',
                analysis_summary='AI analysis is unavailable because no API key is configured.' if report_language == "en" else 'AI 分析功能未启用（未配置 API Key）',
                risk_warning='Configure an LLM API key (GEMINI_API_KEY/ANTHROPIC_API_KEY/OPENAI_API_KEY) and retry.' if report_language == "en" else '请配置 LLM API Key（GEMINI_API_KEY/ANTHROPIC_API_KEY/OPENAI_API_KEY）后重试',
                success=False,
                error_message='LLM API key is not configured' if report_language == "en" else 'LLM API Key 未配置',
                model_used=None,
                report_language=report_language,
            )
        
        try:
            # 格式化输入（包含技术面数据和新闻）
            compact_news_context = self._truncate_news_context(news_context)
            prompt = self._format_prompt(context, name, compact_news_context, report_language=report_language)
            prompt = self._compact_prompt_text(prompt)
            
            config = self._get_runtime_config()
            model_name = config.litellm_model or "unknown"
            logger.info(f"========== AI 分析 {name}({code}) ==========")
            logger.info(f"[LLM配置] 模型: {model_name}")
            logger.info(f"[LLM配置] Prompt 长度: {len(prompt)} 字符")
            logger.info(f"[LLM配置] 是否包含新闻: {'是' if compact_news_context else '否'}")

            # 记录完整 prompt 到日志（INFO级别记录摘要，DEBUG记录完整）
            prompt_preview = prompt[:500] + "..." if len(prompt) > 500 else prompt
            logger.info(f"[LLM Prompt 预览]\n{prompt_preview}")
            logger.debug(f"=== 完整 Prompt ({len(prompt)}字符) ===\n{prompt}\n=== End Prompt ===")

            # 设置生成配置
            generation_config = {
                "temperature": config.llm_temperature,
                "max_output_tokens": 4096,
            }

            logger.info(f"[LLM调用] 开始调用 {model_name}...")
            _emit_progress(68, f"{name}：LLM 已接收请求，等待响应")

            # 使用 litellm 调用（支持完整性校验重试）
            current_prompt = prompt
            integrity_retry_count = 0
            max_integrity_retries = config.report_integrity_retry if config.report_integrity_enabled else 0
            llm_error_retry_count = 0

            while True:
                start_time = time.time()
                try:
                    try:
                        response_text, model_used, llm_usage = self._call_litellm(
                            current_prompt,
                            generation_config,
                            system_prompt=system_prompt,
                            stream=True,
                            stream_progress_callback=stream_progress_callback,
                            response_validator=self._validate_json_response,
                        )
                    except _AllModelsFailedError as exc:
                        if exc.last_response_text is not None:
                            logger.warning(
                                "[LLM JSON] %s(%s): all models returned invalid JSON, using text fallback",
                                name,
                                code,
                            )
                            response_text = exc.last_response_text
                            model_used = exc.last_model
                            llm_usage = exc.last_usage
                        else:
                            raise
                    elapsed = time.time() - start_time

                    # 记录响应信息
                    logger.info(
                        f"[LLM返回] {model_name} 响应成功, 耗时 {elapsed:.2f}s, 响应长度 {len(response_text)} 字符"
                    )
                    response_preview = response_text[:300] + "..." if len(response_text) > 300 else response_text
                    logger.info(f"[LLM返回 预览]\n{response_preview}")
                    logger.debug(
                        f"=== {model_name} 完整响应 ({len(response_text)}字符) ===\n{response_text}\n=== End Response ==="
                    )
                    # Keep parser/retry progress monotonic so task progress/message never "goes backward".
                    parse_progress = min(99, 93 + integrity_retry_count * 2)
                    _emit_progress(parse_progress, f"{name}：LLM 返回完成，正在解析 JSON")

                    # 解析响应
                    result = self._parse_response(response_text, code, name)
                    result.raw_response = response_text
                    result.search_performed = bool(news_context)
                    result.market_snapshot = self._build_market_snapshot(context)
                    result.model_used = model_used
                    result.report_language = report_language
                    llm_error_retry_count = 0
                except Exception as exc:
                    if llm_error_retry_count < ANALYSIS_LLM_ERROR_RETRY_ATTEMPTS:
                        llm_error_retry_count += 1
                        retry_delay = self._resolve_analysis_error_retry_delay(
                            request_delay,
                            llm_error_retry_count,
                        )
                        logger.warning(
                            "[LLM重试] %s(%s) 调用或解析失败，第 %d/%d 次重试将在 %.1fs 后执行: %s",
                            name,
                            code,
                            llm_error_retry_count,
                            ANALYSIS_LLM_ERROR_RETRY_ATTEMPTS,
                            retry_delay,
                            exc,
                        )
                        time.sleep(retry_delay)
                        continue
                    raise

                # 内容完整性校验（可选）
                if not config.report_integrity_enabled:
                    break
                pass_integrity, missing_fields = self._check_content_integrity(result)
                if pass_integrity:
                    break
                if integrity_retry_count < max_integrity_retries:
                    current_prompt = self._build_integrity_retry_prompt(
                        prompt,
                        response_text,
                        missing_fields,
                        report_language=report_language,
                    )
                    integrity_retry_count += 1
                    logger.info(
                        "[LLM完整性] 必填字段缺失 %s，第 %d 次补全重试",
                        missing_fields,
                        integrity_retry_count,
                    )
                    retry_progress = min(99, 92 + integrity_retry_count * 2)
                    _emit_progress(
                        retry_progress,
                        f"{name}：报告字段不完整，正在补全重试（{integrity_retry_count}/{max_integrity_retries}）",
                    )
                else:
                    self._apply_placeholder_fill(result, missing_fields)
                    logger.warning(
                        "[LLM完整性] 必填字段缺失 %s，已占位补全，不阻塞流程",
                        missing_fields,
                    )
                    break

            persist_llm_usage(llm_usage, model_used, call_type="analysis", stock_code=code)

            logger.info(f"[LLM解析] {name}({code}) 分析完成: {result.trend_prediction}, 评分 {result.sentiment_score}")
            return result

        except Exception as e:
            logger.error(f"AI 分析 {name}({code}) 失败: {e}")
            return AnalysisResult(
                code=code,
                name=name,
                sentiment_score=50,
                trend_prediction='Sideways' if report_language == "en" else '震荡',
                operation_advice='Hold' if report_language == "en" else '持有',
                confidence_level='Low' if report_language == "en" else '低',
                analysis_summary=(f'Analysis failed: {str(e)[:100]}' if report_language == "en" else f'分析过程出错: {str(e)[:100]}'),
                risk_warning='Analysis failed. Please retry later or review manually.' if report_language == "en" else '分析失败，请稍后重试或手动分析',
                success=False,
                error_message=str(e),
                model_used=None,
                report_language=report_language,
            )

    @staticmethod
    def _resolve_request_delay(config: Config) -> float:
        request_delay = max(0.0, float(getattr(config, "gemini_request_delay", 0.0) or 0.0))
        if request_delay <= 0:
            return 0.0

        for model in get_effective_litellm_models_to_try(config):
            provider = str(model or "").split("/", 1)[0].strip().lower()
            if provider in {"gemini", "vertex_ai"}:
                return request_delay
        return 0.0

    @staticmethod
    def _resolve_analysis_error_retry_delay(request_delay: float, retry_count: int) -> float:
        base_delay = max(
            ANALYSIS_LLM_ERROR_RETRY_BASE_DELAY_SECONDS,
            float(request_delay or 0.0),
        )
        return base_delay * max(1, int(retry_count or 1))
    
    @staticmethod
    def _format_algorithm_signal_section(
        context: Dict[str, Any],
        report_language: str = "zh",
    ) -> str:
        """Format the SignalEngine algorithm signal as a prompt section.

        This section is placed at the top of the prompt so the LLM sees the
        algorithm's pre-computed decision first and acts as its explainer.
        """
        algo = context.get("algorithm_signal")
        if not algo or not isinstance(algo, dict):
            return ""

        direction = algo.get("direction", "cash")
        confidence = algo.get("confidence", 0.0)
        entry_price = algo.get("entry_price")
        stop_loss = algo.get("stop_loss")
        take_profit = algo.get("take_profit")
        triggered_rules = algo.get("triggered_rules", [])

        pos_sizing = context.get("position_sizing")
        atr_levels = context.get("atr_levels")

        if report_language == "en":
            direction_label = {"long": "LONG", "cash": "CASH"}.get(direction, direction.upper())
            section = f"""## Algorithm Signal (Authoritative)

| Field | Value |
|-------|-------|
| **Direction** | **{direction_label}** |
| **Confidence** | **{confidence:.0%}** |
"""
            if entry_price:
                section += f"| Entry Price | {entry_price} |\n"
            if stop_loss:
                section += f"| Stop Loss | {stop_loss} |\n"
            if take_profit:
                section += f"| Take Profit | {take_profit} |\n"

            if pos_sizing and isinstance(pos_sizing, dict):
                section += f"| Position Size | **{pos_sizing.get('position_pct', 'N/A')}%** (Kelly f={pos_sizing.get('kelly_fraction', 0.5)}) |\n"
                section += f"| Risk per Trade | {pos_sizing.get('risk_per_trade_pct', 'N/A')}% of portfolio |\n"

            if atr_levels and isinstance(atr_levels, dict):
                section += f"| ATR(14) | {atr_levels.get('atr_value', 'N/A')} |\n"
                section += f"| ATR Stop Loss | {atr_levels.get('stop_loss', 'N/A')} (multiplier: {atr_levels.get('atr_multiplier_stop', 2.0)}x) |\n"

            if triggered_rules:
                section += "\n### Triggered Rules\n"
                for r in triggered_rules:
                    name = r.get("name", "?")
                    category = r.get("category", "?")
                    evidence = r.get("evidence", "")
                    section += f"- [{category}] {name}"
                    if evidence:
                        section += f" — {evidence}"
                    section += "\n"

            section += """
**Your role**: You are the **explainer** of this algorithm signal, not its judge.
- Explain WHY each triggered rule fired given the market context
- Provide situational context (news, sector, fundamentals) the algorithm can't see
- Flag risks the algorithm may miss (black swan events, regulatory changes, earnings surprises)
- The algorithm's direction, entry, stop loss, and position size are authoritative — do NOT change them
- If you believe the algorithm is wrong, use the OVERRIDE protocol (see below)
"""
        else:
            direction_label = {"long": "做多", "cash": "观望"}.get(direction, direction)
            section = f"""## 🤖 算法信号（权威决策）

| 字段 | 数值 |
|------|------|
| **交易方向** | **{direction_label}** |
| **置信度** | **{confidence:.0%}** |
"""
            if entry_price:
                section += f"| 入场价 | {entry_price} |\n"
            if stop_loss:
                section += f"| 止损价 | {stop_loss} |\n"
            if take_profit:
                section += f"| 止盈价 | {take_profit} |\n"

            if pos_sizing and isinstance(pos_sizing, dict):
                section += f"| 建议仓位 | **{pos_sizing.get('position_pct', 'N/A')}%**（凯利半仓 f={pos_sizing.get('kelly_fraction', 0.5)}） |\n"
                section += f"| 单笔风险 | 组合的 {pos_sizing.get('risk_per_trade_pct', 'N/A')}% |\n"

            if atr_levels and isinstance(atr_levels, dict):
                section += f"| ATR(14) | {atr_levels.get('atr_value', 'N/A')} |\n"
                section += f"| ATR 动态止损 | {atr_levels.get('stop_loss', 'N/A')}（{atr_levels.get('atr_multiplier_stop', 2.0)}倍 ATR） |\n"

            if triggered_rules:
                section += "\n### 触发规则\n"
                for r in triggered_rules:
                    name = r.get("name", "?")
                    category = r.get("category", "?")
                    evidence = r.get("evidence", "")
                    section += f"- [{category}] {name}"
                    if evidence:
                        section += f" — {evidence}"
                    section += "\n"

            section += """
**你的角色**：你是算法信号的**解说员**，不是裁判。
- 结合市场背景解释每条触发规则为什么成立
- 补充算法无法看到的情境信息（新闻、板块、基本面）
- 标记算法可能遗漏的风险（黑天鹅事件、政策变化、财报意外等）
- 算法的交易方向、入场价、止损价、仓位比例是权威结果 — **不得修改**
- 如果你认为算法判断有误，请使用 OVERRIDE 协议（见下方）
"""
        return section

    def _format_prompt(
        self,
        context: Dict[str, Any],
        name: str,
        news_context: Optional[str] = None,
        report_language: str = "zh",
    ) -> str:
        """
        格式化分析提示词（决策仪表盘 v2.0）
        
        包含：技术指标、实时行情（量比/换手率）、筹码分布、趋势分析、新闻
        
        Args:
            context: 技术面数据上下文（包含增强数据）
            name: 股票名称（默认值，可能被上下文覆盖）
            news_context: 预先搜索的新闻内容
        """
        code = context.get('code', 'Unknown')
        report_language = normalize_report_language(report_language)
        detected_market = detect_market(code)
        market_mode = str(context.get('market_mode', detected_market)).lower()
        if detected_market == 'hk':
            market_mode = 'hk'
        elif detected_market == 'us':
            market_mode = 'us'
        _, _, use_legacy_default_prompt = self._get_skill_prompt_sections()
        
        # 优先使用上下文中的股票名称（从 realtime_quote 获取）
        stock_name = context.get('stock_name', name)
        if not stock_name or stock_name == f'股票{code}':
            stock_name = STOCK_NAME_MAP.get(code, f'股票{code}')
            
        today = context.get('today', {})
        trend_snapshot = context.get('trend_analysis', {}) if isinstance(context.get('trend_analysis'), dict) else {}
        unknown_text = get_unknown_text(report_language)
        no_data_text = get_no_data_text(report_language)
        if report_language == "en":
            if market_mode == 'us':
                price_unit = "USD"
            elif market_mode == 'hk':
                price_unit = "HKD"
            else:
                price_unit = "CNY"
        else:
            if market_mode == 'us':
                price_unit = "美元"
            elif market_mode == 'hk':
                price_unit = "港元"
            else:
                price_unit = "元"
        
        # ========== 构建决策仪表盘格式的输入 ==========
        prompt = f"""# 决策仪表盘分析请求

## 📊 股票基础信息
| 项目 | 数据 |
|------|------|
| 股票代码 | **{code}** |
| 股票名称 | **{stock_name}** |
| 分析日期 | {context.get('date', unknown_text)} |

---
"""
        # ── 算法信号（SignalEngine 产出，置顶）──
        prompt += self._format_algorithm_signal_section(context, report_language)

        # ── 市场情绪背景（来自 MarketSentimentService）──
        prompt += self._format_market_background(context, report_language)

        # ── 资金流与微观结构（来自 CapitalFlowService, T-020）──
        prompt += self._format_capital_flow_section(context, report_language)

        # ── 板块/行业位置（中观）──
        trend_analysis_raw = context.get('trend_analysis', {})
        if isinstance(trend_analysis_raw, dict):
            enhanced = trend_analysis_raw.get('enhanced_indicators', {}) or {}
            sector_data = enhanced.get('sector', {}) or {}
        else:
            sector_data = {}
        if sector_data.get('name'):
            if report_language == "en":
                prompt += f"""## Sector / Industry Position
| Item | Value |
|------|-------|
| Sector | {sector_data.get('name', 'N/A')} |
| Relative Strength | {sector_data.get('strength', 'N/A')} |
| Confidence | Real-time market data |
"""
            else:
                prompt += f"""## 📊 板块/行业位置（中观）
| 项目 | 数据 |
|------|------|
| 所属板块 | {sector_data.get('name', 'N/A')} |
| 相对强弱 | {sector_data.get('strength', 'N/A')} |
| 信息置信度 | ✅ 来自实时行情数据 |
"""
        else:
            if report_language == "en":
                prompt += "## Sector / Industry Position\nSector data unavailable for this stock.\n\n"
            else:
                prompt += "## 📊 板块/行业位置（中观）\n板块数据不可用，请基于个股和宏观背景独立判断。\n\n"

        # ── 持仓数据（提前到技术面之前）──
        if 'futu_positions' in context:
            ref_market = context.get('futu_positions_market', '')
            ref_currency = context.get('futu_positions_currency', '')
            currency_note = ""
            if ref_market == "US" or ref_currency == "USD":
                currency_note = "（美元 USD 计价）"
            elif ref_market == "HK" or ref_currency == "HKD":
                currency_note = "（港币 HKD 计价，A股持仓因数据源限制也可能纳入港股账户参考）"
            prompt += f"""
---
## 💼 实盘持仓数据（券商实时数据）{currency_note}

{context['futu_positions']}

### 持仓增强分析要求
- 请结合持仓成本、浮盈浮亏、仓位权重，给出空仓者与持仓者的差异化建议。
- 请结合近期历史成交记录，识别该标的加减仓节奏、止盈止损执行偏差，避免只基于当前静态持仓下判断。
- 如存在持仓变动记录，请同步给出交易复盘结论。
- 若为美股，请优先使用 EMA8 / EMA21 / VWAP / ATR 体系说明风控与止盈止损。
"""
            if context.get('futu_position_changes'):
                prompt += f"\n{context['futu_position_changes']}\n"
            if context.get('futu_trade_history'):
                prompt += f"\n{context['futu_trade_history']}\n"
            if context.get('futu_trade_review_prompt'):
                prompt += context['futu_trade_review_prompt']

        prompt += f"""
## 📈 技术面数据

### 今日行情
| 指标 | 数值 |
|------|------|
| 收盘价 | {today.get('close', 'N/A')} {price_unit} |
| 开盘价 | {today.get('open', 'N/A')} {price_unit} |
| 最高价 | {today.get('high', 'N/A')} {price_unit} |
| 最低价 | {today.get('low', 'N/A')} {price_unit} |
| 涨跌幅 | {today.get('pct_chg', 'N/A')}% |
| 成交量 | {self._format_volume(today.get('volume'))} |
| 成交额 | {self._format_amount(today.get('amount'))} |
"""
        if market_mode == 'us':
            prompt += f"""

### 美股趋势与动量系统（关键判断指标）
| 指标 | 数值 | 说明 |
|------|------|------|
| EMA8 | {trend_snapshot.get('ema8', no_data_text)} | 超短线生命线 |
| EMA21 | {trend_snapshot.get('ema21', no_data_text)} | 趋势分界线 |
| SMA50 | {trend_snapshot.get('sma50', no_data_text)} | 中期趋势参考 |
| VWAP | {trend_snapshot.get('vwap', no_data_text)} | 机构日内成本线 |
| RSI(14) | {trend_snapshot.get('rsi_14', no_data_text)} | 动量温度计 |
| ATR(14) | {trend_snapshot.get('atr_14', no_data_text)} | 波动与止损参考 |
| ADX | {trend_snapshot.get('adx_value', no_data_text)} | 趋势强度（<20震荡，>25趋势） |
| +DI/-DI | {trend_snapshot.get('di_plus', no_data_text)} / {trend_snapshot.get('di_minus', no_data_text)} | 多空方向 |
| OBV背离 | {trend_snapshot.get('obv_divergence', 'none')} | 量价背离信号 |
| Ichimoku | {trend_snapshot.get('ichimoku_signal', 'neutral')} | 一目均衡综合信号 |
| 趋势结构 | {trend_snapshot.get('ma_alignment', context.get('ma_status', unknown_text))} | 突破/回踩/失效判断基线 |
"""
        else:
            prompt += f"""

### 均线系统（关键判断指标）
| 均线 | 数值 | 说明 |
|------|------|------|
| MA5 | {today.get('ma5', 'N/A')} | 短期趋势线 |
| MA10 | {today.get('ma10', 'N/A')} | 中短期趋势线 |
| MA20 | {today.get('ma20', 'N/A')} | 中期趋势线 |
| 均线形态 | {context.get('ma_status', unknown_text)} | 多头/空头/缠绕 |
"""

        # ── 形态识别（来自 PatternDetector）──
        detected_patterns = context.get('detected_patterns')
        if detected_patterns:
            for i, pat in enumerate(detected_patterns):
                type_zh_map = {
                    'cup_with_handle': '杯柄突破',
                    'double_bottom': '双底反转',
                    'flat_base': '平底整理突破',
                    'chip_concentration': '筹码集中突破',
                }
                ptype = type_zh_map.get(pat.pattern_type, pat.pattern_type)
                prompt += f"""
### 形态识别 #{i+1}：{ptype}
| 属性 | 数值 |
|------|------|
| 形态类型 | {ptype} |
| **突破买点（pivot）** | **{pat.pivot_price} {price_unit}** |
| 买入区间 | {pat.buy_zone_low} - {pat.buy_zone_high} {price_unit} |
| 算法止损位 | {pat.stop_loss} {price_unit} |
| 成交量确认 | {'是（放量突破）' if pat.volume_confirmed else '否（等待确认）'} |
| 形态置信度 | {pat.confidence:.0%} |
| 基底阶段 | 第{pat.base_stage}阶段基底 |
| 形态描述 | {pat.description} |
"""
            prompt += """
**买点约束（硬规则）：** sniper_points 的 ideal_buy 如果在算法 pivot_price ±3% 范围内，必须优先采纳算法买点。如果偏离超过 3%，你必须引用具体技术指标说明理由。
"""
        else:
            prompt += """
### 形态识别
当前未检测到经典形态（杯柄/双底/平底），买点判断请基于技术指标独立分析。
"""

        # 添加实时行情数据（量比、换手率等）
        if 'realtime' in context:
            rt = context['realtime']
            prompt += f"""
### 实时行情增强数据
| 指标 | 数值 | 解读 |
|------|------|------|
| 当前价格 | {rt.get('price', 'N/A')} {price_unit} | |
| **量比** | **{rt.get('volume_ratio', 'N/A')}** | {rt.get('volume_ratio_desc', '')} |
| **换手率** | **{rt.get('turnover_rate', 'N/A')}%** | |
| 市盈率(动态) | {rt.get('pe_ratio', 'N/A')} | |
| 市净率 | {rt.get('pb_ratio', 'N/A')} | |
| 总市值 | {self._format_amount(rt.get('total_mv'))} | |
| 流通市值 | {self._format_amount(rt.get('circ_mv'))} | |
| 60日涨跌幅 | {rt.get('change_60d', 'N/A')}% | 中期表现 |
"""
            if market_mode == 'hk':
                prompt += """

### 港股市场特征（必须纳入判断）
- 港股 **无涨跌停限制**，盘中急拉急杀与隔夜跳空都更常见，止损和仓位不能按 A 股思路机械设置。
- 港股支持 **T+0 交易**，持仓建议可讨论盘中减仓/回补，但必须提醒高波动与流动性风险。
- 请结合 **换手率、振幅、量价配合、港币计价、南向资金/市场情绪** 判断走势质量，而不是只看 MA 位置。
- 若标的属于 ETF、杠杆/反向、每日倍数产品、牛熊证或认股证，请重点分析跟踪标的、损耗与流动性，不要强行使用 PE/PB 逻辑。
"""

        # 添加财报与分红（价值投资口径）
        fundamental_context = context.get("fundamental_context") if isinstance(context, dict) else None
        earnings_block = (
            fundamental_context.get("earnings", {})
            if isinstance(fundamental_context, dict)
            else {}
        )
        earnings_data = (
            earnings_block.get("data", {})
            if isinstance(earnings_block, dict)
            else {}
        )
        financial_report = (
            earnings_data.get("financial_report", {})
            if isinstance(earnings_data, dict)
            else {}
        )
        dividend_metrics = (
            earnings_data.get("dividend", {})
            if isinstance(earnings_data, dict)
            else {}
        )
        if isinstance(financial_report, dict) or isinstance(dividend_metrics, dict):
            financial_report = financial_report if isinstance(financial_report, dict) else {}
            dividend_metrics = dividend_metrics if isinstance(dividend_metrics, dict) else {}
            ttm_yield = dividend_metrics.get("ttm_dividend_yield_pct", "N/A")
            ttm_cash = dividend_metrics.get("ttm_cash_dividend_per_share", "N/A")
            ttm_count = dividend_metrics.get("ttm_event_count", "N/A")
            report_date = financial_report.get("report_date", "N/A")
            prompt += f"""
### 财报与分红（价值投资口径）
| 指标 | 数值 | 说明 |
|------|------|------|
| 最近报告期 | {report_date} | 来自结构化财报字段 |
| 营业收入 | {financial_report.get('revenue', 'N/A')} | |
| 归母净利润 | {financial_report.get('net_profit_parent', 'N/A')} | |
| 经营现金流 | {financial_report.get('operating_cash_flow', 'N/A')} | |
| ROE | {financial_report.get('roe', 'N/A')} | |
| 近12个月每股现金分红 | {ttm_cash} | 仅现金分红、税前口径 |
| TTM 股息率 | {ttm_yield} | 公式：近12个月每股现金分红 / 当前价格 × 100% |
| TTM 分红事件数 | {ttm_count} | |

> 若上述字段为 N/A 或缺失，请明确写"数据缺失，无法判断"，禁止编造。
"""

        # 添加筹码分布数据
        if 'chip' in context:
            chip = context['chip']
            profit_ratio = chip.get('profit_ratio', 0)
            prompt += f"""
### 筹码分布数据（效率指标）
| 指标 | 数值 | 健康标准 |
|------|------|----------|
| **获利比例** | **{profit_ratio:.1%}** | 70-90%时警惕 |
| 平均成本 | {chip.get('avg_cost', 'N/A')} 元 | 现价应高于5-15% |
| 90%筹码集中度 | {chip.get('concentration_90', 0):.2%} | <15%为集中 |
| 70%筹码集中度 | {chip.get('concentration_70', 0):.2%} | |
| 筹码状态 | {chip.get('chip_status', unknown_text)} | |
"""
        
        # 添加趋势分析结果（仅隐式内建 bull_trend 默认回退保留旧口径）
        if 'trend_analysis' in context:
            trend = _sanitize_trend_analysis_for_prompt(
                context['trend_analysis'],
                volume_change_ratio=context.get('volume_change_ratio'),
            )
            consistency_notes = trend.get('prompt_consistency_notes', [])
            if market_mode == 'us':
                bias_ema8 = trend.get('bias_ema8', 0)
                bias_warning = (
                    "🚨 偏离 EMA8 过大，需谨慎评估追高风险"
                    if isinstance(bias_ema8, (int, float)) and bias_ema8 > 5
                    else "✅ 位置相对可控"
                )
                prompt += f"""
### 美股技术与结构分析（独立动量框架）
| 指标 | 数值 | 说明 |
|------|------|------|
| 趋势状态 | {trend.get('trend_status', unknown_text)} | |
| 趋势结构 | {trend.get('ma_alignment', unknown_text)} | 优先根据 Price / EMA8 / EMA21 / SMA50 判断 |
| 趋势强度 | {trend.get('trend_strength', 0)}/100 | |
| **价格位置(EMA8)** | **{trend.get('bias_ema8', 0):+.2f}%** | {bias_warning} |
| 价格位置(EMA21) | {trend.get('bias_ema21', 0):+.2f}% | 中短线趋势确认 |
| 价格相对VWAP | {trend.get('price_vs_vwap', unknown_text)} | 判断机构承接 |
| RSI(14) | {trend.get('rsi_14', no_data_text)} | 60-80 为高动量区 |
| ATR(14) | {trend.get('atr_14', no_data_text)} | 波动与止损参考 |
| ATR止损位 | {trend.get('atr_stop_loss', no_data_text)} | 当前价格 - 2 x ATR |
| 买入模式 | {trend.get('buy_mode', unknown_text)} | breakout / pullback / no-signal |
| 量能状态 | {trend.get('volume_status', unknown_text)} | {trend.get('volume_trend', '')} |
| 系统信号 | {trend.get('buy_signal', unknown_text)} | |
| 系统评分 | {trend.get('signal_score', 0)}/100 | |
| ADX | {trend.get('adx_value', no_data_text)} | 趋势强度（<20 ranging, >25 trending） |
| +DI/-DI | {trend.get('di_plus', no_data_text)} / {trend.get('di_minus', no_data_text)} | 多空方向 |
| OBV | {trend.get('obv_signal') or trend.get('obv_divergence', 'no divergence')} | 量价背离 |
| Ichimoku | {trend.get('ichimoku_signal', 'neutral')} | 一目均衡综合信号 |

#### 系统分析理由
**支持因素**：
{chr(10).join('- ' + r for r in trend.get('signal_reasons', ['无'])) if trend.get('signal_reasons') else '- 无'}

**风险因素**：
{chr(10).join('- ' + r for r in trend.get('risk_factors', ['无'])) if trend.get('risk_factors') else '- 无'}

### 美股输出约束
- 不要把 EMA8 / EMA21 / SMA50 写成 MA5 / MA10 / MA20。
- `dashboard.data_perspective.price_position` 必须优先输出 `ema8`、`ema21`、`sma50`、`bias_ema8`、`bias_ema21`、`vwap`、`price_vs_vwap`。
- `dashboard.battle_plan.sniper_points` 如为突破买点请输出 `breakout_buy`，如为回踩买点请输出 `pullback_buy`；可同时保留 `ideal_buy` / `secondary_buy` 作为兼容字段。
- 风控与仓位说明优先引用 EMA21、VWAP、ATR 止损位，不要再用 MA5/MA10/MA20 语言描述美股。
"""
            elif use_legacy_default_prompt:
                bias_warning = "🚨 超过5%，严禁追高！" if trend.get('bias_ma5', 0) > 5 else "✅ 安全范围"
                prompt += f"""
### 趋势分析预判（基于交易理念）
| 指标 | 数值 | 判定 |
|------|------|------|
| 趋势状态 | {trend.get('trend_status', unknown_text)} | |
| 均线排列 | {trend.get('ma_alignment', unknown_text)} | MA5>MA10>MA20为多头 |
| 趋势强度 | {trend.get('trend_strength', 0)}/100 | |
| **乖离率(MA5)** | **{trend.get('bias_ma5', 0):+.2f}%** | {bias_warning} |
| 乖离率(MA10) | {trend.get('bias_ma10', 0):+.2f}% | |
| 量能状态 | {trend.get('volume_status', unknown_text)} | {trend.get('volume_trend', '')} |
| 系统信号 | {trend.get('buy_signal', unknown_text)} | |
| 系统评分 | {trend.get('signal_score', 0)}/100 | |

#### 系统分析理由
**买入理由**：
{chr(10).join('- ' + r for r in trend.get('signal_reasons', ['无'])) if trend.get('signal_reasons') else '- 无'}

**风险因素**：
{chr(10).join('- ' + r for r in trend.get('risk_factors', ['无'])) if trend.get('risk_factors') else '- 无'}
"""
                if consistency_notes:
                    prompt += f"""

**一致性约束**：
{chr(10).join('- ' + note for note in consistency_notes)}
"""
            else:
                if market_mode == 'hk':
                    bias_warning = (
                        "🚨 偏离明显偏大，需结合振幅、换手率与流动性评估追高风险"
                        if trend.get('bias_ma5', 0) > 6
                        else "✅ 位置尚可，但仍需结合港股高波动特性判断"
                    )
                else:
                    bias_warning = (
                        "🚨 偏离较大，需谨慎评估追高风险"
                        if trend.get('bias_ma5', 0) > 5
                        else "✅ 位置相对可控"
                    )
                prompt += f"""
### {'港股技术与结构分析（供激活技能判断参考）' if market_mode == 'hk' else '技术与结构分析（供激活技能判断参考）'}
| 指标 | 数值 | 说明 |
|------|------|------|
| 趋势状态 | {trend.get('trend_status', unknown_text)} | |
| 均线排列 | {trend.get('ma_alignment', unknown_text)} | {'结合振幅、流动性与资金情绪判断结构强弱' if market_mode == 'hk' else '结合激活技能判断结构强弱'} |
| 趋势强度 | {trend.get('trend_strength', 0)}/100 | |
| **价格位置(MA5)** | **{trend.get('bias_ma5', 0):+.2f}%** | {bias_warning} |
| 价格位置(MA10) | {trend.get('bias_ma10', 0):+.2f}% | |
| 量能状态 | {trend.get('volume_status', unknown_text)} | {trend.get('volume_trend', '')} |
| 系统信号 | {trend.get('buy_signal', unknown_text)} | |
| 系统评分 | {trend.get('signal_score', 0)}/100 | |
| ADX | {trend.get('adx_value', no_data_text)} | 趋势强度（<20震荡，>25趋势） |
| +DI/-DI | {trend.get('di_plus', no_data_text)} / {trend.get('di_minus', no_data_text)} | 方向 |
| OBV背离 | {trend.get('obv_signal') or trend.get('obv_divergence', '无明显背离')} | 量价背离 |

#### 系统分析理由
**支持因素**：
{chr(10).join('- ' + r for r in trend.get('signal_reasons', ['无'])) if trend.get('signal_reasons') else '- 无'}

**风险因素**：
{chr(10).join('- ' + r for r in trend.get('risk_factors', ['无'])) if trend.get('risk_factors') else '- 无'}
"""
                if consistency_notes:
                    prompt += f"""

**一致性约束**：
{chr(10).join('- ' + note for note in consistency_notes)}
"""
                if market_mode == 'hk':
                    prompt += """

### 港股输出约束
- 不要写"跌停承接""封板强度""T+1 次日兑现"之类 A 股专属语句。
- 对港股个股，请优先说明是否存在冲高回落、长上影、流动性不足或隔夜跳空风险。
- 对港股 ETF/杠杆/反向/每日倍数产品，不要把 PE 估值或公司财报当成核心判断依据。
- 若建议持有或买入，必须明确写出更适合港股的触发条件、减仓条件和止损缓冲。
"""
        
        # 添加昨日对比数据
        if 'yesterday' in context:
            volume_change = context.get('volume_change_ratio', 'N/A')
            prompt += f"""
### 量价变化
- 成交量较昨日变化：{volume_change}倍
- 价格较昨日变化：{context.get('price_change_ratio', 'N/A')}%
"""
            parsed_volume_change = _safe_float(volume_change, default=math.nan)
            if math.isfinite(parsed_volume_change) and parsed_volume_change > 10:
                prompt += """
- ⚠️ 量能异常提示：成交量较昨日放大超过10倍，可能受异常数据或一次性冲量影响，必须降权解读，不能机械视为强确认信号
"""
        
        # 添加新闻搜索结果（重点区域）
        news_window_days: Optional[int] = None
        context_window = context.get("news_window_days")
        try:
            if context_window is not None:
                parsed_window = int(context_window)
                if parsed_window > 0:
                    news_window_days = parsed_window
        except (TypeError, ValueError):
            news_window_days = None

        if news_window_days is None:
            prompt_config = self._get_runtime_config()
            news_window_days = resolve_news_window_days(
                news_max_age_days=getattr(prompt_config, "news_max_age_days", 3),
                news_strategy_profile=getattr(prompt_config, "news_strategy_profile", "short"),
            )
        prompt += """
---

## 📰 舆情情报
"""
        if news_context:
            prompt += f"""
以下是 **{stock_name}({code})** 近{news_window_days}日的新闻搜索结果，请重点提取：
1. 🚨 **风险警报**：减持、处罚、利空
2. 🎯 **利好催化**：业绩、合同、政策
3. 📊 **业绩预期**：年报预告、业绩快报
4. 🕒 **时间规则（强制）**：
   - 输出到 `risk_alerts` / `positive_catalysts` / `latest_news` 的每一条都必须带具体日期（YYYY-MM-DD）
   - 超出近{news_window_days}日窗口的新闻一律忽略
   - 时间未知、无法确定发布日期的新闻一律忽略

```
{news_context}
```
"""
        else:
            prompt += """
未搜索到该股票近期的相关新闻。请主要依据技术面数据进行分析。
"""

        # 注入缺失数据警告
        if context.get('data_missing'):
            prompt += """
⚠️ **数据缺失警告**
由于接口限制，当前无法获取完整的实时行情和技术指标数据。
请 **忽略上述表格中的 N/A 数据**，重点依据 **【📰 舆情情报】** 中的新闻进行基本面和情绪面分析。
在回答技术面问题（如均线、乖离率）时，请直接说明"数据缺失，无法判断"，**严禁编造数据**。
"""

        # 明确的输出要求
        prompt += f"""
---

## ✅ 分析任务

请为 **{stock_name}({code})** 生成【决策仪表盘】，严格按照 JSON 格式输出。
"""
        if context.get('is_index_etf'):
            prompt += """
> ⚠️ **指数/ETF 分析约束**：该标的为指数跟踪型 ETF 或市场指数。
> - 风险分析仅关注：**指数走势、跟踪误差、市场流动性**
> - 严禁将基金公司的诉讼、声誉、高管变动纳入风险警报
> - 业绩预期基于**指数成分股整体表现**，而非基金公司财报
> - `risk_alerts` 中不得出现基金管理人相关的公司经营风险

"""
        prompt += f"""
### ⚠️ 重要：输出正确的股票名称格式
正确的股票名称格式为"股票名称（股票代码）"，例如"贵州茅台（600519）"。
如果上方显示的股票名称为"股票{code}"或不正确，请在分析开头**明确输出该股票的正确中文全称**。
"""
        if market_mode == 'us':
            prompt += f"""

### 重点关注（必须明确回答）：
1. ❓ 当前是否满足 Price>EMA8>EMA21，或至少站稳 EMA21 并保持上升结构？
2. ❓ 当前价格相对 VWAP 的位置如何，是否属于机构承接区还是被动反弹区？
3. ❓ 是突破型机会还是回踩型机会？分别对应的 `breakout_buy` / `pullback_buy` 是什么？
4. ❓ ATR 风险是否与建议仓位匹配，止损位是否基于 EMA21 / ATR 失效条件？
5. ❓ 量能、消息面、财报预期是否支持当前动量结论，而不是单纯超跌反弹？
6. ❓ 若看多，必须明确写出突破确认条件；若看空，必须明确写出失效与减仓条件。
"""
        elif market_mode == 'hk':
            prompt += f"""

### 重点关注（必须明确回答）：
1. ❓ 当前上涨/下跌是否具备港股市场下的真实承接，还是仅由低流动性、高振幅或情绪驱动放大？
2. ❓ 当前价位相对 MA5 / MA10 / MA20 的偏离是否已经过大？判断时必须结合振幅、换手率和冲高回落风险，而不是机械套用 A 股阈值。
3. ❓ 若为港股普通个股，南向资金/情绪催化/消息面是否支持趋势延续；若为 ETF/杠杆/反向产品，是否应改为分析跟踪标的、损耗与流动性？
4. ❓ 无涨跌停与隔夜跳空条件下，止损位、减仓位和建议仓位是否足够保守？
5. ❓ 持仓者是否适合盘中分批止盈/减仓，空仓者是否应等待回踩确认而非追涨？
6. ❓ 若结论成立，必须写清楚港股场景下的确认信号、失效信号与风险缓冲。
"""
        elif use_legacy_default_prompt:
            prompt += f"""

### 重点关注（必须明确回答）：
1. ❓ 是否满足 MA5>MA10>MA20 多头排列？
2. ❓ 当前乖离率是否在安全范围内（<5%）？—— 超过5%必须标注"严禁追高"
3. ❓ 量能是否配合（缩量回调/放量突破）？
4. ❓ 筹码结构是否健康？
5. ❓ 消息面有无重大利空？（减持、处罚、业绩变脸等）
"""
        else:
            prompt += f"""

### 重点关注（必须明确回答）：
1. ❓ 当前结构是否满足激活技能的关键触发条件？
2. ❓ 当前入场位置与风险回报是否合理？若偏离过大，请明确说明等待条件
3. ❓ 量能、波动与筹码结构是否支持当前结论？
4. ❓ 消息面有无重大利空或与技能结论冲突的信息？
5. ❓ 若结论成立，具体触发条件、止损位、观察点分别是什么？
6. ❓ 当前结构最关键的确认信号与失效信号分别是什么？
"""
        prompt += f"""

### 决策仪表盘要求：
- **股票名称**：必须输出正确的中文全称（如"贵州茅台"而非"股票600519"）
- **核心结论**：一句话说清该买/该卖/该等
- **持仓分类建议**：空仓者怎么做 vs 持仓者怎么做
- **具体狙击点位**：买入价、止损价、目标价（精确到分）
- **检查清单**：每项用 ✅/⚠️/❌ 标记
- **消息面时间合规**：`latest_news`、`risk_alerts`、`positive_catalysts` 不得包含超出近{news_window_days}日或时间未知的信息
- **技术面一致性**：严禁把"空头排列"和"多头排列"等互斥结论同时当作有效依据；若基本面/事件面与技术面冲突，必须明确写"事件先行、技术待确认"或"基本面偏多，但技术面尚未确认"
 
请输出完整的 JSON 格式决策仪表盘。"""

        if report_language == "en":
            prompt += """

### Output language requirements (highest priority)
- Keep every JSON key exactly as defined above; do not translate keys.
- `decision_type` must remain `buy`, `hold`, or `sell`.
- All human-readable JSON values must be in English.
- This includes `stock_name`, `trend_prediction`, `operation_advice`, `confidence_level`, all nested dashboard text, checklist items, and every summary field.
- Use the common English company name when you are confident. If not, keep the listed company name rather than inventing one.
- When data is missing, explain it in English instead of Chinese.
"""
        else:
            prompt += f"""

### 输出语言要求（最高优先级）
- 所有 JSON 键名必须保持不变，不要翻译键名。
- `decision_type` 必须保持为 `buy`、`hold`、`sell`。
- 所有面向用户的人类可读文本值必须使用中文。
- 当数据缺失时，请使用中文直接说明"{no_data_text}，无法判断"。
"""
        
        return prompt

    def _format_market_background(self, context: Dict[str, Any], report_language: str) -> str:
        """Build the market sentiment background section injected before technical data.

        T-018: 升级为连续评分 + z-score + 滚动分位数 + 板块情绪。
        """
        from src.services.market_sentiment_service import MarketSentiment

        sentiment = context.get('market_sentiment')
        if sentiment is None:
            if report_language == "en":
                return "## Market Background\nData unavailable, use individual stock technicals for independent assessment.\n\n"
            return "## 市场背景（今日大盘情绪）\n市场情绪数据不可用，请基于个股技术面独立判断。\n\n"

        if not isinstance(sentiment, MarketSentiment) or not sentiment.is_available:
            if report_language == "en":
                return "## Market Background\nMarket sentiment data unavailable, use individual stock technicals only.\n\n"
            return "## 市场背景（今日大盘情绪）\n市场情绪数据不可用，请基于个股技术面独立判断。\n\n"

        is_en = report_language == "en"

        temp_en_map = {"risk_on": "Risk-On (Greed)", "risk_off": "Risk-Off (Fear)", "neutral": "Neutral"}
        temp_zh_map = {"risk_on": "Risk-On（贪婪）", "risk_off": "Risk-Off（恐惧）", "neutral": "中性"}

        regime_en_map = {
            "trending_up": "Trending Up", "ranging": "Ranging",
            "correction": "Correction", "crash": "Crash / High Volatility", None: None,
        }
        regime_zh_map = {
            "trending_up": "上升趋势", "ranging": "震荡盘整",
            "correction": "修正回调", "crash": "崩盘/高波动", None: None,
        }

        breadth_en_map = {
            "expanding": "Expanding (broad participation)",
            "contracting": "Contracting (narrow participation)", "neutral": "Neutral", None: None,
        }
        breadth_zh_map = {
            "expanding": "扩张（广泛参与）", "contracting": "收缩（少数个股领涨）",
            "neutral": "中性", None: None,
        }

        heat_en_map = {
            "leading": "Leading", "lagging": "Lagging",
            "neutral": "Neutral", "rotating_out": "Rotating Out",
        }
        heat_zh_map = {
            "leading": "领涨", "lagging": "滞后",
            "neutral": "中性", "rotating_out": "资金流出",
        }

        if is_en:
            # T-018: enhanced temperature line with percentile / z-score
            temp_line = f"- Temperature: {temp_en_map.get(sentiment.temperature, sentiment.temperature)} (score {sentiment.fear_greed_score}/100"
            if sentiment.temperature_score is not None:
                temp_line += f", continuous {sentiment.temperature_score}"
            if sentiment.fear_greed_z is not None:
                temp_line += f", z={sentiment.fear_greed_z:+.1f}" if hasattr(sentiment, 'fear_greed_z') and isinstance(sentiment.fear_greed_z, (int, float)) else ""
            if sentiment.fear_greed_percentile_1y is not None:
                temp_line += f", 1y pctl {sentiment.fear_greed_percentile_1y}%"
            temp_line += ")"

            interp = self._build_sentiment_interp(sentiment, is_en=True)
            if interp:
                temp_line += f"\n  Interpretation: {interp}"

            lines = ["## Market Background (Sentiment Thermometer)", temp_line]
            if sentiment.breadth_health:
                lines.append(f"- Market Breadth: {breadth_en_map.get(sentiment.breadth_health, sentiment.breadth_health)}")
            if sentiment.regime:
                lines.append(f"- Regime: {regime_en_map.get(sentiment.regime, sentiment.regime)}")
            if sentiment.vix_or_equivalent is not None:
                vix_line = f"- VIX / Volatility Index: {sentiment.vix_or_equivalent}"
                if sentiment.fear_greed_percentile_1y is not None:
                    vix_line += f" (1y pctl {sentiment.fear_greed_percentile_1y}%)"
                lines.append(vix_line)
            if sentiment.advance_decline_ratio:
                lines.append(f"- Advance/Decline Ratio: {sentiment.advance_decline_ratio}")
            if sentiment.new_high_new_low_ratio:
                lines.append(f"- New High/New Low Ratio: {sentiment.new_high_new_low_ratio}")
            if sentiment.put_call_ratio:
                lines.append(f"- Put/Call Ratio: {sentiment.put_call_ratio}")

            # T-018: Sector heat
            sector_lines = self._format_sector_heat(context, is_en=True)
            if sector_lines:
                lines.append("- Sector Heat:")
                lines.extend(sector_lines)

            if sentiment.source_notes:
                lines.append(f"- Data Sources: {', '.join(sentiment.source_notes)}")
        else:
            # T-018: enhanced temperature line
            temp_line = f"- 情绪温度：{temp_zh_map.get(sentiment.temperature, sentiment.temperature)}（评分 {sentiment.fear_greed_score}/100"
            if sentiment.temperature_score is not None:
                temp_line += f"，连续值 {sentiment.temperature_score}"
            z = getattr(sentiment, 'fear_greed_z', None)
            if z is not None and isinstance(z, (int, float)):
                temp_line += f"，z-score {z:+.1f}"
            if sentiment.fear_greed_percentile_1y is not None:
                temp_line += f"，1年分位数 {sentiment.fear_greed_percentile_1y}%"
            temp_line += "）"

            interp = self._build_sentiment_interp(sentiment, is_en=False)
            if interp:
                temp_line += f"\n  解读：{interp}"

            lines = ["## 市场背景（今日大盘情绪）", temp_line]
            if sentiment.breadth_health:
                lines.append(f"- 市场广度：{breadth_zh_map.get(sentiment.breadth_health, sentiment.breadth_health)}")
            if sentiment.regime:
                lines.append(f"- 市场状态：{regime_zh_map.get(sentiment.regime, sentiment.regime)}")
            if sentiment.vix_or_equivalent is not None:
                vix_line = f"- VIX/波指：{sentiment.vix_or_equivalent}"
                if sentiment.fear_greed_percentile_1y is not None:
                    vix_line += f"（1年分位数 {sentiment.fear_greed_percentile_1y}%）"
                lines.append(vix_line)
            if sentiment.advance_decline_ratio:
                lines.append(f"- 涨跌比：{sentiment.advance_decline_ratio}")
            if sentiment.new_high_new_low_ratio:
                lines.append(f"- 新高新低比：{sentiment.new_high_new_low_ratio}")
            if sentiment.put_call_ratio:
                lines.append(f"- Put/Call比率：{sentiment.put_call_ratio}")

            # T-018: Sector heat
            sector_lines = self._format_sector_heat(context, is_en=False)
            if sector_lines:
                lines.append("- 板块热度：")
                lines.extend(sector_lines)

            if sentiment.source_notes:
                lines.append(f"- 数据来源：{', '.join(sentiment.source_notes)}")

        lines.append("")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _build_sentiment_interp(sentiment, is_en: bool = False) -> str:
        """T-018: Build plain-language interpretation of the sentiment data."""
        pctl = getattr(sentiment, 'fear_greed_percentile_1y', None)
        score = sentiment.fear_greed_score

        if pctl is not None and score is not None:
            if pctl > 80:
                if is_en:
                    return "Market sentiment is in the top 20% of the past year — elevated greed territory, consider tightening stop-losses"
                else:
                    return "当前市场情绪处于过去一年中最乐观的 20% 区间，偏贪婪，建议收紧止损"
            elif pctl > 60:
                if is_en:
                    return "Sentiment is above median for the past year, moderately optimistic but not extreme"
                else:
                    return "情绪处于过去一年中偏乐观区间，但尚未达到极端贪婪水平"
            elif pctl < 20:
                if is_en:
                    return "Sentiment is in the bottom 20% of the past year — elevated fear, contrarian opportunities may exist"
                else:
                    return "市场情绪处于过去一年中最悲观的 20% 区间，极度恐惧中可能存在逆向机会"
            elif pctl < 40:
                if is_en:
                    return "Sentiment is below median, cautious but not panicked"
                else:
                    return "情绪处于过去一年中偏悲观区间，但尚未达到极端恐惧水平"
            else:
                if is_en:
                    return "Sentiment is near the middle of the past year's range — no strong directional signal"
                else:
                    return "情绪处于过去一年中位附近，无明显方向性信号"

        if score is not None:
            if score > 70:
                return "情绪偏贪婪，注意追高风险" if not is_en else "Greed elevated, watch for overbought risk"
            elif score < 30:
                return "情绪偏恐惧，可能存在逆向机会" if not is_en else "Fear elevated, potential contrarian setup"
        return ""

    @staticmethod
    def _format_capital_flow_section(context: Dict[str, Any], report_language: str) -> str:
        """Format the capital flow section injected after market background (T-020)."""
        from src.services.capital_flow_service import CapitalFlow

        cf = context.get("capital_flow")
        if cf is None:
            return ""

        if not isinstance(cf, CapitalFlow) or not cf.is_available:
            if report_language == "en":
                return "## Capital Flow\nCapital flow data unavailable.\n\n"
            return "## 资金面\n资金面数据不可用。\n\n"

        is_en = report_language == "en"
        lines: list[str] = []

        if is_en:
            lines.append("## Capital Flow & Microstructure\n")
        else:
            lines.append("## 资金面（主力动向）\n")

        # 北向资金
        if cf.north_bound_flow_5d is not None:
            direction = "net inflow" if cf.north_bound_flow_5d > 0 else "net outflow"
            if is_en:
                lines.append(f"- North-bound (5d): {cf.north_bound_flow_5d:+.2f} 亿 CNY ({direction})")
            else:
                label = "净流入" if cf.north_bound_flow_5d > 0 else "净流出"
                lines.append(f"- 北向资金（5日）：{cf.north_bound_flow_5d:+.2f} 亿元（{label}）")
            if cf.north_bound_holding_pct is not None:
                chg = ""
                if cf.north_bound_holding_change_5d is not None:
                    chg = f"，5日变化 {cf.north_bound_holding_change_5d:+.2f}%"
                if is_en:
                    lines.append(f"  Holdings: {cf.north_bound_holding_pct}%{chg}")
                else:
                    lines.append(f"  持仓占比：{cf.north_bound_holding_pct}%{chg}")

        # 主力资金
        if cf.main_force_direction is not None:
            dir_map = {"inflow": "主力净流入", "outflow": "主力净流出", "balanced": "主力资金均衡"}
            dir_en = {"inflow": "net inflow", "outflow": "net outflow", "balanced": "balanced"}
            net_str = ""
            if cf.main_force_net_flow_5d is not None:
                net_str = f" ({cf.main_force_net_flow_5d:+.1f} 万元)" if not is_en else f" ({cf.main_force_net_flow_5d:+.1f} 万 CNY)"
            if is_en:
                lines.append(f"- Main force (5d): {dir_en.get(cf.main_force_direction, cf.main_force_direction)}{net_str}")
            else:
                lines.append(f"- 主力资金（5日）：{dir_map.get(cf.main_force_direction, cf.main_force_direction)}{net_str}")

        # 大单成交
        if cf.large_order_ratio_5d is not None:
            if is_en:
                lines.append(f"- Large order ratio (5d): {cf.large_order_ratio_5d}%")
            else:
                lines.append(f"- 大单成交占比（5日）：{cf.large_order_ratio_5d}%")

        # 板块轮动
        sector_rot = context.get("sector_rotation", {})
        if sector_rot:
            accelerating_in = [s for s, v in sector_rot.items() if v == "accelerating_in"]
            accelerating_out = [s for s, v in sector_rot.items() if v == "accelerating_out"]
            if accelerating_in:
                if is_en:
                    lines.append(f"- Sectors with accelerating inflow: {', '.join(accelerating_in[:5])}")
                else:
                    lines.append(f"- 资金加速流入板块：{'、'.join(accelerating_in[:5])}")
            if accelerating_out:
                if is_en:
                    lines.append(f"- Sectors with accelerating outflow: {', '.join(accelerating_out[:5])}")
                else:
                    lines.append(f"- 资金加速流出板块：{'、'.join(accelerating_out[:5])}")

        # 数据来源
        if cf.source_notes:
            if is_en:
                lines.append(f"- Sources: {', '.join(cf.source_notes)}")
            else:
                src_map = {
                    "north_bound": "北向资金",
                    "main_force": "主力资金",
                    "hk_connect": "港股通",
                    "us_volume_proxy": "美股量能代理",
                    "volume_anomaly_bullish": "放量偏多",
                    "volume_anomaly_bearish": "放量偏空",
                }
                translated = [src_map.get(s, s) for s in cf.source_notes]
                lines.append(f"- 数据来源：{'、'.join(translated)}")

        llm_hint = (
            "**LLM 指引**：请结合资金面数据判断当前走势的可持续性。"
            "北向/主力持续流入+技术面看多=增强信号；"
            "技术面看多但主力持续流出=警惕诱多。"
            "若资金面数据不可用或板块数据缺失，仅基于技术面和基本面独立判断，不要虚构资金流向。"
        ) if not is_en else (
            "**LLM guidance**: Assess sustainability of current trend using capital flow data. "
            "North-bound/main force inflow + bullish technicals = stronger signal. "
            "Bullish technicals with persistent main force outflow = caution (potential bull trap). "
            "If capital flow data is unavailable, rely on technicals and fundamentals only — do not fabricate flows."
        )
        lines.append(f"\n{llm_hint}\n")

        return "\n".join(lines) + "\n"

    @staticmethod
    def _format_sector_heat(context: dict, is_en: bool = False) -> list[str]:
        """T-018: Format sector sentiment heat indicators."""
        sector_sentiment = context.get('sector_sentiment')
        if not sector_sentiment:
            return []

        sector_labels = {
            "technology": "Technology" if is_en else "科技",
            "finance": "Finance" if is_en else "金融",
            "energy": "Energy" if is_en else "能源",
            "consumer": "Consumer" if is_en else "消费",
        }
        heat_icons = {
            "leading": "🔥",
            "lagging": "❄️",
            "neutral": "✅",
            "rotating_out": "⚠️",
        }
        heat_labels_en = {
            "leading": "leading", "lagging": "lagging",
            "neutral": "neutral", "rotating_out": "rotating out",
        }
        heat_labels_zh = {
            "leading": "领涨", "lagging": "滞后",
            "neutral": "中性", "rotating_out": "资金流出",
        }

        lines = []
        for sector_key in ["technology", "finance", "energy", "consumer"]:
            s = sector_sentiment.get(sector_key)
            if s is None:
                continue
            icon = heat_icons.get(s.heat, "  ")
            label = sector_labels.get(sector_key, sector_key)
            hl = heat_labels_en.get(s.heat, s.heat) if is_en else heat_labels_zh.get(s.heat, s.heat)
            detail = ""
            if s.strength_z is not None:
                detail += f" (z={s.strength_z:+.1f})" if isinstance(s.strength_z, (int, float)) else ""
            if s.volume_ratio_vs_20d is not None:
                detail += f" vol={s.volume_ratio_vs_20d:.1f}x"
            lines.append(f"  {icon} {label}：{hl}{detail}")
        return lines

    def _format_volume(self, volume: Optional[float]) -> str:
        """格式化成交量显示"""
        if volume is None:
            return 'N/A'
        if volume >= 1e8:
            return f"{volume / 1e8:.2f} 亿股"
        elif volume >= 1e4:
            return f"{volume / 1e4:.2f} 万股"
        else:
            return f"{volume:.0f} 股"
    
    def _format_amount(self, amount: Optional[float]) -> str:
        """格式化成交额显示"""
        if amount is None:
            return 'N/A'
        if amount >= 1e8:
            return f"{amount / 1e8:.2f} 亿元"
        elif amount >= 1e4:
            return f"{amount / 1e4:.2f} 万元"
        else:
            return f"{amount:.0f} 元"

    def _format_percent(self, value: Optional[float]) -> str:
        """格式化百分比显示"""
        if value is None:
            return 'N/A'
        try:
            return f"{float(value):.2f}%"
        except (TypeError, ValueError):
            return 'N/A'

    def _format_price(self, value: Optional[float]) -> str:
        """格式化价格显示"""
        if value is None:
            return 'N/A'
        try:
            return f"{float(value):.2f}"
        except (TypeError, ValueError):
            return 'N/A'

    def _build_market_snapshot(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """构建当日行情快照（展示用）"""
        today = context.get('today', {}) or {}
        realtime = context.get('realtime', {}) or {}
        yesterday = context.get('yesterday', {}) or {}

        prev_close = yesterday.get('close')
        close = today.get('close')
        high = today.get('high')
        low = today.get('low')

        amplitude = None
        change_amount = None
        if prev_close not in (None, 0) and high is not None and low is not None:
            try:
                amplitude = (float(high) - float(low)) / float(prev_close) * 100
            except (TypeError, ValueError, ZeroDivisionError):
                amplitude = None
        if prev_close is not None and close is not None:
            try:
                change_amount = float(close) - float(prev_close)
            except (TypeError, ValueError):
                change_amount = None

        snapshot = {
            "date": context.get('date', '未知'),
            "close": self._format_price(close),
            "open": self._format_price(today.get('open')),
            "high": self._format_price(high),
            "low": self._format_price(low),
            "prev_close": self._format_price(prev_close),
            "pct_chg": self._format_percent(today.get('pct_chg')),
            "change_amount": self._format_price(change_amount),
            "amplitude": self._format_percent(amplitude),
            "volume": self._format_volume(today.get('volume')),
            "amount": self._format_amount(today.get('amount')),
        }

        if realtime:
            snapshot.update({
                "price": self._format_price(realtime.get('price')),
                "volume_ratio": realtime.get('volume_ratio', 'N/A'),
                "turnover_rate": self._format_percent(realtime.get('turnover_rate')),
                "source": getattr(realtime.get('source'), 'value', realtime.get('source', 'N/A')),
            })

        return snapshot

    def _check_content_integrity(self, result: AnalysisResult) -> Tuple[bool, List[str]]:
        """Delegate to module-level check_content_integrity."""
        return check_content_integrity(result)

    def _build_integrity_complement_prompt(self, missing_fields: List[str], report_language: str = "zh") -> str:
        """Build complement instruction for missing mandatory fields."""
        report_language = normalize_report_language(report_language)
        if report_language == "en":
            lines = ["### Completion requirements: fill the missing mandatory fields below and output the full JSON again:"]
            for f in missing_fields:
                if f == "sentiment_score":
                    lines.append("- sentiment_score: integer score from 0 to 100")
                elif f == "operation_advice":
                    lines.append("- operation_advice: localized action advice")
                elif f == "analysis_summary":
                    lines.append("- analysis_summary: concise analysis summary")
                elif f == "dashboard.core_conclusion.one_sentence":
                    lines.append("- dashboard.core_conclusion.one_sentence: one-line decision")
                elif f == "dashboard.intelligence.risk_alerts":
                    lines.append("- dashboard.intelligence.risk_alerts: risk alert list (can be empty)")
                elif f == "dashboard.battle_plan.sniper_points.stop_loss":
                    lines.append("- dashboard.battle_plan.sniper_points.stop_loss: stop-loss level")
            return "\n".join(lines)

        lines = ["### 补全要求：请在上方分析基础上补充以下必填内容，并输出完整 JSON："]
        for f in missing_fields:
            if f == "sentiment_score":
                lines.append("- sentiment_score: 0-100 综合评分")
            elif f == "operation_advice":
                lines.append("- operation_advice: 买入/加仓/持有/减仓/卖出/观望")
            elif f == "analysis_summary":
                lines.append("- analysis_summary: 综合分析摘要")
            elif f == "dashboard.core_conclusion.one_sentence":
                lines.append("- dashboard.core_conclusion.one_sentence: 一句话决策")
            elif f == "dashboard.intelligence.risk_alerts":
                lines.append("- dashboard.intelligence.risk_alerts: 风险警报列表（可为空数组）")
            elif f == "dashboard.battle_plan.sniper_points.stop_loss":
                lines.append("- dashboard.battle_plan.sniper_points.stop_loss: 止损价")
        return "\n".join(lines)

    def _build_integrity_retry_prompt(
        self,
        base_prompt: str,
        previous_response: str,
        missing_fields: List[str],
        report_language: str = "zh",
    ) -> str:
        """Build retry prompt using the previous response as the complement baseline."""
        complement = self._build_integrity_complement_prompt(missing_fields, report_language=report_language)
        previous_output = previous_response.strip()
        if normalize_report_language(report_language) == "en":
            prefix = "### The previous output is below. Complete the missing fields based on that output and return the full JSON again. Do not omit existing fields:"
        else:
            prefix = "### 上一次输出如下，请在该输出基础上补齐缺失字段，并重新输出完整 JSON。不要省略已有字段："
        return "\n\n".join([
            base_prompt,
            prefix,
            previous_output,
            complement,
        ])

    def _apply_placeholder_fill(self, result: AnalysisResult, missing_fields: List[str]) -> None:
        """Delegate to module-level apply_placeholder_fill."""
        apply_placeholder_fill(result, missing_fields)

    @staticmethod
    def _summarize_structured_value(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, (int, float, bool)):
            return str(value)
        if isinstance(value, dict):
            parts: List[str] = []
            for key, item in value.items():
                text = GeminiAnalyzer._summarize_structured_value(item)
                if not text:
                    continue
                label = str(key).replace("_", " ")
                parts.append(f"{label}: {text}")
            return "; ".join(parts[:6])
        if isinstance(value, (list, tuple, set)):
            parts = [GeminiAnalyzer._summarize_structured_value(item) for item in value]
            parts = [part for part in parts if part]
            return "；".join(parts[:6])
        return str(value).strip()

    @classmethod
    def _normalize_string_list(cls, value: Any) -> List[str]:
        if not value:
            return []
        if isinstance(value, (list, tuple, set)):
            items = [cls._summarize_structured_value(item) for item in value]
            return [item for item in items if item]
        text = cls._summarize_structured_value(value)
        return [text] if text else []

    @classmethod
    def _normalize_numeric_score(cls, value: Any, default: int = 50) -> int:
        if value is None:
            return default
        if isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return max(0, min(100, int(round(float(value)))))
        if isinstance(value, dict):
            for key in ("sentiment_score", "overall_score", "score", "value", "rating"):
                if key not in value:
                    continue
                normalized = cls._normalize_numeric_score(value.get(key), default=-1)
                if normalized >= 0:
                    return normalized
            text = cls._summarize_structured_value(value)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                normalized = cls._normalize_numeric_score(item, default=-1)
                if normalized >= 0:
                    return normalized
            text = cls._summarize_structured_value(value)
        else:
            text = str(value).strip()
        if not text:
            return default
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return default
        try:
            return max(0, min(100, int(round(float(match.group(0))))))
        except (TypeError, ValueError):
            return default

    def _normalize_llm_payload(
        self,
        data: Dict[str, Any],
        report_language: str,
    ) -> Dict[str, Any]:
        payload = dict(data or {})
        dashboard = payload.get("dashboard")
        dashboard = dashboard if isinstance(dashboard, dict) else {}
        decision_dashboard = payload.get("decision_dashboard")
        if isinstance(decision_dashboard, dict):
            if not dashboard:
                dashboard = dict(decision_dashboard)
            else:
                for key, value in decision_dashboard.items():
                    if value and not dashboard.get(key):
                        dashboard[key] = value
            for key in ("stock_name", "decision_type", "decision_summary", "trend_prediction", "trend_status"):
                if decision_dashboard.get(key) and not payload.get(key):
                    payload[key] = decision_dashboard.get(key)
            if payload.get("sentiment_score") in (None, "", {}, []):
                for candidate_key in ("overall_score", "system_score", "score"):
                    candidate = decision_dashboard.get(candidate_key)
                    normalized = self._normalize_numeric_score(candidate, default=-1)
                    if normalized >= 0:
                        payload["sentiment_score"] = normalized
                        break

        core = dashboard.get("core_conclusion")
        core = core if isinstance(core, dict) else {}
        nested_intel = core.get("intelligence")
        if isinstance(nested_intel, dict) and not dashboard.get("intelligence"):
            dashboard["intelligence"] = nested_intel
        nested_battle = core.get("battle_plan")
        if isinstance(nested_battle, dict) and not dashboard.get("battle_plan"):
            dashboard["battle_plan"] = nested_battle
        top_core = payload.get("core_conclusion")
        if isinstance(top_core, dict):
            for key in ("one_sentence", "time_sensitivity", "signal_type"):
                if top_core.get(key) and not core.get(key):
                    core[key] = top_core.get(key)
            if isinstance(top_core.get("position_advice"), dict) and not core.get("position_advice"):
                core["position_advice"] = top_core.get("position_advice")
        elif isinstance(top_core, str) and top_core.strip() and not core.get("one_sentence"):
            core["one_sentence"] = top_core.strip()

        if not core.get("one_sentence"):
            for candidate_key in ("decision_summary", "decision_reason", "summary"):
                candidate = payload.get(candidate_key)
                if isinstance(candidate, str) and candidate.strip():
                    core["one_sentence"] = candidate.strip()
                    break

        position_analysis = payload.get("position_analysis")
        if isinstance(position_analysis, dict) and not core.get("position_advice"):
            no_position = (
                position_analysis.get("no_position")
                or position_analysis.get("no_position_advice")
                or position_analysis.get("entry_advice")
            )
            has_position = (
                position_analysis.get("has_position")
                or position_analysis.get("has_position_advice")
                or position_analysis.get("holding_advice")
                or position_analysis.get("exit_rationale")
            )
            advice_block = {}
            if no_position:
                advice_block["no_position"] = self._summarize_structured_value(no_position)
            if has_position:
                advice_block["has_position"] = self._summarize_structured_value(has_position)
            if advice_block:
                core["position_advice"] = advice_block

        if core:
            dashboard["core_conclusion"] = core

        intel = dashboard.get("intelligence")
        intel = intel if isinstance(intel, dict) else {}
        market_assessment = payload.get("market_assessment")
        market_assessment = market_assessment if isinstance(market_assessment, dict) else {}
        if not intel.get("sentiment_summary"):
            for candidate in (
                payload.get("market_sentiment"),
                market_assessment.get("overall_sentiment"),
                payload.get("trend_assessment"),
            ):
                text = self._summarize_structured_value(candidate)
                if text:
                    intel["sentiment_summary"] = text
                    break
        if not intel.get("earnings_outlook"):
            for candidate in (
                payload.get("earnings_outlook"),
                payload.get("fundamental_analysis"),
            ):
                text = self._summarize_structured_value(candidate)
                if text:
                    intel["earnings_outlook"] = text
                    break
        if not intel.get("latest_news"):
            for candidate in (payload.get("latest_news"), payload.get("news_summary")):
                text = self._summarize_structured_value(candidate)
                if text:
                    intel["latest_news"] = text
                    break
        if not intel.get("risk_alerts"):
            for candidate in (
                payload.get("risk_alerts"),
                payload.get("risk_factors"),
                payload.get("risks"),
            ):
                items = self._normalize_string_list(candidate)
                if items:
                    intel["risk_alerts"] = items
                    break
        if not intel.get("positive_catalysts"):
            for candidate in (
                payload.get("positive_catalysts"),
                payload.get("positive_factors"),
                market_assessment.get("key_observations"),
            ):
                items = self._normalize_string_list(candidate)
                if items:
                    intel["positive_catalysts"] = items
                    break
        if intel:
            dashboard["intelligence"] = intel

        battle = dashboard.get("battle_plan")
        battle = battle if isinstance(battle, dict) else {}
        sniper = battle.get("sniper_points")
        sniper = sniper if isinstance(sniper, dict) else {}
        scalar_candidates = (
            ("ideal_buy", ("ideal_buy", "entry_price", "buy_price", "support_level")),
            ("secondary_buy", ("secondary_buy", "pullback_buy", "current_price")),
            ("stop_loss", ("stop_loss", "stop_loss_price")),
            ("take_profit", ("take_profit", "target_price", "resistance_level")),
        )
        for target_key, candidate_keys in scalar_candidates:
            if sniper.get(target_key):
                continue
            for candidate_key in candidate_keys:
                candidate = payload.get(candidate_key)
                if candidate not in (None, "", []):
                    sniper[target_key] = candidate
                    break
        price_target_range = payload.get("price_target_range")
        if isinstance(price_target_range, dict):
            for target_key, candidate_keys in (
                ("ideal_buy", ("optimal_buy_zone", "buy_zone", "entry_zone", "support_levels")),
                ("secondary_buy", ("secondary_buy", "pullback_buy", "watch_zone")),
                ("stop_loss", ("stop_loss", "stop_loss_level", "support_levels")),
                ("take_profit", ("target_price", "price_target", "resistance_levels")),
            ):
                if sniper.get(target_key):
                    continue
                for candidate_key in candidate_keys:
                    candidate = price_target_range.get(candidate_key)
                    text = self._summarize_structured_value(candidate)
                    if text:
                        sniper[target_key] = text
                        break
        if sniper:
            battle["sniper_points"] = sniper

        position_strategy = battle.get("position_strategy")
        position_strategy = position_strategy if isinstance(position_strategy, dict) else {}
        if isinstance(position_analysis, dict):
            for target_key, candidate_keys in (
                ("suggested_position", ("suggested_position", "position_size")),
                ("entry_plan", ("entry_plan", "entry_advice")),
                ("risk_control", ("risk_control", "risk_management")),
            ):
                if position_strategy.get(target_key):
                    continue
                for candidate_key in candidate_keys:
                    candidate = position_analysis.get(candidate_key)
                    text = self._summarize_structured_value(candidate)
                    if text:
                        position_strategy[target_key] = text
                        break
        entry_strategy = payload.get("entry_strategy")
        if isinstance(entry_strategy, dict):
            for target_key, candidate_keys in (
                ("entry_plan", ("entry_plan", "buy_strategy", "timing")),
                ("risk_control", ("risk_control", "stop_loss_strategy", "risk_management")),
            ):
                if position_strategy.get(target_key):
                    continue
                for candidate_key in candidate_keys:
                    text = self._summarize_structured_value(entry_strategy.get(candidate_key))
                    if text:
                        position_strategy[target_key] = text
                        break
        if position_strategy:
            battle["position_strategy"] = position_strategy
        if battle:
            dashboard["battle_plan"] = battle

        payload["dashboard"] = dashboard

        if payload.get("sentiment_score") in (None, "", {}, []):
            for candidate in (
                payload.get("overall_score"),
                payload.get("system_score"),
                dashboard.get("overall_score"),
                dashboard.get("system_score"),
                market_assessment.get("score"),
            ):
                normalized = self._normalize_numeric_score(candidate, default=-1)
                if normalized >= 0:
                    payload["sentiment_score"] = normalized
                    break

        if not payload.get("analysis_summary"):
            payload["analysis_summary"] = (
                self._summarize_structured_value(payload.get("decision_summary"))
                or self._summarize_structured_value(core.get("one_sentence"))
                or ("Analysis completed" if report_language == "en" else "分析完成")
            )

        if not payload.get("operation_advice"):
            decision_type = str(payload.get("decision_type", "") or "").lower()
            localized_defaults = {
                "en": {"buy": "Buy", "hold": "Hold", "sell": "Sell"},
                "zh": {"buy": "买入", "hold": "持有", "sell": "卖出"},
            }
            payload["operation_advice"] = localized_defaults["en" if report_language == "en" else "zh"].get(
                decision_type,
                "Hold" if report_language == "en" else "持有",
            )

        for key in (
            "fundamental_analysis",
            "news_summary",
            "market_sentiment",
            "hot_topics",
            "buy_reason",
            "risk_warning",
            "key_points",
        ):
            value = payload.get(key)
            if isinstance(value, (dict, list, tuple, set)):
                payload[key] = self._summarize_structured_value(value)

        return payload

    def _parse_response(
        self, 
        response_text: str, 
        code: str, 
        name: str
    ) -> AnalysisResult:
        """
        解析 Gemini 响应（决策仪表盘版）
        
        尝试从响应中提取 JSON 格式的分析结果，包含 dashboard 字段
        如果解析失败，尝试智能提取或返回默认结果
        """
        try:
            report_language = normalize_report_language(
                getattr(self._get_runtime_config(), "report_language", "zh")
            )
            # 清理响应文本：移除 markdown 代码块标记
            cleaned_text = response_text
            if '```json' in cleaned_text:
                cleaned_text = cleaned_text.replace('```json', '').replace('```', '')
            elif '```' in cleaned_text:
                cleaned_text = cleaned_text.replace('```', '')
            
            # 尝试找到 JSON 内容
            json_start = cleaned_text.find('{')
            json_end = cleaned_text.rfind('}') + 1
            
            if json_start >= 0 and json_end > json_start:
                json_str = cleaned_text[json_start:json_end]
                
                # 尝试修复常见的 JSON 问题
                json_str = self._fix_json_string(json_str)
                
                data = json.loads(json_str)
                data = self._normalize_llm_payload(data, report_language)

                # Schema validation (lenient: on failure, continue with raw dict)
                try:
                    AnalysisReportSchema.model_validate(data)
                except Exception as e:
                    logger.warning(
                        "LLM report schema validation failed, continuing with raw dict: %s",
                        str(e)[:100],
                    )

                # 提取 dashboard 数据
                dashboard = normalize_dashboard_by_market(data.get('dashboard', None), code)

                # 优先使用 AI 返回的股票名称（如果原名称无效或包含代码）
                ai_stock_name = data.get('stock_name')
                if ai_stock_name and (name.startswith('股票') or name == code or 'Unknown' in name or '待确认' in name):
                    name = ai_stock_name

                # 解析所有字段，使用默认值防止缺失
                # 解析 decision_type，如果没有则根据 operation_advice 推断
                decision_type = data.get('decision_type', '')
                if not decision_type:
                    op = data.get('operation_advice', 'Hold' if report_language == "en" else '持有')
                    decision_type = infer_decision_type_from_advice(op, default='hold')
                
                # 提取 LLM override 请求
                llm_override = data.get('llm_override', None)

                return AnalysisResult(
                    code=code,
                    name=name,
                    # 核心指标
                    sentiment_score=self._normalize_numeric_score(
                        data.get('sentiment_score', data.get('overall_score', data.get('system_score', 50))),
                        default=50,
                    ),
                    trend_prediction=data.get('trend_prediction', 'Sideways' if report_language == "en" else '震荡'),
                    operation_advice=data.get('operation_advice', 'Hold' if report_language == "en" else '持有'),
                    decision_type=decision_type,
                    confidence_level=localize_confidence_level(
                        data.get('confidence_level', 'Medium' if report_language == "en" else '中'),
                        report_language,
                    ),
                    report_language=report_language,
                    # 决策仪表盘
                    dashboard=dashboard,
                    # 走势分析
                    trend_analysis=data.get('trend_analysis', ''),
                    short_term_outlook=data.get('short_term_outlook', ''),
                    medium_term_outlook=data.get('medium_term_outlook', ''),
                    # 技术面
                    technical_analysis=data.get('technical_analysis', ''),
                    ma_analysis=data.get('ma_analysis', ''),
                    volume_analysis=data.get('volume_analysis', ''),
                    pattern_analysis=data.get('pattern_analysis', ''),
                    # 基本面
                    fundamental_analysis=data.get('fundamental_analysis', ''),
                    sector_position=data.get('sector_position', ''),
                    company_highlights=data.get('company_highlights', ''),
                    # 情绪面/消息面
                    news_summary=data.get('news_summary', ''),
                    market_sentiment=data.get('market_sentiment', ''),
                    hot_topics=data.get('hot_topics', ''),
                    # 综合
                    analysis_summary=data.get('analysis_summary', 'Analysis completed' if report_language == "en" else '分析完成'),
                    key_points=data.get('key_points', ''),
                    risk_warning=data.get('risk_warning', ''),
                    buy_reason=data.get('buy_reason', ''),
                    # 元数据
                    search_performed=data.get('search_performed', False),
                    data_sources=data.get('data_sources', 'Technical data' if report_language == "en" else '技术面数据'),
                    trade_review=data.get('trade_review', None),
                    signal_override=llm_override,
                    success=True,
                )
            else:
                # 没有找到 JSON，标记为失败
                logger.warning(f"无法从响应中提取 JSON，标记为解析失败")
                return self._parse_text_response(response_text, code, name)
                
        except json.JSONDecodeError as e:
            logger.warning(f"JSON 解析失败: {e}，标记为解析失败")
            return self._parse_text_response(response_text, code, name)
    
    def _fix_json_string(self, json_str: str) -> str:
        """修复常见的 JSON 格式问题"""
        import re
        
        # 移除注释
        json_str = re.sub(r'//.*?\n', '\n', json_str)
        json_str = re.sub(r'/\*.*?\*/', '', json_str, flags=re.DOTALL)
        
        # 修复尾随逗号
        json_str = re.sub(r',\s*}', '}', json_str)
        json_str = re.sub(r',\s*]', ']', json_str)
        
        # 确保布尔值是小写
        json_str = json_str.replace('True', 'true').replace('False', 'false')
        
        # fix by json-repair
        json_str = repair_json(json_str)
        
        return json_str

    def _validate_json_response(self, text: str) -> None:
        """Validate that *text* contains a parseable JSON object.

        Used as the ``response_validator`` argument to :meth:`_call_litellm` so
        that a JSON-less or unparseable reply from the primary model is treated
        as a model failure and triggers fallback to the next configured model.

        Raises:
            ValueError: if no JSON object is found in *text*.
            json.JSONDecodeError: if the extracted JSON cannot be parsed (after
                :meth:`_fix_json_string` attempts repair).
        """
        cleaned = text
        if "```json" in cleaned:
            cleaned = cleaned.replace("```json", "").replace("```", "")
        elif "```" in cleaned:
            cleaned = cleaned.replace("```", "")

        json_start = cleaned.find("{")
        json_end = cleaned.rfind("}") + 1

        if json_start < 0 or json_end <= json_start:
            raise ValueError("No JSON object found in LLM response")

        json_str = cleaned[json_start:json_end]
        json_str = self._fix_json_string(json_str)
        json.loads(json_str)
    
    def _parse_text_response(
        self, 
        response_text: str, 
        code: str, 
        name: str
    ) -> AnalysisResult:
        """从纯文本响应中尽可能提取分析信息"""
        report_language = normalize_report_language(
            getattr(self._get_runtime_config(), "report_language", "zh")
        )
        # 尝试识别关键词来判断情绪
        sentiment_score = 50
        trend = 'Sideways' if report_language == "en" else '震荡'
        advice = 'Hold' if report_language == "en" else '持有'
        
        text_lower = response_text.lower()
        
        # 简单的情绪识别
        positive_keywords = ['看多', '买入', '上涨', '突破', '强势', '利好', '加仓', 'bullish', 'buy']
        negative_keywords = ['看空', '卖出', '下跌', '跌破', '弱势', '利空', '减仓', 'bearish', 'sell']
        
        positive_count = sum(1 for kw in positive_keywords if kw in text_lower)
        negative_count = sum(1 for kw in negative_keywords if kw in text_lower)
        
        if positive_count > negative_count + 1:
            sentiment_score = 65
            trend = 'Bullish' if report_language == "en" else '看多'
            advice = 'Buy' if report_language == "en" else '买入'
            decision_type = 'buy'
        elif negative_count > positive_count + 1:
            sentiment_score = 35
            trend = 'Bearish' if report_language == "en" else '看空'
            advice = 'Sell' if report_language == "en" else '卖出'
            decision_type = 'sell'
        else:
            decision_type = 'hold'
        
        # 截取前500字符作为摘要
        summary = response_text[:500] if response_text else ('No analysis result' if report_language == "en" else '无分析结果')
        
        return AnalysisResult(
            code=code,
            name=name,
            sentiment_score=sentiment_score,
            trend_prediction=trend,
            operation_advice=advice,
            decision_type=decision_type,
            confidence_level='Low' if report_language == "en" else '低',
            analysis_summary=summary,
            key_points='JSON parsing failed; treat this as best-effort output.' if report_language == "en" else 'JSON解析失败，仅供参考',
            risk_warning='The result may be inaccurate. Cross-check with other information.' if report_language == "en" else '分析结果可能不准确，建议结合其他信息判断',
            raw_response=response_text,
            success=False,
            error_message='LLM response is not valid JSON; analysis result will not be persisted',
            report_language=report_language,
        )
