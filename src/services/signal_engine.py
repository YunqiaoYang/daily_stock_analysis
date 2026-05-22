"""算法信号引擎 — Scorecard 规则模型替代 LLM 交易决策.

T-017: LLM 角色降级 — SignalEngine 产出 TradeSignal，
LLM 降级为信号解释者和情境补充者。

核心设计:
- 15 条可配置权重规则，累加总分
- > +1.5 → long，< -1.5 → cash，介于之间 → cash
- 置信度 = sigmoid(abs(total_score)) 纯数学
- 异常时静默回退到 cash
"""

from __future__ import annotations

import math
import logging
from typing import Any, Callable, Dict, List, Optional

from src.core.pnl_simulator import TradeSignal
# 单一真源：席位数失衡 proxy 阈值 import 自 broker_queue_service，避免多处 0.3 漂移。
# 这是**席位数失衡**阈值（富途 BROKER 仅返席位明细不返成交量），**非成交量校准**，
# 与 stock_analyzer 的成交量失衡阈值口径不同。
from src.services.broker_queue_service import (
    _SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD as BROKER_INSTITUTIONAL_IMBALANCE_THRESHOLD,
)

logger = logging.getLogger(__name__)

# P1② — CHIP_PROFIT_HIGH 阈值（0-1 口径，非 0-100 百制）。
# profit_ratio / concentration_90 均为 0-1 小数（data_provider/realtime_types.py:195,201）。
# concentration_90 **越小越集中**（realtime_types.py:247-255：<0.15 即较集中），
# 故「筹码集中」= concentration_90 小于阈值；阈值对齐 get_chip_status 的「较集中」档。
CHIP_HIGH_PROFIT_THRESHOLD = 0.80      # 获利盘 > 80%
CHIP_CONCENTRATION_THRESHOLD = 0.15    # 90%(或70%)集中度 < 0.15 视为筹码集中


# ── dataclasses ──────────────────────────────────────────────────────────────

class SignalRule:
    """信号规则 — 一条条件 + 权重."""

    __slots__ = ("name", "category", "condition", "weight", "evidence")

    def __init__(
        self,
        name: str,
        category: str,
        condition: Callable,
        weight: float,
        evidence: str = "",
    ):
        self.name = name
        self.category = category  # trend / momentum / pattern / sentiment / volume / chip
        self.condition = condition
        self.weight = weight
        self.evidence = evidence


class SignalContext:
    """SignalEngine 输入上下文 — 所有算法产出的聚合.

    P2 字段追加: fundamental_signal / news_signal. 现有字段语义不变。
    P0 broker queue Phase 3 字段追加: broker_queue（经纪队列聚合 dict）。
    P0-b 字段追加: capital_flow（资金流聚合 dict）。
    P1③ 字段追加: sector_sentiment（市场级板块聚合 dict）。
    """

    __slots__ = ("code", "market", "trend_analysis", "patterns",
                 "market_sentiment", "chip_data", "chan_result",
                 "fundamental_signal", "news_signal", "broker_queue",
                 "capital_flow", "sector_sentiment")

    def __init__(
        self,
        code: str,
        market: str,
        trend_analysis: Optional[Dict[str, Any]] = None,
        patterns: Optional[List[Any]] = None,
        market_sentiment: Optional[Any] = None,
        chip_data: Optional[Dict[str, Any]] = None,
        chan_result: Optional[Dict[str, Any]] = None,
        fundamental_signal: Optional[Any] = None,
        news_signal: Optional[Any] = None,
        broker_queue: Optional[Dict[str, Any]] = None,
        capital_flow: Optional[Dict[str, Any]] = None,
        sector_sentiment: Optional[Dict[str, Any]] = None,
    ):
        self.code = code
        self.market = market  # "cn" / "hk" / "us"
        self.trend_analysis = _normalize_trend_analysis(trend_analysis or {})
        self.patterns = patterns or []
        self.market_sentiment = market_sentiment
        self.chip_data = chip_data or {}
        self.chan_result = chan_result or {}
        # P2 — 基本面 / 消息面信号；fail-open: 缺失时 None
        self.fundamental_signal = fundamental_signal
        self.news_signal = news_signal
        # P0 broker queue Phase 3 — 经纪队列聚合 dict；fail-soft: 缺失时空 dict
        self.broker_queue = broker_queue or {}
        # P0-b — 资金流聚合 dict；fail-soft: 缺失时空 dict
        self.capital_flow = capital_flow or {}
        # P1③ — 市场级板块聚合 dict（leading_count/rotating_out_count/
        # max_strength_z/available）；fail-soft: 缺失时空 dict
        self.sector_sentiment = sector_sentiment or {}


# ── helpers ──────────────────────────────────────────────────────────────────

def _get_nested(data: dict, *keys, default=None):
    """Safely get nested dict value."""
    for k in keys:
        if isinstance(data, dict):
            data = data.get(k, {})
        else:
            return default
    return data if data != {} else default


def _to_float(val, default=0.0) -> float:
    """Safe float conversion."""
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _normalize_trend_analysis(data: Dict[str, Any]) -> Dict[str, Any]:
    """Map TrendAnalysisResult.to_dict keys to SignalEngine rule names."""
    if not isinstance(data, dict):
        return {}

    normalized = dict(data)
    aliases = {
        "adx": ("adx_value",),
        "plus_di": ("di_plus",),
        "minus_di": ("di_minus",),
        "bollinger_upper": ("bb_upper",),
        "bollinger_lower": ("bb_lower",),
        "atr": ("atr_14",),
        "rsi": ("rsi_14", "rsi_12", "rsi_6", "rsi_24"),
    }
    for target, source_keys in aliases.items():
        if normalized.get(target) is not None:
            continue
        for source_key in source_keys:
            value = normalized.get(source_key)
            if value is not None:
                normalized[target] = value
                break
    return normalized


# ── SignalEngine ─────────────────────────────────────────────────────────────

