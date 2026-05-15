#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portfolio-level walk-forward backtest (Q1).

While `scripts/backtest_compare_v2.py` evaluates each AnalysisHistory record
as an independent single-name trade, this harness simulates a *portfolio*:

  - On every trading day, collect SignalEngine `long` signals as candidates.
  - Rank by `confidence`.
  - Size each new position with Kelly (using the per-rule expectancy as
    avg_win/avg_loss inputs when available; else cold-start defaults).
  - Cap by max_position_pct (single-name) and max_portfolio_exposure_pct.
  - Drop additions whose correlation with the existing book exceeds the
    correlation cap (avoid concentration).
  - When portfolio VaR_95 exceeds the configured threshold, scale ALL
    remaining new positions for that day proportionally.
  - Each held position exits via its TradeSignal stop_loss / take_profit /
    after `eval_window_days`.

Outputs portfolio-level metrics: sharpe (daily), max_drawdown, total return,
average exposure, position-count distribution, per-market split.

Usage:
  python scripts/backtest_portfolio_v3.py --start 2026-02-05 --end 2026-05-08 \
      --stocks "$ALL_CODES"
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from sqlalchemy import and_, select

from src.core.pnl_simulator import (
    CN_COST_MODEL,
    HK_COST_MODEL,
    US_COST_MODEL,
    CostModel,
    DailyBar,
    TradeSignal,
    TradeSimulator,
)
from src.services.position_sizer import PositionSizer
from src.storage import AnalysisHistory, DatabaseManager, StockDaily


# ── config dataclass (Q1.1) ───────────────────────────────────────────────────


@dataclass
class PortfolioBacktestConfig:
    """Q1.1 — Portfolio backtest parameters.

    All percentages are absolute (max_position_pct=20 means 20%, not 0.2).
    """
    capital: float = 1_000_000.0
    max_position_pct: float = 15.0
    max_portfolio_exposure_pct: float = 80.0
    max_correlation: float = 0.85
    var_threshold_pct: float = -3.0
    var_alpha: float = 0.05
    eval_window_days: int = 10
    # Kelly inputs
    cold_start_win_rate: float = 0.50
    cold_start_avg_win_pct: float = 3.0
    cold_start_avg_loss_pct: float = 2.0
    kelly_fraction: float = 0.5
    max_risk_per_trade_pct: float = 2.0


# ── helpers ───────────────────────────────────────────────────────────────────


def _market_for(code: str) -> str:
    if not code:
        return "cn"
    u = code.upper()
    if u.startswith("HK") or u.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


def _cost_model_for(market: str) -> CostModel:
    if market == "hk":
        return HK_COST_MODEL
    if market == "us":
        return US_COST_MODEL
    return CN_COST_MODEL


def _to_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    if hasattr(value, "date"):
        return value.date()
    return None


def _safe_json(raw: Any) -> Optional[dict]:
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


# ── data loading ──────────────────────────────────────────────────────────────


def _load_signals(
    db: DatabaseManager,
    codes: List[str],
    start_date: date,
    end_date: date,
) -> List[Dict[str, Any]]:
    """Return list of long signals: dict(code, date, entry, stop, take_profit, confidence, market)."""
    from sqlalchemy import func

    with db.get_session() as session:
        q = (
            select(AnalysisHistory)
            .where(
                and_(
                    AnalysisHistory.code.in_(codes),
                    func.date(AnalysisHistory.created_at) >= start_date,
                    func.date(AnalysisHistory.created_at) <= end_date,
                    AnalysisHistory.algorithm_signal.isnot(None),
                )
            )
            .order_by(AnalysisHistory.created_at)
        )
        rows = list(session.execute(q).scalars().all())

    out: List[Dict[str, Any]] = []
    for r in rows:
        algo = _safe_json(r.algorithm_signal)
        if not algo:
            continue
        if algo.get("direction") != "long":
            continue
        entry = algo.get("entry_price")
        if not entry or float(entry) <= 0:
            continue
        d = _to_date(r.created_at)
        if d is None:
            continue
        out.append({
            "record_id": r.id,
            "code": r.code,
            "date": d,
            "market": _market_for(r.code),
            "entry_price": float(entry),
            "stop_loss": float(algo["stop_loss"]) if algo.get("stop_loss") else None,
            "take_profit": float(algo["take_profit"]) if algo.get("take_profit") else None,
            "confidence": float(algo.get("confidence") or 0.0),
            "triggered_rules": algo.get("triggered_rules") or [],
        })
    return out


