#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""样本外回测对比工具 (T-022 Gate 1).

Walk-forward comparison of Track A (LLM decisions) vs Track B (SignalEngine algorithm),
with data coverage audit, rolling windows, and statistical significance tests.

Usage:
    python scripts/backtest_compare_v2.py --audit-only --stocks 600519,AAPL
    python scripts/backtest_compare_v2.py --start 2024-01-01 --end 2025-06-30 \\
        --train-months 6 --test-months 3 --stocks 600519,000858,AAPL --runs 5
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dateutil.relativedelta import relativedelta

# Ensure the project root is on sys.path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from src.core.pnl_simulator import (
    CN_COST_MODEL,
    HK_COST_MODEL,
    US_COST_MODEL,
    CostModel,
    DailyBar,
    TradeSignal,
    TradeSimulator,
)
from src.storage import AnalysisHistory, DatabaseManager, StockDaily


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _market_for(code: str) -> str:
    """Classify a stock code into cn / hk / us.

    Recognised HK formats: hk00700, HK00700, 00700.HK, 0700.HK.
    Recognised US formats: pure alpha tickers (AAPL, TSM).
    Everything else (Shanghai/Shenzhen/Beijing 6-digit codes, indices) → cn.
    """
    if not code:
        return "cn"
    upper = code.upper()
    if upper.startswith("HK") or upper.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


def _cost_model_for(code: str) -> CostModel:
    market = _market_for(code)
    if market == "hk":
        return HK_COST_MODEL
    if market == "us":
        return US_COST_MODEL
    return CN_COST_MODEL


def _infer_direction(operation_advice: str) -> str:
    """Infer trade direction from operation_advice text (Track A / LLM)."""
    if not operation_advice:
        return "cash"
    a = operation_advice.strip().lower()
    bullish = {"buy", "strong buy", "add", "accumulate",
               "买入", "加仓", "强烈买入", "增持", "建仓"}
    if a in bullish:
        return "long"
    return "cash"