class SignalEngine:
    """量化信号引擎 — 规则评分卡模型产出交易信号."""

    def __init__(self, config=None):
        self.config = config
        self._enabled = getattr(config, "enabled", True) if config else True

    # ── public API ───────────────────────────────────────────────────────

    def generate_signal(self, code: str, context: SignalContext) -> TradeSignal:
        """主入口 — 根据算法上下文生成 TradeSignal.

        异常时静默回退到 cash。
        """
        if not self._enabled:
            return TradeSignal(direction="cash", signal_source="algorithm", confidence=0.0)

        try:
            return self._do_generate(code, context)
        except Exception:
            logger.warning("SignalEngine.generate_signal 异常", exc_info=True)
            return TradeSignal(direction="cash", signal_source="algorithm", confidence=0.0)

    # ── internal ─────────────────────────────────────────────────────────

    def _do_generate(self, code: str, ctx: SignalContext) -> TradeSignal:
        market = ctx.market.lower() if ctx.market else "cn"
        rules = self._build_rules(market)
        ta = ctx.trend_analysis or {}

        # Pass 1 — detect chop modifier and which rules fire.
        fired: List[SignalRule] = []
        is_choppy = False
        for rule in rules:
            if rule.name == "ADX_CHOPPY":
                if self._is_rule_enabled(rule, market) and rule.condition(ta, ctx):
                    is_choppy = True
                continue
            if not self._is_rule_enabled(rule, market):
                continue
            try:
                if rule.condition(ta, ctx):
                    fired.append(rule)
            except Exception:
                logger.debug("规则 %s 执行异常", rule.name, exc_info=True)

        # Q0.2 / Q0.3 — resolve mutex pairs (BB / KDJ / MA alignment).
        fired = self._apply_mutex_exclusions(fired, ta)

        # Pass 2 — score.
        triggered: List[SignalRule] = []
        total = 0.0
        for rule in fired:
            weight = self._get_rule_weight(rule, market)
            if is_choppy and rule.category == "trend":
                weight *= 0.5
            total += weight
            triggered.append(rule)

        direction = "long" if total > self._long_threshold(market) else "cash"
        confidence = self._compute_confidence(abs(total)) if direction == "long" else 0.0

        entry_price = self._resolve_entry(ctx)
        stop_loss = self._resolve_stop_loss(ctx, entry_price)
        # P0-4 — Decoupled operators: breakout entry / target produced
        # independently from entry/stop.
        breakout_price = self._resolve_breakout_price(ctx)
        take_profit = self._resolve_take_profit(ctx, entry_price, stop_loss)

        logger.info(
            "SignalEngine %s: score=%.2f dir=%s conf=%.2f rules=%d",
            code, total, direction, confidence, len(triggered),
        )

        return TradeSignal(
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            signal_source="algorithm",
            confidence=confidence,
            triggered_rules=[
                {"name": r.name, "category": r.category, "evidence": r.evidence}
                for r in triggered
            ] if triggered else None,
            breakout_price=breakout_price,
        )

    # ── rule builder ─────────────────────────────────────────────────────

    def _build_rules(self, market: str) -> List[SignalRule]:
        is_us = market in ("us", "usd")

        rules: List[SignalRule] = [
            # ADX_CHOPPY must be first — it's a modifier for trend rules
            SignalRule("ADX_CHOPPY", "trend",
                       _rule_adx_choppy, 0.0,
                       "ADX < 20，震荡市，趋势规则折半"),
            # ── trend ─────────────────────────────────────────────
            SignalRule("MA_BULLISH_ALIGNMENT", "trend",
                       _rule_ma_bullish(is_us), 0.5,
                       "MA 多头排列" if not is_us else "EMA8 > EMA21 > SMA50"),
            SignalRule("MA_BEARISH_ALIGNMENT", "trend",
                       _rule_ma_bearish(is_us), -0.3,
                       "MA 空头排列" if not is_us else "EMA8 < EMA21 < SMA50"),
            SignalRule("ADX_TREND_STRONG", "trend",
                       _rule_adx_strong, 0.4,
                       "ADX > 25 且 +DI > -DI，强趋势"),
            # ── trend (P0-c weekly confirm) ───────────────────────
            SignalRule("WEEKLY_TREND_CONFIRMED", "trend",
                       _rule_weekly_trend_confirmed, 0.4,
                       "周线多头确认"),
            # ── momentum ──────────────────────────────────────────
            SignalRule("OBV_BULLISH_DIVERGENCE", "momentum",
                       _rule_obv_bullish, 0.6,
                       "OBV 底背离 — 价格新低 OBV 不配合"),
            SignalRule("OBV_BEARISH_DIVERGENCE", "momentum",
                       _rule_obv_bearish, -0.5,
                       "OBV 顶背离 — 价格新高 OBV 不配合"),
            SignalRule("BOLLINGER_OVERSOLD", "momentum",
                       _rule_bb_oversold, 0.3,
                       "价格接近布林下轨，超卖"),
            SignalRule("BOLLINGER_OVERBOUGHT", "momentum",
                       _rule_bb_overbought, -0.3,
                       "价格接近布林上轨，超买"),
            SignalRule("KDJ_OVERSOLD", "momentum",
                       _rule_kdj_oversold, 0.3,
                       "K < 20 且 J < 0，超卖"),
            SignalRule("KDJ_OVERBOUGHT", "momentum",
                       _rule_kdj_overbought, -0.3,
                       "K > 80 且 J > 100，超买"),
            SignalRule("RSI_STRONG_MOMENTUM", "momentum",
                       _rule_rsi_momentum, 0.3,
                       "RSI 40-70 区间上行，健康动量"),
            # ── pattern ───────────────────────────────────────────
            SignalRule("PATTERN_BREAKOUT", "pattern",
                       _rule_pattern_breakout, 0.8,
                       "检测到突破形态且成交量确认"),
            # ── sentiment ─────────────────────────────────────────
            SignalRule("MARKET_RISK_ON", "sentiment",
                       _rule_sentiment_risk_on, 0.3,
                       "市场情绪 Risk-On"),
            SignalRule("MARKET_RISK_OFF", "sentiment",
                       _rule_sentiment_risk_off, -0.4,
                       "市场情绪 Risk-Off"),
            # ── sentiment (P1③ sector strength, 市场级语义) ────────
            SignalRule("SECTOR_LEADING", "sentiment",
                       _rule_sector_leading, 0.25,
                       "市场存在领涨板块(结构偏进攻)"),
            SignalRule("SECTOR_ROTATING_OUT", "sentiment",
                       _rule_sector_rotating_out, -0.3,
                       "市场存在板块资金轮出(结构转防御)"),
            # ── chip ──────────────────────────────────────────────
            SignalRule("CHIP_PROFIT_HIGH", "chip",
                       _rule_chip_high_profit, 0.4,
                       "获利比例 > 80% 且筹码集中(90%集中度 < 0.15)"),
            # ── volume (P0 broker queue Phase 3) ──────────────────
            SignalRule("BROKER_INSTITUTIONAL_BUY", "volume",
                       _rule_broker_institutional_buy, 0.3,
                       "经纪队列机构净买入"),
            # ── volume (P0-b capital flow) ────────────────────────
            SignalRule("CAPITAL_INFLOW_STRONG", "volume",
                       _rule_capital_inflow_strong, 0.3,
                       "主力资金净流入"),
            SignalRule("CAPITAL_OUTFLOW", "volume",
                       _rule_capital_outflow, -0.4,
                       "主力资金净流出"),
            # ── fundamental (P2) ──────────────────────────────────
            SignalRule("FUND_VALUATION_LOW", "fundamental",
                       _rule_fund_valuation_low, 0.5,
                       "估值 z-score < -1，低估"),
            SignalRule("FUND_VALUATION_HIGH", "fundamental",
                       _rule_fund_valuation_high, -0.4,
                       "估值 z-score > 1.5，高估"),
            SignalRule("FUND_EARNINGS_BEAT", "fundamental",
                       _rule_fund_earnings_beat, 0.5,
                       "EPS surprise > +5%，超预期"),
            SignalRule("FUND_QUALITY_HIGH", "fundamental",
                       _rule_fund_quality_high, 0.3,
                       "质量分 > 75，ROE/利润率/负债综合优"),
            # ── news (P2) ──────────────────────────────────────────
            SignalRule("NEWS_POSITIVE_RECENT", "news",
                       _rule_news_positive_recent, 0.5,
                       "近 14 天 polarity > +0.5 的利好事件"),
            SignalRule("NEWS_NEGATIVE_CATALYST", "news",
                       _rule_news_negative_catalyst, -0.6,
                       "近 30 天 polarity < -0.5 的利空催化剂"),
        ]

        # Ichimoku — US only
        if is_us:
            rules.append(SignalRule("ICHIMOKU_ABOVE_CLOUD", "trend",
                         _rule_ichimoku_above_cloud, 0.3,
                         "价格在一目均衡云层上方"))

        return rules

    # ── mutex exclusions (Q0.2 / Q0.3) ───────────────────────────────────

    def _apply_mutex_exclusions(
        self,
        fired: List[SignalRule],
        ta: Dict[str, Any],
    ) -> List[SignalRule]:
        """Ensure at most one rule from each mutex group survives.

        Groups:
          - BOLLINGER_OVERSOLD vs BOLLINGER_OVERBOUGHT
              (band-squeeze can satisfy both 5% bands; pick closer band)
          - KDJ_OVERSOLD vs KDJ_OVERBOUGHT (impossible in clean data;
              regression lock — keep whichever is more extreme on |j-50|)
          - MA_BULLISH_ALIGNMENT vs MA_BEARISH_ALIGNMENT (likewise; drop both
              when both fire to flag the inconsistency)
        """
        if not fired:
            return fired

        by_name = {r.name: r for r in fired}

        # BB resolution — pick the band the price is closer to (smaller relative gap)
        if "BOLLINGER_OVERSOLD" in by_name and "BOLLINGER_OVERBOUGHT" in by_name:
            price = _to_float(_get_nested(ta, "current_price"))
            lower = _to_float(_get_nested(ta, "bollinger_lower"))
            upper = _to_float(_get_nested(ta, "bollinger_upper"))
            keep_oversold = True
            if price > 0 and lower > 0 and upper > 0:
                # Smaller gap wins.
                gap_lower = (price - lower) / lower
                gap_upper = (upper - price) / upper
                # Equal gap → keep neither, signal is ambiguous.
                if abs(gap_lower - gap_upper) < 1e-9:
                    fired = [r for r in fired if r.name not in (
                        "BOLLINGER_OVERSOLD", "BOLLINGER_OVERBOUGHT",
                    )]
                    by_name = {r.name: r for r in fired}
                else:
                    keep_oversold = gap_lower <= gap_upper
                    drop = "BOLLINGER_OVERBOUGHT" if keep_oversold else "BOLLINGER_OVERSOLD"
                    fired = [r for r in fired if r.name != drop]
                    by_name = {r.name: r for r in fired}
            else:
                # No band data — conservatively drop both
                fired = [r for r in fired if r.name not in (
                    "BOLLINGER_OVERSOLD", "BOLLINGER_OVERBOUGHT",
                )]
                by_name = {r.name: r for r in fired}

        # KDJ resolution — keep whichever is more extreme on j vs 50
        if "KDJ_OVERSOLD" in by_name and "KDJ_OVERBOUGHT" in by_name:
            j = _to_float(_get_nested(ta, "kdj_j"), 50.0)
            keep_oversold = j < 50.0
            drop = "KDJ_OVERBOUGHT" if keep_oversold else "KDJ_OVERSOLD"
            fired = [r for r in fired if r.name != drop]
            by_name = {r.name: r for r in fired}

        # MA alignment — both firing implies data inconsistency; drop both.
        if "MA_BULLISH_ALIGNMENT" in by_name and "MA_BEARISH_ALIGNMENT" in by_name:
            fired = [r for r in fired if r.name not in (
                "MA_BULLISH_ALIGNMENT", "MA_BEARISH_ALIGNMENT",
            )]

        return fired

    # ── thresholds ───────────────────────────────────────────────────────

    def _long_threshold(self, market: Optional[str] = None) -> float:
        """Per-market long_threshold (Q0.5).

        Priority: market_profile[market].long_threshold > config.long_threshold > 1.5
        """
        if self.config and market:
            profiles = getattr(self.config, "market_profiles", None)
            if profiles:
                profile = profiles.get(market.lower())
                if profile is not None:
                    val = getattr(profile, "long_threshold", None)
                    if val is not None:
                        return float(val)
        if self.config:
            return getattr(self.config, "long_threshold", 1.5)
        return 1.5

    def _market_override(self, rule_name: str, market: Optional[str]) -> Optional[Any]:
        """Look up per-market rule override; returns SignalEngineRuleConfig or None."""
        if not self.config or not market:
            return None
        profiles = getattr(self.config, "market_profiles", None)
        if not profiles:
            return None
        profile = profiles.get(market.lower())
        if not profile:
            return None
        overrides = getattr(profile, "rule_overrides", None)
        if not overrides:
            return None
        return overrides.get(rule_name)

    def _is_rule_enabled(self, rule: SignalRule, market: Optional[str] = None) -> bool:
        # P3 — per-market override wins
        override = self._market_override(rule.name, market)
        if override is not None:
            return override.enabled
        if self.config and hasattr(self.config, "rules"):
            rc = self.config.rules.get(rule.name)
            if rc:
                return rc.enabled
        return True

    def _get_rule_weight(self, rule: SignalRule, market: Optional[str] = None) -> float:
        # P3 — per-market override wins (allows zeroing out a rule in one market)
        override = self._market_override(rule.name, market)
        if override is not None:
            return override.weight
        if self.config and hasattr(self.config, "rules"):
            rc = self.config.rules.get(rule.name)
            if rc:
                return rc.weight
        return rule.weight

    def _compute_confidence(self, abs_score: float) -> float:
        """Sigmoid 映射 abs_score ⇒ confidence."""
        mp = 1.5
        steep = 3.0
        if self.config:
            mp = getattr(self.config, "confidence_midpoint", 1.5)
            steep = getattr(self.config, "confidence_steepness", 3.0)
        try:
            return 1.0 / (1.0 + math.exp(-steep * (abs_score - mp)))
        except OverflowError:
            return 1.0 if abs_score > mp else 0.0

    # ── price resolution ─────────────────────────────────────────────────

    def _resolve_entry(self, ctx: SignalContext) -> Optional[float]:
        """从形态 pivot 或当前价确定入场价."""
        for p in ctx.patterns:
            pivot = getattr(p, "pivot_price", None)
            if pivot is not None:
                return float(pivot)
        ta = ctx.trend_analysis or {}
        price = _to_float(_get_nested(ta, "current_price"))
        return price if price > 0 else None

    def _resolve_stop_loss(self, ctx: SignalContext, entry: Optional[float]) -> Optional[float]:
        """P0-4 — 止损 = max(关键结构位, 入场价 - 2×ATR, EMA21 下沿).

        结构位优先采用形态自带的 stop_loss（pattern.stop_loss），其次回退到 ATR×2 算子。
        """
        ta = ctx.trend_analysis or {}
        structural_low = None
        for p in ctx.patterns:
            sl = getattr(p, "stop_loss", None)
            if sl is not None:
                try:
                    structural_low = float(sl)
                    break
                except (TypeError, ValueError):
                    structural_low = None
        atr = _to_float(_get_nested(ta, "atr"), 0) or None
        ema21 = _to_float(_get_nested(ta, "ema21"), 0) or None
        computed = compute_atr_stop_loss(
            entry_price=entry,
            atr=atr,
            structural_low=structural_low,
            ema21=ema21,
        )
        if computed is not None:
            return computed
        # 最终兜底：旧的 0.95×entry 静态回退，避免直接返回 None 破坏既有调用方契约。
        if entry:
            return round(entry * 0.95, 2)
        return None

    def _resolve_breakout_price(self, ctx: SignalContext) -> Optional[float]:
        """P0-4 — 突破买点 = 近期 swing high + 0.3×ATR.

        swing_high 缺失时返回 None；上层 align 时回退到 entry_price。
        """
        ta = ctx.trend_analysis or {}
        swing_high = (
            _to_float(_get_nested(ta, "swing_high"), 0)
            or _to_float(_get_nested(ta, "recent_high"), 0)
            or _to_float(_get_nested(ta, "highest_high_20"), 0)
            or None
        )
        atr = _to_float(_get_nested(ta, "atr"), 0) or None
        return compute_breakout_price(swing_high=swing_high, atr=atr)

    def _resolve_take_profit(
        self,
        ctx: SignalContext,
        entry: Optional[float],
        stop_loss: Optional[float],
    ) -> Optional[float]:
        """P0-4 — 目标 = min(R:R≥2 对应价, 1.5×ATR 扩展, 压力位)."""
        ta = ctx.trend_analysis or {}
        atr = _to_float(_get_nested(ta, "atr"), 0) or None
        resistance = (
            _to_float(_get_nested(ta, "resistance_level"), 0)
            or _to_float(_get_nested(ta, "next_resistance"), 0)
            or _to_float(_get_nested(ta, "swing_high"), 0)
            or None
        )
        return compute_take_profit(
            entry_price=entry,
            stop_loss=stop_loss,
            atr=atr,
            resistance=resistance,
        )


