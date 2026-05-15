# -*- coding: utf-8 -*-
"""P&L trade simulator — replaces keyword-based direction inference.

This module is DB-agnostic and operates on plain dataclasses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence


@dataclass(frozen=True)
class CostModel:
    """Transaction cost model per market convention."""
    commission_rate: float        # Commission per side (e.g. 0.00025 for A-share)
    stamp_duty_rate: float        # Stamp duty (sell only; 0.0005 for A-share)
    slippage_bps: float           # Slippage in basis points
    min_commission: float = 5.0   # Minimum commission (common for A-share)
    trade_notional: float = 10000.0  # Notional used for percentage-based simulation


# Default cost models per market
CN_COST_MODEL = CostModel(
    commission_rate=0.00025,
    stamp_duty_rate=0.0005,
    slippage_bps=5.0,
    min_commission=5.0,
)

US_COST_MODEL = CostModel(
    commission_rate=0.0,
    stamp_duty_rate=0.0,
    slippage_bps=2.0,
    min_commission=0.0,
)

HK_COST_MODEL = CostModel(
    commission_rate=0.0003,
    stamp_duty_rate=0.001,
    slippage_bps=5.0,
    min_commission=0.0,
)


@dataclass(frozen=True)
class TradeSignal:
    """Normalized trade signal produced by the analysis pipeline."""
    direction: str                          # "long" / "short" / "cash"
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    position_pct: Optional[float] = None    # Suggested position size (0-1)
    signal_source: str = "llm"              # "algorithm" / "llm" / "hybrid"
    confidence: Optional[float] = None
    triggered_rules: Optional[List[Dict[str, Any]]] = None  # rules that fired (SignalEngine)
    # P0-4 — Decoupled breakout entry (swing high + 0.3×ATR), independent of entry_price/stop_loss.
    breakout_price: Optional[float] = None


@dataclass(frozen=True)
class SimulatedTrade:
    """Complete P&L path for a single trade simulation."""

    # Entry
    entry_date: date
    entry_price: float

    # Exit
    exit_date: date
    exit_price: float
    exit_reason: str            # "stop_loss" / "take_profit" / "time_exit" / "untestable"

    # Path metrics
    max_adverse_excursion: float    # Max adverse excursion (lowest - entry) as percentage
    max_favorable_excursion: float  # Max favorable excursion (highest - entry) as percentage
    path_low: float
    path_high: float
    holding_days: int

    # Returns
    gross_return_pct: float         # Gross return (no costs)
    net_return_pct: float           # Net return (after commission + stamp duty + slippage)
    total_cost_pct: float           # Total cost as percentage of entry


@dataclass(frozen=True)
class DailyBar:
    """A single daily OHLC bar used for simulation."""
    date: date
    open: float
    high: float
    low: float
    close: float


class TradeSimulator:
    """Simulate a trade from signal to exit using daily bar data.

    Key design decisions:
    - Entry at NEXT day's open to eliminate look-ahead bias
    - Stop-loss checked against bar.low, take-profit against bar.high
    - Ambiguous intraday ordering: assume stop-loss takes priority (conservative)
    - All samples counted (including untestable), never excluded from statistics
    """

    @classmethod
    def simulate(
        cls,
        signal: TradeSignal,
        bars: List[DailyBar],
        cost_model: CostModel,
        eval_window_days: int = 10,
    ) -> Optional[SimulatedTrade]:
        """Execute a single trade simulation.

        Args:
            signal: TradeSignal produced by analysis
            bars: Daily bar sequence starting from analysis date (index 0 = analysis day)
            cost_model: Market-specific cost parameters
            eval_window_days: Maximum holding period in trading days

        Returns:
            SimulatedTrade if the trade is executable, None if untestable
        """
        if signal.direction != "long":
            return None

        # Need at least 2 bars: analysis day + entry day
        if len(bars) < 2:
            return None

        if bars[1].open is None or bars[1].open <= 0:
            return None

        entry_bar = bars[1]
        entry_price = entry_bar.open
        entry_date = entry_bar.date

        # Window bars for path tracking (from entry day onward, up to eval_window_days)
        window_bars = bars[1:1 + eval_window_days]
        if not window_bars:
            return None

        path_low = min(b.low for b in window_bars if b.low is not None)
        path_high = max(b.high for b in window_bars if b.high is not None)

        # Simulate exit
        exit_price: Optional[float] = None
        exit_date_val: date = window_bars[-1].date
        exit_reason = "time_exit"
        holding_days = len(window_bars)

        for i, bar in enumerate(window_bars, start=1):
            # Stop-loss check: use bar.low
            if signal.stop_loss is not None and bar.low is not None and bar.low <= signal.stop_loss:
                exit_price = signal.stop_loss
                exit_date_val = bar.date
                exit_reason = "stop_loss"
                holding_days = i
                break

            # Take-profit check: use bar.high
            if signal.take_profit is not None and bar.high is not None and bar.high >= signal.take_profit:
                exit_price = signal.take_profit
                exit_date_val = bar.date
                exit_reason = "take_profit"
                holding_days = i
                break

        # If neither triggered, exit at last bar's close
        if exit_price is None:
            exit_price = window_bars[-1].close
            if exit_price is None:
                exit_price = entry_price

        # Calculate gross return
        gross_return_pct = (exit_price - entry_price) / entry_price * 100

        # Calculate costs from order notional rather than per-share prices.
        entry_notional = max(float(cost_model.trade_notional), entry_price)
        quantity = entry_notional / entry_price
        exit_notional = exit_price * quantity
        buy_cost = max(
            entry_notional * cost_model.commission_rate,
            cost_model.min_commission,
        )
        sell_cost = max(
            exit_notional * cost_model.commission_rate,
            cost_model.min_commission,
        )
        stamp_duty = exit_notional * cost_model.stamp_duty_rate
        slippage_total = (entry_notional + exit_notional) * cost_model.slippage_bps / 10000

        total_cost = buy_cost + sell_cost + stamp_duty + slippage_total
        total_cost_pct = total_cost / entry_notional * 100

        net_return_pct = gross_return_pct - total_cost_pct

        # Path excursions (relative to entry price)
        max_adverse_excursion = (path_low - entry_price) / entry_price * 100
        max_favorable_excursion = (path_high - entry_price) / entry_price * 100

        return SimulatedTrade(
            entry_date=entry_date,
            entry_price=entry_price,
            exit_date=exit_date_val,
            exit_price=exit_price,
            exit_reason=exit_reason,
            max_adverse_excursion=max_adverse_excursion,
            max_favorable_excursion=max_favorable_excursion,
            path_low=path_low,
            path_high=path_high,
            holding_days=holding_days,
            gross_return_pct=round(gross_return_pct, 4),
            net_return_pct=round(net_return_pct, 4),
            total_cost_pct=round(total_cost_pct, 4),
        )

    @classmethod
    def simulate_or_untestable(
        cls,
        signal: Optional[TradeSignal],
        bars: List[DailyBar],
        cost_model: CostModel,
        eval_window_days: int = 10,
    ) -> dict:
        """Simulate a trade, returning untestable marker when signal/bars are insufficient.

        Unlike simulate(), this always returns a result dict — untestable samples
        are counted in statistics rather than excluded.
        """
        if signal is None or signal.direction == "cash":
            return {
                "eval_status": "untestable",
                "eval_reason": "no_signal" if signal is None else "cash_signal",
            }

        if len(bars) < 2:
            return {
                "eval_status": "untestable",
                "eval_reason": "insufficient_bars",
            }

        trade = cls.simulate(signal, bars, cost_model, eval_window_days)
        if trade is None:
            return {
                "eval_status": "untestable",
                "eval_reason": "simulation_failed",
            }

        return {
            "eval_status": "completed",
            "trade": trade,
        }
