#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0-4 regression — run SignalEngine end-to-end on real data and verify that
breakout_price, stop_loss and take_profit are produced by independent operators.

Usage:
    python scripts/regression_p0_4_levels.py
    python scripts/regression_p0_4_levels.py --stocks NVDA,MU,MRAM,AAPL --days 90

Checks (per stock):
  - stop_loss < entry_price
  - breakout_price != stop_loss (P0-4 hard rule)
  - take_profit > entry_price (when present)
  - validate_levels result matches expectations
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from src.services.signal_engine import (  # noqa: E402
    SignalContext,
    SignalEngine,
    validate_levels,
)


DEFAULT_STOCKS = ["NVDA", "MU", "MRAM", "AMD", "AAPL", "TSLA", "WDC", "SNDK"]


def _load_history(code: str, days: int) -> Optional[pd.DataFrame]:
    """Load OHLCV history for a single ticker from the DSA database."""
    from src.storage import DatabaseManager
    from src.services.history_loader import get_frozen_target_date
    from src.core.trading_calendar import get_market_now
    from src.market_context import detect_market

    db = DatabaseManager.get_instance()
    market = detect_market(code)
    end_date = get_frozen_target_date() or get_market_now(market).date()
    start_date = end_date - timedelta(days=days)
    bars = db.get_data_range(code, start_date, end_date)
    if not bars:
        return None
    df = pd.DataFrame([b.to_dict() for b in bars])
    if df.empty:
        return None
    return df.sort_values("date", ascending=True).reset_index(drop=True)


def _build_trend_dict(code: str, df: pd.DataFrame) -> Dict[str, Any]:
    """Run the same trend analyzer the live pipeline uses, return its dict."""
    from src.stock_analyzer import StockTrendAnalyzer, USStockMomentumAnalyzer
    from data_provider.us_index_mapping import is_us_stock_code

    if is_us_stock_code(code):
        result = USStockMomentumAnalyzer().analyze(df, code)
    else:
        result = StockTrendAnalyzer().analyze(df, code)
    trend_dict = result.to_dict() if hasattr(result, "to_dict") else {}
    # Inject swing_high / resistance hints the same way pipeline.py does.
    try:
        if "high" in df.columns:
            swing_high = float(df["high"].iloc[-20:].max())
            if swing_high > 0:
                trend_dict.setdefault("swing_high", swing_high)
                trend_dict.setdefault("recent_high", swing_high)
    except Exception:
        pass
    try:
        resistance_levels = getattr(result, "resistance_levels", None) or []
        if resistance_levels:
            trend_dict.setdefault("resistance_level", float(min(resistance_levels)))
    except Exception:
        pass
    return trend_dict


def _detect_patterns(df: pd.DataFrame) -> List[Any]:
    try:
        from src.services.pattern_detector import PatternDetector
        return PatternDetector().detect(df) or []
    except Exception:
        return []


def regress_one(code: str, days: int) -> Dict[str, Any]:
    df = _load_history(code, days=days)
    if df is None or df.empty:
        return {"code": code, "status": "no_data"}
    trend_dict = _build_trend_dict(code, df)
    patterns = _detect_patterns(df)
    from src.market_context import detect_market
    ctx = SignalContext(
        code=code,
        market=detect_market(code),
        trend_analysis=trend_dict,
        patterns=patterns,
    )
    engine = SignalEngine()
    signal = engine.generate_signal(code, ctx)
    levels = validate_levels(
        entry_price=signal.entry_price,
        stop_loss=signal.stop_loss,
        breakout_price=signal.breakout_price,
        take_profit=signal.take_profit,
    )
    # Hard regression checks
    checks: Dict[str, Any] = {}
    if signal.entry_price is not None and signal.stop_loss is not None:
        checks["stop_below_entry"] = signal.stop_loss < signal.entry_price
    if signal.entry_price is not None and signal.take_profit is not None:
        checks["target_above_entry"] = signal.take_profit > signal.entry_price
    if signal.breakout_price is not None and signal.stop_loss is not None:
        checks["breakout_neq_stop"] = (
            abs(signal.breakout_price - signal.stop_loss) > 1e-6
        )
    return {
        "code": code,
        "status": "ok",
        "direction": signal.direction,
        "entry_price": signal.entry_price,
        "stop_loss": signal.stop_loss,
        "breakout_price": signal.breakout_price,
        "take_profit": signal.take_profit,
        "swing_high": trend_dict.get("swing_high"),
        "atr": trend_dict.get("atr") or trend_dict.get("atr_14"),
        "ema21": trend_dict.get("ema21"),
        "resistance_level": trend_dict.get("resistance_level"),
        "validate_levels": levels,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="P0-4 levels regression")
    parser.add_argument("--stocks", default=",".join(DEFAULT_STOCKS))
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    codes = [c.strip().upper() for c in args.stocks.split(",") if c.strip()]
    reports = [regress_one(c, args.days) for c in codes]
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2, default=str))
    else:
        for r in reports:
            if r["status"] != "ok":
                print(f"  {r['code']}: {r['status']}")
                continue
            print(
                f"  {r['code']:6s} dir={r['direction']:5s} "
                f"entry={r['entry_price']!s:>8} "
                f"stop={r['stop_loss']!s:>8} "
                f"breakout={r['breakout_price']!s:>8} "
                f"target={r['take_profit']!s:>8} "
                f"violations={len(r['validate_levels']['violations'])}"
            )
            for v in r["validate_levels"]["violations"]:
                print(f"      ! {v}")
    # Exit 1 on any failed check or violation
    failed = 0
    for r in reports:
        if r["status"] != "ok":
            continue
        if not r["validate_levels"]["is_valid"]:
            failed += 1
        if not all(v for v in r["checks"].values()):
            failed += 1
    print(f"\n  failed_stocks={failed} / total={len(reports)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