# ── rule conditions (pure functions, no side effects) ────────────────────────


def _rule_ma_bullish(is_us: bool):
    def _check(ta: dict, ctx: SignalContext) -> bool:
        if is_us:
            e8 = _to_float(_get_nested(ta, "ema8"))
            e21 = _to_float(_get_nested(ta, "ema21"))
            s50 = _to_float(_get_nested(ta, "sma50"))
            return e8 > e21 > s50 > 0
        m5 = _to_float(_get_nested(ta, "ma5"))
        m10 = _to_float(_get_nested(ta, "ma10"))
        m20 = _to_float(_get_nested(ta, "ma20"))
        return m5 > m10 > m20 > 0
    return _check


def _rule_ma_bearish(is_us: bool):
    def _check(ta: dict, ctx: SignalContext) -> bool:
        if is_us:
            e8 = _to_float(_get_nested(ta, "ema8"))
            e21 = _to_float(_get_nested(ta, "ema21"))
            s50 = _to_float(_get_nested(ta, "sma50"))
            return 0 < e8 < e21 < s50
        m5 = _to_float(_get_nested(ta, "ma5"))
        m10 = _to_float(_get_nested(ta, "ma10"))
        m20 = _to_float(_get_nested(ta, "ma20"))
        return 0 < m5 < m10 < m20
    return _check