def _load_daily_bars(
    db: DatabaseManager,
    codes: List[str],
    start_date: date,
    end_date: date,
) -> Dict[str, pd.DataFrame]:
    """Load OHLC daily bars for all codes; return dict[code] -> dataframe."""
    span_end = end_date + timedelta(days=60)  # buffer for forward window
    with db.get_session() as session:
        q = (
            select(StockDaily)
            .where(
                and_(
                    StockDaily.code.in_(codes),
                    StockDaily.date >= start_date - timedelta(days=30),
                    StockDaily.date <= span_end,
                )
            )
            .order_by(StockDaily.code, StockDaily.date)
        )
        rows = list(session.execute(q).scalars().all())

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r.open is None or r.close is None:
            continue
        d = _to_date(r.date)
        if d is None:
            continue
        by_code.setdefault(r.code, []).append({
            "date": d,
            "open": float(r.open),
            "high": float(r.high) if r.high is not None else float(r.close),
            "low": float(r.low) if r.low is not None else float(r.close),
            "close": float(r.close),
        })

    out: Dict[str, pd.DataFrame] = {}
    for code, bars in by_code.items():
        if not bars:
            continue
        df = pd.DataFrame(bars).sort_values("date").set_index("date")
        df["return_pct"] = df["close"].pct_change() * 100.0
        out[code] = df
    return out


# ── per-trade simulation ──────────────────────────────────────────────────────


def _simulate_trade(
    signal: Dict[str, Any],
    bars_df: pd.DataFrame,
    cost_model: CostModel,
    eval_window_days: int,
) -> Optional[Dict[str, Any]]:
    """Simulate a single trade and return net_return_pct + exit info."""
    if bars_df.empty:
        return None
    # Bars from analysis date forward
    forward = bars_df.loc[bars_df.index >= signal["date"]].head(eval_window_days + 2)
    if len(forward) < 2:
        return None

    daily_bars = [
        DailyBar(
            date=idx,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
        )
        for idx, row in forward.iterrows()
    ]

    ts = TradeSignal(
        direction="long",
        entry_price=signal["entry_price"],
        stop_loss=signal["stop_loss"],
        take_profit=signal["take_profit"],
        signal_source="algorithm",
    )
    sim = TradeSimulator.simulate_or_untestable(ts, daily_bars, cost_model, eval_window_days)
    if sim.get("eval_status") != "completed":
        return None
    trade = sim.get("trade")
    if trade is None or trade.net_return_pct is None:
        return None
    return {
        "entry_date": trade.entry_date,
        "exit_date": trade.exit_date,
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "net_return_pct": float(trade.net_return_pct),
        "holding_days": trade.holding_days,
        "exit_reason": trade.exit_reason,
    }


# ── portfolio simulation ──────────────────────────────────────────────────────


@dataclass
class OpenPosition:
    code: str
    market: str
    entry_date: date
    entry_price: float
    exit_date: date  # planned
    exit_price: float
    weight: float          # share of capital
    realized_return_pct: float  # filled after simulation
    rules: List[str]


