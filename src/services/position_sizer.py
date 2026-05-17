# -*- coding: utf-8 -*-
"""仓位管理系统 — 凯利公式 + ATR 动态止损 (T-019).

用凯利公式替代 LLM 主观仓位判断，用 ATR 动态止损替代固定点位止损。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)


# P0-3 (M6): if fewer than this many *completed* historical trades back the
# Kelly inputs, the resolver labels the result as a "cold_start" so the
# downstream pipeline / report layer can switch to a conservative fixed
# allocation instead of a noisy Kelly fraction. The threshold matches the
# default value of `min_samples` so a `resolve_kelly_inputs(...)` call
# without an explicit override behaves the same as before.
MIN_KELLY_SAMPLE_COUNT = 20

# Conservative position pct returned alongside the cold-start label.
# Downstream consumers MAY use this directly when they want to honor the
# cold-start downgrade (M6 plan §2.3); it is intentionally additive so
# existing callers that ignore the field keep working unchanged.
COLD_START_POSITION_PCT = 2.0


@dataclass(frozen=True)
class PositionSizing:
    """凯利公式仓位计算结果."""
    kelly_fraction: float
    raw_kelly_pct: float
    position_pct: float
    risk_per_trade_pct: float
    max_shares: int
    inputs: Dict[str, Any]


@dataclass(frozen=True)
class ATRLevels:
    """ATR 动态止损/止盈价位."""
    stop_loss: float
    take_profit: float
    atr_value: float
    atr_multiplier_stop: float
    atr_multiplier_tp: float
    swing_low: Optional[float] = None
    swing_high: Optional[float] = None


@dataclass(frozen=True)
class CorrCheck:
    """组合相关性检查结果."""
    correlation_warning: bool = False
    overconcentration_warning: bool = False
    same_sector_count: int = 0
    message: str = ""


class PositionSizer:
    """仓位计算器 — 凯利公式 + ATR 动态止损 + 组合风控."""

    def __init__(self, config=None):
        self.config = config
        self._enabled = getattr(config, "enabled", True) if config else True

    # ── public API ───────────────────────────────────────────────────────

    def calculate_kelly_position(
        self,
        win_rate: float,
        avg_win_pct: float,
        avg_loss_pct: float,
        current_price: float = 100.0,
        capital: float = 100000.0,
        max_risk_per_trade_pct: float = 2.0,
        kelly_fraction: float = 0.5,
        max_position_pct: float = 25.0,
    ) -> PositionSizing:
        """凯利公式仓位计算.

        f* = (p * W - (1-p) * L) / (W * L)
        """

        loss_pct = abs(avg_loss_pct) if avg_loss_pct != 0 else 2.0
        if avg_win_pct <= 0:
            avg_win_pct = 1.0

        p = max(0.01, min(0.99, win_rate))
        raw_kelly = (p * avg_win_pct - (1.0 - p) * loss_pct) / (avg_win_pct * loss_pct)
        raw_kelly_pct = raw_kelly * 100.0

        kelly_position_pct = raw_kelly_pct * kelly_fraction

        risk_based_cap = (max_risk_per_trade_pct / loss_pct) * 100.0

        position_pct = min(kelly_position_pct, risk_based_cap, max_position_pct)
        position_pct = max(0.0, position_pct)

        risk_per_trade_pct = (position_pct / 100.0) * loss_pct

        if current_price > 0:
            max_shares = int((capital * position_pct / 100.0) / current_price)
        else:
            max_shares = 0

        return PositionSizing(
            kelly_fraction=kelly_fraction,
            raw_kelly_pct=round(raw_kelly_pct, 2),
            position_pct=round(position_pct, 2),
            risk_per_trade_pct=round(risk_per_trade_pct, 2),
            max_shares=max_shares,
            inputs={
                "win_rate": win_rate,
                "avg_win_pct": avg_win_pct,
                "avg_loss_pct": loss_pct,
                "max_risk_per_trade_pct": max_risk_per_trade_pct,
                "max_position_pct": max_position_pct,
                "current_price": current_price,
                "capital": capital,
            },
        )

    @staticmethod
    def calculate_atr_stop_loss(
        df: pd.DataFrame,
        atr_period: int = 14,
        atr_multiplier: float = 2.0,
    ) -> Optional[ATRLevels]:
        """计算 ATR 动态止损和止盈价位.

        止损 = 当前收盘价 - ATR × multiplier
        止盈 = 当前收盘价 + ATR × 3.0
        止损与最近 swing low 比较，取更低的。
        """
        if df is None or df.empty or len(df) < atr_period + 1:
            return None

        close = df["close"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        current_close = close.iloc[-1]

        atr = PositionSizer._compute_atr(high, low, close, atr_period)
        if atr is None or atr <= 0:
            return None

        stop_loss = current_close - atr * atr_multiplier
        take_profit = current_close + atr * 3.0

        swing_low = PositionSizer._find_swing_low(low, lookback=20)
        if swing_low is not None and stop_loss > swing_low:
            stop_loss = swing_low

        return ATRLevels(
            stop_loss=round(stop_loss, 2),
            take_profit=round(take_profit, 2),
            atr_value=round(atr, 4),
            atr_multiplier_stop=atr_multiplier,
            atr_multiplier_tp=3.0,
            swing_low=round(swing_low, 2) if swing_low else None,
        )

    @staticmethod
    def check_portfolio_correlation(
        stock_code: str,
        stock_sector: str,
        existing_positions: List[str],
        existing_sectors: List[str],
        max_same_sector: int = 3,
    ) -> CorrCheck:
        """检查组合集中度风险."""
        same_sector = sum(1 for s in existing_sectors if s == stock_sector)

        if same_sector >= max_same_sector:
            return CorrCheck(
                correlation_warning=True,
                overconcentration_warning=True,
                same_sector_count=same_sector,
                message=(
                    f"同板块已有 {same_sector} 只持仓（≥{max_same_sector}），"
                    f"建议降低仓位或等待板块内持仓减少后再入场"
                ),
            )

        if same_sector > 0:
            return CorrCheck(
                correlation_warning=True,
                overconcentration_warning=False,
                same_sector_count=same_sector,
                message=(
                    f"同板块已有 {same_sector} 只持仓，注意集中度风险"
                ),
            )

        return CorrCheck()

    @staticmethod
    def resolve_kelly_inputs(
        backtest_summary: Optional[Dict[str, Any]],
        default_win_rate: float = 0.50,
        default_avg_win_pct: float = 3.0,
        default_avg_loss_pct: float = 2.0,
        min_samples: int = MIN_KELLY_SAMPLE_COUNT,
    ) -> Dict[str, Any]:
        """从回测摘要解析凯利输入，样本不足时与默认值平滑混合.

        P0-3: 返回值现在追加 ``kelly_sample_status`` / ``kelly_sample_count``
        / ``kelly_reason`` / ``cold_start_position_pct`` 四个键，便于上游
        pipeline 与报告层在样本不足时降级到固定保守仓位（不删改原有字段）.
        """
        if backtest_summary is None:
            return {
                "win_rate": default_win_rate,
                "avg_win_pct": default_avg_win_pct,
                "avg_loss_pct": default_avg_loss_pct,
                "sample_count": 0,
                "blend_factor": 0.0,
                "kelly_sample_status": "cold_start",
                "kelly_sample_count": 0,
                "kelly_reason": "no_backtest_summary",
                "cold_start_position_pct": COLD_START_POSITION_PCT,
            }

        completed = backtest_summary.get("completed_count", 0) or 0

        bt_win_rate = backtest_summary.get("win_rate_pct")
        if bt_win_rate is not None:
            bt_win_rate = float(bt_win_rate) / 100.0
        else:
            ratio = backtest_summary.get("win_rate")
            bt_win_rate = float(ratio) if ratio is not None else None

        profitable = backtest_summary.get("profitable_count", 0) or 0
        if bt_win_rate is None and completed > 0:
            bt_win_rate = profitable / completed

        bt_avg_win = backtest_summary.get("avg_win_pct")
        bt_avg_loss = backtest_summary.get("avg_loss_pct")

        if completed < min_samples:
            blend = completed / max(min_samples, 1)
            wr = (
                default_win_rate * (1.0 - blend) + (bt_win_rate or default_win_rate) * blend
                if bt_win_rate is not None
                else default_win_rate
            )
            aw = (
                default_avg_win_pct * (1.0 - blend) + (bt_avg_win or default_avg_win_pct) * blend
                if bt_avg_win is not None
                else default_avg_win_pct
            )
            al = (
                default_avg_loss_pct * (1.0 - blend) + 2.0 * blend
                if bt_avg_loss is None
                else default_avg_loss_pct * (1.0 - blend) + float(bt_avg_loss) * blend
            )
            return {
                "win_rate": round(wr, 4),
                "avg_win_pct": round(aw, 2),
                "avg_loss_pct": round(al, 2),
                "sample_count": completed,
                "blend_factor": round(blend, 4),
                "kelly_sample_status": "cold_start",
                "kelly_sample_count": completed,
                "kelly_reason": (
                    f"sample_insufficient_{completed}_lt_{min_samples}"
                ),
                "cold_start_position_pct": COLD_START_POSITION_PCT,
            }

        return {
            "win_rate": bt_win_rate if bt_win_rate is not None else default_win_rate,
            "avg_win_pct": float(bt_avg_win) if bt_avg_win is not None else default_avg_win_pct,
            "avg_loss_pct": float(bt_avg_loss) if bt_avg_loss is not None else default_avg_loss_pct,
            "sample_count": completed,
            "blend_factor": 1.0,
            "kelly_sample_status": "data_driven",
            "kelly_sample_count": completed,
            "kelly_reason": f"sample_sufficient_{completed}_gte_{min_samples}",
            "cold_start_position_pct": None,
        }

    # ── internal helpers ──────────────────────────────────────────────────

    @staticmethod
    def _compute_atr(high, low, close, period: int = 14) -> Optional[float]:
        """Compute ATR(period) from OHLC series."""
        if len(close) < period + 1:
            return None

        prev_close = close.shift(1)
        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

        atr = tr.rolling(window=period).mean().iloc[-1]
        return float(atr) if pd.notna(atr) and atr > 0 else None

    @staticmethod
    def _find_swing_low(low_series, lookback: int = 20) -> Optional[float]:
        """Find the lowest low in the recent lookback window."""
        if len(low_series) < lookback:
            return None
        window = low_series.iloc[-lookback:-1]
        if window.empty:
            return None
        return float(window.min())

    # ── P4 — 组合层风险 (correlation matrix + VaR/CVaR) ──────────────────

    @staticmethod
    def calculate_correlation_matrix(
        returns_by_code: Dict[str, "pd.Series"],
    ) -> Optional["pd.DataFrame"]:
        """Compute pairwise Pearson correlation across multiple stock return series.

        Args:
            returns_by_code: {code: pd.Series of daily returns (pct)}.
                Series must share a date index. Codes with fewer than 10
                observations are dropped to avoid spurious correlations.

        Returns:
            DataFrame with codes on both axes; None if fewer than 2 codes
            have usable data.
        """
        if not returns_by_code or len(returns_by_code) < 2:
            return None
        valid = {k: v.dropna() for k, v in returns_by_code.items() if len(v.dropna()) >= 10}
        if len(valid) < 2:
            return None
        df = pd.DataFrame(valid)
        if df.empty:
            return None
        return df.corr(method="pearson")

    @staticmethod
    def calculate_portfolio_var(
        weights: Dict[str, float],
        returns_by_code: Dict[str, "pd.Series"],
        alpha: float = 0.05,
    ) -> Optional[float]:
        """Historical Value-at-Risk at confidence (1-alpha).

        Returns the α-quantile of the weighted portfolio return distribution.
        Negative value = expected loss. Returns None if inputs insufficient.

        Args:
            weights: portfolio weights per code (need not sum to 1; will be normalised).
            returns_by_code: per-code historical daily returns.
            alpha: tail probability (0.05 = 95% confidence VaR).
        """
        if not weights or not returns_by_code or alpha <= 0 or alpha >= 1:
            return None
        common_codes = [c for c in weights if c in returns_by_code]
        if not common_codes:
            return None
        total = sum(abs(weights[c]) for c in common_codes)
        if total <= 0:
            return None
        norm_w = {c: weights[c] / total for c in common_codes}

        # Align series on dates
        df = pd.DataFrame({c: returns_by_code[c] for c in common_codes}).dropna()
        if df.empty or len(df) < 20:
            return None
        weighted = sum(df[c] * norm_w[c] for c in common_codes)
        try:
            return float(weighted.quantile(alpha))
        except (ValueError, TypeError):
            return None

    @staticmethod
    def calculate_portfolio_cvar(
        weights: Dict[str, float],
        returns_by_code: Dict[str, "pd.Series"],
        alpha: float = 0.05,
    ) -> Optional[float]:
        """Conditional VaR (expected shortfall) — average of returns below VaR.

        CVaR is always ≤ VaR (more conservative); both negative for losses.
        """
        if not weights or not returns_by_code or alpha <= 0 or alpha >= 1:
            return None
        common_codes = [c for c in weights if c in returns_by_code]
        if not common_codes:
            return None
        total = sum(abs(weights[c]) for c in common_codes)
        if total <= 0:
            return None
        norm_w = {c: weights[c] / total for c in common_codes}

        df = pd.DataFrame({c: returns_by_code[c] for c in common_codes}).dropna()
        if df.empty or len(df) < 20:
            return None
        weighted = sum(df[c] * norm_w[c] for c in common_codes)
        try:
            var_threshold = float(weighted.quantile(alpha))
        except (ValueError, TypeError):
            return None
        tail = weighted[weighted <= var_threshold]
        if tail.empty:
            return var_threshold
        return float(tail.mean())