def _rule_adx_strong(ta: dict, ctx: SignalContext) -> bool:
    adx = _to_float(_get_nested(ta, "adx"))
    plus_di = _to_float(_get_nested(ta, "plus_di"))
    minus_di = _to_float(_get_nested(ta, "minus_di"))
    return adx > 25 and plus_di > minus_di


def _rule_weekly_trend_confirmed(ta: dict, ctx: SignalContext) -> bool:
    """周线多头确认 → 看多信号（trend 类，P0-c）.

    复用 trend_dict 注入链：周线字段经 TrendAnalysisResult.to_dict() →
    trend_analysis dict 到位，规则直接从 ta 读 ``weekly_trend_confirmed``，
    无需新 SignalContext 字段。降级不阻断：缺失/False/None 时安全返回 False。
    """
    return bool(_get_nested(ta, "weekly_trend_confirmed", default=False))


def _rule_adx_choppy(ta: dict, ctx: SignalContext) -> bool:
    adx = _to_float(_get_nested(ta, "adx"))
    return 0 < adx < 20


def _rule_obv_bullish(ta: dict, ctx: SignalContext) -> bool:
    """OBV 底背离 — 价格近 20 日新低但 OBV 未同步新低."""
    obv_div = _get_nested(ta, "obv_divergence")
    if isinstance(obv_div, str):
        return "bullish" in obv_div.lower()
    return bool(_get_nested(ta, "obv_bullish_divergence", default=False))