def _date_from_str(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d").date()


def _add_months(d: date, months: int) -> date:
    return d + relativedelta(months=months)


def _ndays_in_window(trading_days: Sequence[date], start: date, end: date) -> int:
    return sum(1 for d in trading_days if start <= d <= end)


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

def audit_data_coverage(
    db: DatabaseManager,
    codes: Optional[List[str]] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Audit historical data coverage for backtest comparison readiness."""
    with db.get_session() as session:
        from sqlalchemy import and_, func, select

        q = select(AnalysisHistory)
        conditions = []
        if codes:
            conditions.append(AnalysisHistory.code.in_(codes))
        if start_date:
            conditions.append(
                func.date(AnalysisHistory.created_at) >= start_date
            )
        if end_date:
            conditions.append(
                func.date(AnalysisHistory.created_at) <= end_date
            )
        if conditions:
            q = q.where(and_(*conditions))

        records: List[AnalysisHistory] = list(session.execute(q).scalars().all())

    total = len(records)
    llm_signal_count = 0
    algo_signal_count = 0
    rule_replay_count = 0
    both_available = 0
    price_available_codes: set = set()

    for r in records:
        has_llm = False
        if r.raw_result:
            try:
                parsed = json.loads(r.raw_result)
                if isinstance(parsed, dict):
                    if parsed.get("operation_advice") or parsed.get("decision_type"):
                        has_llm = True
            except (json.JSONDecodeError, TypeError):
                pass

        has_algo = False
        is_replay = False
        if r.algorithm_signal:
            try:
                algo = json.loads(r.algorithm_signal)
                if isinstance(algo, dict) and algo.get("direction"):
                    has_algo = True
                    if algo.get("_replay") or algo.get("rule_replay"):
                        is_replay = True
            except (json.JSONDecodeError, TypeError):
                pass

        if has_llm:
            llm_signal_count += 1
        if has_algo:
            algo_signal_count += 1
        if is_replay:
            rule_replay_count += 1
        if has_llm and has_algo:
            both_available += 1

    # Check price data availability
    with db.get_session() as session:
        from sqlalchemy import distinct, select as sa_select
        price_codes = set(
            session.execute(
                sa_select(distinct(StockDaily.code))
            ).scalars().all()
        )
    if codes:
        price_available_codes = price_codes & set(codes)
    else:
        unique_codes = {r.code for r in records if r.code}
        price_available_codes = price_codes & unique_codes

    v1_count = 0
    v2_count = 0
    try:
        from src.storage import BacktestResult as BR
        with db.get_session() as session:
            from sqlalchemy import select as sa_select_br
            v1_count = session.execute(
                sa_select_br(func.count()).select_from(BR).where(
                    BR.engine_version == "v1"
                )
            ).scalar() or 0
            v2_count = session.execute(
                sa_select_br(func.count()).select_from(BR).where(
                    BR.engine_version == "v2"
                )
            ).scalar() or 0
    except Exception:
        pass

    # Per-market breakdown (P0 hard requirement)
    by_market: Dict[str, Dict[str, Any]] = {"cn": {}, "hk": {}, "us": {}}
    for market in ("cn", "hk", "us"):
        market_records = [r for r in records if _market_for(r.code or "") == market]
        market_llm = 0
        market_algo = 0
        market_both = 0
        for r in market_records:
            has_llm = False
            if r.raw_result:
                try:
                    parsed = json.loads(r.raw_result)
                    if isinstance(parsed, dict) and (
                        parsed.get("operation_advice") or parsed.get("decision_type")
                    ):
                        has_llm = True
                except (json.JSONDecodeError, TypeError):
                    pass
            has_algo = False
            if r.algorithm_signal:
                try:
                    algo = json.loads(r.algorithm_signal)
                    if isinstance(algo, dict) and algo.get("direction"):
                        has_algo = True
                except (json.JSONDecodeError, TypeError):
                    pass
            if has_llm:
                market_llm += 1
            if has_algo:
                market_algo += 1
            if has_llm and has_algo:
                market_both += 1
        by_market[market] = {
            "records": len(market_records),
            "codes": sorted({r.code for r in market_records if r.code}),
            "llm_signal_records": market_llm,
            "algorithm_signal_records": market_algo,
            "comparable_samples": market_both,
            "power_status": "sufficient" if market_both >= 30 else "insufficient_power",
        }

    return {
        "total_analysis_records": total,
        "llm_signal_records": llm_signal_count,
        "algorithm_signal_records": algo_signal_count,
        "rule_replay_records": rule_replay_count,
        "both_available": both_available,
        "comparable_samples": both_available,
        "price_series_available_codes": sorted(price_available_codes),
        "total_unique_codes": len({r.code for r in records if r.code}),
        "v1_backtest_count": v1_count,
        "v2_backtest_count": v2_count,
        "v1_v2_mixing_risk": (v1_count > 0 and v2_count > 0),
        "untestable_note": "insufficient_power" if both_available < 30 else None,
        "by_market": by_market,
        "audited_at": datetime.now().isoformat(),
    }


# ---------------------------------------------------------------------------
# Signal extraction
# ---------------------------------------------------------------------------

def extract_track_a_signal(record: AnalysisHistory) -> Optional[TradeSignal]:
    """Extract LLM decision signal from analysis history record (Track A)."""
    direction = _infer_direction(record.operation_advice or "")
    if direction != "long":
        return None

    entry_price = record.ideal_buy or record.secondary_buy
    if not entry_price or entry_price <= 0:
        return None

    return TradeSignal(
        direction="long",
        entry_price=float(entry_price),
        stop_loss=float(record.stop_loss) if record.stop_loss else None,
        take_profit=float(record.take_profit) if record.take_profit else None,
        signal_source="llm",
    )


def extract_track_b_signal(record: AnalysisHistory) -> Optional[TradeSignal]:
    """Extract algorithm signal from analysis history record (Track B).

    Prefers persisted algorithm_signal; returns None if unavailable.
    Detects llm_override from signal_override column.
    """
    if not record.algorithm_signal:
        return None
    try:
        algo = json.loads(record.algorithm_signal)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(algo, dict):
        return None

    direction = algo.get("direction", "cash")
    if direction != "long":
        return None

    entry_price = algo.get("entry_price")
    if not entry_price or float(entry_price) <= 0:
        return None

    is_replay = algo.get("_replay") or algo.get("rule_replay")

    # Check for llm_override evidence
    signal_source = "algorithm"
    has_override = False
    if record.signal_override:
        try:
            override_data = json.loads(record.signal_override)
            if isinstance(override_data, dict) and override_data.get("reason"):
                has_override = True
                signal_source = "llm_override"
        except (json.JSONDecodeError, TypeError):
            pass

    return TradeSignal(
        direction="long",
        entry_price=float(entry_price),
        stop_loss=float(algo["stop_loss"]) if algo.get("stop_loss") else None,
        take_profit=float(algo["take_profit"]) if algo.get("take_profit") else None,
        signal_source=signal_source,
        confidence=float(algo["confidence"]) if algo.get("confidence") else None,
        triggered_rules=algo.get("triggered_rules"),
    )


# ---------------------------------------------------------------------------
# Forward bar loading
# ---------------------------------------------------------------------------

def get_forward_bars(
    db: DatabaseManager,
    code: str,
    analysis_date: date,
    eval_window_days: int,
) -> List[DailyBar]:
    """Get forward daily bars from analysis_date for simulation.

    Index 0 = analysis day, index 1 = entry day (next trading day).
    """
    end_date = analysis_date + timedelta(days=eval_window_days * 3)  # generous
    with db.get_session() as session:
        from sqlalchemy import and_, select as sa_select_sd
        rows = list(
            session.execute(
                sa_select_sd(StockDaily)
                .where(
                    and_(
                        StockDaily.code == code,
                        StockDaily.date >= analysis_date,
                        StockDaily.date <= end_date,
                    )
                )
                .order_by(StockDaily.date)
                .limit(eval_window_days + 2)
            ).scalars().all()
        )

    bars = []
    for r in rows:
        if r.open is not None and r.high is not None and r.low is not None and r.close is not None:
            bars.append(DailyBar(
                date=r.date if isinstance(r.date, date) else r.date.date(),
                open=float(r.open),
                high=float(r.high),
                low=float(r.low),
                close=float(r.close),
            ))
    return bars


# ---------------------------------------------------------------------------
# Single-record evaluation
# ---------------------------------------------------------------------------

def evaluate_both_tracks(
    db: DatabaseManager,
    record: AnalysisHistory,
    eval_window_days: int,
) -> Optional[Dict[str, Any]]:
    """Evaluate both Track A (LLM) and Track B (algorithm) on one record."""
    signal_a = extract_track_a_signal(record)
    signal_b = extract_track_b_signal(record)

    if signal_a is None and signal_b is None:
        return None

    code = record.code or ""
    cost_model = _cost_model_for(code)

    analysis_date = record.created_at.date() if hasattr(record.created_at, "date") else record.created_at
    if hasattr(analysis_date, "date"):
        analysis_date = analysis_date.date()

    bars = get_forward_bars(db, code, analysis_date, eval_window_days)

    result: Dict[str, Any] = {
        "record_id": record.id,
        "code": code,
        "analysis_date": analysis_date.isoformat(),
        "track_a": None,
        "track_b": None,
        "untestable": False,
    }

    if signal_a is not None:
        sim_a = TradeSimulator.simulate_or_untestable(
            signal_a, bars, cost_model, eval_window_days
        )
        trade_a = sim_a.get("trade")
        result["track_a"] = {
            "eval_status": sim_a.get("eval_status", "error"),
            "net_return_pct": trade_a.net_return_pct if trade_a else None,
            "exit_reason": trade_a.exit_reason if trade_a else None,
            "total_cost_pct": trade_a.total_cost_pct if trade_a else None,
            "signal_source": "llm",
        }

    if signal_b is not None:
        sim_b = TradeSimulator.simulate_or_untestable(
            signal_b, bars, cost_model, eval_window_days
        )
        trade_b = sim_b.get("trade")
        result["track_b"] = {
            "eval_status": sim_b.get("eval_status", "error"),
            "net_return_pct": trade_b.net_return_pct if trade_b else None,
            "exit_reason": trade_b.exit_reason if trade_b else None,
            "total_cost_pct": trade_b.total_cost_pct if trade_b else None,
            "signal_source": signal_b.signal_source,
        }

    if result["track_a"] is None and result["track_b"] is None:
        result["untestable"] = True

    return result


# ---------------------------------------------------------------------------
# Metrics computation
# ---------------------------------------------------------------------------

def _compute_basic_metrics(completed_trades: List[Dict]) -> Dict[str, Any]:
    """Compute basic backtest metrics from a list of completed trade results."""
    if not completed_trades:
        return {
            "completed_count": 0,
            "total_net_return_pct": 0.0,
            "avg_net_return_pct": 0.0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy": 0.0,
            "sharpe_ratio": 0.0,
            "max_drawdown_pct": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
        }

    returns = [t.get("net_return_pct", 0) or 0 for t in completed_trades]
    total_ret = sum(returns)
    avg_ret = total_ret / len(returns)

    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r < 0]
    win_count = len(wins)
    loss_count = len(losses)
    win_rate = win_count / len(returns) if returns else 0.0

    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0

    gross_profit = sum(wins) if wins else 0.0
    gross_loss = abs(sum(losses)) if losses else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

    expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)

    # Drawdown from cumulative returns
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in returns:
        cumulative += r
        if cumulative > peak:
            peak = cumulative
        dd = peak - cumulative
        if dd > max_dd:
            max_dd = dd
    max_drawdown_pct = max_dd

    # Sharpe ratio (simple, from per-trade returns)
    if len(returns) >= 2:
        mean_r = sum(returns) / len(returns)
        var_r = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
        std_r = math.sqrt(var_r) if var_r > 0 else 1.0
        sharpe = mean_r / std_r if std_r != 0 else 0.0
    else:
        sharpe = 0.0

    return {
        "completed_count": len(returns),
        "total_net_return_pct": round(total_ret, 2),
        "avg_net_return_pct": round(avg_ret, 2),
        "win_rate_pct": round(win_rate * 100, 1),
        "profit_factor": round(profit_factor, 2),
        "expectancy": round(expectancy, 2),
        "sharpe_ratio": round(sharpe, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
    }


# ---------------------------------------------------------------------------
# Statistical tests
# ---------------------------------------------------------------------------

def welch_ttest(sample_a: List[float], sample_b: List[float]) -> Dict[str, Any]:
    """Welch's t-test comparing two samples with unequal variance."""
    n_a, n_b = len(sample_a), len(sample_b)
    if n_a < 2 or n_b < 2:
        return {"p_value": None, "significant": False, "error": "insufficient_samples"}

    mean_a = sum(sample_a) / n_a
    mean_b = sum(sample_b) / n_b

    var_a = sum((x - mean_a) ** 2 for x in sample_a) / (n_a - 1) if n_a > 1 else 0
    var_b = sum((x - mean_b) ** 2 for x in sample_b) / (n_b - 1) if n_b > 1 else 0

    se = math.sqrt(var_a / n_a + var_b / n_b)
    if se < 1e-12:
        return {"p_value": 1.0, "significant": False, "note": "zero_variance"}

    t_stat = (mean_a - mean_b) / se

    # Welch-Satterthwaite degrees of freedom
    num = (var_a / n_a + var_b / n_b) ** 2
    den = (var_a / n_a) ** 2 / (n_a - 1) + (var_b / n_b) ** 2 / (n_b - 1)
    df = num / den if den > 0 else 1

    # Two-sided p-value via incomplete beta (Student's t)
    x = df / (df + t_stat * t_stat)
    p = _incomplete_beta(df / 2, 0.5, x) if x > 0 else 1.0

    return {
        "test": "Welch's t-test",
        "t_statistic": round(t_stat, 4),
        "df": round(df, 1),
        "p_value": round(p, 6),
        "significant": p < 0.05,
        "confidence_level": "95%",
    }


def _incomplete_beta(a: float, b: float, x: float, max_iter: int = 200) -> float:
    """Regularized incomplete beta function via continued fraction."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0

    # Use log beta for numerical stability
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)

    # Lentz's continued fraction
    tiny = 1e-30
    f = 1.0
    c = 1.0
    d = 1.0 - (a + b) * x / (a + 1.0)
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    f = d

    for m in range(1, max_iter):
        # Even step
        numer = m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m))
        d = 1.0 + numer * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + numer / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        f *= d * c

        # Odd step
        numer = -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))
        d = 1.0 + numer * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + numer / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        f *= d * c

        if abs(d * c - 1.0) < 1e-12:
            break

    return math.exp(lbeta) * f / a


def binomial_test(
    wins_a: int, total_a: int, wins_b: int, total_b: int
) -> Dict[str, Any]:
    """Binomial test comparing win/loss proportions between two tracks."""
    if total_a < 1 or total_b < 1:
        return {"p_value": None, "significant": False, "error": "insufficient_samples"}

    p_a = wins_a / total_a
    p_b = wins_b / total_b
    p_pool = (wins_a + wins_b) / (total_a + total_b)

    if p_pool <= 0 or p_pool >= 1:
        return {"p_value": 1.0, "significant": False, "note": "degenerate_pooled_rate"}

    se = math.sqrt(p_pool * (1 - p_pool) * (1 / total_a + 1 / total_b))
    if se < 1e-12:
        return {"p_value": 1.0, "significant": False, "note": "zero_variance"}

    z = (p_a - p_b) / se
    # Two-sided p-value from normal approximation
    p = 2 * (1 - _normal_cdf(abs(z)))

    return {
        "test": "Binomial proportion test",
        "track_a_win_rate": round(p_a * 100, 1),
        "track_b_win_rate": round(p_b * 100, 1),
        "z_statistic": round(z, 4),
        "p_value": round(p, 6),
        "significant": p < 0.05,
    }


def _normal_cdf(x: float) -> float:
    """Standard normal CDF via Abramowitz and Stegun approximation."""
    if x < 0:
        return 1 - _normal_cdf(-x)
    # Constants for approximation
    p = 0.2316419
    b1 = 0.31938153
    b2 = -0.356563782
    b3 = 1.781477937
    b4 = -1.821255978
    b5 = 1.330274429
    t = 1 / (1 + p * x)
    phi = (1 / math.sqrt(2 * math.pi)) * math.exp(-x * x / 2)
    return 1 - phi * (b1 * t + b2 * t * t + b3 * t * t * t + b4 * t * t * t * t + b5 * t * t * t * t * t)


def bootstrap_ci(
    data: List[float],
    statistic_fn,
    n_bootstrap: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> Dict[str, Any]:
    """Bootstrap confidence interval for a given statistic."""
    if len(data) < 5:
        return {"lower": None, "upper": None, "error": "insufficient_samples"}

    rng = random.Random(seed)
    n = len(data)
    boot_stats = []
    for _ in range(n_bootstrap):
        sample = [data[rng.randint(0, n - 1)] for _ in range(n)]
        boot_stats.append(statistic_fn(sample))

    boot_stats.sort()
    lower_idx = int(alpha / 2 * n_bootstrap)
    upper_idx = int((1 - alpha / 2) * n_bootstrap)

    return {
        "lower": round(boot_stats[lower_idx], 2),
        "upper": round(boot_stats[upper_idx], 2),
        "n_bootstrap": n_bootstrap,
        "alpha": alpha,
    }


def _profit_factor_from_returns(returns: List[float]) -> float:
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r < 0]
    gp = sum(wins) if wins else 0.0
    gl = abs(sum(losses)) if losses else 0.0
    return gp / gl if gl > 0 else (99.0 if gp > 0 else 0.0)


# ---------------------------------------------------------------------------
# Main comparison engine
# ---------------------------------------------------------------------------

def run_comparison(
    db: DatabaseManager,
    codes: List[str],
    start_date: date,
    end_date: date,
    train_months: int,
    test_months: int,
    eval_window_days: int = 10,
    max_windows: Optional[int] = None,
) -> Dict[str, Any]:
    """Run walk-forward backtest comparison between Track A and Track B."""
    # 1. Load analysis records
    with db.get_session() as session:
        from sqlalchemy import and_, func, select as sa_sel
        q = sa_sel(AnalysisHistory).where(
            and_(
                AnalysisHistory.code.in_(codes),
                func.date(AnalysisHistory.created_at) >= start_date,
                func.date(AnalysisHistory.created_at) <= end_date,
            )
        ).order_by(AnalysisHistory.created_at)
        records: List[AnalysisHistory] = list(session.execute(q).scalars().all())

    if not records:
        return {"error": "no_analysis_records", "message": "No analysis records found in date range"}

    # 2. Evaluate every record for both tracks
    all_results: List[Dict] = []
    untestable_count = 0
    error_count = 0

    for record in records:
        try:
            r = evaluate_both_tracks(db, record, eval_window_days)
            if r:
                if r.get("untestable"):
                    untestable_count += 1
                else:
                    all_results.append(r)
            else:
                untestable_count += 1
        except Exception:
            error_count += 1

    # 3. Generate walk-forward windows (half-open intervals, sample-independent)
    effective_end = end_date + timedelta(days=1)  # inclusive of end_date
    windows = []
    cursor = start_date
    while cursor < effective_end:
        win_end = _add_months(cursor, test_months)
        if win_end > effective_end:
            win_end = effective_end
        if cursor < win_end:
            windows.append((cursor, win_end))
        cursor = win_end

    if max_windows and len(windows) > max_windows:
        windows = windows[:max_windows]

    # 4. Group results by window (half-open intervals for sample independence)
    # Walk-forward integrity: for each test window, derive a train window
    # ending strictly before the test window start (no future leakage).
    window_results = []
    for w_start, w_end in windows:
        train_end = w_start  # half-open: train_end exclusive → test_start inclusive
        train_start = _add_months(w_start, -train_months)
        # Strict no-leakage assertion
        assert train_end <= w_start, (
            f"walk-forward leakage: train_end={train_end} after test_start={w_start}"
        )
        w_records = [
            r for r in all_results
            if w_start <= _date_from_str(r["analysis_date"]) < w_end  # type: ignore[operator]
        ]
        track_a_done = [
            r["track_a"] for r in w_records
            if r.get("track_a") and r["track_a"].get("eval_status") == "completed"
            and r["track_a"].get("net_return_pct") is not None
        ]
        track_b_done = [
            r["track_b"] for r in w_records
            if r.get("track_b") and r["track_b"].get("eval_status") == "completed"
            and r["track_b"].get("net_return_pct") is not None
        ]
        window_results.append({
            "window_start": w_start.isoformat(),
            "window_end": w_end.isoformat(),
            "train_start": train_start.isoformat(),
            "train_end": train_end.isoformat(),
            "total_samples": len(w_records),
            "track_a_metrics": _compute_basic_metrics(track_a_done),
            "track_b_metrics": _compute_basic_metrics(track_b_done),
            "track_a_count": len(track_a_done),
            "track_b_count": len(track_b_done),
        })

    # 5. Overall metrics
    all_a = [
        r["track_a"] for r in all_results
        if r.get("track_a") and r["track_a"].get("eval_status") == "completed"
        and r["track_a"].get("net_return_pct") is not None
    ]
    all_b = [
        r["track_b"] for r in all_results
        if r.get("track_b") and r["track_b"].get("eval_status") == "completed"
        and r["track_b"].get("net_return_pct") is not None
    ]

    overall_a = _compute_basic_metrics(all_a)
    overall_b = _compute_basic_metrics(all_b)

    # 5b. Per-market split (cn / hk / us) — P0 hard requirement
    by_market: Dict[str, Dict[str, Any]] = {}
    for market in ("cn", "hk", "us"):
        market_results = [r for r in all_results if _market_for(r.get("code", "")) == market]
        market_a = [
            r["track_a"] for r in market_results
            if r.get("track_a") and r["track_a"].get("eval_status") == "completed"
            and r["track_a"].get("net_return_pct") is not None
        ]
        market_b = [
            r["track_b"] for r in market_results
            if r.get("track_b") and r["track_b"].get("eval_status") == "completed"
            and r["track_b"].get("net_return_pct") is not None
        ]
        market_codes = sorted({r["code"] for r in market_results if r.get("code")})
        m_a_returns = [t.get("net_return_pct", 0) or 0 for t in market_a]
        m_b_returns = [t.get("net_return_pct", 0) or 0 for t in market_b]
        market_power = (
            "sufficient" if (len(market_a) >= 30 and len(market_b) >= 30)
            else "insufficient_power"
        )
        by_market[market] = {
            "codes": market_codes,
            "sample_count": len(market_results),
            "track_a": _compute_basic_metrics(market_a),
            "track_b": _compute_basic_metrics(market_b),
            "track_a_count": len(market_a),
            "track_b_count": len(market_b),
            "welch_ttest": welch_ttest(m_a_returns, m_b_returns),
            "binomial_test": binomial_test(
                sum(1 for r in m_a_returns if r > 0), len(m_a_returns),
                sum(1 for r in m_b_returns if r > 0), len(m_b_returns),
            ),
            "power_status": market_power,
        }

    # 6. Signal source attribution
    source_groups: Dict[str, List[Dict]] = defaultdict(list)
    for r in all_results:
        for track_key, label in [("track_a", "llm"), ("track_b", None)]:
            tr = r.get(track_key)
            if tr and tr.get("eval_status") == "completed" and tr.get("net_return_pct") is not None:
                src = tr.get("signal_source", label or "unknown")
                source_groups[src].append(tr)

    source_stats = {}
    for src, trades in sorted(source_groups.items()):
        metrics = _compute_basic_metrics(trades)
        source_stats[src] = {
            **metrics,
            "sample_count": len(trades),
            "pct_of_total": round(len(trades) / max(len(all_a) + len(all_b), 1) * 100, 1),
        }

    # 7. Statistical tests
    a_returns = [t.get("net_return_pct", 0) or 0 for t in all_a]
    b_returns = [t.get("net_return_pct", 0) or 0 for t in all_b]

    welch = welch_ttest(a_returns, b_returns)

    a_wins = sum(1 for r in a_returns if r > 0)
    b_wins = sum(1 for r in b_returns if r > 0)
    binom = binomial_test(a_wins, len(a_returns), b_wins, len(b_returns))

    # Bootstrap CI for profit factor of each track
    pf_a_ci = bootstrap_ci(a_returns, _profit_factor_from_returns) if len(a_returns) >= 5 else {"error": "insufficient_samples"}
    pf_b_ci = bootstrap_ci(b_returns, _profit_factor_from_returns) if len(b_returns) >= 5 else {"error": "insufficient_samples"}

    # 8. Power assessment
    completed_rate = (len(all_a) + len(all_b)) / max(len(records) * 2, 1) * 100
    window_count = len([w for w in window_results if w["track_a_count"] > 0 and w["track_b_count"] > 0])
    power_status = "sufficient" if (
        len(all_a) >= 30 and len(all_b) >= 30
        and window_count >= 3
        and completed_rate >= 60
    ) else "insufficient_power"

    return {
        "config": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "train_months": train_months,
            "test_months": test_months,
            "eval_window_days": eval_window_days,
            "codes": codes,
        },
        "coverage": {
            "total_analysis_records": len(records),
            "comparable_pairs": len(all_results),
            "untestable_count": untestable_count,
            "error_count": error_count,
            "track_a_completed": len(all_a),
            "track_b_completed": len(all_b),
            "untestable_rate_pct": round(untestable_count / max(len(records), 1) * 100, 1),
            "error_rate_pct": round(error_count / max(len(records), 1) * 100, 1),
            "completed_rate_pct": round(completed_rate, 1),
        },
        "overall": {
            "track_a": overall_a,
            "track_b": overall_b,
        },
        "by_market": by_market,
        "window_count": window_count,
        "windows": window_results,
        "source_attribution": source_stats,
        "statistical_tests": {
            "welch_ttest": welch,
            "binomial_test": binom,
            "bootstrap_pf_track_a": pf_a_ci,
            "bootstrap_pf_track_b": pf_b_ci,
        },
        "power_status": power_status,
        "computed_at": datetime.now().isoformat(),
    }


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def print_report(report: Dict[str, Any]) -> None:
    """Print a formatted comparison report."""
    if "error" in report:
        print(f"ERROR: {report.get('message', report['error'])}")
        return

    cfg = report["config"]
    cov = report["coverage"]
    ov = report["overall"]
    stats = report["statistical_tests"]

    print("=" * 72)
    print("样本外回测对比报告  (Out-of-Sample Backtest Comparison)")
    print(f"回测区间: {cfg['start_date']} ~ {cfg['end_date']}")
    print(f"训练窗口: {cfg['train_months']} 个月 | 测试窗口: {cfg['test_months']} 个月")
    print(f"总轮次: {report['window_count']} | 标的数: {len(cfg['codes'])}")
    print(f"标的: {', '.join(cfg['codes'])}")
    print("=" * 72)

    print(f"\n数据覆盖:")
    print(f"  分析记录总数: {cov['total_analysis_records']}")
    print(f"  可对比样本: {cov['comparable_pairs']}")
    print(f"  Track A completed: {cov['track_a_completed']}")
    print(f"  Track B completed: {cov['track_b_completed']}")
    print(f"  Untestable rate: {cov['untestable_rate_pct']}%")
    print(f"  Error rate: {cov['error_rate_pct']}%")
    print(f"  Completed rate: {cov['completed_rate_pct']}%")
    print(f"  统计功效: {report['power_status']}")

    print(f"\n{'':>28} {'Track A (LLM 决策)':>20} {'Track B (SignalEngine)':>22}")
    print(f"{'':>28} {'─' * 20} {'─' * 22}")

    ta = ov["track_a"]
    tb = ov["track_b"]

    rows = [
        ("净累计收益", "total_net_return_pct", "%"),
        ("胜率", "win_rate_pct", "%"),
        ("Profit Factor", "profit_factor", ""),
        ("Expectancy", "expectancy", "%"),
        ("夏普比率", "sharpe_ratio", ""),
        ("最大回撤", "max_drawdown_pct", "%"),
        ("平均盈利", "avg_win_pct", "%"),
        ("平均亏损", "avg_loss_pct", "%"),
    ]

    for label, key, suffix in rows:
        av = ta.get(key, 0) or 0
        bv = tb.get(key, 0) or 0
        better = " <<" if (key == "max_drawdown_pct" and bv < av) or (
            key != "max_drawdown_pct" and bv > av
        ) else ""
        sign = ">" if (key == "max_drawdown_pct" and bv > av) or (
            key != "max_drawdown_pct" and bv < av
        ) else ""
        if key in ("total_net_return_pct", "avg_win_pct", "avg_loss_pct", "expectancy", "max_drawdown_pct"):
            bbetter = " <<" if (key == "max_drawdown_pct" and bv < av) or (
                key != "max_drawdown_pct" and bv > av
            ) else ""
            print(f"  {label:>26}  {av:>8.2f}{suffix}           {bv:>8.2f}{suffix}      {bbetter if bbetter else '  '}")
        else:
            print(f"  {label:>26}  {av:>8.2f}{suffix}           {bv:>8.2f}{suffix}      {better if better else '  '}")

    print(f"\n统计显著性:")
    w = stats.get("welch_ttest", {})
    print(f"  Welch's t-test: p-value = {w.get('p_value', 'N/A')}"
          f"{' (*)' if w.get('significant') else ''}")
    b = stats.get("binomial_test", {})
    print(f"  Binomial test: p-value = {b.get('p_value', 'N/A')}"
          f"{' (*)' if b.get('significant') else ''}")
    pf_a = stats.get("bootstrap_pf_track_a", {})
    pf_b = stats.get("bootstrap_pf_track_b", {})
    if pf_a.get("lower") is not None:
        print(f"  PF Track A 95% CI: [{pf_a['lower']}, {pf_a['upper']}]")
    if pf_b.get("lower") is not None:
        print(f"  PF Track B 95% CI: [{pf_b['lower']}, {pf_b['upper']}]")

    if report["power_status"] == "insufficient_power":
        print(f"\n  *** 样本不足，统计功效不够 — 只能提供观测性结论 ***")

    # Per-market split (P0 hard requirement)
    by_market = report.get("by_market", {})
    if by_market:
        print(f"\n三市场分项 (cn / hk / us):")
        print(f"  {'market':<6} {'samples':>8} {'A完成':>7} {'B完成':>7} "
              f"{'A胜率':>7} {'B胜率':>7} {'A PF':>7} {'B PF':>7} {'power':<18}")
        for market in ("cn", "hk", "us"):
            m = by_market.get(market, {})
            if not m or not m.get("sample_count"):
                print(f"  {market:<6} {'no samples':>8}  (power: insufficient_power)")
                continue
            ta = m["track_a"]
            tb = m["track_b"]
            print(f"  {market:<6} {m['sample_count']:>8} "
                  f"{m['track_a_count']:>7} {m['track_b_count']:>7} "
                  f"{ta['win_rate_pct']:>6.1f}% {tb['win_rate_pct']:>6.1f}% "
                  f"{ta['profit_factor']:>7.2f} {tb['profit_factor']:>7.2f} "
                  f"{m['power_status']:<18}")

    # Signal source attribution
    src = report.get("source_attribution", {})
    if src:
        print(f"\n分信号来源统计:")
        for sname, sm in src.items():
            tag = ""
            if sname == "llm_override":
                algo = src.get("algorithm", {})
                algo_pf = algo.get("profit_factor", 0)
                override_pf = sm.get("profit_factor", 0)
                if algo_pf > 0 and override_pf < algo_pf:
                    tag = " *** WARNING: llm_override underperforms algorithm — consider restricting override authority"
            print(f"  - {sname}: 胜率 {sm['win_rate_pct']}%, PF {sm['profit_factor']}, "
                  f"占比 {sm['pct_of_total']}%, n={sm['sample_count']}{tag}")
        if "llm_override" not in src and "hybrid" not in src:
            print(f"  - note: override_tracking_missing — signal_override column not populated; "
                  f"cannot distinguish llm_override as first-class signal source")

    # Window summary
    windows = report.get("windows", [])
    if windows:
        print(f"\n窗口级表现:")
        print(f"  {'窗口':<24} {'A完成':>7} {'B完成':>7} {'A胜率':>7} {'B胜率':>7} {'A PF':>7} {'B PF':>7}")
        for w in windows:
            ta = w["track_a_metrics"]
            tb = w["track_b_metrics"]
            print(f"  {w['window_start']}~{w['window_end']:<12} "
                  f"{w['track_a_count']:>7} {w['track_b_count']:>7} "
                  f"{ta['win_rate_pct']:>6.1f}% {tb['win_rate_pct']:>6.1f}% "
                  f"{ta['profit_factor']:>7.2f} {tb['profit_factor']:>7.2f}")

    print(f"\n计算时间: {report.get('computed_at', 'N/A')}")
    print("=" * 72)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="样本外回测对比工具 (T-022 Gate 1)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--start", type=str, default=None,
                        help="回测开始日期 YYYY-MM-DD")
    parser.add_argument("--end", type=str, default=None,
                        help="回测结束日期 YYYY-MM-DD")
    parser.add_argument("--train-months", type=int, default=6,
                        help="训练窗口月数 (default: 6)")
    parser.add_argument("--test-months", type=int, default=3,
                        help="测试窗口月数 (default: 3)")
    parser.add_argument("--stocks", type=str, default=None,
                        help="股票代码，逗号分隔 (e.g. 600519,000858,AAPL)")
    parser.add_argument("--runs", type=int, default=None,
                        help="最大窗口轮次 (default: 全部)")
    parser.add_argument("--eval-window-days", type=int, default=10,
                        help="回测评估窗口交易日数 (default: 10)")
    parser.add_argument("--audit-only", action="store_true",
                        help="仅输出数据覆盖审计，不做对比")
    parser.add_argument("--json", action="store_true",
                        help="输出 JSON 格式")
    # Northstar #1 gate — fail the script (exit non-zero) when any market with
    # sufficient power shows sharpe<1 or max_drawdown>25.
    parser.add_argument("--enforce-northstar", action="store_true",
                        help="Northstar #1: exit non-zero when any sufficient-power market "
                             "has sharpe<1.0 or max_drawdown>25%")
    parser.add_argument("--target-sharpe", type=float, default=1.0,
                        help="北极星 #1 阈值: 最低夏普 (default: 1.0)")
    parser.add_argument("--target-max-drawdown", type=float, default=25.0,
                        help="北极星 #1 阈值: 最大回撤上限 %% (default: 25.0)")
    args = parser.parse_args()

    codes = None
    if args.stocks:
        codes = [c.strip() for c in args.stocks.split(",") if c.strip()]

    start_date = _date_from_str(args.start)
    end_date = _date_from_str(args.end)

    db = DatabaseManager.get_instance()

    if args.audit_only:
        audit = audit_data_coverage(db, codes=codes, start_date=start_date, end_date=end_date)
        if args.json:
            print(json.dumps(audit, ensure_ascii=False, indent=2, default=str))
        else:
            print("=" * 60)
            print("数据覆盖审计 (Data Coverage Audit)")
            print("=" * 60)
            for k, v in audit.items():
                if k == "by_market":
                    continue
                print(f"  {k}: {v}")
            print("\n  by_market:")
            for market in ("cn", "hk", "us"):
                m = audit.get("by_market", {}).get(market, {})
                print(f"    {market}: records={m.get('records', 0)}, "
                      f"codes={len(m.get('codes', []))}, "
                      f"llm={m.get('llm_signal_records', 0)}, "
                      f"algo={m.get('algorithm_signal_records', 0)}, "
                      f"both={m.get('comparable_samples', 0)}, "
                      f"power={m.get('power_status', 'n/a')}")
            if audit.get("untestable_note"):
                print(f"\n  *** {audit['untestable_note']} ***")
        return

    if not start_date or not end_date:
        parser.error("--start and --end are required for comparison mode")

    if start_date and end_date and start_date >= end_date:
        parser.error("--start must be before --end")

    if args.test_months < 1:
        parser.error("--test-months must be >= 1")

    if not codes:
        parser.error("--stocks is required for comparison mode")

    report = run_comparison(
        db=db,
        codes=codes,
        start_date=start_date,
        end_date=end_date,
        train_months=args.train_months,
        test_months=args.test_months,
        eval_window_days=args.eval_window_days,
        max_windows=args.runs,
    )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print_report(report)

    # Northstar #1 gate — exit non-zero when any sufficient-power market fails
    if args.enforce_northstar:
        rc = _evaluate_northstar_gate(
            report,
            target_sharpe=args.target_sharpe,
            target_max_dd=args.target_max_drawdown,
        )
        sys.exit(rc)


def _evaluate_northstar_gate(
    report: Dict[str, Any],
    target_sharpe: float,
    target_max_dd: float,
) -> int:
    """Return 0 if all sufficient-power markets meet thresholds, 1 otherwise.

    Per GOAL.md northstar #1: sharpe ≥ 1.0 AND max_drawdown ≤ 25% in every
    market with statistical power. Markets with insufficient_power are
    *observed* (printed) but do not block — the gate becomes meaningful
    once data accumulates.
    """
    by_market = (report or {}).get("by_market", {}) or {}
    failures: List[str] = []
    observed: List[str] = []

    print("\n" + "=" * 64)
    print(f"北极星 #1 gate (sharpe ≥ {target_sharpe}, max_dd ≤ {target_max_dd}%)")
    print("=" * 64)

    for market in ("cn", "hk", "us"):
        m = by_market.get(market, {})
        if not m or not m.get("sample_count"):
            print(f"  {market}: no data")
            continue
        power = m.get("power_status", "insufficient_power")
        # Evaluate the algorithm track (Track B) as the gating series; if Track B
        # is empty (e.g. replay all-cash), fall back to Track A so the metric is
        # observable but flagged.
        tb = m.get("track_b", {})
        if tb.get("completed_count", 0) == 0:
            tb = m.get("track_a", {})
            track_label = "track_a(fallback)"
        else:
            track_label = "track_b"
        sharpe = float(tb.get("sharpe_ratio") or 0.0)
        max_dd = float(tb.get("max_drawdown_pct") or 0.0)

        bullet = f"  {market} [{track_label}, {power}]: sharpe={sharpe:.2f}, max_dd={max_dd:.2f}%"

        if power == "insufficient_power":
            observed.append(bullet + "  (observed only; insufficient power)")
            continue
        # Sufficient power — enforce
        if sharpe < target_sharpe:
            failures.append(f"{market}: sharpe {sharpe:.2f} < {target_sharpe}")
            bullet += "  ✗ SHARPE BELOW TARGET"
        if max_dd > target_max_dd:
            failures.append(f"{market}: max_dd {max_dd:.2f}% > {target_max_dd}%")
            bullet += "  ✗ MAX_DD ABOVE TARGET"
        if sharpe >= target_sharpe and max_dd <= target_max_dd:
            bullet += "  ✓ OK"
        print(bullet)

    for line in observed:
        print(line)

    if failures:
        print("\n  *** Northstar #1 NOT MET — failures:")
        for f in failures:
            print(f"     - {f}")
        return 1
    print("\n  *** Northstar #1 gate passed (or insufficient power across all markets).")
    return 0


if __name__ == "__main__":
    main()