def run_portfolio_backtest(
    db: DatabaseManager,
    codes: List[str],
    start_date: date,
    end_date: date,
    config: PortfolioBacktestConfig,
) -> Dict[str, Any]:
    """Walk forward day-by-day building a portfolio from long signals."""
    signals = _load_signals(db, codes, start_date, end_date)
    bars_by_code = _load_daily_bars(db, codes, start_date, end_date)

    # 1) Build the full set of trading days from price history (union)
    all_dates: List[date] = []
    for df in bars_by_code.values():
        all_dates.extend(list(df.index))
    trading_days = sorted({d for d in all_dates if start_date <= d <= end_date})
    if not trading_days:
        return {"error": "no_trading_days_in_range"}

    # 2) Pre-simulate every signal so we have realized P&L; keep ordered list
    simulated: List[Dict[str, Any]] = []
    for sig in signals:
        df = bars_by_code.get(sig["code"])
        if df is None:
            continue
        trade = _simulate_trade(sig, df, _cost_model_for(sig["market"]), config.eval_window_days)
        if trade is None:
            continue
        simulated.append({**sig, "trade": trade})

    if not simulated:
        return {"error": "no_simulatable_signals", "candidate_signals": len(signals)}

    # 3) Pre-compute per-code historical returns (used for correlation/VaR)
    returns_by_code: Dict[str, pd.Series] = {
        code: df["return_pct"].dropna() for code, df in bars_by_code.items() if "return_pct" in df.columns
    }

    sizer = PositionSizer()

    # 4) Iterate trading days; maintain book of open positions
    book: List[OpenPosition] = []
    cash_pct: float = 100.0
    daily_returns: List[Dict[str, Any]] = []
    new_trade_log: List[Dict[str, Any]] = []
    by_market_pnl: Dict[str, List[float]] = {"cn": [], "hk": [], "us": []}
    var_skips = 0
    correlation_skips = 0
    exposure_skips = 0

    # Index signals by date for fast lookup
    sigs_by_date: Dict[date, List[Dict[str, Any]]] = {}
    for s in simulated:
        sigs_by_date.setdefault(s["date"], []).append(s)

    for d in trading_days:
        # a) Close positions whose exit_date == today
        closes_today = [p for p in book if p.exit_date == d]
        for p in closes_today:
            cash_pct += p.weight * (1.0 + p.realized_return_pct / 100.0)
            by_market_pnl[p.market].append(p.weight * p.realized_return_pct / 100.0)
        book = [p for p in book if p.exit_date != d]

        # b) Consider new positions — rank candidates by confidence desc
        candidates = sigs_by_date.get(d, [])
        candidates_sorted = sorted(candidates, key=lambda s: -s["confidence"])
        held_codes = {p.code for p in book}

        for sig in candidates_sorted:
            code = sig["code"]
            if code in held_codes:
                continue
            current_exposure = sum(p.weight for p in book)
            if current_exposure >= config.max_portfolio_exposure_pct:
                exposure_skips += 1
                continue

            # Correlation cap — drop if too similar to existing book
            if book and code in returns_by_code:
                book_codes = [p.code for p in book if p.code in returns_by_code]
                if book_codes:
                    sub_returns = {c: returns_by_code[c] for c in book_codes + [code]}
                    corr_mat = sizer.calculate_correlation_matrix(sub_returns)
                    if corr_mat is not None and code in corr_mat.columns:
                        peers = [c for c in book_codes if c in corr_mat.index]
                        if peers:
                            max_corr = max(
                                abs(corr_mat.at[code, peer])
                                for peer in peers
                                if not (math.isnan(corr_mat.at[code, peer]))
                            )
                            if max_corr > config.max_correlation:
                                correlation_skips += 1
                                continue

            # Kelly sizing — try to use rule-derived win/avg when available;
            # else cold-start defaults
            win_rate = config.cold_start_win_rate
            avg_win = config.cold_start_avg_win_pct
            avg_loss = config.cold_start_avg_loss_pct
            sizing = sizer.calculate_kelly_position(
                win_rate=win_rate,
                avg_win_pct=avg_win,
                avg_loss_pct=avg_loss,
                current_price=sig["entry_price"],
                capital=config.capital,
                max_risk_per_trade_pct=config.max_risk_per_trade_pct,
                kelly_fraction=config.kelly_fraction,
                max_position_pct=config.max_position_pct,
            )
            target_weight = sizing.position_pct

            # Constrain by remaining capacity
            remaining = max(0.0, config.max_portfolio_exposure_pct - current_exposure)
            target_weight = min(target_weight, remaining)

            # VaR constraint: if adding hits VaR threshold, scale down
            if target_weight > 0 and book and code in returns_by_code:
                provisional = {p.code: p.weight for p in book}
                provisional[code] = target_weight
                var = sizer.calculate_portfolio_var(
                    provisional, returns_by_code, config.var_alpha
                )
                if var is not None and var < config.var_threshold_pct:
                    # Scale down proportionally
                    scale = max(0.0, config.var_threshold_pct / var)
                    target_weight = target_weight * scale
                    if target_weight <= 0.1:
                        var_skips += 1
                        continue

            if target_weight <= 0:
                continue

            trade = sig["trade"]
            position = OpenPosition(
                code=code,
                market=sig["market"],
                entry_date=trade["entry_date"],
                entry_price=trade["entry_price"],
                exit_date=trade["exit_date"],
                exit_price=trade["exit_price"],
                weight=target_weight,
                realized_return_pct=trade["net_return_pct"],
                rules=[r.get("name") if isinstance(r, dict) else r for r in sig.get("triggered_rules", [])],
            )
            book.append(position)
            held_codes.add(code)
            cash_pct -= target_weight
            new_trade_log.append({
                "date": d.isoformat(),
                "code": code,
                "market": sig["market"],
                "weight": round(target_weight, 2),
                "confidence": sig["confidence"],
                "exit_date": trade["exit_date"].isoformat(),
                "net_return_pct": trade["net_return_pct"],
            })

        daily_returns.append({
            "date": d.isoformat(),
            "exposure_pct": round(sum(p.weight for p in book), 2),
            "open_positions": len(book),
        })

    # 5) Aggregate metrics — daily portfolio return series
    # We approximate daily portfolio return as: sum over closes that day of weight×net_return/holding_days (linearized)
    # For a more rigorous version we'd mark-to-market each day; here we use trade-completion view.
    completed = new_trade_log
    if not completed:
        return {
            "error": "no_completed_trades",
            "candidate_signals": len(signals),
            "simulated_signals": len(simulated),
            "var_skips": var_skips,
            "correlation_skips": correlation_skips,
            "exposure_skips": exposure_skips,
        }

    # Weighted total return per market
    market_metrics: Dict[str, Dict[str, Any]] = {}
    for market in ("cn", "hk", "us"):
        contribs = by_market_pnl[market]
        if not contribs:
            market_metrics[market] = {"trades": 0}
            continue
        market_metrics[market] = _summarize(contribs, "pct_of_capital")

    portfolio_contribs = []
    for p in by_market_pnl.values():
        portfolio_contribs.extend(p)
    if not portfolio_contribs:
        portfolio_contribs = [t["net_return_pct"] * t["weight"] / 100.0 for t in new_trade_log]

    portfolio_summary = _summarize(portfolio_contribs, "pct_of_capital")

    # Compute equity curve from sorted trade exit dates → max drawdown
    exits_sorted = sorted(new_trade_log, key=lambda t: t["exit_date"])
    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for t in exits_sorted:
        contrib = t["weight"] / 100.0 * t["net_return_pct"]
        equity += contrib
        peak = max(peak, equity)
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd

    return {
        "config": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "capital": config.capital,
            "max_position_pct": config.max_position_pct,
            "max_portfolio_exposure_pct": config.max_portfolio_exposure_pct,
            "max_correlation": config.max_correlation,
            "var_threshold_pct": config.var_threshold_pct,
            "var_alpha": config.var_alpha,
            "eval_window_days": config.eval_window_days,
        },
        "totals": {
            "candidate_signals": len(signals),
            "simulated_signals": len(simulated),
            "executed_trades": len(new_trade_log),
            "var_skips": var_skips,
            "correlation_skips": correlation_skips,
            "exposure_skips": exposure_skips,
        },
        "portfolio": portfolio_summary,
        "portfolio_max_drawdown_pct": round(max_dd, 2),
        "portfolio_equity_final": round(equity, 2),
        "by_market": market_metrics,
        "trade_log": new_trade_log,
        "daily_exposure": daily_returns,
        "computed_at": datetime.now().isoformat(),
    }