def _rule_obv_bearish(ta: dict, ctx: SignalContext) -> bool:
    obv_div = _get_nested(ta, "obv_divergence")
    if isinstance(obv_div, str):
        return "bearish" in obv_div.lower()
    return bool(_get_nested(ta, "obv_bearish_divergence", default=False))


def _rule_pattern_breakout(ta: dict, ctx: SignalContext) -> bool:
    for p in ctx.patterns:
        if getattr(p, "volume_confirmed", False):
            return True
    return any(getattr(p, "confidence", 0) > 0.6 for p in ctx.patterns)


def _rule_bb_oversold(ta: dict, ctx: SignalContext) -> bool:
    price = _to_float(_get_nested(ta, "current_price"))
    lower = _to_float(_get_nested(ta, "bollinger_lower"))
    if price <= 0 or lower <= 0:
        return False
    return (price - lower) / lower <= 0.05


def _rule_bb_overbought(ta: dict, ctx: SignalContext) -> bool:
    price = _to_float(_get_nested(ta, "current_price"))
    upper = _to_float(_get_nested(ta, "bollinger_upper"))
    if price <= 0 or upper <= 0:
        return False
    return (upper - price) / upper <= 0.05


def _rule_kdj_oversold(ta: dict, ctx: SignalContext) -> bool:
    k = _to_float(_get_nested(ta, "kdj_k"))
    j = _to_float(_get_nested(ta, "kdj_j"))
    return k < 20 and j < 0


def _rule_kdj_overbought(ta: dict, ctx: SignalContext) -> bool:
    k = _to_float(_get_nested(ta, "kdj_k"))
    j = _to_float(_get_nested(ta, "kdj_j"))
    return k > 80 and j > 100


def _rule_rsi_momentum(ta: dict, ctx: SignalContext) -> bool:
    rsi = _to_float(_get_nested(ta, "rsi"))
    if not (40 <= rsi <= 70):
        return False
    # 简化判断: RSI 在中性偏强区域即可
    return True


def _rule_ichimoku_above_cloud(ta: dict, ctx: SignalContext) -> bool:
    price = _to_float(_get_nested(ta, "current_price"))
    cloud_top = _to_float(_get_nested(ta, "ichimoku_cloud_top"))
    return price > cloud_top > 0


def _rule_sentiment_risk_on(ta: dict, ctx: SignalContext) -> bool:
    ms = ctx.market_sentiment
    if ms is None:
        return False
    temp = getattr(ms, "temperature", None)
    if isinstance(ms, dict):
        temp = ms.get("temperature")
    return str(temp).lower() == "risk_on"


def _rule_sentiment_risk_off(ta: dict, ctx: SignalContext) -> bool:
    ms = ctx.market_sentiment
    if ms is None:
        return False
    temp = getattr(ms, "temperature", None)
    if isinstance(ms, dict):
        temp = ms.get("temperature")
    return str(temp).lower() == "risk_off"


def _rule_chip_high_profit(ta: dict, ctx: SignalContext) -> bool:
    """获利盘高 + 筹码集中 → 看多信号（chip 类）.

    口径(P1②修复)：``profit_ratio`` / ``concentration_90`` 均为 **0-1 小数**
    (``data_provider/realtime_types.py:195,201``)；旧实现误用 0-100 百制阈值
    (``profit > 80 and conc > 70``)，在所有路径永不触发。

    语义(P1②修复)：``concentration_90`` **越小越集中**(``realtime_types.py:247-255``
    get_chip_status：``<0.15`` 即较集中)。看多条件是「筹码集中」=
    ``concentration_90 < 阈值``，旧实现方向相反。

    降级不阻断：``_to_float(None)→0``，缺失的 concentration 不得被当成「极致集中」
    误触发，故要求 ``0 < conc < 阈值``（必须是真实小值，非缺失的 0）。
    """
    cd = ctx.chip_data or {}
    profit = _to_float(_get_nested(cd, "profit_ratio"))
    conc = _to_float(_get_nested(cd, "concentration_90"))
    # 若 concentration_90 不存在(0)，尝试 concentration_70 兜底
    if conc <= 0:
        conc = _to_float(_get_nested(cd, "concentration_70"))
    # 集中度越小越集中；要求真实小值(>0)，避免缺失数据(0)误判为极致集中
    is_concentrated = 0 < conc < CHIP_CONCENTRATION_THRESHOLD
    return profit > CHIP_HIGH_PROFIT_THRESHOLD and is_concentrated


