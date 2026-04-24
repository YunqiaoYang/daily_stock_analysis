# -*- coding: utf-8 -*-
"""Multi-strategy stock screener service."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import logging
from typing import Any, Callable, Dict, Iterable, List, Optional

import pandas as pd

from data_provider.base import canonical_stock_code, normalize_stock_code
from src.config import get_config
from src.core.runtime_factory import build_fetcher_manager, build_search_service
from src.repositories.stock_repo import StockRepository
from src.search_service import SearchResponse
from src.services.futu_stock_list_service import get_futu_stock_list_snapshot
from src.stock_analyzer import analyze_stock_auto
from src.stock_classifier import Market, detect_market

logger = logging.getLogger(__name__)


class ScreenerStrategy(str, Enum):
    """Supported screening strategies."""

    ULTRA_SHORT = "ultra_short"
    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"
    HOT_THEME = "hot_theme"
    POPULAR = "popular"
    UNDERVALUED = "undervalued"


class ScreenerMarket(str, Enum):
    """Supported market filters."""

    ALL = "all"
    CN = "cn"
    HK = "hk"
    US = "us"


class ScreenerUniverseType(str, Enum):
    """Supported candidate pool sources."""

    CUSTOM = "custom"
    WATCHLIST = "watchlist"
    STOCK_LIST = "stock_list"
    LOCAL_HISTORY = "local_history"


STRATEGY_DESCRIPTIONS: Dict[ScreenerStrategy, str] = {
    ScreenerStrategy.ULTRA_SHORT: "偏 1-5 日节奏，强调量价爆发、近端突破与短新闻催化。",
    ScreenerStrategy.SHORT_TERM: "偏 1-4 周趋势延续，强调均线结构、量能确认与回踩买点。",
    ScreenerStrategy.LONG_TERM: "偏中长期布局，强调估值、盈利质量、长期趋势与风险过滤。",
    ScreenerStrategy.HOT_THEME: "寻找近期主线热点，强调涨幅、量能、资金与事件密度。",
    ScreenerStrategy.POPULAR: "寻找近期高关注高活跃标的，强调成交、振幅、新闻覆盖与热度。",
    ScreenerStrategy.UNDERVALUED: "寻找低估值但不是明显价值陷阱的标的，强调估值、质量和趋势下限。",
}

NEWS_WEIGHT_BY_STRATEGY: Dict[ScreenerStrategy, float] = {
    ScreenerStrategy.ULTRA_SHORT: 0.25,
    ScreenerStrategy.SHORT_TERM: 0.20,
    ScreenerStrategy.LONG_TERM: 0.15,
    ScreenerStrategy.HOT_THEME: 0.30,
    ScreenerStrategy.POPULAR: 0.35,
    ScreenerStrategy.UNDERVALUED: 0.20,
}

POSITIVE_NEWS_KEYWORDS = (
    "upgrade",
    "beat",
    "record",
    "strong",
    "surge",
    "rebound",
    "breakout",
    "backlog",
    "guidance raised",
    "订单",
    "中标",
    "回购",
    "预增",
    "上调",
    "突破",
    "创新高",
    "利好",
    "签约",
    "增持",
)

NEGATIVE_NEWS_KEYWORDS = (
    "downgrade",
    "miss",
    "lawsuit",
    "investigation",
    "probe",
    "delay",
    "warning",
    "cut guidance",
    "fraud",
    "减持",
    "处罚",
    "诉讼",
    "亏损",
    "爆雷",
    "立案",
    "问询",
    "违约",
    "下调",
)

HOT_NEWS_KEYWORDS = (
    "ai",
    "robot",
    "chip",
    "semiconductor",
    "cloud",
    "nuclear",
    "battery",
    "新质生产力",
    "机器人",
    "算力",
    "芯片",
    "半导体",
    "低空",
    "军工",
    "电池",
    "新能源",
)


@dataclass
class ScreenerCandidate:
    """In-memory representation of a screened stock."""

    stock_code: str
    stock_name: str
    market: str
    strategy: str
    signal: str
    data_score: float
    news_score: float = 50.0
    total_score: float = 50.0
    tags: List[str] = field(default_factory=list)
    rationale: List[str] = field(default_factory=list)
    risks: List[str] = field(default_factory=list)
    coverage: Dict[str, str] = field(default_factory=dict)
    metrics: Dict[str, Optional[float]] = field(default_factory=dict)
    news_support: List[Dict[str, Optional[str]]] = field(default_factory=list)

    def to_dict(self, rank: int) -> Dict[str, Any]:
        return {
            "rank": rank,
            "stock_code": self.stock_code,
            "stock_name": self.stock_name,
            "market": self.market,
            "strategy": self.strategy,
            "signal": self.signal,
            "data_score": round(self.data_score, 2),
            "news_score": round(self.news_score, 2),
            "total_score": round(self.total_score, 2),
            "tags": _dedupe_strings(self.tags),
            "rationale": _dedupe_strings(self.rationale),
            "risks": _dedupe_strings(self.risks),
            "coverage": self.coverage,
            "metrics": _round_metrics(self.metrics),
            "news_support": self.news_support,
        }


def _dedupe_strings(values: Iterable[str], limit: int = 6) -> List[str]:
    seen = set()
    items: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        items.append(text)
        if len(items) >= limit:
            break
    return items


def _round_metrics(metrics: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    rounded: Dict[str, Optional[float]] = {}
    for key, value in metrics.items():
        if value is None:
            rounded[key] = None
        elif isinstance(value, (int, float)):
            rounded[key] = round(float(value), 4 if abs(float(value)) < 1 else 2)
        else:
            rounded[key] = value
    return rounded


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    return parsed


def _score_linear(value: Optional[float], low: float, high: float) -> Optional[float]:
    if value is None:
        return None
    if high == low:
        return 100.0 if value >= high else 0.0
    if value <= low:
        return 0.0
    if value >= high:
        return 100.0
    return (value - low) / (high - low) * 100.0


def _score_inverse(value: Optional[float], good_low: float, bad_high: float) -> Optional[float]:
    if value is None or value <= 0:
        return None
    if value <= good_low:
        return 100.0
    if value >= bad_high:
        return 0.0
    return (bad_high - value) / (bad_high - good_low) * 100.0


def _score_centered(value: Optional[float], ideal: float, tolerance: float) -> Optional[float]:
    if value is None:
        return None
    distance = abs(value - ideal)
    if distance >= tolerance:
        return 0.0
    return max(0.0, 100.0 - distance / tolerance * 100.0)


def _weighted_score(parts: List[tuple[float, Optional[float]]], *, default: float = 50.0) -> float:
    weighted = [(weight, score) for weight, score in parts if score is not None]
    if not weighted:
        return default
    total_weight = sum(weight for weight, _ in weighted)
    return sum(weight * float(score) for weight, score in weighted) / total_weight


def _market_detection_code(code: str) -> str:
    normalized = canonical_stock_code(str(code or "").strip())
    if not normalized:
        return ""
    if normalized.endswith(".US"):
        return canonical_stock_code(normalized[:-3])
    return normalize_stock_code(normalized)


def _market_label(code: str) -> str:
    market = detect_market(_market_detection_code(code) or code)
    if market == Market.HK:
        return "HK"
    if market == Market.US:
        return "US"
    return "CN"


def _resolve_signal(score: float) -> str:
    if score >= 80:
        return "STRONG_BUY"
    if score >= 65:
        return "BUY"
    if score >= 50:
        return "WATCH"
    if score >= 35:
        return "AVOID"
    return "HIGH_RISK"


class StockScreenerService:
    """Rank stock candidates by market, strategy, data, and news support."""

    def __init__(
        self,
        *,
        fetcher_manager=None,
        search_service=None,
        stock_repo: Optional[StockRepository] = None,
        config=None,
    ):
        self.config = config or get_config()
        self.fetcher_manager = fetcher_manager or build_fetcher_manager()
        self.search_service = search_service or build_search_service(self.config)
        self.stock_repo = stock_repo or StockRepository()

    def run_screener(
        self,
        *,
        strategy: ScreenerStrategy | str,
        market: ScreenerMarket | str = ScreenerMarket.ALL,
        universe_type: ScreenerUniverseType | str = ScreenerUniverseType.STOCK_LIST,
        codes: Optional[List[str]] = None,
        watchlist_group: Optional[str] = None,
        candidate_limit: int = 30,
        result_limit: int = 10,
        include_news: bool = True,
        news_top_k: int = 8,
        news_per_stock: int = 3,
        progress_callback: Optional[Callable[[int, Optional[str]], None]] = None,
    ) -> Dict[str, Any]:
        strategy = ScreenerStrategy(strategy)
        market = ScreenerMarket(market)
        universe_type = ScreenerUniverseType(universe_type)
        candidate_limit = max(1, min(int(candidate_limit), 200))
        result_limit = max(1, min(int(result_limit), 50))
        news_top_k = max(0, min(int(news_top_k), candidate_limit))
        news_per_stock = max(0, min(int(news_per_stock), 10))

        pool_codes, universe_meta = self._resolve_universe(
            market=market,
            universe_type=universe_type,
            codes=codes or [],
            watchlist_group=watchlist_group,
            candidate_limit=candidate_limit,
        )
        if progress_callback:
            progress_callback(
                8,
                f"股票池已解析，共 {len(pool_codes)} 只候选股票",
            )
        if not pool_codes:
            raise ValueError(str(universe_meta.get("message") or "未提供任何可筛选股票"))

        candidates: List[ScreenerCandidate] = []
        selected_codes = pool_codes[:candidate_limit]
        total_candidates = len(selected_codes)
        for index, code in enumerate(selected_codes, start=1):
            candidate = None
            try:
                candidate = self._evaluate_candidate(code=code, strategy=strategy)
            except Exception:
                logger.exception("跳过 %s：选股评估失败", code)
            if progress_callback and total_candidates > 0:
                progress = 8 + int(index / total_candidates * 62)
                progress_callback(progress, f"正在评估候选股票 {index}/{total_candidates}")
            if candidate is None:
                continue
            candidates.append(candidate)

        if not candidates:
            raise ValueError("当前股票池没有足够的历史数据，无法完成选股")

        candidates.sort(key=lambda item: item.data_score, reverse=True)
        if progress_callback:
            progress_callback(74, "数据评分完成，正在整理候选排序")

        news_enriched_count = 0
        if include_news and news_top_k > 0 and news_per_stock > 0:
            total_news_targets = min(len(candidates), news_top_k)
            for index, candidate in enumerate(candidates[:news_top_k], start=1):
                self._enrich_candidate_with_news(candidate, strategy=strategy, max_results=news_per_stock)
                if candidate.coverage.get("news") == "ok":
                    news_enriched_count += 1
                if progress_callback and total_news_targets > 0:
                    progress = 74 + int(index / total_news_targets * 20)
                    progress_callback(progress, f"正在补充新闻证据 {index}/{total_news_targets}")
        else:
            for candidate in candidates:
                candidate.coverage["news"] = "disabled"
                candidate.total_score = candidate.data_score

        for candidate in candidates:
            if candidate.total_score == 50.0 and candidate.coverage.get("news") != "ok":
                candidate.total_score = candidate.data_score

        candidates.sort(key=lambda item: (item.total_score, item.data_score), reverse=True)
        returned = candidates[:result_limit]
        if progress_callback:
            progress_callback(98, "选股完成，正在生成结果")

        market_counter = Counter(item.market for item in returned)
        return {
            "strategy": strategy.value,
            "strategy_description": STRATEGY_DESCRIPTIONS[strategy],
            "market": market.value,
            "generated_at": datetime.now().isoformat(),
            "universe": universe_meta,
            "summary": {
                "evaluated_count": len(candidates),
                "returned_count": len(returned),
                "include_news": include_news,
                "news_enriched_count": news_enriched_count,
                "market_breakdown": dict(sorted(market_counter.items())),
            },
            "items": [candidate.to_dict(rank=index + 1) for index, candidate in enumerate(returned)],
        }

    def _resolve_universe(
        self,
        *,
        market: ScreenerMarket,
        universe_type: ScreenerUniverseType,
        codes: List[str],
        watchlist_group: Optional[str],
        candidate_limit: int,
    ) -> tuple[List[str], Dict[str, Any]]:
        resolved_type = universe_type.value
        message = ""

        if universe_type == ScreenerUniverseType.CUSTOM:
            normalized_codes = self._normalize_codes(codes)
            if not normalized_codes:
                raise ValueError("自定义股票池为空，请传入 codes")
        elif universe_type == ScreenerUniverseType.STOCK_LIST:
            normalized_codes = self._normalize_codes(list(getattr(self.config, "stock_list", []) or []))
            message = (
                "已使用后端 STOCK_LIST 作为选股股票池。"
                if normalized_codes
                else "后端 STOCK_LIST 为空，请在系统设置中配置股票代码，或切换到自定义 / 富途 / 本地历史股票池。"
            )
        elif universe_type == ScreenerUniverseType.LOCAL_HISTORY:
            local_limit = max(candidate_limit * 4, 50)
            normalized_codes = self._load_local_history_codes(
                market=market,
                min_rows=30,
                target_count=local_limit,
            )
            message = "已使用本地数据库中已有历史行情的股票池。"
        else:
            snapshot = get_futu_stock_list_snapshot(self.config)
            resolved_type = "watchlist" if snapshot.get("source") == "futu_watchlist" else "stock_list"
            message = str(snapshot.get("message", "") or "").strip()
            if watchlist_group:
                groups = snapshot.get("groups") or []
                matched = next((group for group in groups if group.get("group_name") == watchlist_group), None)
                if matched is None and snapshot.get("source") == "futu_watchlist":
                    raise ValueError(f"未找到富途分组: {watchlist_group}")
                items = matched.get("items", []) if matched else snapshot.get("items", [])
            else:
                items = snapshot.get("items", [])
            normalized_codes = self._normalize_codes(item.get("stock_code") for item in items)

        filtered_codes = [
            code for code in normalized_codes
            if market == ScreenerMarket.ALL or _market_label(code).lower() == market.value
        ]
        if not filtered_codes and normalized_codes and market != ScreenerMarket.ALL:
            message = (
                f"当前股票池有 {len(normalized_codes)} 只候选，但没有匹配 {market.value.upper()} 市场的股票；"
                "请切换市场为“全部市场”，或选择包含该市场代码的股票池。"
            )
        elif not filtered_codes and not message:
            message = "未提供任何可筛选股票。"

        return filtered_codes, {
            "requested_type": universe_type.value,
            "resolved_type": resolved_type,
            "pool_size": len(filtered_codes),
            "message": message or "股票池解析完成。",
            "watchlist_group": watchlist_group,
        }

    def _load_local_history_codes(
        self,
        *,
        market: ScreenerMarket,
        min_rows: int,
        target_count: int,
    ) -> List[str]:
        if market == ScreenerMarket.ALL:
            return self._normalize_codes(self.stock_repo.list_codes(min_rows=min_rows, limit=target_count))

        scan_limit = target_count
        while True:
            normalized_codes = self._normalize_codes(
                self.stock_repo.list_codes(min_rows=min_rows, limit=scan_limit)
            )
            filtered_codes = [
                code for code in normalized_codes
                if _market_label(code).lower() == market.value
            ]
            if len(filtered_codes) >= target_count or len(normalized_codes) < scan_limit:
                return filtered_codes
            scan_limit *= 2

    @staticmethod
    def _normalize_codes(codes: Iterable[Any]) -> List[str]:
        seen = set()
        result: List[str] = []
        for code in codes:
            normalized = canonical_stock_code(str(code or "").strip())
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            result.append(normalized)
        return result

    def _evaluate_candidate(self, *, code: str, strategy: ScreenerStrategy) -> Optional[ScreenerCandidate]:
        history_days = 260 if strategy in {
            ScreenerStrategy.LONG_TERM,
            ScreenerStrategy.UNDERVALUED,
        } else 120
        df, _source = self.fetcher_manager.get_daily_data(code, days=history_days)
        if df is None or df.empty or len(df) < 30:
            logger.info("跳过 %s：历史数据不足", code)
            return None

        work_df = df.sort_values("date").reset_index(drop=True)
        quote = self.fetcher_manager.get_realtime_quote(code)
        stock_name = (
            getattr(quote, "name", None)
            or self.fetcher_manager.get_stock_name(code, allow_realtime=False)
            or code
        )
        market = _market_label(code)
        fundamental_context = self._load_fundamental_context(code, market=market, strategy=strategy)
        technical = analyze_stock_auto(work_df, code)
        metrics = self._build_metrics(
            code=code,
            df=work_df,
            quote=quote,
            technical=technical,
            fundamental_context=fundamental_context,
        )
        score_result = self._score_candidate(
            strategy=strategy,
            market=market,
            metrics=metrics,
            technical=technical,
            fundamental_context=fundamental_context,
        )

        coverage = {
            "history": "ok",
            "quote": "ok" if quote is not None else "missing",
            "fundamental": str((fundamental_context or {}).get("status", "not_supported")),
        }
        return ScreenerCandidate(
            stock_code=code,
            stock_name=str(stock_name),
            market=market,
            strategy=strategy.value,
            signal=score_result["signal"],
            data_score=score_result["data_score"],
            total_score=score_result["data_score"],
            tags=score_result["tags"],
            rationale=score_result["rationale"],
            risks=score_result["risks"],
            coverage=coverage,
            metrics=metrics,
        )

    def _load_fundamental_context(
        self,
        code: str,
        *,
        market: str,
        strategy: ScreenerStrategy,
    ) -> Dict[str, Any]:
        if market != "CN":
            return {"status": "not_supported"}
        if strategy not in {
            ScreenerStrategy.LONG_TERM,
            ScreenerStrategy.HOT_THEME,
            ScreenerStrategy.UNDERVALUED,
        }:
            return {"status": "not_requested"}
        try:
            return self.fetcher_manager.get_fundamental_context(code, budget_seconds=2.5)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("获取 %s 基本面上下文失败: %s", code, exc)
            return {"status": "failed", "errors": [str(exc)]}

    def _build_metrics(
        self,
        *,
        code: str,
        df: pd.DataFrame,
        quote: Any,
        technical: Any,
        fundamental_context: Dict[str, Any],
    ) -> Dict[str, Optional[float]]:
        closes = pd.to_numeric(df["close"], errors="coerce")
        highs = pd.to_numeric(df["high"], errors="coerce")
        lows = pd.to_numeric(df["low"], errors="coerce")
        volumes = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
        latest_close = _safe_float(closes.iloc[-1]) or _safe_float(getattr(quote, "price", None))
        current_price = _safe_float(getattr(quote, "price", None)) or latest_close

        ma5 = _safe_float(closes.tail(5).mean()) if len(closes) >= 5 else None
        ma10 = _safe_float(closes.tail(10).mean()) if len(closes) >= 10 else None
        ma20 = _safe_float(closes.tail(20).mean()) if len(closes) >= 20 else None
        ma60 = _safe_float(closes.tail(60).mean()) if len(closes) >= 60 else None

        def pct_return(window: int) -> Optional[float]:
            if len(closes) <= window:
                return None
            base = _safe_float(closes.iloc[-window - 1])
            if base is None or base <= 0:
                return None
            return (_safe_float(closes.iloc[-1]) - base) / base * 100.0

        def pct_gap(reference: Optional[float]) -> Optional[float]:
            if current_price is None or reference is None or reference <= 0:
                return None
            return (current_price - reference) / reference * 100.0

        high_20d = _safe_float(highs.tail(20).max()) if len(highs) >= 20 else None
        high_52w = _safe_float(getattr(quote, "high_52w", None)) or _safe_float(highs.tail(250).max())
        low_52w = _safe_float(getattr(quote, "low_52w", None)) or _safe_float(lows.tail(250).min())

        volume_ratio = (
            _safe_float(getattr(quote, "volume_ratio", None))
            or _safe_float(getattr(technical, "volume_ratio_5d", None))
            or _safe_float(getattr(technical, "volume_ratio_10d", None))
        )
        if volume_ratio is None and len(volumes) >= 6:
            base_volume = _safe_float(volumes.iloc[-6:-1].mean())
            current_volume = _safe_float(volumes.iloc[-1])
            if current_volume is not None and base_volume and base_volume > 0:
                volume_ratio = current_volume / base_volume

        growth_data = ((fundamental_context or {}).get("growth") or {}).get("data") or {}
        earnings_data = ((fundamental_context or {}).get("earnings") or {}).get("data") or {}
        dividend_data = earnings_data.get("dividend") if isinstance(earnings_data, dict) else {}
        capital_flow_data = ((fundamental_context or {}).get("capital_flow") or {}).get("data") or {}
        stock_flow_data = capital_flow_data.get("stock_flow") if isinstance(capital_flow_data, dict) else {}
        dragon_tiger_data = ((fundamental_context or {}).get("dragon_tiger") or {}).get("data") or {}

        metrics = {
            "current_price": current_price,
            "change_pct": _safe_float(getattr(quote, "change_pct", None)),
            "volume_ratio": volume_ratio,
            "turnover_rate": _safe_float(getattr(quote, "turnover_rate", None)),
            "amplitude": _safe_float(getattr(quote, "amplitude", None)) or (
                ((highs.iloc[-1] - lows.iloc[-1]) / lows.iloc[-1] * 100.0)
                if len(highs) > 0 and _safe_float(lows.iloc[-1]) not in (None, 0)
                else None
            ),
            "return_5d_pct": pct_return(5),
            "return_20d_pct": pct_return(20),
            "return_60d_pct": pct_return(60),
            "distance_to_20d_high_pct": pct_gap(high_20d),
            "distance_to_52w_high_pct": pct_gap(high_52w),
            "distance_to_52w_low_pct": pct_gap(low_52w),
            "ma_gap_5_pct": _safe_float(getattr(technical, "bias_ma5", None))
            or _safe_float(getattr(technical, "bias_ema8", None))
            or pct_gap(ma5),
            "ma_gap_10_pct": _safe_float(getattr(technical, "bias_ma10", None))
            or _safe_float(getattr(technical, "bias_ema21", None))
            or pct_gap(ma10),
            "ma_gap_20_pct": _safe_float(getattr(technical, "bias_ma20", None)) or pct_gap(ma20),
            "atr_ratio": _safe_float(getattr(technical, "atr_ratio", None)),
            "technical_signal_score": _safe_float(getattr(technical, "signal_score", None)),
            "pe_ratio": _safe_float(getattr(quote, "pe_ratio", None))
            or _safe_float((((fundamental_context or {}).get("valuation") or {}).get("data") or {}).get("pe_ratio")),
            "pb_ratio": _safe_float(getattr(quote, "pb_ratio", None))
            or _safe_float((((fundamental_context or {}).get("valuation") or {}).get("data") or {}).get("pb_ratio")),
            "dividend_yield_pct": _safe_float((dividend_data or {}).get("ttm_dividend_yield_pct")),
            "revenue_yoy": _safe_float((growth_data or {}).get("revenue_yoy")),
            "net_profit_yoy": _safe_float((growth_data or {}).get("net_profit_yoy")),
            "roe": _safe_float((growth_data or {}).get("roe"))
            or _safe_float(((earnings_data or {}).get("financial_report") or {}).get("roe")),
            "main_net_inflow": _safe_float((stock_flow_data or {}).get("main_net_inflow")),
            "dragon_tiger": 100.0 if (dragon_tiger_data or {}).get("is_on_list") else 0.0,
        }
        return metrics

    def _score_candidate(
        self,
        *,
        strategy: ScreenerStrategy,
        market: str,
        metrics: Dict[str, Optional[float]],
        technical: Any,
        fundamental_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        if strategy == ScreenerStrategy.ULTRA_SHORT:
            return self._score_ultra_short(metrics=metrics, technical=technical)
        if strategy == ScreenerStrategy.SHORT_TERM:
            return self._score_short_term(metrics=metrics, technical=technical)
        if strategy == ScreenerStrategy.LONG_TERM:
            return self._score_long_term(metrics=metrics, technical=technical, market=market)
        if strategy == ScreenerStrategy.HOT_THEME:
            return self._score_hot_theme(metrics=metrics, technical=technical, fundamental_context=fundamental_context)
        if strategy == ScreenerStrategy.POPULAR:
            return self._score_popular(metrics=metrics, technical=technical)
        return self._score_undervalued(metrics=metrics, technical=technical)

    def _score_ultra_short(self, *, metrics: Dict[str, Optional[float]], technical: Any) -> Dict[str, Any]:
        score = _weighted_score(
            [
                (0.2, _score_centered(metrics.get("change_pct"), ideal=3.0, tolerance=6.0)),
                (0.2, _score_linear(metrics.get("return_5d_pct"), 0.0, 12.0)),
                (0.25, _score_linear(metrics.get("volume_ratio"), 1.0, 3.0)),
                (0.15, _score_linear(metrics.get("turnover_rate"), 1.0, 12.0)),
                (0.1, _score_linear(metrics.get("amplitude"), 1.5, 8.0)),
                (0.1, _score_centered(metrics.get("distance_to_20d_high_pct"), ideal=-1.0, tolerance=7.0)),
            ]
        )
        tags = []
        rationale = []
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("volume_ratio") or 0) >= 1.6:
            tags.append("量价放大")
            rationale.append("量比明显放大，适合超短线观察。")
        if (metrics.get("distance_to_20d_high_pct") or -99) >= -2.0:
            tags.append("临近突破")
            rationale.append("价格接近近 20 日高点，具备突破观察价值。")
        if (metrics.get("ma_gap_5_pct") or 0) > 8:
            risks.append("偏离快线较大，超短线追高风险偏高。")
            score -= 10
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    def _score_short_term(self, *, metrics: Dict[str, Optional[float]], technical: Any) -> Dict[str, Any]:
        score = _weighted_score(
            [
                (0.45, metrics.get("technical_signal_score")),
                (0.15, _score_linear(metrics.get("return_20d_pct"), 2.0, 20.0)),
                (0.15, _score_linear(metrics.get("volume_ratio"), 1.0, 2.5)),
                (0.1, _score_centered(metrics.get("distance_to_20d_high_pct"), ideal=-1.0, tolerance=8.0)),
                (0.15, _score_centered(metrics.get("ma_gap_10_pct"), ideal=1.5, tolerance=6.0)),
            ]
        )
        tags = []
        rationale = list(getattr(technical, "signal_reasons", []) or [])
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("technical_signal_score") or 0) >= 70:
            tags.append("趋势延续")
        if (metrics.get("volume_ratio") or 0) >= 1.5:
            tags.append("量能确认")
        if (metrics.get("distance_to_20d_high_pct") or -99) >= -2.0:
            tags.append("临近前高")
            rationale.append("价格靠近近 20 日高点，强势股延续概率更高。")
        if (metrics.get("ma_gap_5_pct") or 0) > 7:
            risks.append("距离短期均线偏离过大，容易出现回撤。")
            score -= 8
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    def _score_long_term(
        self,
        *,
        metrics: Dict[str, Optional[float]],
        technical: Any,
        market: str,
    ) -> Dict[str, Any]:
        valuation_score = _weighted_score(
            [
                (0.6, _score_inverse(metrics.get("pe_ratio"), 10.0, 35.0)),
                (0.4, _score_inverse(metrics.get("pb_ratio"), 1.2, 6.0)),
            ],
            default=55.0 if market != "CN" else 45.0,
        )
        quality_score = _weighted_score(
            [
                (0.35, _score_linear(metrics.get("revenue_yoy"), 0.0, 20.0)),
                (0.35, _score_linear(metrics.get("net_profit_yoy"), 0.0, 20.0)),
                (0.3, _score_linear(metrics.get("roe"), 8.0, 22.0)),
            ],
            default=55.0,
        )
        score = _weighted_score(
            [
                (0.3, _score_linear(metrics.get("return_60d_pct"), 0.0, 25.0)),
                (0.25, valuation_score),
                (0.25, quality_score),
                (0.1, _score_linear(metrics.get("dividend_yield_pct"), 1.0, 5.0)),
                (0.1, metrics.get("technical_signal_score")),
            ]
        )
        tags = []
        rationale = []
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("pe_ratio") or 999) <= 18 and (metrics.get("pb_ratio") or 999) <= 3:
            tags.append("估值友好")
            rationale.append("估值处于相对合理区间。")
        if (metrics.get("roe") or 0) >= 15:
            tags.append("盈利质量")
            rationale.append("ROE 维持在较高水平，质量筛选加分。")
        if (metrics.get("return_60d_pct") or 0) < -5:
            risks.append("中期趋势偏弱，长线布局需等待趋势修复。")
            score -= 10
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    def _score_hot_theme(
        self,
        *,
        metrics: Dict[str, Optional[float]],
        technical: Any,
        fundamental_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        boards_data = ((fundamental_context or {}).get("boards") or {}).get("data") or {}
        sector_boost = 80.0 if (boards_data.get("top") or []) else None
        score = _weighted_score(
            [
                (0.25, _score_linear(metrics.get("return_5d_pct"), 3.0, 18.0)),
                (0.2, _score_linear(metrics.get("return_20d_pct"), 5.0, 30.0)),
                (0.15, _score_linear(metrics.get("volume_ratio"), 1.2, 3.0)),
                (0.1, _score_linear(metrics.get("turnover_rate"), 2.0, 15.0)),
                (0.15, _score_linear(metrics.get("main_net_inflow"), 0.0, 80_000_000.0)),
                (0.05, metrics.get("dragon_tiger")),
                (0.1, sector_boost),
            ]
        )
        tags = ["热点观察"]
        rationale = list(getattr(technical, "signal_reasons", []) or [])
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("main_net_inflow") or 0) > 0:
            tags.append("资金流入")
            rationale.append("主力净流入为正，热点持续性更强。")
        if (metrics.get("volume_ratio") or 0) >= 2:
            tags.append("情绪升温")
        if (metrics.get("ma_gap_5_pct") or 0) > 9:
            risks.append("热点股短线偏离较大，容易高位分歧。")
            score -= 10
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    def _score_popular(self, *, metrics: Dict[str, Optional[float]], technical: Any) -> Dict[str, Any]:
        score = _weighted_score(
            [
                (0.25, _score_linear(metrics.get("volume_ratio"), 1.2, 3.0)),
                (0.25, _score_linear(metrics.get("turnover_rate"), 1.5, 15.0)),
                (0.15, _score_linear(metrics.get("amplitude"), 2.0, 10.0)),
                (0.15, _score_linear(abs(metrics.get("change_pct") or 0.0), 1.0, 7.0)),
                (0.2, metrics.get("technical_signal_score")),
            ]
        )
        tags = ["高活跃度"]
        rationale = list(getattr(technical, "signal_reasons", []) or [])
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("volume_ratio") or 0) >= 1.8:
            rationale.append("成交活跃度明显升温，属于近期热门标的。")
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    def _score_undervalued(self, *, metrics: Dict[str, Optional[float]], technical: Any) -> Dict[str, Any]:
        valuation_score = _weighted_score(
            [
                (0.55, _score_inverse(metrics.get("pe_ratio"), 8.0, 30.0)),
                (0.45, _score_inverse(metrics.get("pb_ratio"), 1.0, 5.0)),
            ],
            default=45.0,
        )
        quality_floor = _weighted_score(
            [
                (0.35, _score_linear(metrics.get("roe"), 8.0, 20.0)),
                (0.25, _score_linear(metrics.get("dividend_yield_pct"), 1.0, 5.0)),
                (0.2, _score_linear(metrics.get("revenue_yoy"), 0.0, 15.0)),
                (0.2, _score_linear(metrics.get("net_profit_yoy"), 0.0, 15.0)),
            ],
            default=50.0,
        )
        score = _weighted_score(
            [
                (0.45, valuation_score),
                (0.25, quality_floor),
                (0.15, metrics.get("technical_signal_score")),
                (0.15, _score_centered(metrics.get("distance_to_52w_high_pct"), ideal=-15.0, tolerance=25.0)),
            ]
        )
        tags = []
        rationale = []
        risks = list(getattr(technical, "risk_factors", []) or [])
        if (metrics.get("pe_ratio") or 999) <= 15 and (metrics.get("pb_ratio") or 999) <= 2.5:
            tags.append("低估值")
            rationale.append("市盈率/市净率均处于低位，具备低估筛选特征。")
        if (metrics.get("dividend_yield_pct") or 0) >= 3:
            tags.append("股息支撑")
        if (metrics.get("net_profit_yoy") or 0) < 0:
            risks.append("净利润同比为负，需警惕价值陷阱。")
            score -= 12
        if (metrics.get("technical_signal_score") or 0) < 40:
            risks.append("趋势尚未修复，低估不等于立刻启动。")
        return self._finalize_score(score, tags=tags, rationale=rationale, risks=risks)

    @staticmethod
    def _finalize_score(
        score: float,
        *,
        tags: List[str],
        rationale: List[str],
        risks: List[str],
    ) -> Dict[str, Any]:
        bounded = max(0.0, min(100.0, score))
        return {
            "data_score": bounded,
            "signal": _resolve_signal(bounded),
            "tags": _dedupe_strings(tags),
            "rationale": _dedupe_strings(rationale or ["量化因子综合评分靠前。"]),
            "risks": _dedupe_strings(risks),
        }

    def _enrich_candidate_with_news(
        self,
        candidate: ScreenerCandidate,
        *,
        strategy: ScreenerStrategy,
        max_results: int,
    ) -> None:
        try:
            response = self.search_service.search_stock_news(
                candidate.stock_code,
                candidate.stock_name,
                max_results=max_results,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("新闻检索失败 %s: %s", candidate.stock_code, exc)
            candidate.coverage["news"] = "failed"
            candidate.risks.append("新闻检索失败，本次未纳入事件催化评分。")
            candidate.total_score = candidate.data_score
            return

        news_score, news_items, news_reasons, news_risks = self._score_news_response(response, strategy=strategy)
        candidate.news_score = news_score
        candidate.news_support = news_items
        candidate.rationale = news_reasons + candidate.rationale
        candidate.risks.extend(news_risks)
        candidate.coverage["news"] = "ok" if news_items else "empty"
        news_weight = NEWS_WEIGHT_BY_STRATEGY[strategy] if news_items else 0.0
        candidate.total_score = candidate.data_score * (1 - news_weight) + news_score * news_weight

    def _score_news_response(
        self,
        response: SearchResponse,
        *,
        strategy: ScreenerStrategy,
    ) -> tuple[float, List[Dict[str, Optional[str]]], List[str], List[str]]:
        if not response.success or not response.results:
            return 45.0, [], ["近期有效新闻较少，暂按数据面为主。"], []

        score = 45.0
        positive_hits = 0
        negative_hits = 0
        hot_hits = 0
        news_items: List[Dict[str, Optional[str]]] = []

        for result in response.results[:5]:
            title = str(result.title or "").strip()
            snippet = str(result.snippet or "").strip()
            text = f"{title} {snippet}".lower()
            positive_hits += sum(1 for keyword in POSITIVE_NEWS_KEYWORDS if keyword.lower() in text)
            negative_hits += sum(1 for keyword in NEGATIVE_NEWS_KEYWORDS if keyword.lower() in text)
            if strategy in {ScreenerStrategy.HOT_THEME, ScreenerStrategy.POPULAR, ScreenerStrategy.ULTRA_SHORT}:
                hot_hits += sum(1 for keyword in HOT_NEWS_KEYWORDS if keyword.lower() in text)

            published_date = str(result.published_date or "").strip() or None
            news_items.append(
                {
                    "title": title or None,
                    "source": str(result.source or "").strip() or None,
                    "url": str(result.url or "").strip() or None,
                    "published_date": published_date,
                    "snippet": snippet or None,
                }
            )

        score += min(len(news_items), 5) * 6
        score += min(positive_hits, 4) * 7
        score -= min(negative_hits, 4) * 9
        score += min(hot_hits, 3) * 4
        score = max(0.0, min(100.0, score))

        reasons = []
        risks = []
        first_title = str(news_items[0].get("title") or "").strip() if news_items else ""
        if positive_hits > 0:
            reasons.append("近期新闻中出现正向催化词，事件面加分。")
            if first_title:
                reasons.append(f"新闻催化: {first_title}")
        if hot_hits > 0:
            reasons.append("新闻覆盖指向近期热点主题，热度延续性更强。")
        if negative_hits > 0:
            risks.append("近期新闻包含利空或风险提示，需要结合仓位控制。")
        return score, news_items, reasons, risks