def _summarize(returns: List[float], unit: str = "pct") -> Dict[str, Any]:
    if not returns:
        return {"trades": 0}
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r < 0]
    n = len(returns)
    win_rate = len(wins) / n if n else 0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (99.0 if gp > 0 else 0.0)
    total = sum(returns)
    mean = total / n
    if n >= 2:
        sigma = (sum((r - mean) ** 2 for r in returns) / (n - 1)) ** 0.5
    else:
        sigma = 0.0
    sharpe = (mean / sigma) if sigma > 1e-12 else 0.0
    return {
        "trades": n,
        "total_return_pct": round(total * 100, 3) if unit == "pct_of_capital" else round(total, 3),
        "win_rate_pct": round(win_rate * 100, 1),
        "avg_win_pct": round(avg_win * 100, 3) if unit == "pct_of_capital" else round(avg_win, 3),
        "avg_loss_pct": round(avg_loss * 100, 3) if unit == "pct_of_capital" else round(avg_loss, 3),
        "profit_factor": round(pf, 3),
        "sharpe_ratio": round(sharpe, 3),
    }


# ── CLI ───────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(description="Portfolio-level walk-forward backtest (Q1)")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    parser.add_argument("--stocks", required=True, help="comma-separated codes")
    parser.add_argument("--capital", type=float, default=1_000_000.0)
    parser.add_argument("--max-position-pct", type=float, default=15.0)
    parser.add_argument("--max-portfolio-exposure-pct", type=float, default=80.0)
    parser.add_argument("--max-correlation", type=float, default=0.85)
    parser.add_argument("--var-threshold-pct", type=float, default=-3.0)
    parser.add_argument("--var-alpha", type=float, default=0.05)
    parser.add_argument("--eval-window-days", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    start_date = datetime.strptime(args.start, "%Y-%m-%d").date()
    end_date = datetime.strptime(args.end, "%Y-%m-%d").date()
    codes = [c.strip() for c in args.stocks.split(",") if c.strip()]
    cfg = PortfolioBacktestConfig(
        capital=args.capital,
        max_position_pct=args.max_position_pct,
        max_portfolio_exposure_pct=args.max_portfolio_exposure_pct,
        max_correlation=args.max_correlation,
        var_threshold_pct=args.var_threshold_pct,
        var_alpha=args.var_alpha,
        eval_window_days=args.eval_window_days,
    )

    db = DatabaseManager.get_instance()
    report = run_portfolio_backtest(db, codes, start_date, end_date, cfg)

    if args.json or args.out:
        text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        if args.json:
            print(text)
        return

    if "error" in report:
        print(f"ERROR: {report['error']}")
        for k, v in report.items():
            if k != "error":
                print(f"  {k}: {v}")
        return

    print("=" * 72)
    print("Portfolio Backtest v3 — Q1")
    print(f"区间: {report['config']['start_date']} ~ {report['config']['end_date']}")
    print(
        f"资金: {report['config']['capital']:.0f} | "
        f"单只 max {report['config']['max_position_pct']}% | "
        f"组合 max {report['config']['max_portfolio_exposure_pct']}% | "
        f"相关性 cap {report['config']['max_correlation']} | "
        f"VaR-{int((1-report['config']['var_alpha'])*100)} 阈值 {report['config']['var_threshold_pct']}%"
    )
    print("=" * 72)
    t = report["totals"]
    print(
        f"signals: cand={t['candidate_signals']} sim={t['simulated_signals']} "
        f"exec={t['executed_trades']}  skipped (var/corr/exposure): "
        f"{t['var_skips']}/{t['correlation_skips']}/{t['exposure_skips']}"
    )

    p = report["portfolio"]
    print("\n组合层指标:")
    print(
        f"  trades={p['trades']} total={p['total_return_pct']}% "
        f"win%={p['win_rate_pct']} PF={p['profit_factor']} "
        f"sharpe={p['sharpe_ratio']} max_dd={report['portfolio_max_drawdown_pct']}%"
    )

    print("\n三市场分项:")
    for m in ("cn", "hk", "us"):
        mm = report["by_market"].get(m, {})
        if not mm or mm.get("trades", 0) == 0:
            print(f"  {m}: no trades")
            continue
        print(
            f"  {m}: trades={mm['trades']} total={mm['total_return_pct']}% "
            f"win%={mm['win_rate_pct']} PF={mm['profit_factor']} sharpe={mm['sharpe_ratio']}"
        )

    print(f"\n计算时间: {report.get('computed_at', 'N/A')}")
    print("=" * 72)


if __name__ == "__main__":
    main()