# ── P2 — 基本面 / 消息面规则 ────────────────────────────────────────────────

def _fundamental_field(ctx: SignalContext, key: str) -> Optional[float]:
    """Safely read a fundamental field, fail-open on None."""
    fs = ctx.fundamental_signal
    if fs is None:
        return None
    val = getattr(fs, key, None)
    if val is None and isinstance(fs, dict):
        val = fs.get(key)
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _news_field(ctx: SignalContext, key: str) -> Any:
    ns = ctx.news_signal
    if ns is None:
        return None
    val = getattr(ns, key, None)
    if val is None and isinstance(ns, dict):
        val = ns.get(key)
    return val


def _rule_fund_valuation_low(ta: dict, ctx: SignalContext) -> bool:
    """估值 z-score < -1（低估超过 1 标准差）→ 看多信号."""
    z = _fundamental_field(ctx, "valuation_zscore")
    return z is not None and z < -1.0


def _rule_fund_valuation_high(ta: dict, ctx: SignalContext) -> bool:
    """估值 z-score > +1.5（明显高估）→ 看空信号."""
    z = _fundamental_field(ctx, "valuation_zscore")
    return z is not None and z > 1.5


def _rule_fund_earnings_beat(ta: dict, ctx: SignalContext) -> bool:
    """EPS surprise > +5% → 看多信号."""
    s = _fundamental_field(ctx, "earnings_surprise")
    return s is not None and s > 5.0


def _rule_fund_quality_high(ta: dict, ctx: SignalContext) -> bool:
    """质量分 > 75（ROE 高 / 负债低 / 利润率高）→ 看多信号."""
    q = _fundamental_field(ctx, "quality_score")
    return q is not None and q > 75.0


def _rule_news_positive_recent(ta: dict, ctx: SignalContext) -> bool:
    """近 14 天内 polarity > +0.5 的事件 → 看多信号."""
    pol = _news_field(ctx, "event_polarity")
    age = _news_field(ctx, "event_recency")
    if pol is None or age is None:
        return False
    try:
        return float(pol) > 0.5 and float(age) <= 14
    except (TypeError, ValueError):
        return False


def _rule_news_negative_catalyst(ta: dict, ctx: SignalContext) -> bool:
    """近 30 天内 polarity < -0.5 的事件 → 看空信号."""
    pol = _news_field(ctx, "event_polarity")
    age = _news_field(ctx, "event_recency")
    if pol is None or age is None:
        return False
    try:
        return float(pol) < -0.5 and float(age) <= 30
    except (TypeError, ValueError):
        return False


# ── P0 broker queue Phase 3 — 经纪队列规则 ─────────────────────────────────────
# 失衡阈值 BROKER_INSTITUTIONAL_IMBALANCE_THRESHOLD 在文件顶部从 broker_queue_service
# import（单一真源，席位数失衡 proxy 阈值，非成交量校准）。


def _rule_broker_institutional_buy(ta: dict, ctx: SignalContext) -> bool:
    """经纪队列机构净买入 → 看多信号（volume 类）.

    机构买入判定：broker_status == "INSTITUTIONAL_BUY"，或**席位数失衡 proxy**
    imbalance > 阈值（席位数口径，非成交量校准）。薄盘已在 BrokerQueueService 层
    （``_MIN_SEATS_FOR_SIGNAL``）置 imbalance=None / status=NEUTRAL，本规则不会被
    薄盘误触。降级不阻断：broker_queue 缺失/空/字段缺失时安全返回 False。
    """
    bq = ctx.broker_queue or {}
    status = bq.get("broker_status")
    imbalance = _to_float(bq.get("imbalance"))
    return (
        status == "INSTITUTIONAL_BUY"
        or imbalance > BROKER_INSTITUTIONAL_IMBALANCE_THRESHOLD
    )


# ── P0-b — 资金流规则 ──────────────────────────────────────────────────────────


def _rule_capital_inflow_strong(ta: dict, ctx: SignalContext) -> bool:
    """主力资金净流入 → 看多信号（volume 类）.

    判定：capital_flow.main_force_direction == "inflow"。降级不阻断：
    capital_flow 缺失/空/字段缺失（balanced / None）时安全返回 False。
    方向口径与 CapitalFlowService._fetch_main_force / _fetch_us_flow 一致。
    """
    cf = ctx.capital_flow or {}
    return cf.get("main_force_direction") == "inflow"


def _rule_capital_outflow(ta: dict, ctx: SignalContext) -> bool:
    """主力资金净流出 → 看空信号（volume 类，负权重）.

    判定：capital_flow.main_force_direction == "outflow"。降级不阻断：
    缺失/空/balanced/None 时安全返回 False。

    已知偏置（H3，设计权衡而非 bug）：本规则是看空刹车，capital_flow **不可用**时
    （get(...) 返回 None ≠ "outflow"）刹车不 fire 而非静默看空——这是本系统唯一
    「降级方向不保守」的点（资金流数据缺失反而更易过 long 阈值）。刻意**不**在缺数据时
    强制看空（避免引入假看空）；可用率由 ``data_source_availability.capital_flow``
    监测，可结合 ``error`` 标记区分「数据缺失」与「代码回归」。
    """
    cf = ctx.capital_flow or {}
    return cf.get("main_force_direction") == "outflow"


# ── P1③ — 板块强弱规则（市场级语义）──────────────────────────────────────────────


