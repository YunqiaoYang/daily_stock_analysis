# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - 核心分析流水线
===================================

职责：
1. 管理整个分析流程
2. 协调数据获取、存储、搜索、分析、通知等模块
3. 实现并发控制和异常处理
4. 提供股票分析的核心功能
"""

import logging
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from threading import BoundedSemaphore, Thread
from typing import Callable, List, Dict, Any, Optional, Tuple

import pandas as pd

from src.config import get_config, Config
from src.storage import get_db
from data_provider import DataFetcherManager
from data_provider.base import normalize_stock_code
from data_provider.realtime_types import ChipDistribution
from src.analyzer import (
    GeminiAnalyzer,
    AnalysisResult,
    fill_chip_structure_if_needed,
    fill_price_position_if_needed,
    fill_volume_analysis_if_needed,
    fill_enhanced_indicators_if_needed,
    fill_chan_theory_if_needed,
)
from src.services.signal_engine import SignalEngine, SignalContext
from src.services.position_sizer import PositionSizer, ATRLevels
from src.data.stock_mapping import STOCK_NAME_MAP
from src.notification import NotificationService, NotificationChannel
from src.report_language import (
    get_unknown_text,
    localize_confidence_level,
    normalize_report_language,
)
from src.search_service import SearchService
from src.services.social_sentiment_service import SocialSentimentService
from src.services.market_sentiment_service import MarketSentimentService
from src.services.pattern_detector import PatternDetector
from src.enums import ReportType
from src.market_context import detect_market
from src.stock_analyzer import StockTrendAnalyzer, TrendAnalysisResult, USStockMomentumAnalyzer, USMomentumResult
from src.stock_logger import get_stock_logger
from src.core.trading_calendar import (
    get_effective_trading_date,
    get_market_for_stock,
    get_market_now,
    is_market_open,
)
from data_provider.us_index_mapping import is_us_stock_code
from bot.models import BotMessage
from src.stock_classifier import build_stock_profile, get_profile_description, StockProfile
from src.chan_analyzer import ChanTheoryAnalyzer, ChanTheoryResult
from src.analysis_config import get_stock_config, StockTypeConfig
from src.core.runtime_factory import (
    build_analyzer,
    build_fetcher_manager,
    build_market_sentiment_service,
    build_notification_service,
    build_search_service,
    build_social_sentiment_service,
    build_capital_flow_service,
)
from src.utils.analysis_output import round_numeric_payload


logger = logging.getLogger(__name__)

# 防御性 guard：当实例绕过 __init__（如测试中 __new__）构造时，
# double-check 初始化 _single_stock_notify_lock 仍然线程安全。
_SINGLE_STOCK_NOTIFY_LOCK_INIT_GUARD = threading.Lock()


class StockAnalysisPipeline:
    """
    股票分析主流程调度器
    
    职责：
    1. 管理整个分析流程
    2. 协调数据获取、存储、搜索、分析、通知等模块
    3. 实现并发控制和异常处理
    """
    
    def __init__(
        self,
        config: Optional[Config] = None,
        max_workers: Optional[int] = None,
        source_message: Optional[BotMessage] = None,
        query_id: Optional[str] = None,
        query_source: Optional[str] = None,
        save_context_snapshot: Optional[bool] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        fetcher_manager: Optional[DataFetcherManager] = None,
        analyzer: Optional[GeminiAnalyzer] = None,
        notifier: Optional[NotificationService] = None,
        search_service: Optional[SearchService] = None,
        social_sentiment_service: Optional[SocialSentimentService] = None,
        market_sentiment_service: Optional[MarketSentimentService] = None,
        pattern_detector: Optional[PatternDetector] = None,
    ):
        """
        初始化调度器

        Args:
            config: 配置对象（可选，默认使用全局配置）
            max_workers: 最大并发线程数（可选，默认从配置读取）
        """
        self.config = config or get_config()
        self.max_workers = max_workers or getattr(self.config, "max_workers", 3)
        self.source_message = source_message
        self.query_id = query_id
        self.query_source = self._resolve_query_source(query_source)
        self.save_context_snapshot = (
            self.config.save_context_snapshot if save_context_snapshot is None else save_context_snapshot
        )
        self.progress_callback = progress_callback
        
        # 初始化各模块
        self.db = get_db()
        self.fetcher_manager = fetcher_manager or build_fetcher_manager()
        # 不再单独创建 akshare_fetcher，统一使用 fetcher_manager 获取增强数据
        self.trend_analyzer = StockTrendAnalyzer()  # 技术分析器
        self.us_momentum_analyzer = USStockMomentumAnalyzer()  # 美股动量分析器
        self.chan_analyzer = ChanTheoryAnalyzer()  # 缠论分析器
        self.analyzer = analyzer or build_analyzer(self.config)
        self.enable_chan_theory = getattr(self.config, 'enable_chan_theory', True)  # 启用缠论分析
        self.notifier = notifier or build_notification_service(source_message=source_message)
        self._single_stock_notify_lock = threading.Lock()

        # 初始化搜索服务
        self.search_service = search_service or build_search_service(self.config)
        self.stock_logger = get_stock_logger()
        self.news_cache_hours = getattr(self.config, 'news_cache_hours', 4)
        self.enable_news_cache = getattr(self.config, 'enable_news_cache', True)
        self._stage_timeout_worker_limit = max(1, min(8, int(self.max_workers)))
        self._stage_timeout_slots = BoundedSemaphore(self._stage_timeout_worker_limit)
        self.futu_positions_context = None
        self._stock_name_cache: Dict[str, str] = {}
        self._stock_name_miss_cache: set[str] = set()
        
        logger.info(f"调度器初始化完成，最大并发数: {self.max_workers}")
        logger.info("已启用技术分析引擎（A股/港股: MA5>MA10>MA20；美股: EMA8>EMA21 动量策略）")
        logger.info(f"新闻缓存: {'启用' if self.enable_news_cache else '禁用'} ({self.news_cache_hours}小时有效期)")
        # 打印实时行情/筹码配置状态
        if self.config.enable_realtime_quote:
            logger.info(f"实时行情已启用 (优先级: {self.config.realtime_source_priority})")
        else:
            logger.info("实时行情已禁用，将使用历史收盘价")
        if self.config.enable_chip_distribution:
            logger.info("筹码分布分析已启用")
        else:
            logger.info("筹码分布分析已禁用")
        if self.search_service is None:
            logger.warning("搜索服务未启用（初始化失败或依赖缺失）")
        elif self.search_service.is_available:
            logger.info("搜索服务已启用")
        else:
            logger.warning("搜索服务未启用（未配置搜索能力）")

        # 初始化社交舆情服务（仅美股）
        self.social_sentiment_service = social_sentiment_service or build_social_sentiment_service(self.config)
        if self.social_sentiment_service is not None and self.social_sentiment_service.is_available:
            logger.info("Social sentiment service enabled (Reddit/X/Polymarket, US stocks only)")

        # 初始化市场情绪温度计（P1: 复用共享 fetcher_manager 以支持富途期权 IV/PC）
        self.market_sentiment_service = market_sentiment_service or build_market_sentiment_service(
            self.config, fetcher_manager=self.fetcher_manager
        )
        if self.market_sentiment_service is not None and self.market_sentiment_service.enabled:
            logger.info("Market sentiment service enabled (market temperature + breadth + regime)")

        # T-018: 初始化板块情绪服务
        self.sector_sentiment_service = None
        if self.market_sentiment_service is not None and self.market_sentiment_service.sector_sentiment_enabled:
            from src.core.runtime_factory import build_sector_sentiment_service
            self.sector_sentiment_service = build_sector_sentiment_service(self.config)
            if self.sector_sentiment_service is not None and self.sector_sentiment_service.enabled:
                logger.info("Sector sentiment service enabled (technology / finance / energy / consumer)")

        # 初始化形态检测器
        self.pattern_detector = pattern_detector or PatternDetector()
        logger.info("Pattern detector enabled (cup_with_handle / double_bottom / flat_base)")

        # 初始化算法信号引擎 (T-017)
        self.signal_engine = self._init_signal_engine()

        # 初始化仓位管理系统 (T-019)
        self.position_sizer = self._init_position_sizer()

        # 初始化资金流服务 (T-020)
        self.capital_flow_service = self._init_capital_flow_service()

    @staticmethod
    def _init_signal_engine() -> Optional[SignalEngine]:
        """Initialize SignalEngine with config gating; return None on failure."""
        try:
            from src.analysis_config import load_signal_engine_config
            se_config = load_signal_engine_config()
            if not se_config.enabled:
                logger.info("SignalEngine disabled via config — LLM decision mode active")
                return None
            return SignalEngine(se_config)
        except Exception:
            logger.warning("SignalEngine init failed, falling back to LLM mode", exc_info=True)
            return None

    @staticmethod
    def _init_position_sizer() -> Optional[PositionSizer]:
        """Initialize PositionSizer with config gating; return None on failure."""
        try:
            from src.analysis_config import load_position_sizer_config
            ps_config = load_position_sizer_config()
            if not ps_config.enabled:
                logger.info("PositionSizer disabled via config — LLM position sizing active")
                return None
            return PositionSizer(ps_config)
        except Exception:
            logger.warning("PositionSizer init failed, falling back to LLM mode", exc_info=True)
            return None

    @staticmethod
    def _init_capital_flow_service():
        """Initialize CapitalFlowService with config gating; return None on failure."""
        try:
            from src.analysis_config import load_capital_flow_config
            from src.services.capital_flow_service import CapitalFlowService
            cf_config = load_capital_flow_config()
            if not cf_config.enabled:
                logger.info("CapitalFlowService disabled via config")
                return None
            return CapitalFlowService(cf_config)
        except Exception:
            logger.warning("CapitalFlowService init failed", exc_info=True)
            return None

    def _fetch_broker_queue_dict(
        self,
        code: str,
        enhanced_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetch broker-queue aggregate for SignalContext (P0 broker queue Phase 5).

        Builds a ``BrokerQueueService`` over the shared ``fetcher_manager`` and
        returns its ``as_dict()`` payload when available, else ``None``. Mirrors
        the capital_flow gating/try-except/source_notes-log template (Step 6.7).

        Phase 5 wiring:
        - ``enabled`` is read from ``broker_queue.enabled`` in
          ``strategies/analysis_config.yaml`` (via ``load_broker_queue_config``);
          defaults to ``True`` when the section / key is absent.
        - When ``enhanced_context`` is provided, source_notes / availability are
          surfaced into ``enhanced_context['data_source_availability']
          ['broker_queue']`` (append-only) so the data-source availability is
          monitorable, not just logged (AGENTS.md §7 阶段化监测).

        Fail-soft contract: any exception (OpenD down, non-HK market, service
        error) degrades to ``None`` and never interrupts the main analysis flow.
        CN codes are skipped at the service layer (BROKER unsupported).

        Args:
            code: Stock code (cn/hk/us); market is resolved via detect_market.
            enhanced_context: Optional analysis context dict; when supplied the
                availability monitoring sub-block is written into it (append-only).

        Returns:
            Broker-queue aggregate dict (broker_status / imbalance / totals)
            when available, else ``None``.
        """
        try:
            from src.analysis_config import load_broker_queue_config
            from src.services.broker_queue_service import BrokerQueueService

            bq_config = load_broker_queue_config()
            bq_service = BrokerQueueService(
                fetcher_manager=self.fetcher_manager,
                enabled=bq_config.enabled,
            )
            bq_signal = bq_service.get_broker_queue_signal(code, market=detect_market(code))
            # Availability monitoring: log source_notes (mirrors capital_flow Step 6.7).
            # 可预期的「无数据/未授权」(service 层已在 source_notes 标 disabled/
            # cn_unsupported/opend_unavailable) 走 info；非异常，error=False。
            logger.info(
                "[broker_queue] %s available=%s source_notes=%s",
                code, bq_signal.is_available, bq_signal.source_notes,
            )
            self._record_broker_queue_availability(enhanced_context, bq_signal)
            if bq_signal.is_available:
                return bq_signal.as_dict()
            return None
        except Exception as e:
            # 真异常（多为本 wrapper 的构造/配置加载 bug，service 层已 fail-soft 不抛）：
            # 带栈 ERROR 日志 + error=True 标记，使监测能区分「代码回归」与「数据缺失」，
            # 而非静默降级成「数据不可用」。降级仍不阻断主流程。
            logger.error("[broker_queue] %s fail-soft (exception): %s", code, e, exc_info=True)
            self._record_broker_queue_availability(enhanced_context, None, error=True)
            return None

    @staticmethod
    def _record_broker_queue_availability(
        enhanced_context: Optional[Dict[str, Any]],
        bq_signal: Optional[Any],
        error: bool = False,
    ) -> None:
        """Append broker_queue availability into the monitoring sub-block.

        Append-only: never clobbers existing ``enhanced_context`` keys nor the
        ``data_source_availability`` block. No-op when ``enhanced_context`` is None.

        ``error`` distinguishes a code/exception failure (``error=True``) from a
        normal data outage / unauthorized / unsupported (``error=False``), so the
        监测 (data_source_availability) can tell a code regression apart from a
        missing-data degradation (AGENTS.md §7 阶段化监测可区分性).
        """
        if enhanced_context is None:
            return
        if bq_signal is None:
            payload: Dict[str, Any] = {
                "available": False,
                "source_notes": ("error",) if error else (),
                "error": error,
            }
        else:
            payload = {
                "available": bool(bq_signal.is_available),
                "source_notes": tuple(bq_signal.source_notes or ()),
                "error": error,
            }
        availability = enhanced_context.setdefault("data_source_availability", {})
        availability["broker_queue"] = payload

    def _build_sector_sentiment_dict(
        self,
        code: str,
        enhanced_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Build market-level sector aggregate for SignalContext (P1③ wiring).

        Sector sentiment is already fetched upstream (Step 6) into
        ``enhanced_context['sector_sentiment']`` as a raw
        ``dict[str, SectorSentiment]`` for prompt injection. This helper reads
        that (NO re-fetch, mirrors the capital_flow "fetch once" discipline) and
        collapses it into a market-level aggregate dict via
        ``SectorSentimentService.as_market_signal_dict`` so the SECTOR_LEADING /
        SECTOR_ROTATING_OUT rules consume a flat dict.

        **Market-level semantics**: individual-stock→sector mapping is unreliable
        (HK/US have no belong_boards; A-share concept stocks span multiple
        boards), so the signal answers "does this market have leading / rotating
        sectors" rather than "is this stock's own sector leading".

        Fail-soft: missing / empty sector_sentiment, or any exception, degrades to
        ``None`` and never interrupts the main flow. Availability is surfaced into
        ``enhanced_context['data_source_availability']['sector_sentiment']``.

        Returns:
            Market-level aggregate dict (leading_count / rotating_out_count /
            max_strength_z / available) when sector data is available, else
            ``None``.
        """
        try:
            from src.services.sector_sentiment_service import SectorSentimentService

            raw = None
            if isinstance(enhanced_context, dict):
                raw = enhanced_context.get('sector_sentiment')
            agg = SectorSentimentService.as_market_signal_dict(raw)
            logger.info(
                "[sector_sentiment] %s available=%s leading=%s rotating_out=%s",
                code, agg.get("available"), agg.get("leading_count"),
                agg.get("rotating_out_count"),
            )
            self._record_sector_sentiment_availability(enhanced_context, agg)
            if agg.get("available"):
                return agg
            return None
        except Exception as e:
            # 真异常（多为本 wrapper 的聚合/导入 bug；service 层与 fetch 已 fail-soft）：
            # 带栈 ERROR 日志 + error=True 标记，使监测能区分代码回归与数据缺失。
            logger.error("[sector_sentiment] %s fail-soft (exception): %s", code, e, exc_info=True)
            self._record_sector_sentiment_availability(enhanced_context, None, error=True)
            return None

    @staticmethod
    def _record_sector_sentiment_availability(
        enhanced_context: Optional[Dict[str, Any]],
        agg: Optional[Dict[str, Any]],
        error: bool = False,
    ) -> None:
        """Append sector_sentiment availability into the monitoring sub-block.

        Append-only; no-op when ``enhanced_context`` is None. ``error`` separates a
        code/exception failure (``error=True``) from a normal data outage
        (``error=False``) so 阶段化监测 can tell a regression apart from missing
        data (AGENTS.md §7).
        """
        if enhanced_context is None:
            return
        if agg is None:
            payload: Dict[str, Any] = {"available": False, "error": error}
        else:
            payload = {
                "available": bool(agg.get("available")),
                "leading_count": agg.get("leading_count", 0),
                "rotating_out_count": agg.get("rotating_out_count", 0),
                "error": error,
            }
        availability = enhanced_context.setdefault("data_source_availability", {})
        availability["sector_sentiment"] = payload

    def _compute_algorithm_signal(
        self,
        code: str,
        stock_name: str,
        trend_result: Any,
        history_df: Optional[pd.DataFrame],
        patterns: List[Any],
        chan_result: Any,
        market_sentiment: Any,
        chip_data: Optional[Dict[str, Any]],
        enhanced_context: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Run the SignalEngine decision core and return the algorithm_signal dict.

        Step-A extraction (was inline Step 6.5, pipeline.py:1436-1523). Behavior
        is preserved exactly: this fetches broker_queue / capital_flow /
        sector_sentiment aggregates (via the existing fail-soft helpers, which
        also write availability + capital_flow/broker_queue into
        ``enhanced_context``), builds the SignalContext, runs
        ``signal_engine.generate_signal``, writes ``enhanced_context
        ['algorithm_signal']`` and returns the same dict (or None when the engine
        is absent / fails — fail-soft, degrade to LLM mode).

        Decoupled from where it is called: takes all inputs explicitly so it can
        run either before or after the agent/normal fork (Step B coexistence).
        """
        if self.signal_engine is None:
            return None
        try:
            # detect_market 已在模块顶部 import（:54）；此处不可再 local import，
            # 否则 Python 会把 detect_market 视为函数局部变量，使更早处（Step 6
            # 板块情绪 fetch）的同名调用触发 UnboundLocalError 而被静默吞掉
            # （T-018 板块情绪 prompt 注入曾因此长期失效；P1③ 接线测试暴露）。
            trend_dict = trend_result.to_dict() if hasattr(trend_result, 'to_dict') else {}
            # P0-4 — Inject swing_high / resistance into trend_analysis so
            # SignalEngine._resolve_breakout_price and _resolve_take_profit
            # have the inputs they need.
            try:
                if history_df is not None and not history_df.empty and 'high' in history_df.columns:
                    swing_high = float(history_df['high'].iloc[-20:].max())
                    if swing_high > 0:
                        trend_dict.setdefault('swing_high', swing_high)
                        trend_dict.setdefault('recent_high', swing_high)
            except Exception:
                logger.debug("swing_high 注入失败", exc_info=True)
            try:
                resistance_levels = getattr(trend_result, 'resistance_levels', None) or []
                if resistance_levels:
                    trend_dict.setdefault('resistance_level', float(min(resistance_levels)))
            except Exception:
                logger.debug("resistance_level 注入失败", exc_info=True)
            # P0 broker queue Phase 4 — fetch broker-queue aggregate and feed it
            # into the SignalContext (decision core, NOT prompt-only). Fail-soft
            # inside the helper; HK LV2 only, CN skipped, OpenD down → None. Must
            # be a SignalContext kwarg so BROKER_INSTITUTIONAL_BUY is not dormant.
            broker_queue_dict = self._fetch_broker_queue_dict(
                code, enhanced_context=enhanced_context
            )
            # P0-b — fetch capital-flow aggregate ONCE here and feed it into the
            # SignalContext (decision core, NOT prompt-only). The helper also
            # attaches the source CapitalFlow object to
            # enhanced_context['capital_flow'] for LLM explanation, so the later
            # Step 6.7 must NOT fetch again (avoids double fetch). Fail-soft.
            capital_flow_dict = self._fetch_capital_flow_dict(
                code, enhanced_context=enhanced_context
            )
            # P1③ — collapse the already-fetched sector_sentiment into a
            # market-level aggregate and feed it into SignalContext (decision
            # core, NOT prompt-only). No re-fetch. Fail-soft inside the helper.
            sector_sentiment_dict = self._build_sector_sentiment_dict(
                code, enhanced_context=enhanced_context
            )
            signal_ctx = SignalContext(
                code=code,
                market=detect_market(code),
                trend_analysis=trend_dict,
                patterns=patterns,
                market_sentiment=market_sentiment,
                chip_data=chip_data,
                chan_result=chan_result.to_dict() if chan_result and hasattr(chan_result, 'to_dict') else None,
                broker_queue=broker_queue_dict,
                capital_flow=capital_flow_dict,
                sector_sentiment=sector_sentiment_dict,
            )
            # Optional: also surface to enhanced_context so the LLM can explain
            # the structural signal (explanation only — the authoritative wiring
            # is the SignalContext kwarg above).
            if broker_queue_dict:
                enhanced_context['broker_queue'] = broker_queue_dict
            signal = self.signal_engine.generate_signal(code, signal_ctx)
            algo_signal = {
                'direction': signal.direction,
                'confidence': signal.confidence,
                'entry_price': signal.entry_price,
                'stop_loss': signal.stop_loss,
                'take_profit': signal.take_profit,
                # P0-4 — propagate decoupled breakout into the alignment payload
                # so analyzer.align_result_with_algorithm can stamp it into
                # sniper_points and run validate_levels.
                'breakout_price': signal.breakout_price,
                'signal_source': signal.signal_source,
                'triggered_rules': signal.triggered_rules or [],
            }
            enhanced_context['algorithm_signal'] = algo_signal
            logger.info(
                "%s(%s) SignalEngine: dir=%s conf=%.2f",
                stock_name, code, signal.direction, signal.confidence,
            )
            return algo_signal
        except Exception as e:
            logger.warning("%s(%s) SignalEngine 调用失败，降级到 LLM 模式: %s", stock_name, code, e)
            return None

    def _compute_position_sizing(
        self,
        code: str,
        stock_name: str,
        history_df: Optional[pd.DataFrame],
        current_price: float,
        enhanced_context: Dict[str, Any],
    ) -> None:
        """Compute ATR stop-loss + Kelly position sizing into enhanced_context.

        Step-A extraction (was inline Step 6.6, pipeline.py:1525-1614). Behavior
        preserved exactly. Writes ``enhanced_context['position_sizing']`` and
        ``['atr_levels']`` and, when present, tightens
        ``enhanced_context['algorithm_signal']`` stop_loss/take_profit with the
        ATR-based level (long only). Fail-soft. ``current_price`` is passed in
        explicitly (decoupled from enhanced_context) so this can run pre-fork.
        """
        if self.position_sizer is None:
            return
        try:
            ps_cfg = self.position_sizer.config
            # ATR stop loss from daily OHLC data
            atr_levels: Optional[ATRLevels] = None
            if history_df is not None and not history_df.empty:
                required_cols = {"open", "high", "low", "close"}
                if required_cols.issubset(set(history_df.columns)):
                    atr_levels = self.position_sizer.calculate_atr_stop_loss(
                        history_df,
                        atr_period=getattr(ps_cfg, "atr_period", 14),
                        atr_multiplier=getattr(ps_cfg, "atr_stop_multiplier", 2.0),
                    )

            # Kelly position sizing from backtest data
            from src.services.backtest_service import BacktestService
            bt_svc = BacktestService(self.db)
            bt_summary = bt_svc.get_stock_summary(code)
            kelly_inputs = PositionSizer.resolve_kelly_inputs(
                bt_summary,
                default_win_rate=getattr(ps_cfg, "default_win_rate", 0.50),
                default_avg_win_pct=getattr(ps_cfg, "default_avg_win_pct", 3.0),
                default_avg_loss_pct=getattr(ps_cfg, "default_avg_loss_pct", 2.0),
                min_samples=getattr(ps_cfg, "min_samples", 20),
            )

            sizing = self.position_sizer.calculate_kelly_position(
                win_rate=kelly_inputs["win_rate"],
                avg_win_pct=kelly_inputs["avg_win_pct"],
                avg_loss_pct=kelly_inputs["avg_loss_pct"],
                current_price=current_price or 100.0,
                max_risk_per_trade_pct=getattr(ps_cfg, "max_risk_per_trade_pct", 2.0),
                kelly_fraction=getattr(ps_cfg, "kelly_fraction", 0.5),
                max_position_pct=getattr(ps_cfg, "max_position_pct", 25.0),
            )

            enhanced_context["position_sizing"] = {
                "position_pct": sizing.position_pct,
                "raw_kelly_pct": sizing.raw_kelly_pct,
                "kelly_fraction": sizing.kelly_fraction,
                "risk_per_trade_pct": sizing.risk_per_trade_pct,
                "max_shares": sizing.max_shares,
                "kelly_inputs": sizing.inputs,
                "sample_count": kelly_inputs.get("sample_count", 0),
                "blend_factor": kelly_inputs.get("blend_factor", 0.0),
                # P0-3 (M6): cold-start status forwarded for the analyzer/report
                # layer so it can downgrade to a conservative fixed allocation
                # when samples are insufficient.
                "kelly_sample_status": kelly_inputs.get("kelly_sample_status"),
                "kelly_sample_count": kelly_inputs.get("kelly_sample_count"),
                "kelly_reason": kelly_inputs.get("kelly_reason"),
                "cold_start_position_pct": kelly_inputs.get("cold_start_position_pct"),
            }

            if atr_levels is not None:
                enhanced_context["atr_levels"] = {
                    "stop_loss": atr_levels.stop_loss,
                    "take_profit": atr_levels.take_profit,
                    "atr_value": atr_levels.atr_value,
                    "atr_multiplier_stop": atr_levels.atr_multiplier_stop,
                    "atr_multiplier_tp": atr_levels.atr_multiplier_tp,
                    "swing_low": atr_levels.swing_low,
                }
                # Update algorithm_signal stop_loss with ATR-based value
                algo = enhanced_context.get("algorithm_signal")
                if algo and isinstance(algo, dict) and algo.get("direction") == "long":
                    if algo.get("stop_loss") is None or atr_levels.stop_loss < algo["stop_loss"]:
                        algo["stop_loss"] = atr_levels.stop_loss
                        algo["take_profit"] = atr_levels.take_profit

            logger.info(
                "%s(%s) PositionSizer: pos=%.1f%% kelly_raw=%.1f%% atr=%.4s samples=%d",
                stock_name, code, sizing.position_pct, sizing.raw_kelly_pct,
                atr_levels.atr_value if atr_levels else "N/A",
                kelly_inputs.get("sample_count", 0),
            )
        except Exception as e:
            logger.warning("%s(%s) PositionSizer 调用失败: %s", stock_name, code, e)

    def _compute_decision_core_for_agent(
        self,
        code: str,
        stock_name: str,
        trend_result: Any,
        history_df: Optional[pd.DataFrame],
        patterns: List[Any],
        chan_result: Any,
        realtime_quote: Any,
        chip_data: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Run the SignalEngine decision core for the Agent path (coexistence Step B).

        The Agent branch forks before normal mode's Step 4.6/6 fetches, so this
        gathers exactly what the decision core needs into an **isolated** context
        (does NOT touch the normal-mode enhanced_context) and runs the same
        ``_compute_algorithm_signal`` + ``_compute_position_sizing`` extracted in
        Step A. Everything is fail-soft: each fetch degrades to None and the
        decision core itself degrades to an empty result, never blocking the
        Agent analysis.

        Returns a dict with keys: ``algorithm_signal`` (Optional[dict]),
        ``position_sizing`` (Optional[dict]), ``atr_levels`` (Optional[dict]),
        ``broker_queue`` / ``capital_flow`` (Optional[dict], for LLM explanation),
        ``market_sentiment`` / ``sector_sentiment`` (raw, for prompt parity).
        """
        ec: Dict[str, Any] = {}

        # Market sentiment (mirror normal-mode Step 4.6).
        market_sentiment = None
        if self.market_sentiment_service is not None and self.market_sentiment_service.enabled:
            try:
                market_sentiment = self.market_sentiment_service.get_sentiment(detect_market(code))
            except Exception as e:
                logger.warning("%s(%s) Agent 市场情绪获取失败: %s", stock_name, code, e)
        if market_sentiment is not None:
            ec['market_sentiment'] = market_sentiment

        # Sector sentiment (mirror normal-mode Step 6; raw dict keyed by sector).
        if self.sector_sentiment_service is not None and self.sector_sentiment_service.enabled:
            try:
                sector_sentiment = self.sector_sentiment_service.get_sector_sentiment(detect_market(code))
                if sector_sentiment:
                    ec['sector_sentiment'] = sector_sentiment
            except Exception as e:
                logger.warning("%s(%s) Agent 板块情绪获取失败: %s", stock_name, code, e)

        # Decision core (Step A extracted methods — identical computation as
        # normal mode). chip_data here is the agent's already-resolved fallback.
        self._compute_algorithm_signal(
            code, stock_name, trend_result, history_df, patterns,
            chan_result, market_sentiment, chip_data, ec,
        )
        current_price = float(getattr(realtime_quote, "price", 0) or 0)
        self._compute_position_sizing(code, stock_name, history_df, current_price, ec)

        # F3: _fetch_capital_flow_dict 往 ec 写的是 CapitalFlow 对象（普通模式给
        # analyzer 类型化格式化用）；Agent 路径走 json.dumps 注入 prompt，需转成 dict，
        # 否则 default=str 出无用的 "CapitalFlow(...)" repr 串（与 broker_queue 的
        # as_dict() 口径对齐）。
        cf = ec.get("capital_flow")
        capital_flow_dict = cf.as_dict() if hasattr(cf, "as_dict") else cf
        return {
            "algorithm_signal": ec.get("algorithm_signal"),
            "position_sizing": ec.get("position_sizing"),
            "atr_levels": ec.get("atr_levels"),
            "broker_queue": ec.get("broker_queue"),
            "capital_flow": capital_flow_dict,
            "market_sentiment": ec.get("market_sentiment"),
            "sector_sentiment": ec.get("sector_sentiment"),
            "data_source_availability": ec.get("data_source_availability"),
        }

    def _fetch_capital_flow_dict(
        self,
        code: str,
        enhanced_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetch capital-flow aggregate for SignalContext (P0-b decision-core wiring).

        Fetches the capital flow **once** via the shared ``capital_flow_service``
        and returns its ``as_dict()`` payload when available, else ``None``.
        Mirrors the broker_queue helper template (Step 6.7), but the source
        object (``CapitalFlow``) is also returned to the caller via
        ``enhanced_context['capital_flow']`` so the LLM can explain it — there is
        no second fetch (avoids the double-fetch the prompt-only path used to do).

        Wiring contract:
        - ``enabled`` is read from the service (``capital_flow.enabled`` in YAML).
        - When ``enhanced_context`` is provided, source_notes / availability are
          surfaced into ``enhanced_context['data_source_availability']
          ['capital_flow']`` (append-only) so availability is monitorable
          (AGENTS.md §7 阶段化监测).
        - When available, the source ``CapitalFlow`` object is attached to
          ``enhanced_context['capital_flow']`` (append-only) for LLM explanation.

        Fail-soft contract: any exception degrades to ``None`` and never
        interrupts the main analysis flow. Market is resolved via detect_market.

        Args:
            code: Stock code (cn/hk/us).
            enhanced_context: Optional analysis context dict; when supplied the
                availability sub-block and the source object are written into it.

        Returns:
            Capital-flow aggregate dict (main_force_direction / net flow / ...)
            when available, else ``None``.
        """
        service = getattr(self, "capital_flow_service", None)
        if service is None or not getattr(service, "enabled", False):
            self._record_capital_flow_availability(enhanced_context, None)
            return None

        try:
            market = detect_market(code)
            capital_flow = service.get_capital_flow(code, market)
            # 可预期的「无数据」由 capital_flow.is_available + source_notes 表达；非异常。
            logger.info(
                "[capital_flow] %s available=%s source_notes=%s",
                code, capital_flow.is_available, capital_flow.source_notes,
            )
            self._record_capital_flow_availability(enhanced_context, capital_flow)
            if capital_flow.is_available:
                # Append-only: attach source object for LLM explanation (no 2nd fetch).
                if enhanced_context is not None:
                    enhanced_context["capital_flow"] = capital_flow
                return capital_flow.as_dict()
            return None
        except Exception as e:
            # 真异常（service 内部已 fail-soft；到这里多为本 wrapper 的 bug 或意外抛出）：
            # 带栈 ERROR + error=True 标记，使监测能区分「代码回归」与「数据缺失」。
            # 降级不阻断主流程。
            logger.error("[capital_flow] %s fail-soft (exception): %s", code, e, exc_info=True)
            self._record_capital_flow_availability(enhanced_context, None, error=True)
            return None

    @staticmethod
    def _record_capital_flow_availability(
        enhanced_context: Optional[Dict[str, Any]],
        capital_flow: Optional[Any],
        error: bool = False,
    ) -> None:
        """Append capital_flow availability into the monitoring sub-block.

        Append-only: never clobbers existing ``enhanced_context`` keys nor the
        ``data_source_availability`` block. No-op when ``enhanced_context`` is None.
        ``source_notes`` is a list on ``CapitalFlow`` → normalized to a tuple.

        ``error`` distinguishes an exception failure (``error=True``) from a normal
        unavailable / disabled degradation (``error=False``) for 阶段化监测可区分性.
        """
        if enhanced_context is None:
            return
        if capital_flow is None:
            payload: Dict[str, Any] = {
                "available": False,
                "source_notes": ("error",) if error else (),
                "error": error,
            }
        else:
            payload = {
                "available": bool(capital_flow.is_available),
                "source_notes": tuple(capital_flow.source_notes or ()),
                "error": error,
            }
        availability = enhanced_context.setdefault("data_source_availability", {})
        availability["capital_flow"] = payload

    def _fetch_weekly_df(
        self,
        code: str,
        enhanced_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[pd.DataFrame]:
        """Fetch + resample an independent daily range into weekly bars (P0-c).

        ``_analyze_weekly_confirm`` 要求 weekly_df ≥ 20 周才不走「数据不可用」。
        Step 3 现成的 ``history_df`` 只有 89 天日线（≈12 周 < 20 周阈值），所以这里
        **单独拉一段 ≥200 天日线**专供 resample，不复用 history_df，再聚合成周线
        （``W-FRI``）传给 ``trend_analyzer.analyze(weekly_df=...)``（非 US 分支）。

        不可变：resample 产出新 df，不修改任何入参。
        Fail-soft：db 失败 / 数据不足（resample 后 < 20 周）→ ``None``，降级不阻断
        主分析流程（AGENTS.md §7 降级不阻断）。

        可用性写入 ``enhanced_context['data_source_availability']['weekly_confirm']``
        （append-only），供阶段化监测，不只是 log。

        Args:
            code: 股票代码（cn/hk/us 皆可；US 分支不调用本 helper）。
            enhanced_context: 可选分析上下文 dict；提供时写入可用性监测子块。

        Returns:
            周线 DataFrame（含 date/open/high/low/close/volume 列、≥20 行）；
            数据不足或异常时返回 ``None``。
        """
        try:
            from src.services.history_loader import get_frozen_target_date
            _mkt = get_market_for_stock(normalize_stock_code(code))
            frozen = get_frozen_target_date()
            end_date = frozen if frozen else get_market_now(_mkt).date()
            # 独立调用：~200 自然日 ≈ 28 周，远超 _analyze_weekly_confirm 的 20 周阈值。
            start_date = end_date - timedelta(days=200)
            bars = self.db.get_data_range(code, start_date, end_date)
            if not bars:
                self._record_weekly_availability(enhanced_context, None)
                return None

            df = pd.DataFrame([bar.to_dict() for bar in bars])
            if df.empty or 'close' not in df.columns or 'date' not in df.columns:
                self._record_weekly_availability(enhanced_context, None)
                return None

            df['date'] = pd.to_datetime(df['date'])
            df = df.set_index('date').sort_index()
            # W-FRI: 周锚定到周五收盘；dropna 丢掉聚合不出整周的残缺行。
            weekly = (
                df.resample('W-FRI')
                .agg({
                    'open': 'first',
                    'high': 'max',
                    'low': 'min',
                    'close': 'last',
                    'volume': 'sum',
                })
                .dropna()
            )
            weekly = weekly.reset_index()
            # 注：保留全部周（含当周可能未收盘的最后一根）；analyzer 用 iloc[-1]，
            # 当周未收盘可能略有偏差，但保留全部周有助于满足 ≥20 周阈值。
            if len(weekly) < 20:
                logger.info(
                    "[weekly_confirm] %s weeks=%d < 20，周线降级 None", code, len(weekly)
                )
                self._record_weekly_availability(enhanced_context, None)
                return None

            logger.info("[weekly_confirm] %s available weeks=%d", code, len(weekly))
            self._record_weekly_availability(enhanced_context, weekly)
            return weekly
        except Exception as e:
            # 真异常（db IO 失败，或 to_dict/resample 等纯逻辑触发的 AttributeError/
            # TypeError/KeyError 编程 bug）：带栈 ERROR + error=True 标记，使监测能区分
            # 「代码回归」与「数据缺失」。降级不阻断主流程（AGENTS.md §7 降级不阻断）。
            logger.error("[weekly_confirm] %s fail-soft (exception): %s", code, e, exc_info=True)
            self._record_weekly_availability(enhanced_context, None, error=True)
            return None

    @staticmethod
    def _record_weekly_availability(
        enhanced_context: Optional[Dict[str, Any]],
        weekly: Optional[Any],
        error: bool = False,
    ) -> None:
        """Append weekly_confirm availability into the monitoring sub-block.

        Append-only: never clobbers existing ``enhanced_context`` keys nor the
        ``data_source_availability`` block. No-op when ``enhanced_context`` is None.
        ``weeks`` is the resampled weekly-bar count (0 when unavailable).

        ``error`` distinguishes an exception failure (``error=True``) from a normal
        insufficient-data degradation (``error=False``) for 阶段化监测可区分性.
        """
        if enhanced_context is None:
            return
        weeks = len(weekly) if weekly is not None else 0
        payload: Dict[str, Any] = {
            "available": weeks >= 20,
            "weeks": weeks,
            "error": error,
        }
        availability = enhanced_context.setdefault("data_source_availability", {})
        availability["weekly_confirm"] = payload

    def _emit_progress(self, progress: int, message: str) -> None:
        """Best-effort bridge from pipeline stages to task SSE progress."""
        callback = getattr(self, "progress_callback", None)
        if callback is None:
            return
        try:
            callback(progress, message)
        except Exception as exc:
            query_id = getattr(self, "query_id", None)
            logger.warning(
                "[pipeline] progress callback failed: %s (progress=%s, message=%r, query_id=%s)",
                exc,
                progress,
                message,
                query_id,
                extra={
                    "progress": progress,
                    "progress_message": message,
                    "query_id": query_id,
                },
            )

    def _ensure_stage_timeout_guards(self) -> None:
        if not getattr(self, "_stage_timeout_worker_limit", None):
            max_workers = max(1, int(getattr(self, "max_workers", 1) or 1))
            self._stage_timeout_worker_limit = max(1, min(8, max_workers))
        if not hasattr(self, "_stage_timeout_slots") or self._stage_timeout_slots is None:
            self._stage_timeout_slots = BoundedSemaphore(self._stage_timeout_worker_limit)

    def _run_with_stage_timeout(
        self,
        task: Callable[[], Any],
        timeout_seconds: float,
        task_name: str,
    ) -> Tuple[Optional[Any], Optional[str]]:
        timeout_value = max(0.0, float(timeout_seconds or 0.0))
        if timeout_value <= 0:
            try:
                return task(), None
            except Exception as exc:
                return None, str(exc)

        self._ensure_stage_timeout_guards()
        result_holder: Dict[str, Any] = {}
        error_holder: Dict[str, Exception] = {}

        if not self._stage_timeout_slots.acquire(blocking=False):
            return None, f"{task_name} timeout worker pool exhausted"

        def runner() -> None:
            try:
                result_holder["value"] = task()
            except Exception as exc:
                error_holder["value"] = exc
            finally:
                try:
                    self._stage_timeout_slots.release()
                except ValueError:
                    pass

        worker = Thread(target=runner, daemon=True, name=f"pipeline-{task_name}")
        try:
            worker.start()
        except Exception as exc:
            try:
                self._stage_timeout_slots.release()
            except ValueError:
                pass
            return None, str(exc)

        worker.join(timeout=timeout_value)
        if worker.is_alive():
            return None, f"{task_name} timeout after {timeout_value:.1f}s"
        if "value" in error_holder:
            return None, str(error_holder["value"])
        return result_holder.get("value"), None

    def fetch_and_save_stock_data(
        self, 
        code: str,
        force_refresh: bool = False,
        current_time: Optional[datetime] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        获取并保存单只股票数据
        
        断点续传逻辑：
        1. 检查数据库是否已有最新可复用交易日数据
        2. 如果有且不强制刷新，则跳过网络请求
        3. 否则从数据源获取并保存
        
        Args:
            code: 股票代码
            force_refresh: 是否强制刷新（忽略本地缓存）
            current_time: 本轮运行冻结的参考时间，用于统一断点续传目标交易日判断
            
        Returns:
            Tuple[是否成功, 错误信息]
        """
        stock_name = code
        try:
            # 首先获取股票名称
            stock_name = self.fetcher_manager.get_stock_name(code, allow_realtime=False)

            today = date.today()
            # 注意：这里用自然日 date.today() 做"断点续传"判断。
            # 若在周末/节假日/非交易日运行，或机器时区不在中国，可能出现：
            # - 数据库已有最新交易日数据但仍会重复拉取（has_today_data 返回 False）
            # - 或在跨日/时区偏移时误判"今日已有数据"
            # 该行为目前保留（按需求不改逻辑），但如需更严谨可改为"最新交易日/数据源最新日期"判断。

            # 断点续传检查：如果今日数据已存在，跳过
            if not force_refresh and self.db.has_today_data(code, today):
                logger.info(f"{stock_name}({code}) 今日数据已存在，跳过获取（断点续传）")
                return True, None

            # 从数据源获取数据
            logger.info(f"{stock_name}({code}) 开始从数据源获取数据...")
            df, source_name = self.fetcher_manager.get_daily_data(code, days=30)

            if df is None or df.empty:
                return False, "获取数据为空"

            # 保存到数据库
            saved_count = self.db.save_daily_data(df, code, source_name)
            logger.info(f"{stock_name}({code}) 数据保存成功（来源: {source_name}，新增 {saved_count} 条）")

            return True, None

        except Exception as e:
            error_msg = f"获取/保存数据失败: {str(e)}"
            if self._has_recent_cached_history(code):
                logger.warning(f"{stock_name}({code}) {error_msg}，使用近期本地历史数据继续分析")
                return True, None
            logger.error(f"{stock_name}({code}) {error_msg}")
            return False, error_msg

    def _has_recent_cached_history(self, code: str, min_rows: int = 20, max_age_days: int = 7) -> bool:
        """Allow analysis to continue when network refresh fails but local history is recent."""
        try:
            recent_data = self.db.get_latest_data(code, days=min_rows)
        except Exception as exc:
            logger.debug("[%s] 读取本地历史兜底失败: %s", code, exc)
            return False

        if len(recent_data) < min_rows:
            return False
        latest_date = getattr(recent_data[0], "date", None)
        if latest_date is None:
            return False
        if isinstance(latest_date, datetime):
            latest_date = latest_date.date()
        if not isinstance(latest_date, date):
            return False

        age_days = (date.today() - latest_date).days
        return 0 <= age_days <= max_age_days

    @staticmethod
    def _position_code_candidates(code: str) -> set[str]:
        """Build comparable code candidates across raw and normalized formats."""
        raw = str(code or "").strip().upper()
        if not raw:
            return set()

        normalized = normalize_stock_code(raw).upper()
        candidates = {raw, normalized}
        if normalized.startswith("HK") and normalized[2:].isdigit():
            candidates.add(normalized[2:])
        if "." in raw:
            base, _ = raw.rsplit(".", 1)
            if base:
                candidates.add(base)
        return {candidate for candidate in candidates if candidate}

    @staticmethod
    def _market_bucket(market: str) -> str:
        """Collapse SH/SZ into CN so portfolio weights are comparable."""
        normalized = str(market or "").strip().upper()
        return "CN" if normalized in ("SH", "SZ") else normalized

    def _get_futu_position_snapshot(self, code: str) -> Optional[Any]:
        """Find the matching Futu position snapshot for a stock code, if available."""
        ctx = self.futu_positions_context if isinstance(self.futu_positions_context, dict) else None
        if not ctx:
            return None

        snapshots = ctx.get('snapshots') or []
        target_candidates = self._position_code_candidates(code)
        if not target_candidates:
            return None

        for snapshot in snapshots:
            snapshot_candidates = self._position_code_candidates(getattr(snapshot, 'code', ''))
            simple_code = str(getattr(snapshot, 'simple_code', '')).strip().upper()
            if simple_code:
                snapshot_candidates.add(simple_code)
            if target_candidates & snapshot_candidates:
                return snapshot

        return None

    def _build_futu_chip_fallback(self, code: str) -> Optional[Dict[str, Any]]:
        """Build a chip-like fallback block from Futu position data when chip distribution is unavailable."""
        snapshot = self._get_futu_position_snapshot(code)
        if snapshot is None:
            return None

        ctx = self.futu_positions_context if isinstance(self.futu_positions_context, dict) else {}
        snapshots = ctx.get('snapshots') or []
        bucket = self._market_bucket(getattr(snapshot, 'market', ''))
        same_market_positions = [
            pos for pos in snapshots
            if self._market_bucket(getattr(pos, 'market', '')) == bucket
        ]

        total_market_value = sum(float(getattr(pos, 'market_val', 0.0) or 0.0) for pos in same_market_positions)
        current_market_value = float(getattr(snapshot, 'market_val', 0.0) or 0.0)
        cost_price = float(getattr(snapshot, 'cost_price', 0.0) or 0.0)
        pl_ratio = float(getattr(snapshot, 'pl_ratio', 0.0) or 0.0)

        if pl_ratio >= 10:
            chip_health = '健康'
        elif pl_ratio >= -5:
            chip_health = '一般'
        else:
            chip_health = '警惕'

        concentration_display = '持仓参考'
        if total_market_value > 0:
            concentration_display = f"仓位 {current_market_value / total_market_value * 100:.1f}%"

        avg_cost_display = f"{cost_price:.2f}" if cost_price > 0 else 'N/A'
        return {
            # P1② — 诚实数值键：avg_cost 可从个人成本价直接得出；
            # profit_ratio(市场获利盘比例) / concentration_90(筹码集中度) 需全市场
            # 持仓人成本分布，个人持仓快照算不出 → 置 None 不伪造，CHIP_PROFIT_HIGH
            # 规则因此不会被假数据误触发（降级不阻断且不假阳性）。
            'source': 'futu_position_fallback',
            'avg_cost': cost_price if cost_price > 0 else None,
            'profit_ratio': None,
            'concentration_90': None,
            'profit_ratio_display': f"持仓盈亏 {pl_ratio:+.2f}%",
            'avg_cost_display': avg_cost_display,
            'concentration_display': concentration_display,
            'chip_health': chip_health,
        }

    @staticmethod
    def _build_us_volume_profile_chip_fallback(
        code: str,
        history_df: Optional[pd.DataFrame],
        realtime_quote: Any,
    ) -> Optional[Dict[str, Any]]:
        """
        Build a US-stock cost-zone proxy from recent OHLCV.

        US data providers do not expose A-share style chip distribution. This
        uses volume-at-close distribution as a deterministic cost reference.
        """
        if not is_us_stock_code(code) or history_df is None or history_df.empty:
            return None
        if "close" not in history_df.columns or "volume" not in history_df.columns:
            return None

        df = history_df[["close", "volume"]].copy()
        df["close"] = pd.to_numeric(df["close"], errors="coerce")
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
        df = df.dropna(subset=["close", "volume"])
        df = df[(df["close"] > 0) & (df["volume"] > 0)].tail(120)
        if df.empty:
            return None

        total_volume = float(df["volume"].sum())
        if total_volume <= 0:
            return None

        current_price = getattr(realtime_quote, "price", None) if realtime_quote else None
        try:
            current = float(current_price) if current_price is not None else float(df["close"].iloc[-1])
        except (TypeError, ValueError):
            current = float(df["close"].iloc[-1])
        if current <= 0:
            return None

        avg_cost = float((df["close"] * df["volume"]).sum() / total_volume)
        profit_ratio = float(df.loc[df["close"] <= current, "volume"].sum() / total_volume)

        ordered = df.sort_values("close").reset_index(drop=True)
        cumulative = ordered["volume"].cumsum() / total_volume

        def weighted_price_at(q: float) -> float:
            idx = cumulative.searchsorted(q, side="left")
            idx = min(max(int(idx), 0), len(ordered) - 1)
            return float(ordered.iloc[idx]["close"])

        cost_05 = weighted_price_at(0.05)
        cost_95 = weighted_price_at(0.95)
        concentration = (cost_95 - cost_05) / current if current > 0 else 0.0
        if profit_ratio >= 0.9 or concentration >= 0.25:
            chip_health = "警惕"
        elif concentration < 0.15 and 0.3 <= profit_ratio < 0.9:
            chip_health = "健康"
        else:
            chip_health = "一般"

        return {
            "source": "us_volume_profile",
            "profit_ratio": profit_ratio,
            "profit_ratio_display": f"约{profit_ratio:.1%}成交量成本低于现价",
            "avg_cost": round(avg_cost, 2),
            "concentration_90": concentration,
            "concentration_display": f"90%成交量成本区 {cost_05:.2f}-{cost_95:.2f}",
            "chip_health": chip_health,
        }

    def _get_cached_stock_name(self, code: str) -> Optional[str]:
        normalized_code = str(code or "").strip()
        if not normalized_code:
            return None
        if normalized_code in self._stock_name_cache:
            return self._stock_name_cache[normalized_code]
        if normalized_code in self._stock_name_miss_cache:
            return None

        snapshot = self._get_futu_position_snapshot(normalized_code)
        snapshot_name = str(getattr(snapshot, 'stock_name', '') or '').strip() if snapshot is not None else ''
        if snapshot_name and snapshot_name.upper() not in {normalized_code.upper(), f"股票{normalized_code}".upper()}:
            self._stock_name_cache[normalized_code] = snapshot_name
            return snapshot_name

        try:
            stock_name = self.fetcher_manager.get_stock_name(normalized_code)
        except Exception as e:
            logger.debug(f"{normalized_code} 股票名称查询失败: {e}")
            stock_name = None

        if stock_name:
            self._stock_name_cache[normalized_code] = stock_name
            return stock_name

        self._stock_name_miss_cache.add(normalized_code)
        return None

    @staticmethod
    def _supports_chip_distribution(code: str) -> bool:
        return detect_market(code) == "cn"

    @staticmethod
    def _intel_search_budget(code: str) -> int:
        market = detect_market(code)
        if market in {"hk", "us"}:
            return 3
        return 4

    @staticmethod
    def _extract_news_evidence_items(intel_results: Any, max_items: int = 6) -> List[Dict[str, Any]]:
        """Convert structured search responses into report-ready news evidence."""
        if not isinstance(intel_results, dict):
            return []

        items: List[Dict[str, Any]] = []
        seen: set[str] = set()
        dimension_order = ["latest_news", "risk_check", "earnings", "market_analysis", "industry"]
        ordered_keys = dimension_order + [key for key in intel_results.keys() if key not in dimension_order]

        for dim_name in ordered_keys:
            response = intel_results.get(dim_name)
            if not response or not getattr(response, "success", False):
                continue
            for result in getattr(response, "results", []) or []:
                title = str(getattr(result, "title", "") or "").strip()
                snippet = str(getattr(result, "snippet", "") or "").strip()
                url = str(getattr(result, "url", "") or "").strip()
                if not title and not snippet:
                    continue
                dedupe_key = url or title
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                items.append({
                    "dimension": dim_name,
                    "title": title,
                    "snippet": snippet,
                    "url": url,
                    "source": str(getattr(result, "source", "") or "").strip(),
                    "published_date": getattr(result, "published_date", None),
                })
                if len(items) >= max_items:
                    return items
        return items

    @classmethod
    def _attach_news_evidence_to_result(cls, result: Optional[AnalysisResult], news_items: List[Dict[str, Any]]) -> None:
        """Attach raw search evidence to the dashboard so reports can show concrete news."""
        if not result or not news_items:
            return
        if not result.dashboard:
            result.dashboard = {}
        intel = result.dashboard.get("intelligence") or {}
        result.dashboard["intelligence"] = intel

        existing_items = intel.get("news_items")
        merged_items: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for item in (existing_items if isinstance(existing_items, list) else []) + news_items:
            if not isinstance(item, dict):
                continue
            key = str(item.get("url") or item.get("title") or "").strip()
            if not key or key in seen:
                continue
            seen.add(key)
            merged_items.append(item)
        if merged_items:
            intel["news_items"] = merged_items[:6]

        latest_news = intel.get("latest_news")
        latest_news_placeholder = (
            latest_news is None
            or str(latest_news).strip().lower() in {
                "",
                "-",
                "n/a",
                "na",
                "none",
                "null",
                "未知",
                "待补充",
                "暂无",
                "暂无最新消息",
                "暂无最新新闻",
            }
        )
        if latest_news_placeholder:
            first = news_items[0]
            date_part = f"{first.get('published_date')} " if first.get("published_date") else ""
            snippet = str(first.get("snippet") or "").strip()
            suffix = f"：{snippet[:120]}" if snippet else ""
            intel["latest_news"] = f"{date_part}{first.get('title', '')}{suffix}".strip()
    
    def analyze_stock(self, code: str, report_type: ReportType, query_id: str) -> Optional[AnalysisResult]:
        """
        分析单只股票（增强版：含量比、换手率、筹码分析、多维度情报）
        
        流程：
        1. 获取实时行情（量比、换手率）- 通过 DataFetcherManager 自动故障切换
        2. 获取筹码分布 - 通过 DataFetcherManager 带熔断保护
        3. 进行趋势分析（基于交易理念）
        4. 多维度情报搜索（最新消息+风险排查+业绩预期）
        5. 从数据库获取分析上下文
        6. 调用 AI 进行综合分析
        
        Args:
            query_id: 查询链路关联 id
            code: 股票代码
            report_type: 报告类型
            
        Returns:
            AnalysisResult 或 None（如果分析失败）
        """
        stock_name = code
        try:
            self._emit_progress(18, f"{code}：正在获取行情与筹码数据")
            # 获取股票名称（先走轻量名称路径，后续若 realtime_quote 有 name 再覆盖）
            stock_name = self.fetcher_manager.get_stock_name(code, allow_realtime=False)

            # Step 1: 获取实时行情（量比、换手率等）- 使用统一入口，自动故障切换
            realtime_quote = None
            try:
                if self.config.enable_realtime_quote:
                    realtime_quote = self.fetcher_manager.get_realtime_quote(code, log_final_failure=False)
                    if realtime_quote:
                        # 使用实时行情返回的真实股票名称
                        if realtime_quote.name:
                            stock_name = realtime_quote.name
                        # 兼容不同数据源的字段（有些数据源可能没有 volume_ratio）
                        volume_ratio = getattr(realtime_quote, 'volume_ratio', None)
                        turnover_rate = getattr(realtime_quote, 'turnover_rate', None)
                        logger.info(f"{stock_name}({code}) 实时行情: 价格={realtime_quote.price}, "
                                  f"量比={volume_ratio}, 换手率={turnover_rate}% "
                                  f"(来源: {realtime_quote.source.value if hasattr(realtime_quote, 'source') else 'unknown'})")
                    else:
                        logger.warning(f"{stock_name}({code}) 所有实时行情数据源均不可用，已降级为历史收盘价继续分析")
                else:
                    logger.info(f"{stock_name}({code}) 实时行情已禁用，使用历史收盘价继续分析")
            except Exception as e:
                logger.warning(f"{stock_name}({code}) 实时行情链路异常，已降级为历史收盘价继续分析: {e}")

            # 若实时行情没有带回名称，再做一次回退查询。
            if not stock_name or stock_name == code:
                fallback_name = self._get_cached_stock_name(code)
                if fallback_name:
                    stock_name = fallback_name

            # 如果还是没有名称，使用代码作为名称
            if not stock_name:
                stock_name = f'股票{code}'

            # Step 2: 获取筹码分布 - 使用统一入口，带熔断保护
            chip_data = None
            if self._supports_chip_distribution(code):
                try:
                    chip_data = self.fetcher_manager.get_chip_distribution(code)
                    if chip_data:
                        logger.info(f"{stock_name}({code}) 筹码分布: 获利比例={chip_data.profit_ratio:.1%}, "
                                  f"90%集中度={chip_data.concentration_90:.2%}")
                    else:
                        logger.debug(f"{stock_name}({code}) 筹码分布获取失败或已禁用")
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 获取筹码分布失败: {e}")
            else:
                logger.info(f"{stock_name}({code}) 跳过筹码分布：当前市场默认不支持该能力")

            # If agent mode is explicitly enabled, or specific agent skills are configured, use the Agent analysis pipeline.
            # NOTE: use config.agent_mode (explicit opt-in) instead of
            # config.is_agent_available() so that users who only configured an
            # API Key for the traditional analysis path are not silently
            # switched to Agent mode (which is slower and more expensive).
            use_agent = getattr(self.config, 'agent_mode', False)
            if not use_agent:
                # Auto-enable agent mode when specific skills are configured (e.g., scheduled task with strategy)
                configured_skills = getattr(self.config, 'agent_skills', [])
                if configured_skills and configured_skills != ['all']:
                    use_agent = True
                    logger.info(f"{stock_name}({code}) Auto-enabled agent mode due to configured skills: {configured_skills}")

            self._emit_progress(32, f"{stock_name}：正在聚合基本面与趋势数据")

            # Step 2.5: 基本面能力聚合（统一入口，异常降级）
            # - 失败时返回 partial/failed，不影响既有技术面/新闻链路
            # - 关闭开关时仍返回 not_supported 结构
            fundamental_context = None
            try:
                fundamental_context = self.fetcher_manager.get_fundamental_context(
                    code,
                    budget_seconds=getattr(self.config, 'fundamental_stage_timeout_seconds', 1.5),
                )
            except Exception as e:
                logger.warning(f"{stock_name}({code}) 基本面聚合失败: {e}")
                fundamental_context = self.fetcher_manager.build_failed_fundamental_context(code, str(e))

            fundamental_context = self._attach_belong_boards_to_fundamental_context(
                code,
                fundamental_context,
            )

            # P0: write-only snapshot, fail-open, no read dependency on this table.
            try:
                self.db.save_fundamental_snapshot(
                    query_id=query_id,
                    code=code,
                    payload=fundamental_context,
                    source_chain=fundamental_context.get("source_chain", []),
                    coverage=fundamental_context.get("coverage", {}),
                )
            except Exception as e:
                logger.debug(f"{stock_name}({code}) 基本面快照写入失败: {e}")

            # Step 2.5: 股票画像与差异化配置（根据股票类型调整分析参数）
            stock_profile: Optional[StockProfile] = None
            stock_config: Optional[StockTypeConfig] = None
            try:
                stock_profile = build_stock_profile(code, fundamental_context)
                stock_config = get_stock_config(stock_profile)
                profile_desc = get_profile_description(stock_profile)
                logger.info(f"{stock_name}({code}) 股票画像: {profile_desc}")
            except Exception as e:
                logger.warning(f"{stock_name}({code}) 股票画像构建失败: {e}")

            # Step 3: 趋势分析（基于交易理念）— 在 Agent 分支之前执行，供两条路径共用
            trend_result: Optional[TrendAnalysisResult] = None
            historical_bars = []
            history_df: Optional[pd.DataFrame] = None
            weekly_df: Optional[pd.DataFrame] = None  # P0-c: 周线确认输入（resample）
            try:
                from src.services.history_loader import get_frozen_target_date
                _mkt = get_market_for_stock(normalize_stock_code(code))
                frozen = get_frozen_target_date()
                end_date = frozen if frozen else get_market_now(_mkt).date()
                start_date = end_date - timedelta(days=89)  # ~60 trading days for MA60
                historical_bars = self.db.get_data_range(code, start_date, end_date)
                if historical_bars:
                    history_df = pd.DataFrame([bar.to_dict() for bar in historical_bars])
                    history_df = history_df.sort_values('date', ascending=True).reset_index(drop=True)
                    # Issue #234: Augment with realtime for intraday MA calculation
                    if self.config.enable_realtime_quote and realtime_quote:
                        history_df = self._augment_historical_with_realtime(history_df, realtime_quote, code)
                    if is_us_stock_code(code):
                        trend_result = self.us_momentum_analyzer.analyze(history_df, code)
                        logger.info(
                            f"{stock_name}({code}) 美股动量分析: {trend_result.trend_status.value}, "
                            f"信号={trend_result.buy_signal.value}, 评分={trend_result.signal_score}"
                        )
                    else:
                        # P0-c: 单独拉 ≥200 天日线 resample 成周线，传入 analyze 做
                        # 多 timeframe 确认（非 US 分支）。US 分支走 USMomentumAnalyzer
                        # 无 weekly，保持不动。fail-soft：weekly_df 不足/失败 → None，
                        # analyzer 内部降级为「数据不可用」，主流程不中断。
                        weekly_df = self._fetch_weekly_df(code)
                        trend_result = self.trend_analyzer.analyze(
                            history_df, code, weekly_df=weekly_df
                        )
                        logger.info(f"{stock_name}({code}) 趋势分析: {trend_result.trend_status.value}, "
                                  f"买入信号={trend_result.buy_signal.value}, 评分={trend_result.signal_score}")
            except Exception as e:
                logger.warning(f"{stock_name}({code}) 趋势分析失败: {e}", exc_info=True)

            us_chip_fallback = None
            if not chip_data and is_us_stock_code(code):
                us_chip_fallback = self._build_us_volume_profile_chip_fallback(
                    code,
                    history_df,
                    realtime_quote,
                )

            # Step 3.5: 缠论分析（可选，基于市场结构识别中枢和背驰）
            chan_result: Optional[ChanTheoryResult] = None
            if self.enable_chan_theory and historical_bars:
                try:
                    chan_result = self.chan_analyzer.analyze(
                        history_df, code, stock_config
                    )
                    logger.info(
                        f"{stock_name}({code}) 缠论分析: "
                        f"中枢={chan_result.hub_count}, "
                        f"背驰={chan_result.divergence_count}, "
                        f"趋势={chan_result.trend_status}, "
                        f"位置={chan_result.current_position}"
                    )
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 缠论分析失败: {e}", exc_info=True)

            # Step 3.6: 形态识别（杯柄/双底/平底）
            patterns: list = []
            if history_df is not None and self.pattern_detector is not None:
                try:
                    patterns = self.pattern_detector.detect(history_df)
                    if patterns:
                        logger.info(
                            f"{stock_name}({code}) 检测到形态: "
                            + ", ".join(f"{p.pattern_type}({p.confidence:.0%})" for p in patterns)
                        )
                    if chip_data:
                        chip_pattern = PatternDetector.detect_chip_concentration_pattern(history_df, chip_data)
                        if chip_pattern:
                            patterns.append(chip_pattern)
                            logger.info(f"{stock_name}({code}) 检测到筹码集中突破形态")
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 形态检测失败: {e}")

            if use_agent:
                logger.info(f"{stock_name}({code}) 启用 Agent 模式进行分析")
                self._emit_progress(58, f"{stock_name}：正在切换 Agent 分析链路")
                # 共存方案 Step B：分叉前跑一遍 SignalEngine 决策核（算法信号 + 凯利仓位），
                # 让 Agent 路径也享受 P0/P1 规则。计算用隔离 context，不影响普通模式。
                agent_chip = chip_data or us_chip_fallback or self._build_futu_chip_fallback(code)
                decision_core = self._compute_decision_core_for_agent(
                    code, stock_name, trend_result, history_df, patterns,
                    chan_result, realtime_quote, agent_chip,
                )
                return self._analyze_with_agent(
                    code,
                    report_type,
                    query_id,
                    stock_name,
                    realtime_quote,
                    agent_chip,
                    fundamental_context,
                    trend_result,
                    chan_result,
                    stock_profile,
                    decision_core=decision_core,
                )

            # Step 4: 多维度情报搜索（最新消息+风险排查+业绩预期）
            news_context = None
            self._emit_progress(46, f"{stock_name}：正在检索新闻与舆情")
            news_from_cache = False
            intel_results: Dict[str, Any] = {}
            news_evidence_items: List[Dict[str, Any]] = []
            if self.enable_news_cache:
                try:
                    cached_news = self.db.format_cached_news_context(code, hours=self.news_cache_hours)
                    if cached_news:
                        news_context = cached_news
                        news_from_cache = True
                        logger.info(f"[{code}] 使用缓存新闻（{self.news_cache_hours}小时内），跳过联网搜索")
                except Exception as e:
                    logger.warning(f"[{code}] 读取新闻缓存失败: {e}")

            if not news_from_cache and self.search_service.is_available:
                logger.info(f"{stock_name}({code}) 开始多维度情报搜索...")
                max_searches = self._intel_search_budget(code)
                search_timeout_seconds = getattr(self.config, 'search_stage_timeout_seconds', 12.0)

                # 使用多维度搜索（按市场收紧搜索预算）
                intel_results, search_error = self._run_with_stage_timeout(
                    lambda: self.search_service.search_comprehensive_intel(
                        stock_code=code,
                        stock_name=stock_name,
                        max_searches=max_searches,
                    ),
                    search_timeout_seconds,
                    f"{code}-intel-search",
                )

                # 格式化情报报告
                if search_error:
                    logger.warning(f"{stock_name}({code}) 情报搜索已跳过: {search_error}")
                elif intel_results:
                    news_context = self.search_service.format_intel_report(intel_results, stock_name)
                    news_evidence_items = self._extract_news_evidence_items(intel_results)
                    total_results = sum(
                        len(r.results) for r in intel_results.values() if r.success
                    )
                    logger.info(f"{stock_name}({code}) 情报搜索完成: 共 {total_results} 条结果")
                    logger.debug(f"{stock_name}({code}) 情报搜索结果:\n{news_context}")

                    # 保存新闻情报到数据库（用于后续复盘与查询）
                    try:
                        query_context = self._build_query_context(query_id=query_id)
                        for dim_name, response in intel_results.items():
                            if response and response.success and response.results:
                                self.db.save_news_intel(
                                    code=code,
                                    name=stock_name,
                                    dimension=dim_name,
                                    query=response.query,
                                    response=response,
                                    query_context=query_context
                                )
                    except Exception as e:
                        logger.warning(f"{stock_name}({code}) 保存新闻情报失败: {e}")
                else:
                    logger.info(f"{stock_name}({code}) 情报搜索未返回有效结果")
            elif not news_from_cache:
                logger.info(f"{stock_name}({code}) 搜索服务不可用，跳过情报搜索")

            # Step 4.5: Social sentiment intelligence (US stocks only)
            if self.social_sentiment_service is not None and self.social_sentiment_service.is_available and is_us_stock_code(code):
                try:
                    social_context = self.social_sentiment_service.get_social_context(code)
                    if social_context:
                        logger.info(f"{stock_name}({code}) Social sentiment data retrieved")
                        if news_context:
                            news_context = news_context + "\n\n" + social_context
                        else:
                            news_context = social_context
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) Social sentiment fetch failed: {e}")

            # Step 4.6: 市场情绪温度计
            market_sentiment = None
            if self.market_sentiment_service is not None and self.market_sentiment_service.enabled:
                try:
                    _mkt = detect_market(code)
                    market_sentiment = self.market_sentiment_service.get_sentiment(_mkt)
                    if market_sentiment.is_available:
                        logger.info(
                            f"{stock_name}({code}) 市场情绪: {market_sentiment.temperature} "
                            f"(score={market_sentiment.fear_greed_score}, regime={market_sentiment.regime})"
                        )
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 市场情绪获取失败: {e}")

            # Step 5: 获取分析上下文（技术面数据）
            self._emit_progress(58, f"{stock_name}：正在整理分析上下文")
            context = self.db.get_analysis_context(code)

            if context is None:
                logger.warning(f"{stock_name}({code}) 无法获取历史行情数据，将仅基于新闻和实时行情分析")
                _mkt_date = get_market_now(
                    get_market_for_stock(normalize_stock_code(code))
                ).date()
                context = {
                    'code': code,
                    'stock_name': stock_name,
                    'date': _mkt_date.isoformat(),
                    'data_missing': True,
                    'today': {},
                    'yesterday': {}
                }
            
            fallback_chip_data = chip_data or us_chip_fallback or self._build_futu_chip_fallback(code)

            # Step 6: 增强上下文数据（添加实时行情、筹码、趋势分析结果、股票名称）
            enhanced_context = self._enhance_context(
                context, 
                realtime_quote, 
                fallback_chip_data,
                trend_result,
                stock_name,  # 传入股票名称
                fundamental_context,
            )

            # P0-c: 周线确认可用性进监测块（append-only；enhanced_context 此时已就绪）。
            self._record_weekly_availability(enhanced_context, weekly_df)

            if news_from_cache:
                enhanced_context['news_from_cache'] = True
                enhanced_context['news_cache_hours'] = self.news_cache_hours

            # Attach market sentiment for prompt injection
            if market_sentiment is not None:
                enhanced_context['market_sentiment'] = market_sentiment

            # T-018: Attach sector sentiment for prompt injection
            if self.sector_sentiment_service is not None and self.sector_sentiment_service.enabled:
                try:
                    _mkt = detect_market(code)
                    sector_sentiment = self.sector_sentiment_service.get_sector_sentiment(_mkt)
                    if sector_sentiment:
                        enhanced_context['sector_sentiment'] = sector_sentiment
                        logger.info(f"{stock_name}({code}) 板块情绪已获取")
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 板块情绪获取失败: {e}")

            # Attach detected patterns for prompt injection
            if patterns:
                enhanced_context['detected_patterns'] = patterns

            # Step 6.5: 算法信号引擎 (T-017) — 生成 TradeSignal 注入上下文
            # Step-A: 抽成 _compute_algorithm_signal（行为不变）。这样 Agent 路径
            # 也能在分叉前复用同一份决策核计算（共存方案 L3/Step B）。
            self._compute_algorithm_signal(
                code, stock_name, trend_result, history_df, patterns,
                chan_result, market_sentiment, fallback_chip_data, enhanced_context,
            )

            # Step 6.6: 仓位管理系统 (T-019) — ATR 止损 + 凯利仓位
            # Step-A: 抽成 _compute_position_sizing（行为不变）。current_price 口径
            # 与原内联完全一致（enhanced_context['current_price'] → realtime.price）。
            _cp = enhanced_context.get("current_price") or 0
            if _cp == 0:
                _rt = enhanced_context.get("realtime", {})
                _cp = float(_rt.get("price", 0)) if isinstance(_rt, dict) else 0
            self._compute_position_sizing(
                code, stock_name, history_df, _cp, enhanced_context,
            )

            # Step 6.7: 板块轮动数据 (T-020)
            # NOTE: 个股 capital_flow 已在上方 SignalContext 构造前由
            # _fetch_capital_flow_dict 取一次（进决策核 + 挂 enhanced_context['capital_flow']
            # 供 LLM 解释），此处**不再二次 fetch**，仅补板块轮动信号（独立数据源）。
            if self.capital_flow_service is not None and self.capital_flow_service.enabled:
                try:
                    if self.capital_flow_service._sector_rotation:
                        _mkt = detect_market(code)
                        sector_rot = self.capital_flow_service.get_sector_rotation(_mkt)
                        if sector_rot:
                            enhanced_context["sector_rotation"] = sector_rot
                except Exception as e:
                    logger.warning("%s(%s) 板块轮动数据获取失败: %s", stock_name, code, e)

            # Step 7: 调用 AI 分析（传入增强的上下文和新闻）
            llm_progress_state = {"last_progress": 64}

            def _on_llm_stream(chars_received: int) -> None:
                dynamic_progress = min(92, 64 + min(chars_received // 80, 28))
                if dynamic_progress <= llm_progress_state["last_progress"]:
                    return
                llm_progress_state["last_progress"] = dynamic_progress
                self._emit_progress(
                    dynamic_progress,
                    f"{stock_name}：LLM 正在生成分析结果（已接收 {chars_received} 字符）",
                )

            self._emit_progress(64, f"{stock_name}：正在请求 LLM 生成报告")
            result = self.analyzer.analyze(
                enhanced_context,
                news_context=news_context,
                progress_callback=self._emit_progress,
                stream_progress_callback=_on_llm_stream,
            )

            # Step 7.5: 填充分析时的价格信息到 result
            if result:
                self._emit_progress(94, f"{stock_name}：正在校验并整理分析结果")
                result.query_id = query_id
                realtime_data = enhanced_context.get('realtime', {})
                result.current_price = realtime_data.get('price')
                result.change_pct = realtime_data.get('change_pct')
                algo_signal = enhanced_context.get('algorithm_signal')
                if algo_signal:
                    result.algorithm_signal = algo_signal
                    # T-021: Enforce algorithm signal authority over LLM output
                    from src.analyzer import align_result_with_algorithm
                    result = align_result_with_algorithm(
                        result, algo_signal,
                        position_sizing=enhanced_context.get("position_sizing"),
                    )
                self._attach_news_evidence_to_result(result, news_evidence_items)

            # Step 7.6: chip_structure fallback (Issue #589)
            if result and fallback_chip_data:
                fill_chip_structure_if_needed(result, fallback_chip_data)

            # Step 7.7: price_position fallback
            if result:
                fill_price_position_if_needed(result, trend_result, realtime_quote)

            # Step 7.8: volume_analysis fallback/sanitizer
            if result:
                fill_volume_analysis_if_needed(result, trend_result, realtime_quote)

            # Step 7.9: enhanced_indicators fallback (KDJ, Bollinger, ATR, broker_queue, weekly, sector)
            if result:
                fill_enhanced_indicators_if_needed(result, trend_result)

            # Step 7.10: chan_theory fallback (缠论分析结果)
            if result:
                fill_chan_theory_if_needed(result, chan_result, stock_profile)
                self._normalize_result_numeric_payload(result)

            # Step 8: 保存分析历史记录
            if result and result.success:
                try:
                    self._emit_progress(97, f"{stock_name}：正在保存分析报告")
                    context_snapshot = self._build_context_snapshot(
                        enhanced_context=enhanced_context,
                        news_content=news_context,
                        realtime_quote=realtime_quote,
                        chip_data=fallback_chip_data
                    )
                    self.db.save_analysis_history(
                        result=result,
                        query_id=query_id,
                        report_type=report_type.value,
                        news_content=news_context,
                        context_snapshot=context_snapshot,
                        save_snapshot=self.save_context_snapshot
                    )
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 保存分析历史失败: {e}")

                try:
                    self.stock_logger.log_analysis(
                        code=code,
                        name=stock_name,
                        result=result,
                        context=enhanced_context,
                    )
                except Exception as e:
                    logger.warning(f"{stock_name}({code}) 记录股票日志失败: {e}")

            return result

        except Exception as e:
            logger.error(f"{stock_name}({code}) 分析失败: {e}")
            logger.exception(f"{stock_name}({code}) 详细错误信息:")
            return None
    
    def _enhance_context(
        self,
        context: Dict[str, Any],
        realtime_quote,
        chip_data: Optional[ChipDistribution],
        trend_result: Optional[TrendAnalysisResult | USMomentumResult],
        stock_name: str = "",
        fundamental_context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        增强分析上下文
        
        将实时行情、筹码分布、趋势分析结果、股票名称添加到上下文中
        
        Args:
            context: 原始上下文
            realtime_quote: 实时行情数据（UnifiedRealtimeQuote 或 None）
            chip_data: 筹码分布数据
            trend_result: 趋势分析结果
            stock_name: 股票名称
            
        Returns:
            增强后的上下文
        """
        enhanced = context.copy()
        enhanced["report_language"] = normalize_report_language(getattr(self.config, "report_language", "zh"))
        enhanced['market_mode'] = detect_market(context.get('code', ''))
        
        # 添加股票名称
        if stock_name:
            enhanced['stock_name'] = stock_name
        elif realtime_quote and getattr(realtime_quote, 'name', None):
            enhanced['stock_name'] = realtime_quote.name

        # 将运行时搜索窗口透传给 analyzer，避免与全局配置重新读取产生窗口不一致
        enhanced['news_window_days'] = getattr(self.search_service, "news_window_days", 3)
        
        # 添加实时行情（兼容不同数据源的字段差异）
        if realtime_quote:
            # 使用 getattr 安全获取字段，缺失字段返回 None 或默认值
            volume_ratio = getattr(realtime_quote, 'volume_ratio', None)
            if volume_ratio is None and isinstance(trend_result, USMomentumResult):
                volume_ratio = trend_result.volume_ratio_10d
            enhanced['realtime'] = {
                'name': getattr(realtime_quote, 'name', ''),
                'price': getattr(realtime_quote, 'price', None),
                'change_pct': getattr(realtime_quote, 'change_pct', None),
                'volume_ratio': volume_ratio,
                'volume_ratio_desc': self._describe_volume_ratio(volume_ratio) if volume_ratio else '无数据',
                'turnover_rate': getattr(realtime_quote, 'turnover_rate', None),
                'pe_ratio': getattr(realtime_quote, 'pe_ratio', None),
                'pb_ratio': getattr(realtime_quote, 'pb_ratio', None),
                'total_mv': getattr(realtime_quote, 'total_mv', None),
                'circ_mv': getattr(realtime_quote, 'circ_mv', None),
                'change_60d': getattr(realtime_quote, 'change_60d', None),
                'source': getattr(realtime_quote, 'source', None),
            }
            # 移除 None 值以减少上下文大小
            enhanced['realtime'] = {k: v for k, v in enhanced['realtime'].items() if v is not None}
        
        # 添加筹码分布
        if chip_data:
            current_price = getattr(realtime_quote, 'price', 0) if realtime_quote else 0
            if hasattr(chip_data, "profit_ratio"):
                enhanced['chip'] = {
                    'profit_ratio': chip_data.profit_ratio,
                    'avg_cost': chip_data.avg_cost,
                    'concentration_90': chip_data.concentration_90,
                    'concentration_70': chip_data.concentration_70,
                    'chip_status': chip_data.get_chip_status(current_price or 0),
                }
            elif isinstance(chip_data, dict):
                chip_health = chip_data.get('chip_health') or chip_data.get('chip_status')
                enhanced['chip'] = {
                    'profit_ratio': chip_data.get('profit_ratio'),
                    'profit_ratio_display': chip_data.get('profit_ratio_display'),
                    'avg_cost': chip_data.get('avg_cost') or chip_data.get('avg_cost_display'),
                    'concentration_90': chip_data.get('concentration_90') or chip_data.get('concentration'),
                    'concentration_display': chip_data.get('concentration_display'),
                    'chip_health': chip_health,
                    'chip_status': chip_health,
                    'source': chip_data.get('source'),
                }
        
        # 添加趋势分析结果
        if isinstance(trend_result, USMomentumResult):
            enhanced['market_mode'] = 'us'
            enhanced['trend_analysis'] = {
                'trend_status': trend_result.trend_status.value,
                'ma_alignment': trend_result.ma_alignment,
                'trend_strength': trend_result.trend_strength,
                'ema8': trend_result.ema8,
                'ema21': trend_result.ema21,
                'sma50': trend_result.sma50,
                'bias_ema8': trend_result.bias_ema8,
                'bias_ema21': trend_result.bias_ema21,
                'atr_14': trend_result.atr_14,
                'atr_stop_loss': trend_result.atr_stop_loss,
                'atr_ratio': trend_result.atr_ratio,
                'vwap': trend_result.vwap,
                'price_vs_vwap': trend_result.price_vs_vwap,
                'volume_status': trend_result.volume_status.value,
                'volume_ratio_10d': trend_result.volume_ratio_10d,
                'volume_trend': trend_result.volume_trend,
                'is_breakout': trend_result.is_breakout,
                'breakout_level': trend_result.breakout_level,
                'is_new_high': trend_result.is_new_high,
                'consolidation_days': trend_result.consolidation_days,
                'has_pinbar': trend_result.has_pinbar,
                'has_engulfing': trend_result.has_engulfing,
                'buy_mode': trend_result.buy_mode.value,
                'buy_signal': trend_result.buy_signal.value,
                'signal_score': trend_result.signal_score,
                'signal_reasons': trend_result.signal_reasons,
                'risk_factors': trend_result.risk_factors,
                'rsi_14': trend_result.rsi_14,
                'in_momentum_zone': trend_result.in_momentum_zone,
                # ADX / OBV / Ichimoku
                'adx_value': trend_result.adx_value,
                'adx_regime': trend_result.adx_regime,
                'adx_signal': trend_result.adx_signal or '',
                'di_plus': trend_result.di_plus,
                'di_minus': trend_result.di_minus,
                'obv_divergence': trend_result.obv_divergence,
                'obv_signal': trend_result.obv_signal or '',
                'ichimoku_tenkan': trend_result.ichimoku_tenkan,
                'ichimoku_kijun': trend_result.ichimoku_kijun,
                'ichimoku_cloud_top': trend_result.ichimoku_cloud_top,
                'ichimoku_cloud_bottom': trend_result.ichimoku_cloud_bottom,
                'ichimoku_signal': trend_result.ichimoku_signal or '',
            }
        elif isinstance(trend_result, TrendAnalysisResult):
            # P0/P1 新增指标数据
            kdj_info = {}
            if trend_result.kdj_k:
                kdj_info = {
                    'k': trend_result.kdj_k,
                    'd': trend_result.kdj_d,
                    'j': trend_result.kdj_j,
                    'status': trend_result.kdj_status.value if trend_result.kdj_status else 'N/A',
                    'signal': trend_result.kdj_signal or '',
                }
            bollinger_info = {}
            if trend_result.bb_upper:
                bollinger_info = {
                    'upper': trend_result.bb_upper,
                    'middle': trend_result.bb_middle,
                    'lower': trend_result.bb_lower,
                    'width': trend_result.bb_width,
                    'position': trend_result.bb_position,
                    'status': trend_result.bollinger_status.value if trend_result.bollinger_status else 'NORMAL',
                    'signal': trend_result.bollinger_signal or '',
                }
            atr_info = {}
            if trend_result.atr_14:
                atr_info = {
                    'atr': trend_result.atr_14,
                    'ratio': trend_result.atr_ratio,
                    'thresholds': trend_result.adaptive_thresholds or {},
                }
            broker_info = {}
            if trend_result.broker_queue_signal:
                broker_info = {
                    'status': trend_result.broker_queue_signal,
                    'imbalance': trend_result.broker_queue_imbalance,
                    'broker_status': trend_result.broker_queue_status.value if trend_result.broker_queue_status else 'NEUTRAL',
                }
            weekly_info = {}
            if trend_result.weekly_trend_confirmed is not None:
                weekly_info = {
                    'confirmed': trend_result.weekly_trend_confirmed,
                    'status': getattr(trend_result, 'weekly_trend_signal', '') or '',
                    'trend': trend_result.weekly_trend_status.value if trend_result.weekly_trend_status else 'CONSOLIDATION',
                    'strength': trend_result.weekly_trend_strength,
                }
            sector_info = {}
            if trend_result.sector_name:
                sector_info = {
                    'name': trend_result.sector_name,
                    'correlation': trend_result.sector_correlation,
                    'strength': trend_result.relative_strength or '',
                }

            enhanced['trend_analysis'] = {
                'trend_status': trend_result.trend_status.value,
                'ma_alignment': trend_result.ma_alignment,
                'trend_strength': trend_result.trend_strength,
                'bias_ma5': trend_result.bias_ma5,
                'bias_ma10': trend_result.bias_ma10,
                'volume_status': trend_result.volume_status.value,
                'volume_trend': trend_result.volume_trend,
                'buy_signal': trend_result.buy_signal.value,
                'signal_score': trend_result.signal_score,
                'signal_reasons': trend_result.signal_reasons,
                'risk_factors': trend_result.risk_factors,
                # P0/P1 新增指标
                'kdj': kdj_info,
                'bollinger': bollinger_info,
                'atr': atr_info,
                'broker_queue': broker_info,
                'weekly': weekly_info,
                'sector': sector_info,
                # MACD/RSI 原始数据
                'macd_dif': trend_result.macd_dif,
                'macd_dea': trend_result.macd_dea,
                'macd_bar': trend_result.macd_bar,
                'macd_status': trend_result.macd_status.value if trend_result.macd_status else 'BULLISH',
                'macd_signal': trend_result.macd_signal or '',
                'rsi_6': trend_result.rsi_6,
                'rsi_12': trend_result.rsi_12,
                'rsi_24': trend_result.rsi_24,
                'rsi_status': trend_result.rsi_status.value if trend_result.rsi_status else 'NEUTRAL',
                # ADX / OBV
                'adx_value': trend_result.adx_value,
                'adx_regime': trend_result.adx_regime,
                'adx_signal': trend_result.adx_signal or '',
                'di_plus': trend_result.di_plus,
                'di_minus': trend_result.di_minus,
                'obv_divergence': trend_result.obv_divergence,
                'obv_signal': trend_result.obv_signal or '',
                'rsi_signal': trend_result.rsi_signal or '',
            }

        # Issue #234: Override today with realtime OHLC + trend MA for intraday analysis
        # Guard: trend_result.ma5 > 0 ensures MA calculation succeeded (data sufficient)
        if realtime_quote and isinstance(trend_result, TrendAnalysisResult) and trend_result.ma5 > 0:
            price = getattr(realtime_quote, 'price', None)
            if price is not None and price > 0:
                yesterday_close = None
                if enhanced.get('yesterday') and isinstance(enhanced['yesterday'], dict):
                    yesterday_close = enhanced['yesterday'].get('close')
                orig_today = enhanced.get('today') or {}
                open_p = getattr(realtime_quote, 'open_price', None) or getattr(
                    realtime_quote, 'pre_close', None
                ) or yesterday_close or orig_today.get('open') or price
                high_p = getattr(realtime_quote, 'high', None) or price
                low_p = getattr(realtime_quote, 'low', None) or price
                vol = getattr(realtime_quote, 'volume', None)
                amt = getattr(realtime_quote, 'amount', None)
                pct = getattr(realtime_quote, 'change_pct', None)
                realtime_today = {
                    'close': price,
                    'open': open_p,
                    'high': high_p,
                    'low': low_p,
                    'ma5': trend_result.ma5,
                    'ma10': trend_result.ma10,
                    'ma20': trend_result.ma20,
                }
                if vol is not None:
                    realtime_today['volume'] = vol
                if amt is not None:
                    realtime_today['amount'] = amt
                if pct is not None:
                    realtime_today['pct_chg'] = pct
                for k, v in orig_today.items():
                    if k not in realtime_today and v is not None:
                        realtime_today[k] = v
                enhanced['today'] = realtime_today
                enhanced['ma_status'] = self._compute_ma_status(
                    price, trend_result.ma5, trend_result.ma10, trend_result.ma20
                )
                enhanced['date'] = get_market_now(
                    get_market_for_stock(normalize_stock_code(enhanced.get('code', '')))
                ).date().isoformat()
                if yesterday_close is not None:
                    try:
                        yc = float(yesterday_close)
                        if yc > 0:
                            enhanced['price_change_ratio'] = round(
                                (price - yc) / yc * 100, 2
                            )
                    except (TypeError, ValueError):
                        pass
                if vol is not None and enhanced.get('yesterday'):
                    yest_vol = enhanced['yesterday'].get('volume') if isinstance(
                        enhanced['yesterday'], dict
                    ) else None
                    if yest_vol is not None:
                        try:
                            yv = float(yest_vol)
                            if yv > 0:
                                enhanced['volume_change_ratio'] = round(
                                    float(vol) / yv, 2
                                )
                        except (TypeError, ValueError):
                            pass

        # ETF/index flag for analyzer prompt (Fixes #274)
        enhanced['is_index_etf'] = SearchService.is_index_or_etf(
            context.get('code', ''), enhanced.get('stock_name', stock_name)
        )

        if getattr(self, 'futu_positions_context', None):
            ctx = self.futu_positions_context
            if isinstance(ctx, dict):
                from src.position_tracker import PositionTracker

                tracker = ctx.get('tracker') or PositionTracker()
                stock_code = enhanced.get('code', '')
                ref_market = tracker.determine_reference_market(stock_code)

                if ref_market == 'US':
                    enhanced['futu_positions'] = ctx.get('us_context', '')
                    enhanced['futu_positions_currency'] = 'USD'
                else:
                    enhanced['futu_positions'] = ctx.get('hk_context', '')
                    enhanced['futu_positions_currency'] = 'HKD'

                enhanced['futu_positions_market'] = ref_market
                if ctx.get('changes_markdown'):
                    enhanced['futu_position_changes'] = ctx['changes_markdown']
                if ctx.get('recent_orders'):
                    trade_history = tracker.format_recent_orders_markdown(
                        ctx['recent_orders'],
                        ref_market,
                        stock_code=stock_code,
                    )
                    if trade_history:
                        enhanced['futu_trade_history'] = trade_history
                if ctx.get('trade_review_prompt'):
                    enhanced['futu_trade_review_prompt'] = ctx['trade_review_prompt']
            else:
                enhanced['futu_positions'] = ctx

        # P0: append unified fundamental block; keep as additional context only
        enhanced["fundamental_context"] = (
            fundamental_context
            if isinstance(fundamental_context, dict)
            else self.fetcher_manager.build_failed_fundamental_context(
                context.get("code", ""),
                "invalid fundamental context",
            )
        )

        return round_numeric_payload(enhanced, coerce_numeric_strings=True)

    def _attach_belong_boards_to_fundamental_context(
        self,
        code: str,
        fundamental_context: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Attach A-share board membership as a top-level supplemental field.

        Keep this as a shallow copy so cached fundamental contexts are not
        mutated in place after retrieval.
        """
        if isinstance(fundamental_context, dict):
            enriched_context = dict(fundamental_context)
        else:
            enriched_context = self.fetcher_manager.build_failed_fundamental_context(
                code,
                "invalid fundamental context",
            )

        existing_boards = enriched_context.get("belong_boards")
        if isinstance(existing_boards, list):
            enriched_context["belong_boards"] = list(existing_boards)
            return enriched_context

        boards_block = enriched_context.get("boards")
        boards_status = boards_block.get("status") if isinstance(boards_block, dict) else None
        coverage = enriched_context.get("coverage")
        boards_coverage = coverage.get("boards") if isinstance(coverage, dict) else None
        market = enriched_context.get("market")
        if not isinstance(market, str) or not market.strip():
            market = get_market_for_stock(normalize_stock_code(code))

        if (
            market != "cn"
            or boards_status == "not_supported"
            or boards_coverage == "not_supported"
        ):
            enriched_context["belong_boards"] = []
            return enriched_context

        boards: List[Dict[str, Any]] = []
        try:
            raw_boards = self.fetcher_manager.get_belong_boards(code)
            if isinstance(raw_boards, list):
                boards = raw_boards
        except Exception as e:
            logger.debug("%s attach belong_boards failed (fail-open): %s", code, e)

        enriched_context["belong_boards"] = boards
        return enriched_context

    def _ensure_agent_history(self, code: str, min_days: int = 240) -> None:
        """Ensure at least *min_days* of K-line history is in DB for agent tools."""
        from src.services.history_loader import get_frozen_target_date

        target = get_frozen_target_date()
        if target is None:
            target = self._resolve_resume_target_date(code)
        start = target - timedelta(days=int(min_days * 1.8))
        bars = self.db.get_data_range(code, start, target)
        if bars and len(bars) >= min(min_days, 200):
            logger.debug("[%s] Agent history: %d bars in DB, sufficient", code, len(bars))
            return
        try:
            df, source = self.fetcher_manager.get_daily_data(code, days=min_days)
            if df is not None and not df.empty:
                self.db.save_daily_data(df, code, source)
                logger.info("[%s] Prefetched %d rows of history for agent (source: %s)", code, len(df), source)
        except Exception as e:
            logger.warning("[%s] Agent history prefetch failed: %s", code, e)

    def _analyze_with_agent(
        self,
        code: str,
        report_type: ReportType,
        query_id: str,
        stock_name: str,
        realtime_quote: Any,
        chip_data: Any,
        fundamental_context: Optional[Dict[str, Any]] = None,
        trend_result: Optional[TrendAnalysisResult] = None,
        chan_result: Optional[ChanTheoryResult] = None,
        stock_profile: Optional[StockProfile] = None,
        decision_core: Optional[Dict[str, Any]] = None,
    ) -> Optional[AnalysisResult]:
        """
        使用 Agent 模式分析单只股票。

        共存方案 Step B：``decision_core``（由 ``_compute_decision_core_for_agent``
        在分叉前算好）携带 SignalEngine 的 ``algorithm_signal`` + 凯利仓位。它被
        (L1) 注入 Agent 上下文供 LLM/DecisionAgent 知情推理，并在 result 装配后
        (L2) 经 ``align_result_with_algorithm(agent_authority_mode=True)`` 对齐：
        Agent 管线（含 RiskAgent）作为风险已考量的方向权威，算法 long **不**强制
        覆盖 Agent 的看跌/持有结论，冲突记为有证据的 ``llm_override``（可审计）。
        ``decision_core`` 缺失时退化为旧行为（纯 Agent 自主）。
        """
        try:
            from src.agent.factory import build_agent_executor
            report_language = normalize_report_language(getattr(self.config, "report_language", "zh"))

            # Build executor from shared factory (ToolRegistry and SkillManager prototype are cached)
            executor = build_agent_executor(self.config, getattr(self.config, 'agent_skills', None) or None)

            # Build initial context to avoid redundant tool calls
            initial_context = {
                "stock_code": code,
                "stock_name": stock_name,
                "report_type": report_type.value,
                "report_language": report_language,
                "analysis_mode": "agent",
                "fundamental_context": fundamental_context,
            }
            configured_skills = [
                str(skill_id).strip()
                for skill_id in (getattr(self.config, 'agent_skills', None) or [])
                if str(skill_id).strip() and str(skill_id).strip().lower() != "all"
            ]
            if configured_skills:
                initial_context["skills"] = configured_skills
                initial_context["primary_skill_id"] = configured_skills[0]
            
            if realtime_quote:
                initial_context["realtime_quote"] = self._safe_to_dict(realtime_quote)
            if chip_data:
                initial_context["chip_distribution"] = self._safe_to_dict(chip_data)
            if trend_result:
                initial_context["trend_result"] = self._safe_to_dict(trend_result)
            if chan_result:
                initial_context["chan_theory_result"] = chan_result.to_dict()
            if stock_profile:
                initial_context["stock_profile"] = stock_profile.to_dict()

            # 共存 Step B (L1) — 把分叉前算好的算法信号 / 凯利仓位 / 资金面情绪注入
            # Agent 上下文，供 executor user message 和 DecisionAgent 知情推理
            # （解释性约束；强制对齐在下方 L2）。fail-soft：缺失则不注入。
            dc = decision_core or {}
            if dc.get("algorithm_signal"):
                initial_context["algorithm_signal"] = dc["algorithm_signal"]
            if dc.get("position_sizing"):
                initial_context["position_sizing"] = dc["position_sizing"]
            if dc.get("broker_queue"):
                initial_context["broker_queue"] = dc["broker_queue"]
            if dc.get("capital_flow"):
                initial_context["capital_flow"] = dc["capital_flow"]

            # Agent path: inject social sentiment as news_context so both
            # executor (_build_user_message) and orchestrator (ctx.set_data)
            # can consume it through the existing news_context channel
            if self.social_sentiment_service is not None and self.social_sentiment_service.is_available and is_us_stock_code(code):
                try:
                    social_context = self.social_sentiment_service.get_social_context(code)
                    if social_context:
                        existing = initial_context.get("news_context")
                        if existing:
                            initial_context["news_context"] = existing + "\n\n" + social_context
                        else:
                            initial_context["news_context"] = social_context
                        logger.info(f"[{code}] Agent mode: social sentiment data injected into news_context")
                except Exception as e:
                    logger.warning(f"[{code}] Agent mode: social sentiment fetch failed: {e}")

            # Issue #1066: ensure deep history is in DB before agent tools run
            self._ensure_agent_history(code)

            # 运行 Agent
            if report_language == "en":
                message = f"Analyze stock {code} ({stock_name}) and return the full decision dashboard JSON in English."
            else:
                message = f"请分析股票 {code} ({stock_name})，并生成决策仪表盘报告。"
            agent_result = executor.run(message, context=initial_context)

            # 转换为 AnalysisResult
            result = self._agent_result_to_analysis_result(
                agent_result,
                code,
                stock_name,
                report_type,
                query_id,
                trend_result=trend_result,
            )
            if result:
                result.query_id = query_id
                if realtime_quote:
                    result.current_price = getattr(realtime_quote, 'price', None)
                    result.change_pct = getattr(realtime_quote, 'change_pct', None)

            # 共存 Step B (L2) — 把分叉前算好的算法信号写进 result，并经
            # align_result_with_algorithm 对齐。Agent 路径用 agent_authority_mode=True：
            # 多 Agent 管线（含 RiskAgent）本身就是风险已考量的决策权威，故算法 long
            # **不**强制覆盖 Agent 的看跌/持有结论，冲突记为有证据的 llm_override。
            # 注意：这只是把方向权威让给 Agent 管线整体，并非读取某个具体 veto 信号。
            # decision_core 缺失则跳过（退化为旧 Agent 行为）。
            algo_signal = (decision_core or {}).get("algorithm_signal")
            if result and algo_signal:
                try:
                    from src.analyzer import align_result_with_algorithm
                    result.algorithm_signal = algo_signal
                    result = align_result_with_algorithm(
                        result,
                        algo_signal,
                        position_sizing=(decision_core or {}).get("position_sizing"),
                        agent_authority_mode=True,
                    )
                    logger.info(
                        "[%s] Agent 决策核对齐: algo_dir=%s (Agent 管线为方向权威, 算法 long 不强拉 buy)",
                        code, algo_signal.get("direction"),
                    )
                except Exception as e:
                    # align 是「算法权威」强约束点（AGENTS.md §7），异常用 error+栈日志
                    # 区分代码回归与数据问题，而非静默降级成未对齐输出。仍 fail-soft 不中断。
                    logger.error("[%s] Agent 决策核对齐失败（fail-soft）: %s", code, e, exc_info=True)

            # Agent weak integrity: placeholder fill only, no LLM retry
            if result and getattr(self.config, "report_integrity_enabled", False):
                from src.analyzer import check_content_integrity, apply_placeholder_fill

                pass_integrity, missing = check_content_integrity(result)
                if not pass_integrity:
                    apply_placeholder_fill(result, missing)
                    logger.info(
                        "[LLM完整性] integrity_mode=agent_weak 必填字段缺失 %s，已占位补全",
                        missing,
                    )
            # chip_structure fallback (Issue #589), before save_analysis_history
            fallback_chip_data = chip_data or self._build_futu_chip_fallback(code)
            if result and fallback_chip_data:
                fill_chip_structure_if_needed(result, fallback_chip_data)

            # price_position fallback (same as non-agent path Step 7.7)
            if result:
                fill_price_position_if_needed(result, trend_result, realtime_quote)

            # volume_analysis fallback/sanitizer: avoid LLM-emitted None/N/A when
            # computed volume ratio exists in US momentum analysis.
            if result:
                fill_volume_analysis_if_needed(result, trend_result, realtime_quote)

            # enhanced_indicators fallback (same as non-agent path Step 7.8)
            if result:
                fill_enhanced_indicators_if_needed(result, trend_result)

            # chan_theory fallback (same as non-agent path Step 7.9)
            if result:
                fill_chan_theory_if_needed(result, chan_result, stock_profile)
                self._normalize_result_numeric_payload(result)

            resolved_stock_name = result.name if result and result.name else stock_name

            # 保存新闻情报到数据库（Agent 工具结果仅用于 LLM 上下文，未持久化，Fixes #396）
            # 使用 search_stock_news（与 Agent 工具调用逻辑一致），仅 1 次 API 调用，无额外延迟
            if self.search_service is not None and self.search_service.is_available:
                try:
                    news_response = self.search_service.search_stock_news(
                        stock_code=code,
                        stock_name=resolved_stock_name,
                        max_results=5
                    )
                    if news_response.success and news_response.results:
                        self._attach_news_evidence_to_result(
                            result,
                            self._extract_news_evidence_items({"latest_news": news_response}),
                        )
                        query_context = self._build_query_context(query_id=query_id)
                        self.db.save_news_intel(
                            code=code,
                            name=resolved_stock_name,
                            dimension="latest_news",
                            query=news_response.query,
                            response=news_response,
                            query_context=query_context
                        )
                        logger.info(f"[{code}] Agent 模式: 新闻情报已保存 {len(news_response.results)} 条")
                except Exception as e:
                    logger.warning(f"[{code}] Agent 模式保存新闻情报失败: {e}")

            # 保存分析历史记录
            if result and result.success:
                try:
                    initial_context["stock_name"] = resolved_stock_name
                    self.db.save_analysis_history(
                        result=result,
                        query_id=query_id,
                        report_type=report_type.value,
                        news_content=None,
                        context_snapshot=initial_context,
                        save_snapshot=self.save_context_snapshot
                    )
                except Exception as e:
                    logger.warning(f"[{code}] 保存 Agent 分析历史失败: {e}")

            return result

        except Exception as e:
            logger.error(f"[{code}] Agent 分析失败: {e}")
            logger.exception(f"[{code}] Agent 详细错误信息:")
            return None

    def _agent_result_to_analysis_result(
        self,
        agent_result,
        code: str,
        stock_name: str,
        report_type: ReportType,
        query_id: str,
        trend_result: Optional[TrendAnalysisResult] = None,
    ) -> AnalysisResult:
        """
        将 AgentResult 转换为 AnalysisResult。
        """
        report_language = normalize_report_language(getattr(self.config, "report_language", "zh"))
        result = AnalysisResult(
            code=code,
            name=stock_name,
            sentiment_score=50,
            trend_prediction="Unknown" if report_language == "en" else "未知",
            operation_advice="Watch" if report_language == "en" else "观望",
            confidence_level=localize_confidence_level("medium", report_language),
            report_language=report_language,
            success=agent_result.success,
            error_message=agent_result.error or None,
            data_sources=f"agent:{agent_result.provider}",
            model_used=agent_result.model or None,
        )

        if agent_result.success and agent_result.dashboard:
            dash = agent_result.dashboard
            ai_stock_name = str(dash.get("stock_name", "")).strip()
            if (
                ai_stock_name
                and self._is_placeholder_stock_name(stock_name, code)
                and self._is_safe_ai_stock_name(ai_stock_name, code, stock_name)
            ):
                result.name = ai_stock_name
            result.sentiment_score = self._safe_int(dash.get("sentiment_score"), 50)
            # Trend prediction — accept top-level key, otherwise derive from
            # dashboard.decision (direction/verdict) or dashboard.momentum_summary.
            # Many LLM templates put the trend inside decision.direction instead
            # of trend_prediction, leaving the report stuck on "未知".
            result.trend_prediction = self._derive_trend_prediction(
                dash,
                report_language,
            )
            raw_advice = dash.get("operation_advice")
            if raw_advice in (None, ""):
                raw_advice = self._derive_operation_advice(dash, report_language)
            if isinstance(raw_advice, dict):
                # LLM may return {"no_position": "...", "has_position": "..."}
                # Derive a short string from decision_type for the scalar field
                _signal_to_advice = {
                    "buy": "Buy" if report_language == "en" else "买入",
                    "sell": "Sell" if report_language == "en" else "卖出",
                    "hold": "Hold" if report_language == "en" else "持有",
                    "strong_buy": "Strong Buy" if report_language == "en" else "强烈买入",
                    "strong_sell": "Strong Sell" if report_language == "en" else "强烈卖出",
                }
                # Normalize decision_type (strip/lower) before lookup so
                # variants like "BUY" or " Buy " map correctly.
                raw_dt = str(dash.get("decision_type") or "hold").strip().lower()
                result.operation_advice = _signal_to_advice.get(raw_dt, "Watch" if report_language == "en" else "观望")
            else:
                result.operation_advice = str(raw_advice) if raw_advice else ("Watch" if report_language == "en" else "观望")
            from src.agent.protocols import normalize_decision_signal

            result.decision_type = normalize_decision_signal(
                dash.get("decision_type", "hold")
            )
            result.confidence_level = localize_confidence_level(
                dash.get("confidence_level", result.confidence_level),
                report_language,
            )
            result.analysis_summary = dash.get("analysis_summary", "")
            # The AI returns a top-level dict that contains a nested 'dashboard' sub-key
            # with core_conclusion / battle_plan / intelligence.  AnalysisResult's helper
            # methods (get_sniper_points, get_core_conclusion, etc.) expect that inner
            # structure, so we unwrap it here.
            result.dashboard = dash.get("dashboard") or dash
            # Ensure core_conclusion.one_sentence is populated when the LLM put the
            # reasoning under decision.sentiment_interpretation / decision.verdict
            # or recommendation_summary instead.
            self._ensure_core_conclusion_one_sentence(result.dashboard, dash)
            # Promote analysis_summary from the same dashboard structures so the
            # markdown renderer's "决策过程" block has real content.
            if not (result.analysis_summary or "").strip():
                result.analysis_summary = self._derive_analysis_summary(dash)
        else:
            self._apply_trend_fallback(result, trend_result, report_language)
            if not result.error_message:
                result.error_message = "Agent failed to generate a valid decision dashboard" if report_language == "en" else "Agent 未能生成有效的决策仪表盘"

        return result

    @staticmethod
    def _derive_trend_prediction(dash: Dict[str, Any], report_language: str) -> str:
        """Derive trend_prediction from the LLM dashboard.

        Priority:
          1. dash.trend_prediction (legacy explicit key)
          2. dash.decision.direction
          3. dash.decision.verdict (when ≤ 32 chars / looks like a label)
          4. dash.momentum_summary.{label,trend,trend_label,summary}
          5. dash.summary.{price_momentum,verdict,primary_signal} (RKLB-style)
          6. dash.trend_analysis / dash.final_verdict (string only, ≤ 32 chars)
          7. fallback "未知" / "Unknown"
        """
        explicit = dash.get("trend_prediction")
        if explicit and str(explicit).strip():
            return str(explicit).strip()

        decision = dash.get("decision") if isinstance(dash.get("decision"), dict) else {}
        direction = decision.get("direction") if isinstance(decision, dict) else None
        if direction and str(direction).strip():
            return str(direction).strip()

        verdict = decision.get("verdict") if isinstance(decision, dict) else None
        if isinstance(verdict, str) and verdict.strip() and len(verdict) <= 32:
            return verdict.strip()

        momentum = dash.get("momentum_summary")
        if isinstance(momentum, dict):
            for key in ("label", "trend", "trend_label", "summary"):
                value = momentum.get(key)
                if value and str(value).strip():
                    return str(value).strip()

        # RKLB-style: dashboard.summary.verdict.{price_momentum,primary_signal}
        summary = dash.get("summary")
        if isinstance(summary, dict):
            sv = summary.get("verdict")
            if isinstance(sv, dict):
                for key in ("price_momentum", "primary_signal", "trend", "summary"):
                    value = sv.get(key)
                    if value and str(value).strip() and len(str(value)) <= 64:
                        return str(value).strip()
            for key in ("price_momentum", "trend_label", "trend"):
                value = summary.get(key)
                if value and str(value).strip() and len(str(value)) <= 64:
                    return str(value).strip()

        ta = dash.get("trend_analysis")
        if isinstance(ta, str) and ta.strip() and len(ta) <= 32:
            return ta.strip()

        final = dash.get("final_verdict")
        if isinstance(final, str) and final.strip() and len(final) <= 32:
            return final.strip()

        return "Unknown" if report_language == "en" else "未知"

    @staticmethod
    def _derive_operation_advice(dash: Dict[str, Any], report_language: str) -> str:
        """Derive operation_advice from dashboard substructures.

        Verdict tokens like OBSERVE_LIGHT_LONG / BUY / SELL get mapped to
        localized labels. recommendation strings pass through directly.
        Fallback "观望" / "Watch".
        """
        decision = dash.get("decision") if isinstance(dash.get("decision"), dict) else {}
        verdict = decision.get("verdict") if isinstance(decision, dict) else None
        verdict_str = str(verdict).strip() if verdict else ""
        verdict_lower = verdict_str.lower()

        # Token-based mapping for symbolic verdicts (matches src.agent.protocols
        # normalize_decision_signal semantics).
        is_zh = report_language != "en"
        verdict_map = {
            "strong_buy": "强烈买入" if is_zh else "Strong Buy",
            "buy": "买入" if is_zh else "Buy",
            "light_long": "轻仓买入" if is_zh else "Light Long",
            "observe_light_long": "轻仓观察" if is_zh else "Observe Light Long",
            "hold": "持有" if is_zh else "Hold",
            "watch": "观望" if is_zh else "Watch",
            "observe": "观望" if is_zh else "Observe",
            "wait": "等待" if is_zh else "Wait",
            "reduce": "减仓" if is_zh else "Reduce",
            "sell": "卖出" if is_zh else "Sell",
            "strong_sell": "强烈卖出" if is_zh else "Strong Sell",
        }
        if verdict_lower in verdict_map:
            return verdict_map[verdict_lower]
        # Common partial matches (e.g., OBSERVE_LIGHT_LONG)
        for token, label in verdict_map.items():
            if token and token in verdict_lower:
                return label

        # Free-form recommendation / verdict sentences
        recommendation = dash.get("recommendation")
        if isinstance(recommendation, dict):
            rec_text = recommendation.get("recommendation") or recommendation.get("verdict")
            if rec_text and str(rec_text).strip():
                return str(rec_text).strip()
        elif isinstance(recommendation, str) and recommendation.strip():
            return recommendation.strip()

        # RKLB-style: dashboard.summary.verdict.{verdict,recommendation}
        summary = dash.get("summary")
        if isinstance(summary, dict):
            sv = summary.get("verdict")
            if isinstance(sv, dict):
                for key in ("verdict", "recommendation"):
                    value = sv.get(key)
                    if value and str(value).strip():
                        v_lower = str(value).strip().lower()
                        # Try token map first
                        if v_lower in verdict_map:
                            return verdict_map[v_lower]
                        return str(value).strip()[:32]

        # final_verdict (string)
        final = dash.get("final_verdict")
        if isinstance(final, str) and final.strip():
            f_lower = final.strip().lower()
            if f_lower in verdict_map:
                return verdict_map[f_lower]
            return final.strip()[:32]

        if verdict_str:
            return verdict_str[:32]

        return "Watch" if report_language == "en" else "观望"

    @staticmethod
    def _coerce_text_candidate(value: Any) -> Optional[str]:
        """Best-effort conversion of an LLM payload into a one-sentence string.

        Dicts are unwrapped by looking for common text keys, never stringified
        verbatim (a `repr({'verdict':...})` is worse than no rationale at all).
        Returns None when no usable text exists.
        """
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        if isinstance(value, dict):
            for key in (
                "recommendation",
                "summary",
                "rationale",
                "sentiment_interpretation",
                "interpretation",
                "verdict",
                "primary_signal",
                "explanation",
            ):
                inner = value.get(key)
                inner_text = StockAnalysisPipeline._coerce_text_candidate(inner)
                if inner_text:
                    return inner_text
        return None

    @staticmethod
    def _ensure_core_conclusion_one_sentence(
        dashboard: Optional[Dict[str, Any]],
        outer_dash: Dict[str, Any],
    ) -> None:
        """Populate core_conclusion.one_sentence when LLM stored the rationale
        elsewhere (decision.*, recommendation, summary.verdict, final_verdict).
        Dicts are unwrapped via _coerce_text_candidate so we never write a Python
        repr into the report.
        """
        if not isinstance(dashboard, dict):
            return
        core = dashboard.get("core_conclusion")
        if not isinstance(core, dict):
            core = {}
            dashboard["core_conclusion"] = core
        existing = core.get("one_sentence")
        if existing and str(existing).strip() and str(existing).strip() != "待补充":
            return
        # Probe order: most specific → most general.  All paths are tolerant of
        # missing intermediate keys and dict-shaped values.
        coerce = StockAnalysisPipeline._coerce_text_candidate
        probes: List[Any] = []
        for source in (dashboard, outer_dash):
            if not isinstance(source, dict):
                continue
            decision = source.get("decision") if isinstance(source.get("decision"), dict) else {}
            if isinstance(decision, dict):
                for key in ("sentiment_interpretation", "rationale", "primary_signal", "summary", "verdict"):
                    probes.append(decision.get(key))
            for key in (
                "recommendation",
                "recommendation_summary",
                "final_verdict",
                "verdict",
            ):
                probes.append(source.get(key))
            summary = source.get("summary")
            if isinstance(summary, dict):
                probes.append(summary)  # _coerce_text_candidate unwraps recursively
                probes.append(summary.get("verdict"))
                probes.append(summary.get("recommendation"))
            elif isinstance(summary, str):
                probes.append(summary)
            probes.append(source.get("analysis_summary"))
        candidates: List[str] = []
        for raw in probes:
            text = coerce(raw)
            if text and text != "待补充":
                candidates.append(text)
        if candidates:
            core["one_sentence"] = max(candidates, key=len)

    @staticmethod
    def _derive_analysis_summary(dash: Dict[str, Any]) -> str:
        """Derive a one-paragraph analysis_summary from dashboard substructures.

        Used only when the LLM did not write analysis_summary explicitly.
        """
        parts: List[str] = []
        decision = dash.get("decision") if isinstance(dash.get("decision"), dict) else {}
        if isinstance(decision, dict):
            interp = decision.get("sentiment_interpretation") or decision.get("rationale")
            if interp and str(interp).strip():
                parts.append(str(interp).strip())
            verdict = decision.get("verdict")
            if verdict and str(verdict).strip() and str(verdict).strip() not in parts:
                parts.append(f"判断: {str(verdict).strip()}")
        rec = dash.get("recommendation")
        if isinstance(rec, str) and rec.strip() and rec.strip() not in parts:
            parts.append(rec.strip())
        risks = dash.get("risk_warnings")
        if isinstance(risks, list) and risks:
            risk_lines: List[str] = []
            for item in risks[:3]:
                if isinstance(item, dict):
                    label = item.get("risk") or item.get("level") or ""
                    desc = item.get("description") or item.get("detail") or ""
                    snippet = f"{label}: {desc}".strip(": ")
                    if snippet:
                        risk_lines.append(snippet)
                elif isinstance(item, str) and item.strip():
                    risk_lines.append(item.strip())
            if risk_lines:
                parts.append("风险: " + "；".join(risk_lines))
        return " | ".join(parts)[:400]

    @staticmethod
    def _apply_trend_fallback(
        result: AnalysisResult,
        trend_result: Optional[TrendAnalysisResult],
        report_language: str,
    ) -> None:
        if trend_result is None:
            result.sentiment_score = 50
            result.operation_advice = "Watch" if report_language == "en" else "观望"
            return

        score = getattr(trend_result, "signal_score", None)
        try:
            numeric_score = int(score)
        except (TypeError, ValueError):
            numeric_score = 50
        result.sentiment_score = numeric_score if numeric_score > 0 else 50

        trend_status = getattr(trend_result, "trend_status", None)
        trend_label = getattr(trend_status, "value", None) or str(trend_status or "").strip()
        if trend_label:
            result.trend_prediction = trend_label

        buy_signal = getattr(trend_result, "buy_signal", None)
        signal_label = getattr(buy_signal, "value", None) or str(buy_signal or "").strip()
        if signal_label:
            result.operation_advice = signal_label
        else:
            result.operation_advice = "Watch" if report_language == "en" else "观望"

        from src.agent.protocols import normalize_decision_signal

        signal_name = getattr(buy_signal, "name", "").lower()
        signal_to_decision = {
            "strong_buy": "buy",
            "buy": "buy",
            "hold": "hold",
            "wait": "hold",
            "sell": "sell",
            "strong_sell": "sell",
        }
        result.decision_type = signal_to_decision.get(signal_name, result.decision_type or "hold")
        result.decision_type = normalize_decision_signal(result.decision_type)
        result.data_sources = f"{result.data_sources},trend:fallback" if result.data_sources else "trend:fallback"

    @staticmethod
    def _is_placeholder_stock_name(name: str, code: str) -> bool:
        """Return True when the stock name is missing or placeholder-like."""
        if not name:
            return True
        normalized = str(name).strip()
        if not normalized:
            return True
        if normalized == code:
            return True
        if normalized.startswith("股票"):
            return True
        if "Unknown" in normalized:
            return True
        return False

    @classmethod
    def _is_safe_ai_stock_name(cls, ai_stock_name: str, code: str, current_name: str) -> bool:
        """Return True when an LLM-provided display name does not switch identity."""
        name = str(ai_stock_name or "").strip()
        if not name:
            return False

        target_candidates = cls._position_code_candidates(code)
        hinted_candidates = cls._stock_name_code_hints(name)
        if hinted_candidates:
            return bool(target_candidates & hinted_candidates)

        # For plain US tickers, LLM-only company names are too easy to hallucinate
        # when provider metadata is unavailable (for example stale or renamed symbols).
        try:
            if is_us_stock_code(code) and cls._is_placeholder_stock_name(current_name, code):
                return False
        except Exception:
            pass

        return True

    @classmethod
    def _stock_name_code_hints(cls, name: str) -> set[str]:
        """Extract explicit ticker/code hints from a display name."""
        import re

        hints: set[str] = set()
        text = str(name or "").strip().upper()
        if not text:
            return hints

        raw_tokens = re.findall(r"[\(（\[]\s*([A-Z0-9.-]{1,12})\s*[\)）\]]", text)
        for token in raw_tokens:
            normalized_token = token.replace("-", ".")
            hints.update(cls._position_code_candidates(normalized_token))
        return hints

    @staticmethod
    def _safe_int(value: Any, default: int = 50) -> int:
        """安全地将值转换为整数。"""
        if value is None:
            return default
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            import re
            match = re.search(r'-?\d+', value)
            if match:
                return int(match.group())
        return default
    
    def _describe_volume_ratio(self, volume_ratio: float) -> str:
        """
        量比描述
        
        量比 = 当前成交量 / 过去5日平均成交量
        """
        if volume_ratio < 0.5:
            return "极度萎缩"
        elif volume_ratio < 0.8:
            return "明显萎缩"
        elif volume_ratio < 1.2:
            return "正常"
        elif volume_ratio < 2.0:
            return "温和放量"
        elif volume_ratio < 3.0:
            return "明显放量"
        else:
            return "巨量"

    @staticmethod
    def _compute_ma_status(close: float, ma5: float, ma10: float, ma20: float) -> str:
        """
        Compute MA alignment status from price and MA values.
        Logic mirrors storage._analyze_ma_status (Issue #234).
        """
        close = close or 0
        ma5 = ma5 or 0
        ma10 = ma10 or 0
        ma20 = ma20 or 0
        if close > ma5 > ma10 > ma20 > 0:
            return "多头排列 📈"
        elif close < ma5 < ma10 < ma20 and ma20 > 0:
            return "空头排列 📉"
        elif close > ma5 and ma5 > ma10:
            return "短期向好 🔼"
        elif close < ma5 and ma5 < ma10:
            return "短期走弱 🔽"
        else:
            return "震荡整理 ↔️"

    def _augment_historical_with_realtime(
        self, df: pd.DataFrame, realtime_quote: Any, code: str
    ) -> pd.DataFrame:
        """
        Augment historical OHLCV with today's realtime quote for intraday MA calculation.
        Issue #234: Use realtime price instead of yesterday's close for technical indicators.
        """
        if df is None or df.empty or 'close' not in df.columns:
            return df
        if realtime_quote is None:
            return df
        price = getattr(realtime_quote, 'price', None)
        if price is None or not (isinstance(price, (int, float)) and price > 0):
            return df

        # Optional: skip augmentation on non-trading days (fail-open)
        enable_realtime_tech = getattr(
            self.config, 'enable_realtime_technical_indicators', True
        )
        if not enable_realtime_tech:
            return df
        market = get_market_for_stock(code)
        market_today = get_market_now(market).date()
        if market and not is_market_open(market, market_today):
            return df

        last_val = df['date'].max()
        last_date = (
            last_val.date() if hasattr(last_val, 'date') else
            (last_val if isinstance(last_val, date) else pd.Timestamp(last_val).date())
        )
        yesterday_close = float(df.iloc[-1]['close']) if len(df) > 0 else price
        open_p = getattr(realtime_quote, 'open_price', None) or getattr(
            realtime_quote, 'pre_close', None
        ) or yesterday_close
        high_p = getattr(realtime_quote, 'high', None) or price
        low_p = getattr(realtime_quote, 'low', None) or price
        vol = getattr(realtime_quote, 'volume', None) or 0
        amt = getattr(realtime_quote, 'amount', None)
        pct = getattr(realtime_quote, 'change_pct', None)

        if last_date >= market_today:
            # Update last row with realtime close (copy to avoid mutating caller's df)
            df = df.copy()
            idx = df.index[-1]
            df.loc[idx, 'close'] = price
            if open_p is not None:
                df.loc[idx, 'open'] = open_p
            if high_p is not None:
                df.loc[idx, 'high'] = high_p
            if low_p is not None:
                df.loc[idx, 'low'] = low_p
            if vol:
                df.loc[idx, 'volume'] = vol
            if amt is not None:
                df.loc[idx, 'amount'] = amt
            if pct is not None:
                df.loc[idx, 'pct_chg'] = pct
        else:
            # Append virtual today row
            new_row = {
                'code': code,
                'date': market_today,
                'open': open_p,
                'high': high_p,
                'low': low_p,
                'close': price,
                'volume': vol,
                'amount': amt if amt is not None else 0,
                'pct_chg': pct if pct is not None else 0,
            }
            new_df = pd.DataFrame([new_row])
            df = pd.concat([df, new_df], ignore_index=True)
        return df

    def _build_context_snapshot(
        self,
        enhanced_context: Dict[str, Any],
        news_content: Optional[str],
        realtime_quote: Any,
        chip_data: Any
    ) -> Dict[str, Any]:
        """
        构建分析上下文快照
        """
        return {
            "enhanced_context": round_numeric_payload(
                enhanced_context,
                coerce_numeric_strings=True,
            ),
            "news_content": news_content,
            "realtime_quote_raw": self._safe_to_dict(realtime_quote),
            "chip_distribution_raw": self._safe_to_dict(chip_data),
        }

    @staticmethod
    def _resolve_resume_target_date(
        code: str, current_time: Optional[datetime] = None
    ) -> date:
        """
        Resolve the trading date used by checkpoint/resume checks.
        """
        market = get_market_for_stock(normalize_stock_code(code))
        return get_effective_trading_date(market, current_time=current_time)

    @staticmethod
    def _safe_to_dict(value: Any) -> Optional[Dict[str, Any]]:
        """
        安全转换为字典
        """
        if value is None:
            return None
        if hasattr(value, "to_dict"):
            try:
                return round_numeric_payload(
                    value.to_dict(),
                    coerce_numeric_strings=True,
                )
            except Exception:
                return None
        if isinstance(value, dict):
            return round_numeric_payload(value, coerce_numeric_strings=True)
        if hasattr(value, "__dict__"):
            try:
                return round_numeric_payload(
                    dict(value.__dict__),
                    coerce_numeric_strings=True,
                )
            except Exception:
                return None
        return None

    @staticmethod
    def _normalize_result_numeric_payload(result: AnalysisResult) -> None:
        """Round runtime analysis payloads before persistence, reports, and API reuse."""
        result.dashboard = round_numeric_payload(
            result.dashboard,
            coerce_numeric_strings=True,
        )
        result.market_snapshot = round_numeric_payload(
            getattr(result, "market_snapshot", None),
            coerce_numeric_strings=True,
        )
        result.current_price = round_numeric_payload(
            getattr(result, "current_price", None),
            coerce_numeric_strings=True,
        )
        result.change_pct = round_numeric_payload(
            getattr(result, "change_pct", None),
            coerce_numeric_strings=True,
        )

    def _resolve_query_source(self, query_source: Optional[str]) -> str:
        """
        解析请求来源。

        优先级（从高到低）：
        1. 显式传入的 query_source：调用方明确指定时优先使用，便于覆盖推断结果或兼容未来 source_message 来自非 bot 的场景
        2. 存在 source_message 时推断为 "bot"：当前约定为机器人会话上下文
        3. 存在 query_id 时推断为 "web"：Web 触发的请求会带上 query_id
        4. 默认 "system"：定时任务或 CLI 等无上述上下文时

        Args:
            query_source: 调用方显式指定的来源，如 "bot" / "web" / "cli" / "system"

        Returns:
            归一化后的来源标识字符串，如 "bot" / "web" / "cli" / "system"
        """
        if query_source:
            return query_source
        if self.source_message:
            return "bot"
        if self.query_id:
            return "web"
        return "system"

    def _build_query_context(self, query_id: Optional[str] = None) -> Dict[str, str]:
        """
        生成用户查询关联信息
        """
        effective_query_id = query_id or self.query_id or ""

        context: Dict[str, str] = {
            "query_id": effective_query_id,
            "query_source": self.query_source or "",
        }

        if self.source_message:
            context.update({
                "requester_platform": self.source_message.platform or "",
                "requester_user_id": self.source_message.user_id or "",
                "requester_user_name": self.source_message.user_name or "",
                "requester_chat_id": self.source_message.chat_id or "",
                "requester_message_id": self.source_message.message_id or "",
                "requester_query": self.source_message.content or "",
            })

        return context
    
    def process_single_stock(
        self,
        code: str,
        skip_analysis: bool = False,
        single_stock_notify: bool = False,
        report_type: ReportType = ReportType.SIMPLE,
        analysis_query_id: Optional[str] = None,
        current_time: Optional[datetime] = None,
        save_local_report: bool = True,
    ) -> Optional[AnalysisResult]:
        """
        处理单只股票的完整流程

        包括：
        1. 获取数据
        2. 保存数据
        3. AI 分析
        4. 单股推送（可选，#55）

        此方法会被线程池调用，需要处理好异常

        Args:
            analysis_query_id: 查询链路关联 id
            code: 股票代码
            skip_analysis: 是否跳过 AI 分析
            single_stock_notify: 是否启用单股推送模式（每分析完一只立即推送）
            report_type: 报告类型枚举（从配置读取，Issue #119）
            current_time: 本轮运行冻结的参考时间，用于统一断点续传目标交易日判断
            save_local_report: 是否保存单股本地 Markdown 报告

        Returns:
            AnalysisResult 或 None
        """
        logger.info(f"========== 开始处理 {code} ==========")

        from src.services.history_loader import set_frozen_target_date, reset_frozen_target_date
        frozen_td = self._resolve_resume_target_date(code, current_time=current_time)
        token = set_frozen_target_date(frozen_td)
        try:
            self._emit_progress(12, f"{code}：正在准备分析任务")
            # Step 1: 获取并保存数据
            success, error = self.fetch_and_save_stock_data(
                code, current_time=current_time
            )
            
            if not success:
                logger.warning(f"[{code}] 数据获取失败: {error}")
                # 即使获取失败，也尝试用已有数据分析
            else:
                self._emit_progress(16, f"{code}：行情数据准备完成")
            
            # Step 2: AI 分析
            if skip_analysis:
                logger.info(f"[{code}] 跳过 AI 分析（dry-run 模式）")
                return None
            
            effective_query_id = analysis_query_id or self.query_id or uuid.uuid4().hex
            result = self.analyze_stock(code, report_type, query_id=effective_query_id)
            
            if result:
                if not result.success:
                    logger.warning(
                        f"[{code}] 分析未成功: {result.error_message or '未知错误'}"
                    )
                else:
                    logger.info(
                        f"[{code}] 分析完成: {result.operation_advice}, "
                        f"评分 {result.sentiment_score}"
                    )

                if save_local_report and self.query_source in {"api", "web"}:
                    self._save_single_stock_local_report(
                        result=result,
                        report_type=report_type,
                        query_id=effective_query_id,
                    )
                
                # 单股推送模式（#55）：每分析完一只股票立即推送
                if single_stock_notify:
                    self._send_single_stock_notification(
                        result,
                        report_type=report_type,
                        fallback_code=code,
                    )
            elif result:
                logger.warning(
                    f"[{code}] 分析未成功: {result.error_message or '未知错误'}"
                )
            
            return result
            
        except Exception as e:
            # 捕获所有异常，确保单股失败不影响整体
            logger.exception(f"[{code}] 处理过程发生未知异常: {e}")
            return None
        finally:
            reset_frozen_target_date(token)
    
    def run(
        self,
        stock_codes: Optional[List[str]] = None,
        dry_run: bool = False,
        send_notification: bool = True,
        futu_positions_context: Optional[Dict[str, Any] | str] = None,
        merge_notification: bool = False
    ) -> List[AnalysisResult]:
        """
        运行完整的分析流程

        流程：
        1. 获取待分析的股票列表
        2. 使用线程池并发处理
        3. 收集分析结果
        4. 发送通知

        Args:
            stock_codes: 股票代码列表（可选，默认使用配置中的自选股）
            dry_run: 是否仅获取数据不分析
            send_notification: 是否发送推送通知
            futu_positions_context: 富途持仓上下文（用于增强 AI 分析）
            merge_notification: 是否合并推送（跳过本次推送，由 main 层合并个股+大盘后统一发送，Issue #190）

        Returns:
            分析结果列表
        """
        start_time = time.time()

        self.futu_positions_context = futu_positions_context
        if futu_positions_context:
            logger.info("已加载富途持仓上下文，将用于增强 AI 分析")
        
        # 使用配置中的股票列表
        if stock_codes is None:
            self.config.refresh_stock_list()
            stock_codes = self.config.stock_list
        
        if not stock_codes:
            logger.error("未配置自选股列表，请在 .env 文件中设置 STOCK_LIST")
            return []
        
        logger.info(f"===== 开始分析 {len(stock_codes)} 只股票 =====")
        logger.info(f"股票列表: {', '.join(stock_codes)}")
        logger.info(f"并发数: {self.max_workers}, 模式: {'仅获取数据' if dry_run else '完整分析'}")

        # 冻结本轮运行的统一参考时间，避免跨市场收盘边界时同批股票使用不同目标交易日。
        resume_reference_time = datetime.now(timezone.utc)
        
        # === 批量预取实时行情（优化：避免每只股票都触发全量拉取）===
        # 只有股票数量 >= 5 时才进行预取，少量股票直接逐个查询更高效
        if len(stock_codes) >= 5:
            prefetch_count = self.fetcher_manager.prefetch_realtime_quotes(stock_codes)
            if prefetch_count > 0:
                logger.info(f"已启用批量预取架构：一次拉取全市场数据，{len(stock_codes)} 只股票共享缓存")

        # Issue #455: 预取股票名称，避免并发分析时显示「股票xxxxx」
        # dry_run 仅做数据拉取，不需要名称预取，避免额外网络开销
        if not dry_run:
            self.fetcher_manager.prefetch_stock_names(stock_codes, use_bulk=False)

        # 单股推送模式（#55）：从配置读取
        single_stock_notify = getattr(self.config, 'single_stock_notify', False)
        # Issue #119: 从配置读取报告类型
        report_type_str = getattr(self.config, 'report_type', 'simple').lower()
        if report_type_str == 'brief':
            report_type = ReportType.BRIEF
        elif report_type_str == 'full':
            report_type = ReportType.FULL
        else:
            report_type = ReportType.SIMPLE
        # Issue #128: 从配置读取分析间隔
        analysis_delay = getattr(self.config, 'analysis_delay', 0)

        if single_stock_notify:
            logger.info(
                "已启用单股推送模式：分析仍并发执行，通知改为在结果收集侧串行发送（报告类型: %s）",
                report_type_str,
            )
        
        results: List[AnalysisResult] = []
        
        # 使用线程池并发处理
        # 注意：max_workers 设置较低（默认3）以避免触发反爬
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            # 提交任务
            future_to_code = {
                executor.submit(
                    self.process_single_stock,
                    code,
                    skip_analysis=dry_run,
                    single_stock_notify=False,
                    report_type=report_type,  # Issue #119: 传递报告类型
                    analysis_query_id=uuid.uuid4().hex,
                    current_time=resume_reference_time,
                ): code
                for code in stock_codes
            }
            
            # 收集结果
            for idx, future in enumerate(as_completed(future_to_code)):
                code = future_to_code[future]
                try:
                    result = future.result()
                    if result and result.success:
                        results.append(result)
                        if single_stock_notify and send_notification and not dry_run:
                            self._send_single_stock_notification(
                                result,
                                report_type=report_type,
                                fallback_code=code,
                            )
                    elif result and not result.success:
                        logger.warning(
                            f"[{code}] 分析结果标记为失败，不计入汇总: "
                            f"{result.error_message or '未知原因'}"
                        )

                    # Issue #128: 分析间隔 - 在个股分析和大盘分析之间添加延迟
                    if idx < len(stock_codes) - 1 and analysis_delay > 0:
                        # 注意：此 sleep 发生在"主线程收集 future 的循环"中，
                        # 并不会阻止线程池中的任务同时发起网络请求。
                        # 因此它对降低并发请求峰值的效果有限；真正的峰值主要由 max_workers 决定。
                        # 该行为目前保留（按需求不改逻辑）。
                        logger.debug(f"等待 {analysis_delay} 秒后继续下一只股票...")
                        time.sleep(analysis_delay)

                except Exception as e:
                    logger.error(f"[{code}] 任务执行失败: {e}")
        
        # 统计
        elapsed_time = time.time() - start_time
        
        # dry-run 模式下，数据获取成功即视为成功
        if dry_run:
            # 检查哪些股票的数据今天已存在；网络刷新失败但近期本地历史足够时也视为可用
            success_count = sum(
                1
                for code in stock_codes
                if self.db.has_today_data(code) or self._has_recent_cached_history(code)
            )
            fail_count = len(stock_codes) - success_count
        else:
            success_count = len(results)
            fail_count = len(stock_codes) - success_count
        
        logger.info("===== 分析完成 =====")
        logger.info(f"成功: {success_count}, 失败: {fail_count}, 耗时: {elapsed_time:.2f} 秒")

        # M4 — compute the Senior Trader Persona review once per run and
        # stash it on the instance so both _save_local_report and the
        # notification path use the same payload (no double LLM call).
        # Fail-soft: any error returns None and the markdown report stays
        # byte-identical to the persona-disabled path.
        if results and not dry_run:
            self._persona_result_for_run = self._compute_persona_review_safe(results)
        else:
            self._persona_result_for_run = None

        # 保存报告到本地文件（无论是否推送通知都保存）
        if results and not dry_run:
            self._save_local_report(results, report_type)

        # 发送通知（单股推送模式下跳过汇总推送，避免重复）
        if results and send_notification and not dry_run:
            if single_stock_notify:
                # 单股推送模式：只保存汇总报告，不再重复推送
                logger.info("单股推送模式：跳过汇总推送，仅保存报告到本地")
                self._send_notifications(results, report_type, skip_push=True)
            elif merge_notification:
                # 合并模式（Issue #190）：仅保存，不推送，由 main 层合并个股+大盘后统一发送
                logger.info("合并推送模式：跳过本次推送，将在个股+大盘复盘后统一发送")
                self._send_notifications(results, report_type, skip_push=True)
            else:
                self._send_notifications(results, report_type)
        
        return results

    def _send_single_stock_notification(
        self,
        result: AnalysisResult,
        report_type: ReportType = ReportType.SIMPLE,
        fallback_code: Optional[str] = None,
    ) -> None:
        """发送单股通知，供直接单股入口和批量串行推送共用。"""
        if not self.notifier.is_available():
            return

        stock_code = getattr(result, "code", None) or fallback_code or "unknown"
        notify_lock = getattr(self, "_single_stock_notify_lock", None)
        if notify_lock is None:
            with _SINGLE_STOCK_NOTIFY_LOCK_INIT_GUARD:
                notify_lock = getattr(self, "_single_stock_notify_lock", None)
                if notify_lock is None:
                    notify_lock = threading.Lock()
                    setattr(self, "_single_stock_notify_lock", notify_lock)

        with notify_lock:
            try:
                if report_type == ReportType.FULL:
                    report_content = self.notifier.generate_dashboard_report([result])
                    logger.info(f"[{stock_code}] 使用完整报告格式")
                elif report_type == ReportType.BRIEF:
                    report_content = self.notifier.generate_brief_report([result])
                    logger.info(f"[{stock_code}] 使用简洁报告格式")
                else:
                    report_content = self.notifier.generate_single_stock_report(result)
                    logger.info(f"[{stock_code}] 使用精简报告格式")

                if self.notifier.send(report_content, email_stock_codes=[stock_code]):
                    logger.info(f"[{stock_code}] 单股推送成功")
                else:
                    logger.warning(f"[{stock_code}] 单股推送失败")
            except Exception as e:
                logger.error(f"[{stock_code}] 单股推送异常: {e}")

    def _save_local_report(
        self,
        results: List[AnalysisResult],
        report_type: ReportType = ReportType.SIMPLE,
    ) -> None:
        """保存分析报告到本地文件（与通知推送解耦）"""
        try:
            report = self._generate_aggregate_report(results, report_type)
            filepath = self.notifier.save_report_to_file(report)
            logger.info(f"决策仪表盘日报已保存: {filepath}")
        except Exception as e:
            logger.error(f"保存本地报告失败: {e}")

    def _save_single_stock_local_report(
        self,
        *,
        result: AnalysisResult,
        report_type: ReportType,
        query_id: str,
    ) -> None:
        """Persist a single-stock markdown report for API/Web-triggered runs."""
        try:
            if report_type == ReportType.SIMPLE:
                report_content = self.notifier.generate_single_stock_report(result)
            else:
                report_content = self._generate_aggregate_report([result], report_type)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_code = normalize_stock_code(result.code or "stock").replace("/", "_")
            filename = f"report_{timestamp}_{safe_code}_{query_id[:8]}.md"
            filepath = self.notifier.save_report_to_file(report_content, filename=filename)
            logger.info("[%s] 单股分析报告已保存: %s", result.code, filepath)
        except Exception as e:
            logger.error("[%s] 保存单股分析报告失败: %s", getattr(result, "code", "unknown"), e)

    def _send_notifications(
        self,
        results: List[AnalysisResult],
        report_type: ReportType = ReportType.SIMPLE,
        skip_push: bool = False,
    ) -> None:
        """
        发送分析结果通知
        
        生成决策仪表盘格式的报告
        
        Args:
            results: 分析结果列表
            skip_push: 是否跳过推送（仅保存到本地，用于单股推送模式）
        """
        try:
            logger.info("生成决策仪表盘日报...")
            report = self._generate_aggregate_report(results, report_type)
            notify_report_type = getattr(self.config, 'notify_report_type', 'simple').lower()
            if notify_report_type == 'full':
                notify_report = report
            else:
                notify_report = "\n\n---\n\n".join(
                    self.notifier.generate_single_stock_report(result)
                    for result in results
                )
            
            # 跳过推送（单股推送模式 / 合并模式：报告已由 _save_local_report 保存）
            if skip_push:
                return
            
            # 推送通知
            if self.notifier.is_available():
                channels = self.notifier.get_available_channels()
                context_success = self.notifier.send_to_context(notify_report)

                # Issue #455: Markdown 转图片（与 notification.send 逻辑一致）
                from src.md2img import markdown_to_image

                channels_needing_image = {
                    ch for ch in channels
                    if ch.value in self.notifier._markdown_to_image_channels
                }
                non_wechat_channels_needing_image = {
                    ch for ch in channels_needing_image if ch != NotificationChannel.WECHAT
                }

                def _get_md2img_hint() -> str:
                    try:
                        engine = getattr(get_config(), "md2img_engine", "wkhtmltoimage")
                    except Exception:
                        engine = "wkhtmltoimage"
                    return (
                        "npm i -g markdown-to-file" if engine == "markdown-to-file"
                        else "wkhtmltopdf (apt install wkhtmltopdf / brew install wkhtmltopdf)"
                    )

                image_bytes = None
                if non_wechat_channels_needing_image:
                    image_bytes = markdown_to_image(
                        notify_report, max_chars=self.notifier._markdown_to_image_max_chars
                    )
                    if image_bytes:
                        logger.info(
                            "Markdown 已转换为图片，将向 %s 发送图片",
                            [ch.value for ch in non_wechat_channels_needing_image],
                        )
                    else:
                        logger.warning(
                            "Markdown 转图片失败，将回退为文本发送。请检查 MARKDOWN_TO_IMAGE_CHANNELS 配置并安装 %s",
                            _get_md2img_hint(),
                        )

                # 企业微信：只发精简版（平台限制）
                wechat_success = False
                if NotificationChannel.WECHAT in channels:
                    if report_type == ReportType.BRIEF:
                        dashboard_content = self.notifier.generate_brief_report(results)
                    else:
                        dashboard_content = self.notifier.generate_wechat_dashboard(results)
                    logger.info(f"企业微信仪表盘长度: {len(dashboard_content)} 字符")
                    logger.debug(f"企业微信推送内容:\n{dashboard_content}")
                    wechat_image_bytes = None
                    if NotificationChannel.WECHAT in channels_needing_image:
                        wechat_image_bytes = markdown_to_image(
                            dashboard_content,
                            max_chars=self.notifier._markdown_to_image_max_chars,
                        )
                        if wechat_image_bytes is None:
                            logger.warning(
                                "企业微信 Markdown 转图片失败，将回退为文本发送。请检查 MARKDOWN_TO_IMAGE_CHANNELS 配置并安装 %s",
                                _get_md2img_hint(),
                            )
                    use_image = self.notifier._should_use_image_for_channel(
                        NotificationChannel.WECHAT, wechat_image_bytes
                    )
                    if use_image:
                        wechat_success = self.notifier._send_wechat_image(wechat_image_bytes)
                    else:
                        wechat_success = self.notifier.send_to_wechat(dashboard_content)

                # 其他渠道：发完整报告（避免自定义 Webhook 被 wechat 截断逻辑污染）
                non_wechat_success = False
                stock_email_groups = getattr(self.config, 'stock_email_groups', []) or []
                for channel in channels:
                    if channel == NotificationChannel.WECHAT:
                        continue
                    if channel == NotificationChannel.FEISHU:
                        non_wechat_success = self.notifier.send_to_feishu(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.TELEGRAM:
                        use_image = self.notifier._should_use_image_for_channel(
                            channel, image_bytes
                        )
                        if use_image:
                            result = self.notifier._send_telegram_photo(image_bytes)
                        else:
                            result = self.notifier.send_to_telegram(notify_report)
                        non_wechat_success = result or non_wechat_success
                    elif channel == NotificationChannel.EMAIL:
                        if stock_email_groups:
                            code_to_emails: Dict[str, Optional[List[str]]] = {}
                            for r in results:
                                if r.code not in code_to_emails:
                                    canonical = normalize_stock_code(r.code)
                                    emails = []
                                    for stocks, emails_list in stock_email_groups:
                                        if canonical in stocks:
                                            emails.extend(emails_list)
                                    code_to_emails[r.code] = list(dict.fromkeys(emails)) if emails else None
                            emails_to_results: Dict[Optional[Tuple], List] = defaultdict(list)
                            for r in results:
                                recs = code_to_emails.get(r.code)
                                key = tuple(recs) if recs else None
                                emails_to_results[key].append(r)
                            for key, group_results in emails_to_results.items():
                                grp_report = self._generate_aggregate_report(group_results, report_type)
                                grp_image_bytes = None
                                if channel.value in self.notifier._markdown_to_image_channels:
                                    grp_image_bytes = markdown_to_image(
                                        grp_report,
                                        max_chars=self.notifier._markdown_to_image_max_chars,
                                    )
                                use_image = self.notifier._should_use_image_for_channel(
                                    channel, grp_image_bytes
                                )
                                receivers = list(key) if key is not None else None
                                if use_image:
                                    result = self.notifier._send_email_with_inline_image(
                                        grp_image_bytes, receivers=receivers
                                    )
                                else:
                                    result = self.notifier.send_to_email(
                                        grp_report, receivers=receivers
                                    )
                                non_wechat_success = result or non_wechat_success
                        else:
                            use_image = self.notifier._should_use_image_for_channel(
                                channel, image_bytes
                            )
                            if use_image:
                                result = self.notifier._send_email_with_inline_image(image_bytes)
                            else:
                                result = self.notifier.send_to_email(notify_report)
                            non_wechat_success = result or non_wechat_success
                    elif channel == NotificationChannel.CUSTOM:
                        use_image = self.notifier._should_use_image_for_channel(
                            channel, image_bytes
                        )
                        if use_image:
                            result = self.notifier._send_custom_webhook_image(
                                image_bytes, fallback_content=notify_report
                            )
                        else:
                            result = self.notifier.send_to_custom(notify_report)
                        non_wechat_success = result or non_wechat_success
                    elif channel == NotificationChannel.PUSHPLUS:
                        non_wechat_success = self.notifier.send_to_pushplus(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.SERVERCHAN3:
                        non_wechat_success = self.notifier.send_to_serverchan3(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.DISCORD:
                        non_wechat_success = self.notifier.send_to_discord(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.PUSHOVER:
                        non_wechat_success = self.notifier.send_to_pushover(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.ASTRBOT:
                        non_wechat_success = self.notifier.send_to_astrbot(notify_report) or non_wechat_success
                    elif channel == NotificationChannel.SLACK:
                        use_image = self.notifier._should_use_image_for_channel(
                            channel, image_bytes
                        )
                        if use_image and self.notifier._slack_bot_token and self.notifier._slack_channel_id:
                            result = self.notifier._send_slack_image(
                                image_bytes, fallback_content=notify_report
                            )
                        else:
                            result = self.notifier.send_to_slack(notify_report)
                        non_wechat_success = result or non_wechat_success
                    else:
                        logger.warning(f"未知通知渠道: {channel}")

                success = wechat_success or non_wechat_success or context_success
                if success:
                    logger.info("决策仪表盘推送成功")
                else:
                    logger.warning("决策仪表盘推送失败")
            else:
                logger.info("通知渠道未配置，跳过推送")
                
        except Exception as e:
            import traceback
            logger.error(f"发送通知失败: {e}\n{traceback.format_exc()}")

    def _generate_aggregate_report(
        self,
        results: List[AnalysisResult],
        report_type: ReportType,
    ) -> str:
        """Generate aggregate report with backward-compatible notifier fallback."""
        persona_result = getattr(self, "_persona_result_for_run", None)
        generator = getattr(self.notifier, "generate_aggregate_report", None)
        if callable(generator):
            # generate_aggregate_report may not accept persona_result; pass
            # it only when supported so older notifiers stay compatible.
            try:
                return generator(results, report_type, persona_result=persona_result)
            except TypeError:
                return generator(results, report_type)
        if report_type == ReportType.BRIEF and hasattr(self.notifier, "generate_brief_report"):
            return self.notifier.generate_brief_report(results)
        try:
            return self.notifier.generate_dashboard_report(
                results, persona_result=persona_result,
            )
        except TypeError:
            return self.notifier.generate_dashboard_report(results)

    def _compute_persona_review_safe(self, results) -> Optional[Any]:
        """M4 — run TraderPersonaService for the daily aggregate if the
        operator opted in via ``PERSONA_ENABLED``. Always returns None on
        failure so the main pipeline cannot be broken by the persona path.
        """
        return compute_and_persist_persona_review(
            db_manager=self.db,
            enabled_override=None,  # main.py run uses env directly
            env_enabled=bool(getattr(self.config, "persona_enabled", False)),
            account_id=getattr(self.config, "persona_default_account_id", None),
            scope="daily",
        )


def compute_and_persist_persona_review(
    *,
    db_manager: Any,
    enabled_override: Optional[bool],
    env_enabled: bool,
    account_id: Optional[Any],
    scope: str = "daily",
) -> Optional[Any]:
    """Shared persona-review compute path used by both the ``main.py`` run
    and the Web /analyze endpoint.

    Args:
        db_manager: live DatabaseManager — passed through to the service /
            repository so tests can supply isolated SQLite instances.
        enabled_override: explicit per-request toggle. ``None`` means
            "use env"; ``True`` / ``False`` win over env.
        env_enabled: PERSONA_ENABLED current value (only consulted when
            ``enabled_override`` is None).
        account_id: PERSONA_DEFAULT_ACCOUNT_ID; falsy → skip + info log.
        scope: snapshot row scope tag (``daily`` for both today).

    Returns the TraderReviewResult on success, ``None`` when disabled /
    skipped / failed (fail-soft — never raises).
    """
    if enabled_override is None:
        enabled = env_enabled
    else:
        enabled = bool(enabled_override)
    if not enabled:
        return None
    if not account_id:
        logger.info(
            "[Persona] enabled but no PERSONA_DEFAULT_ACCOUNT_ID set; skipping"
        )
        return None
    try:
        from src.services.trader_persona_service import TraderPersonaService

        svc = TraderPersonaService(db_manager=db_manager)
        result = svc.run_review(account_id=int(account_id))
        logger.info(
            "[Persona] review generated for account_id=%s observations=%d violations=%d",
            account_id,
            result.observations_recorded,
            len(result.validation.get("violations", [])),
        )
        try:
            from src.repositories.persona_repo import (
                PersonaReviewSnapshotRepository,
            )

            repo = PersonaReviewSnapshotRepository(db_manager=db_manager)
            snapshot_id = repo.persist(
                account_id=int(account_id),
                review=result.review,
                validation=result.validation,
                cool_down_required=result.cool_down_required,
                scope=scope,
                generated_at=result.generated_at,
            )
            if snapshot_id:
                logger.info(
                    "[Persona] snapshot persisted id=%d account_id=%s",
                    snapshot_id, account_id,
                )
        except Exception as persist_exc:
            logger.warning(
                "[Persona] snapshot persistence failed: %s",
                persist_exc, exc_info=True,
            )
        return result
    except Exception as exc:
        # P1-3 (M6): log the failure with structured fields so the silent
        # degradation can be detected from logs (grep "persona_status=").
        logger.warning(
            "[Persona] run_review failed: %s persona_status=degraded reason=%s account_id=%s",
            exc,
            type(exc).__name__,
            account_id,
            exc_info=True,
        )
        return None
