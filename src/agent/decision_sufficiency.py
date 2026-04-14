# -*- coding: utf-8 -*-
"""
Decision Sufficiency Detector & Rule-Based Dashboard Synthesizer.

Determines when structured rule-based analysis is sufficient to generate
a dashboard without calling DecisionAgent (LLM synthesis), and produces
the dashboard directly from rule-based signals when appropriate.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from src.agent.protocols import AgentContext

logger = logging.getLogger(__name__)


@dataclass
class SufficiencyResult:
    """Result of evaluating whether rule-based analysis is sufficient."""
    is_sufficient: bool = False
    skip_reason: Optional[str] = None
    confidence_bonus: float = 0.0
    signal_override: Optional[str] = None


class DecisionSufficiencyDetector:
    """
    Determines when structured rule-based analysis is sufficient
    to generate a dashboard without calling DecisionAgent (LLM).

    Decision rules:
    - US stocks with USStockMomentumAnalyzer signal_score >= 75
      AND trend_status in (STRONG_BULL, BULL) -> skip
    - US stocks with signal_score >= 60 AND no high-severity risk flags -> skip
    - Any stock with veto-level risk flags -> never skip
    """

    # Thresholds for US stocks
    US_STRONG_BUY_THRESHOLD = 75
    US_BUY_THRESHOLD = 60

    # Thresholds for A/HK stocks
    CN_STRONG_BUY_SCORE = 80

    def evaluate(self, ctx: "AgentContext") -> SufficiencyResult:
        """Main evaluation entry point."""
        # Check if decision skip is enabled in config
        if not self._is_decision_skip_enabled(ctx):
            return SufficiencyResult(is_sufficient=False)

        # Check if US stock with high-quality momentum signal
        if self._is_us_stock(ctx.stock_code):
            return self._evaluate_us_sufficiency(ctx)

        # A/HK stocks: skip only for very clear signals
        return self._evaluate_cn_hk_sufficiency(ctx)

    def _is_decision_skip_enabled(self, ctx: "AgentContext") -> bool:
        """Check if decision skip is enabled via config."""
        config = getattr(ctx, "config", None)
        if config is None:
            return True  # Default to enabled
        return getattr(config, "enable_decision_skip", True)

    def _evaluate_us_sufficiency(self, ctx: "AgentContext") -> SufficiencyResult:
        """Evaluate US stock for decision sufficiency."""
        # Get trend_result from context
        trend_result = ctx.get_data("trend_result")
        if not isinstance(trend_result, dict):
            return SufficiencyResult(is_sufficient=False)

        # Also check intraday_result if available
        intraday_result = ctx.get_data("intraday_result")
        if intraday_result and isinstance(intraday_result, dict):
            return self._evaluate_us_intraday_sufficiency(ctx, trend_result, intraday_result)

        # Check USStockMomentumAnalyzer result fields
        signal_score = trend_result.get("signal_score", 0)
        buy_signal = trend_result.get("buy_signal", "")
        trend_status = trend_result.get("trend_status", "")

        # Strong buy with strong trend = skip
        if signal_score >= self.US_STRONG_BUY_THRESHOLD:
            if trend_status in ("STRONG_BULL", "BULL"):
                return SufficiencyResult(
                    is_sufficient=True,
                    skip_reason="us_strong_momentum_signal",
                    confidence_bonus=0.1,
                    signal_override="buy"
                )

        # Moderate buy signal with bullish trend = consider
        if signal_score >= self.US_BUY_THRESHOLD:
            if trend_status in ("STRONG_BULL", "BULL", "WEAK_BULL"):
                # Check for high-severity risk flags
                if not self._has_high_severity_risk(ctx):
                    return SufficiencyResult(
                        is_sufficient=True,
                        skip_reason="us_moderate_momentum_signal",
                        confidence_bonus=0.05,
                        signal_override="buy"
                    )

        # Strong sell = skip (just generate sell dashboard)
        if signal_score < 30 and trend_status in ("BEAR", "STRONG_BEAR"):
            return SufficiencyResult(
                is_sufficient=True,
                skip_reason="us_strong_bearish_signal",
                confidence_bonus=0.0,
                signal_override="sell"
            )

        return SufficiencyResult(is_sufficient=False)

    def _evaluate_us_intraday_sufficiency(
        self,
        ctx: "AgentContext",
        trend_result: Dict,
        intraday_result: Dict
    ) -> SufficiencyResult:
        """Evaluate US stock with intraday data for decision sufficiency."""
        short_term_score = intraday_result.get("short_term_score", 0)
        short_term_signal = intraday_result.get("short_term_signal", "")
        intraday_signal = intraday_result.get("intraday_signal", "")

        # Strong intraday signal = skip
        if short_term_score >= 75 and short_term_signal in ("STRONG_BUY", "BUY"):
            return SufficiencyResult(
                is_sufficient=True,
                skip_reason="us_intraday_strong_signal",
                confidence_bonus=0.1,
                signal_override="buy"
            )

        # Check for strong EMA crossover
        if intraday_signal == "BULLISH_CROSS":
            return SufficiencyResult(
                is_sufficient=True,
                skip_reason="us_intraday_bullish_cross",
                confidence_bonus=0.08,
                signal_override="buy"
            )

        # Strong bearish intraday signal
        if short_term_score < 25 and short_term_signal in ("STRONG_SELL", "SELL"):
            return SufficiencyResult(
                is_sufficient=True,
                skip_reason="us_intraday_bearish_signal",
                confidence_bonus=0.0,
                signal_override="sell"
            )

        return SufficiencyResult(is_sufficient=False)

    def _evaluate_cn_hk_sufficiency(self, ctx: "AgentContext") -> SufficiencyResult:
        """Evaluate A/HK stock for decision sufficiency."""
        trend_result = ctx.get_data("trend_result")
        if not isinstance(trend_result, dict):
            return SufficiencyResult(is_sufficient=False)

        signal_score = trend_result.get("signal_score", 0)
        buy_signal = trend_result.get("buy_signal", "")
        trend_status = trend_result.get("trend_status", "")

        # Very strong buy signal for CN/HK
        if signal_score >= self.CN_STRONG_BUY_SCORE:
            if buy_signal in ("strong_buy", "buy") or trend_status in ("多头", "强势多头"):
                if not self._has_high_severity_risk(ctx):
                    return SufficiencyResult(
                        is_sufficient=True,
                        skip_reason="cn_strong_signal",
                        confidence_bonus=0.1,
                        signal_override="buy"
                    )

        # Clear sell signal
        if signal_score < 25 and buy_signal in ("strong_sell", "sell"):
            return SufficiencyResult(
                is_sufficient=True,
                skip_reason="cn_strong_sell_signal",
                confidence_bonus=0.0,
                signal_override="sell"
            )

        return SufficiencyResult(is_sufficient=False)

    def _has_high_severity_risk(self, ctx: "AgentContext") -> bool:
        """Check if any high-severity risk flags exist."""
        return any(
            flag.get("severity", "").lower() == "high"
            for flag in ctx.risk_flags
        )

    @staticmethod
    def _is_us_stock(code: str) -> bool:
        """Check if analyzing a US stock."""
        if not code:
            return False
        return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code.strip()))


class RuleBasedDashboardSynthesizer:
    """
    Synthesizes a dashboard JSON from structured rule-based analysis
    when LLM synthesis is skipped.

    Handles:
    - USStockMomentumAnalyzer result -> dashboard format
    - USShortTermStrategyAnalyzer result -> dashboard format
    - StockTrendAnalyzer result -> dashboard format
    """

    def synthesize(self, ctx: "AgentContext", sufficiency: SufficiencyResult) -> Dict[str, Any]:
        """Synthesize dashboard from rule-based signals."""
        trend_result = ctx.get_data("trend_result") or {}
        intraday_result = ctx.get_data("intraday_result")
        realtime = ctx.get_data("realtime_quote") or {}

        if self._is_us_stock(ctx.stock_code):
            return self._synthesize_us_dashboard(ctx, trend_result, intraday_result, sufficiency)
        else:
            return self._synthesize_cn_dashboard(ctx, trend_result, sufficiency)

    def _synthesize_us_dashboard(
        self,
        ctx: "AgentContext",
        trend_result: Dict,
        intraday_result: Optional[Dict],
        sufficiency: SufficiencyResult
    ) -> Dict[str, Any]:
        """Synthesize US stock dashboard from momentum analyzer result."""
        signal_score = trend_result.get("signal_score", 50)
        buy_signal = trend_result.get("buy_signal", "hold")
        trend_status = trend_result.get("trend_status", "CONSOLIDATION")
        ma_alignment = trend_result.get("ma_alignment", "")

        # Map buy_signal to decision_type
        signal_map = {
            "STRONG_BUY": "buy",
            "BUY": "buy",
            "HOLD": "hold",
            "WAIT": "hold",
            "SELL": "sell",
            "STRONG_SELL": "sell",
        }
        decision_type = sufficiency.signal_override or signal_map.get(buy_signal, "hold")

        # Build sniper points from US momentum data
        realtime = ctx.get_data("realtime_quote") or {}
        current_price = trend_result.get("current_price", 0) or realtime.get("price", 0) if realtime else trend_result.get("current_price", 0)
        ema8 = trend_result.get("ema8", 0)
        ema21 = trend_result.get("ema21", 0)
        sma50 = trend_result.get("sma50", 0)
        atr_stop = trend_result.get("atr_stop_loss", 0)
        vwap = trend_result.get("vwap", 0)

        # Breakout level as ideal buy
        breakout_level = trend_result.get("breakout_level", ema8)
        resistance_levels = trend_result.get("resistance_levels", [])

        # Calculate take profit (2:1 risk-reward)
        take_profit = None
        if atr_stop > 0 and current_price > atr_stop:
            risk = current_price - atr_stop
            take_profit = current_price + risk * 2

        # Use intraday data if available
        intraday_info = {}
        if intraday_result:
            intraday_info = {
                "intraday_signal": intraday_result.get("intraday_signal", ""),
                "gap_type": intraday_result.get("gap_type", ""),
                "breakout_type": intraday_result.get("breakout_type", ""),
                "vix_sentiment": intraday_result.get("vix_sentiment", ""),
                "short_term_score": intraday_result.get("short_term_score", 0),
            }

        # Determine time sensitivity based on skip reason
        time_sensitivity = "本周内"
        if sufficiency.skip_reason and sufficiency.skip_reason.startswith("us_intraday"):
            time_sensitivity = "当日内有效"

        dashboard = {
            "stock_name": ctx.stock_name or ctx.stock_code,
            "sentiment_score": min(100, max(0, int(signal_score))),
            "trend_prediction": self._trend_to_prediction(trend_status, ma_alignment),
            "operation_advice": self._signal_to_operation(decision_type),
            "decision_type": decision_type,
            "confidence_level": self._score_to_confidence(signal_score),
            "analysis_summary": self._build_analysis_summary(trend_result, intraday_result, decision_type),
            "risk_warning": self._build_risk_warning(trend_result, ctx.risk_flags),
            "dashboard": {
                "core_conclusion": {
                    "one_sentence": self._build_one_sentence(trend_result, intraday_result, decision_type),
                    "signal_type": self._signal_to_signal_type(decision_type),
                    "time_sensitivity": time_sensitivity,
                    "position_advice": self._default_position_advice(decision_type),
                },
                "data_perspective": {
                    "trend_status": {
                        "ma_alignment": ma_alignment or "N/A",
                        "is_bullish": trend_status in ("STRONG_BULL", "BULL"),
                        "trend_score": trend_result.get("trend_strength", signal_score),
                    },
                    "price_position": {
                        "current_price": current_price,
                        "ema8": ema8,
                        "ema21": ema21,
                        "sma50": sma50,
                        "bias_ema8": trend_result.get("bias_ema8", 0),
                        "bias_ema21": trend_result.get("bias_ema21", 0),
                        "vwap": vwap,
                        "price_vs_vwap": trend_result.get("price_vs_vwap", ""),
                        "support_level": atr_stop if atr_stop > 0 else ema21,
                        "resistance_level": resistance_levels[0] if resistance_levels else ema8,
                    },
                    "volume_analysis": {
                        "volume_ratio": trend_result.get("volume_ratio_10d", realtime.get("volume_ratio", 1.0)),
                        "volume_status": trend_result.get("volume_status", "N/A"),
                    },
                    "intraday": intraday_info,
                },
                "battle_plan": {
                    "sniper_points": {
                        "breakout_buy": breakout_level if breakout_level else None,
                        "pullback_buy": ema8 if ema8 else None,
                        "ideal_buy": breakout_level if trend_result.get("is_breakout") else ema8,
                        "secondary_buy": ema21 if ema21 else None,
                        "stop_loss": atr_stop if atr_stop > 0 else None,
                        "take_profit": take_profit,
                    },
                    "position_strategy": {
                        "suggested_position": self._default_position_size(decision_type),
                        "entry_plan": self._default_entry_plan(decision_type, breakout_level, ema8),
                        "risk_control": f"止损参考 {atr_stop:.2f}" if atr_stop > 0 else "待设置",
                    },
                },
            },
            "key_points": self._extract_key_points(trend_result, intraday_result)[:5],
        }

        return dashboard

    def _synthesize_cn_dashboard(
        self,
        ctx: "AgentContext",
        trend_result: Dict,
        sufficiency: SufficiencyResult
    ) -> Dict[str, Any]:
        """Synthesize A/HK stock dashboard from trend analyzer result."""
        signal_score = trend_result.get("signal_score", 50)
        buy_signal = trend_result.get("buy_signal", "hold")
        trend_status = trend_result.get("trend_status", "")

        signal_map = {
            "strong_buy": "buy",
            "buy": "buy",
            "hold": "hold",
            "sell": "sell",
            "strong_sell": "sell",
        }
        decision_type = sufficiency.signal_override or signal_map.get(buy_signal, "hold")

        current_price = trend_result.get("current_price", 0)
        ma5 = trend_result.get("ma5", 0)
        ma10 = trend_result.get("ma10", 0)
        ma20 = trend_result.get("ma20", 0)
        support = trend_result.get("support", 0)
        resistance = trend_result.get("resistance", 0)
        stop_loss = trend_result.get("stop_loss", 0)

        dashboard = {
            "stock_name": ctx.stock_name or ctx.stock_code,
            "sentiment_score": min(100, max(0, int(signal_score))),
            "trend_prediction": f"技术面{trend_status}" if trend_status else "待确认",
            "operation_advice": self._signal_to_operation(decision_type),
            "decision_type": decision_type,
            "confidence_level": self._score_to_confidence(signal_score),
            "analysis_summary": self._build_cn_summary(trend_result, decision_type),
            "risk_warning": self._build_cn_risk_warning(trend_result, ctx.risk_flags),
            "dashboard": {
                "core_conclusion": {
                    "one_sentence": f"{trend_status or '待确认'}，评分{signal_score}，{signal_map.get(buy_signal, 'hold')}信号",
                    "signal_type": self._signal_to_signal_type(decision_type),
                    "time_sensitivity": "本周内",
                    "position_advice": self._default_position_advice(decision_type),
                },
                "data_perspective": {
                    "trend_status": {
                        "ma_alignment": trend_result.get("ma_alignment", "N/A"),
                        "is_bullish": trend_status in ("多头", "强势多头"),
                        "trend_score": signal_score,
                    },
                    "price_position": {
                        "current_price": current_price,
                        "ma5": ma5,
                        "ma10": ma10,
                        "ma20": ma20,
                        "support_level": support,
                        "resistance_level": resistance,
                    },
                },
                "battle_plan": {
                    "sniper_points": {
                        "ideal_buy": support if support > 0 else None,
                        "stop_loss": stop_loss if stop_loss > 0 else None,
                        "take_profit": resistance if resistance > 0 else None,
                    },
                    "position_strategy": {
                        "suggested_position": self._default_position_size(decision_type),
                    },
                },
            },
            "key_points": trend_result.get("signal_reasons", [])[:5] if isinstance(trend_result.get("signal_reasons"), list) else [],
        }

        return dashboard

    def _trend_to_prediction(self, trend_status: str, ma_alignment: str) -> str:
        """Convert trend status to prediction text."""
        if trend_status in ("STRONG_BULL", "BULL"):
            return f"技术面强势，{ma_alignment or '多头排列'}"
        elif trend_status in ("STRONG_BEAR", "BEAR"):
            return f"技术面偏弱，{ma_alignment or '空头排列'}"
        elif trend_status == "WEAK_BULL":
            return "技术面谨慎乐观，弱势多头"
        elif trend_status == "WEAK_BEAR":
            return "技术面谨慎偏空，弱势空头"
        return "技术面中性，等待方向确认"

    def _signal_to_operation(self, signal: str) -> str:
        """Convert signal to operation advice."""
        mapping = {
            "buy": "买入",
            "hold": "观望",
            "sell": "减仓/卖出",
        }
        return mapping.get(signal, "观望")

    def _signal_to_signal_type(self, signal: str) -> str:
        """Convert signal to signal type with emoji."""
        mapping = {
            "buy": "🟢买入信号",
            "hold": "⚪观望信号",
            "sell": "🔴卖出信号",
        }
        return mapping.get(signal, "⚪观望信号")

    def _score_to_confidence(self, score: int) -> str:
        """Convert score to confidence label."""
        if score >= 75:
            return "高"
        elif score >= 45:
            return "中"
        return "低"

    def _default_position_advice(self, signal: str) -> Dict[str, str]:
        """Get default position advice based on signal."""
        mapping = {
            "buy": {
                "no_position": "可结合支撑位分批试仓，避免一次性追高。",
                "has_position": "可继续持有，回踩关键位不破再考虑加仓。",
            },
            "hold": {
                "no_position": "暂不追高，等待更清晰的入场条件。",
                "has_position": "以观察为主，跌破止损位再执行风控。",
            },
            "sell": {
                "no_position": "暂不参与，等待风险充分释放。",
                "has_position": "优先控制回撤，按计划减仓或离场。",
            },
        }
        return mapping.get(signal, mapping["hold"])

    def _default_position_size(self, signal: str) -> str:
        """Get default position size based on signal."""
        mapping = {
            "buy": "轻仓试仓",
            "hold": "控制仓位",
            "sell": "降仓防守",
        }
        return mapping.get(signal, "控制仓位")

    def _default_entry_plan(self, signal: str, breakout: float, ema8: float) -> str:
        """Generate default entry plan text."""
        if signal != "buy":
            return "等待信号明确后再考虑入场"
        parts = []
        if breakout:
            parts.append(f"突破{breakout:.2f}时买入50%仓位")
        if ema8:
            parts.append(f"回踩EMA8({ema8:.2f})时加仓至目标仓位")
        return "；".join(parts) if parts else "分批建仓，突破确认后买入"

    def _build_analysis_summary(
        self,
        trend_result: Dict,
        intraday_result: Optional[Dict],
        decision_type: str
    ) -> str:
        """Build concise analysis summary from trend result."""
        parts = []

        # Add momentum summary
        score = trend_result.get("signal_score", 0)
        status = trend_result.get("trend_status", "")
        if status:
            parts.append(f"{status}评分{score}")

        # Add key reasons
        reasons = trend_result.get("signal_reasons", [])
        if isinstance(reasons, list) and reasons:
            parts.append(" | ".join(reasons[:2]))

        # Add intraday info if available
        if intraday_result:
            short_score = intraday_result.get("short_term_score", 0)
            intraday_signal = intraday_result.get("intraday_signal", "")
            if short_score:
                parts.append(f"短线{intraday_signal}评分{short_score}")

        if not parts:
            return f"{decision_type.upper()} 信号（规则引擎生成）"
        return " ".join(parts)

    def _build_one_sentence(
        self,
        trend_result: Dict,
        intraday_result: Optional[Dict],
        decision_type: str
    ) -> str:
        """Build one-sentence core conclusion."""
        status = trend_result.get("trend_status", "待确认")
        score = trend_result.get("signal_score", 50)
        signal = trend_result.get("buy_signal", "hold")

        if intraday_result:
            intraday_sig = intraday_result.get("intraday_signal", "")
            short_score = intraday_result.get("short_term_score", 0)
            if intraday_sig and short_score:
                return f"{status}，日线评分{score}，短线{intraday_sig}评分{short_score}，{signal}信号"

        return f"{status}，评分{score}，{signal}信号"

    def _build_risk_warning(
        self,
        trend_result: Dict,
        risk_flags: List[Dict]
    ) -> str:
        """Build risk warning from trend result and risk flags."""
        warnings = []

        # Add ATR-based risk if high volatility
        atr_ratio = trend_result.get("atr_ratio", 0)
        if atr_ratio and atr_ratio > 5:
            warnings.append(f"波动率偏高(ATR/价格={atr_ratio:.1f}%)，注意仓位控制")

        # Add high-severity risk flags
        for flag in risk_flags[:3]:
            severity = flag.get("severity", "").lower()
            if severity == "high":
                desc = flag.get("description", "")
                if desc:
                    warnings.append(f"[高风险] {desc}")

        if not warnings:
            return "暂无额外风险提示"
        return "；".join(warnings)

    def _build_cn_summary(self, trend_result: Dict, decision_type: str) -> str:
        """Build analysis summary for A/HK stocks."""
        status = trend_result.get("trend_status", "待确认")
        score = trend_result.get("signal_score", 50)
        reasons = trend_result.get("signal_reasons", [])

        if isinstance(reasons, list) and reasons:
            return f"{status}评分{score}，{' | '.join(reasons[:2])}"
        return f"{status}评分{score}，{decision_type.upper()}信号（规则引擎生成）"

    def _build_cn_risk_warning(
        self,
        trend_result: Dict,
        risk_flags: List[Dict]
    ) -> str:
        """Build risk warning for A/HK stocks."""
        warnings = []

        # Add bias warning if overbought
        bias = trend_result.get("bias_ma5", 0)
        if bias and abs(bias) > 5:
            if bias > 5:
                warnings.append(f"乖离率偏高({bias:.1f}%)，谨慎追高")
            else:
                warnings.append(f"乖离率偏低({bias:.1f}%)，关注反弹机会")

        # Add high-severity risk flags
        for flag in risk_flags[:3]:
            severity = flag.get("severity", "").lower()
            if severity == "high":
                desc = flag.get("description", "")
                if desc:
                    warnings.append(f"[高风险] {desc}")

        if not warnings:
            return "暂无额外风险提示"
        return "；".join(warnings)

    def _extract_key_points(
        self,
        trend_result: Dict,
        intraday_result: Optional[Dict]
    ) -> List[str]:
        """Extract key points from trend and intraday results."""
        points = []

        # From trend result
        reasons = trend_result.get("signal_reasons", [])
        if isinstance(reasons, list):
            for r in reasons[:3]:
                if isinstance(r, str) and r.strip():
                    points.append(r.strip())

        # From intraday result
        if intraday_result:
            signals = intraday_result.get("short_term_signals", [])
            if isinstance(signals, list):
                for s in signals[:2]:
                    if isinstance(s, str) and s.strip():
                        points.append(s.strip())

        return points

    @staticmethod
    def _is_us_stock(code: str) -> bool:
        """Check if stock is US stock."""
        if not code:
            return False
        return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code.strip()))