def _rule_sector_leading(ta: dict, ctx: SignalContext) -> bool:
    """市场存在领涨板块 → 看多信号（sentiment 类）.

    **市场级语义**（非个股级）：个股→板块映射不可靠（港/美股无 belong_boards），
    故规则消费市场级聚合 ``leading_count`` —— 该市场存在 ≥1 个 ``heat=="leading"``
    板块即「市场结构偏进攻、有热点在跑」。不宣称「该股所属板块在领涨」。
    降级不阻断：sector_sentiment 缺失/空/字段缺失时安全返回 False。
    """
    ss = ctx.sector_sentiment or {}
    return _to_float(ss.get("leading_count")) > 0


def _rule_sector_rotating_out(ta: dict, ctx: SignalContext) -> bool:
    """市场存在板块资金轮出 → 看空信号（sentiment 类，负权重）.

    **市场级语义**：该市场存在 ≥1 个 ``heat=="rotating_out"`` 板块（强度走弱 +
    放量出货）即市场结构转防御。降级不阻断：缺失/空时安全返回 False（不静默看空）。
    """
    ss = ctx.sector_sentiment or {}
    return _to_float(ss.get("rotating_out_count")) > 0


# ── P0-2 — single-source stop-loss reconciliation ────────────────────────────

# 当算法止损与 LLM 止损的距离超过入场价的此比例（百分比）时，视为口径冲突，
# 由上层（_apply_algorithm_signal_authority）隐藏 battle_plan 并提交告警。
STOP_LOSS_CONFLICT_THRESHOLD_PCT = 1.0


def reconcile_stop_loss(
    algorithmic_stop: Optional[float],
    llm_stop_loss: Optional[float],
    entry_price: Optional[float],
    threshold_pct: float = STOP_LOSS_CONFLICT_THRESHOLD_PCT,
) -> Dict[str, Any]:
    """合并算法止损与 LLM 止损为单源 final_stop。

    规则：
    - final_stop = min(algorithmic_stop, llm_stop_loss) — 双方都给出有效值时取更保守者。
    - 仅一方有效时直接取该值。
    - 当 |algorithmic_stop - llm_stop_loss| / entry_price > threshold_pct% 时
      视为冲突（is_conflict=True），上层应隐藏作战计划并输出告警。

    返回:
        {
            "final_stop": Optional[float],
            "is_conflict": bool,
            "conflict_pct": float,        # 0 当任一方缺失
            "reason": Optional[str],      # 当 is_conflict 时填充
        }
    """
    a = algorithmic_stop if isinstance(algorithmic_stop, (int, float)) and algorithmic_stop > 0 else None
    l = llm_stop_loss if isinstance(llm_stop_loss, (int, float)) and llm_stop_loss > 0 else None

    if a is None and l is None:
        return {"final_stop": None, "is_conflict": False, "conflict_pct": 0.0, "reason": None}

    if a is None:
        return {"final_stop": float(l), "is_conflict": False, "conflict_pct": 0.0, "reason": None}

    if l is None:
        return {"final_stop": float(a), "is_conflict": False, "conflict_pct": 0.0, "reason": None}

    a_f = float(a)
    l_f = float(l)
    entry = entry_price if isinstance(entry_price, (int, float)) and entry_price > 0 else None
    if entry is None:
        # 没有入场价无法计算冲突百分比，但仍以保守者为准。
        return {
            "final_stop": round(min(a_f, l_f), 4),
            "is_conflict": False,
            "conflict_pct": 0.0,
            "reason": None,
        }

    pct = abs(a_f - l_f) / float(entry) * 100.0
    is_conflict = pct > threshold_pct
    reason = None
    if is_conflict:
        reason = (
            f"止损口径冲突: 算法止损={a_f:.4f} vs LLM 止损={l_f:.4f}，"
            f"差距={pct:.2f}% > {threshold_pct}% (入场价={float(entry):.4f})"
        )
    return {
        "final_stop": round(min(a_f, l_f), 4),
        "is_conflict": is_conflict,
        "conflict_pct": round(pct, 4),
        "reason": reason,
    }


# ── P0-3 — Risk:Reward gating + position sizing ──────────────────────────────

# R:R < RR_BLOCK_THRESHOLD → 禁止显示突破买点与止盈目标。
RR_BLOCK_THRESHOLD = 1.0
# RR_BLOCK_THRESHOLD ≤ R:R < RR_WARN_THRESHOLD → 仅"持仓减仓/观察"，不输出主动买入。
RR_WARN_THRESHOLD = 2.0
# 默认账户单笔风险占组合 0.5%。
ACCOUNT_RISK_PCT_DEFAULT = 0.5


def compute_rr_ratio(
    entry_price: Optional[float],
    stop_loss: Optional[float],
    take_profit: Optional[float],
) -> Optional[float]:
    """计算 Risk:Reward 比 = (target - entry) / (entry - stop).

    返回 None 当：
    - 任一输入无效或缺失；
    - entry <= stop（"风险"无定义）。
    若 reward <= 0（目标在入场价以下），仍返回 (可能为负或零的) 比值，便于上层判定 'block'。
    """
    try:
        e = float(entry_price) if entry_price is not None else None
        s = float(stop_loss) if stop_loss is not None else None
        t = float(take_profit) if take_profit is not None else None
    except (TypeError, ValueError):
        return None
    if e is None or s is None or t is None:
        return None
    risk = e - s
    if risk <= 0:
        return None
    reward = t - e
    return round(reward / risk, 4)


def compute_position_size_shares(
    account_value: Optional[float],
    account_risk_pct: float,
    entry_price: Optional[float],
    stop_loss: Optional[float],
) -> Optional[int]:
    """按 "账户 × account_risk_pct%" 反推建议股数.

    shares = floor((account_value * account_risk_pct / 100) / (entry - stop)).
    """
    try:
        av = float(account_value) if account_value is not None else None
        rp = float(account_risk_pct)
        e = float(entry_price) if entry_price is not None else None
        s = float(stop_loss) if stop_loss is not None else None
    except (TypeError, ValueError):
        return None
    if av is None or av <= 0 or rp <= 0 or e is None or s is None:
        return None
    risk_per_share = e - s
    if risk_per_share <= 0:
        return None
    budget = av * rp / 100.0
    shares = int(budget // risk_per_share)
    return max(shares, 0)


def classify_rr_gate(rr_ratio: Optional[float]) -> str:
    """根据 R:R 给出闸门类别：'ok' / 'warn' / 'block' / 'unknown'."""
    if rr_ratio is None:
        return "unknown"
    if rr_ratio < RR_BLOCK_THRESHOLD:
        return "block"
    if rr_ratio < RR_WARN_THRESHOLD:
        return "warn"
    return "ok"


# ── P0-4 — Decoupled level operators (stop / breakout / target) ──────────────

ATR_STOP_MULTIPLIER = 2.0      # 止损 = entry - 2 × ATR（向上取 max 与结构位、EMA21）
ATR_BREAKOUT_BUFFER = 0.3      # 突破买点 = swing_high + 0.3 × ATR
ATR_TARGET_EXTENSION = 1.5     # 目标位 = entry + 1.5 × ATR（再与 R:R≥2 + 压力位取 min）
TARGET_RR_REQUIREMENT = 2.0    # R:R≥2 对应的目标下限
LEVEL_EQUIVALENCE_EPS = 1e-6   # breakout_price 与 stop_loss 视为相等的容差


def compute_atr_stop_loss(
    entry_price: Optional[float],
    atr: Optional[float],
    structural_low: Optional[float] = None,
    ema21: Optional[float] = None,
    multiplier: float = ATR_STOP_MULTIPLIER,
) -> Optional[float]:
    """止损 = max(关键结构位, 入场价 - multiplier×ATR, EMA21 下沿).

    所有候选取最大值（最贴近入场价），让止损位距离入场最短，避免承担更多风险。
    任意一个候选无效则被忽略；全部缺失或 entry/atr 缺失时返回 None。
    """
    candidates: List[float] = []
    if entry_price is not None and atr is not None:
        try:
            e = float(entry_price)
            a = float(atr)
            if e > 0 and a > 0:
                candidates.append(e - multiplier * a)
        except (TypeError, ValueError):
            pass
    if structural_low is not None:
        try:
            sl = float(structural_low)
            if sl > 0:
                candidates.append(sl)
        except (TypeError, ValueError):
            pass
    if ema21 is not None:
        try:
            em = float(ema21)
            if em > 0:
                candidates.append(em)
        except (TypeError, ValueError):
            pass
    if not candidates:
        return None
    return round(max(candidates), 4)


def compute_breakout_price(
    swing_high: Optional[float],
    atr: Optional[float],
    buffer_mult: float = ATR_BREAKOUT_BUFFER,
) -> Optional[float]:
    """突破买点 = 近期 swing high + buffer_mult × ATR.

    swing high 或 ATR 缺失时返回 None；为避免与入场结构混淆，buffer 仅基于 ATR。
    """
    try:
        sh = float(swing_high) if swing_high is not None else None
        a = float(atr) if atr is not None else None
    except (TypeError, ValueError):
        return None
    if sh is None or sh <= 0 or a is None or a <= 0:
        return None
    return round(sh + buffer_mult * a, 4)


def compute_take_profit(
    entry_price: Optional[float],
    stop_loss: Optional[float],
    atr: Optional[float],
    resistance: Optional[float] = None,
    rr_min: float = TARGET_RR_REQUIREMENT,
    atr_extension: float = ATR_TARGET_EXTENSION,
) -> Optional[float]:
    """目标 = min(R:R≥rr_min 对应价, entry + atr_extension×ATR, 压力位).

    候选必须严格高于 entry；同时全部缺失或 entry 缺失时返回 None。
    """
    if entry_price is None:
        return None
    try:
        e = float(entry_price)
    except (TypeError, ValueError):
        return None
    if e <= 0:
        return None
    candidates: List[float] = []
    if stop_loss is not None:
        try:
            s = float(stop_loss)
            if 0 < s < e:
                # R:R ≥ rr_min → target ≥ entry + rr_min × (entry - stop)
                candidates.append(e + rr_min * (e - s))
        except (TypeError, ValueError):
            pass
    if atr is not None:
        try:
            a = float(atr)
            if a > 0:
                candidates.append(e + atr_extension * a)
        except (TypeError, ValueError):
            pass
    if resistance is not None:
        try:
            r = float(resistance)
            if r > e:
                candidates.append(r)
        except (TypeError, ValueError):
            pass
    valid = [c for c in candidates if c > e]
    if not valid:
        return None
    return round(min(valid), 4)


def validate_levels(
    entry_price: Optional[float],
    stop_loss: Optional[float],
    breakout_price: Optional[float],
    take_profit: Optional[float],
    eps: float = LEVEL_EQUIVALENCE_EPS,
) -> Dict[str, Any]:
    """检查四个价位的内部一致性，返回 violations 列表与 is_valid 标志.

    硬规则：
    - breakout_price 与 stop_loss 必须显著不相等（差 > eps）。
    - stop_loss 必须严格小于 entry_price。
    - take_profit 必须严格大于 entry_price。

    缺失值视为软警告（unknown），不计入 violations。
    """
    violations: List[str] = []
    if (
        breakout_price is not None
        and stop_loss is not None
        and abs(float(breakout_price) - float(stop_loss)) <= eps
    ):
        violations.append(
            f"breakout_price ({breakout_price}) 与 stop_loss ({stop_loss}) 相同 — 突破买点等于止损位将导致 R:R 无定义"
        )
    if entry_price is not None and stop_loss is not None and float(stop_loss) >= float(entry_price):
        violations.append(
            f"stop_loss ({stop_loss}) ≥ entry_price ({entry_price}) — 止损位必须严格低于入场价"
        )
    if entry_price is not None and take_profit is not None and float(take_profit) <= float(entry_price):
        violations.append(
            f"take_profit ({take_profit}) ≤ entry_price ({entry_price}) — 止盈位必须严格高于入场价"
        )
    return {
        "is_valid": not violations,
        "violations": violations,
    }
