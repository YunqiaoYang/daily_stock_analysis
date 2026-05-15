#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SignalEngine 规则诊断脚本 — Q0.1 (DSA 改进计划 阶段 Q0).

目的:
  统计每条规则的真实 winners / losers 分布、单规则 P&L、规则两两共触发频率，
  为后续权重校准 (Q0.4) 与互斥修复 (Q0.2 / Q0.3) 提供数据。

方法:
  - 读取 AnalysisHistory.algorithm_signal 中的 triggered_rules
  - 取分析日次日开盘价为模拟入场价（消除 look-ahead bias）
  - 用 ATR(14) 估算止损/止盈（与 SignalEngine._resolve_stop_loss 同口径）
  - 在 eval_window_days 内模拟交易，得到 net_return_pct
  - 把该窗口的真实收益归因到所有触发的规则（单规则视图）
  - 同时统计两两 co-trigger 频次

注意:
  本脚本只观察规则触发后的 forward window 表现，与 SignalEngine 当前得分逻辑无关。
  这是为了把"规则该不该 vote long"的判断与"score 阈值"的判断解耦。

Usage:
  python scripts/signal_rule_diagnostics.py
  python scripts/signal_rule_diagnostics.py --market cn
  python scripts/signal_rule_diagnostics.py --eval-window-days 10 --json --out /tmp/diag.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


# ── market classification (duplicated from backtest_compare_v2 to stay self-contained) ──

def _market_for(code: str) -> str:
    if not code:
        return "cn"
    upper = code.upper()
    if upper.startswith("HK") or upper.endswith(".HK"):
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


# ── forward bar loader ─────────────────────────────────────────────────────────

def _load_forward_bars(
    db: DatabaseManager,
    code: str,
    analysis_date: date,
    eval_window_days: int,
) -> List[DailyBar]:
    end_date = analysis_date + timedelta(days=eval_window_days * 3)
    with db.get_session() as session:
        from sqlalchemy import and_, select
        rows = list(
            session.execute(
                select(StockDaily)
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

    bars: List[DailyBar] = []
    for r in rows:
        if (
            r.open is not None
            and r.high is not None
            and r.low is not None
            and r.close is not None
        ):
            bar_date = _to_date(r.date)
            if bar_date is None:
                continue
            bars.append(DailyBar(
                date=bar_date,
                open=float(r.open),
                high=float(r.high),
                low=float(r.low),
                close=float(r.close),
            ))
    return bars


# ── per-record evaluation ──────────────────────────────────────────────────────

def _build_synthetic_signal(
    bars: List[DailyBar],
    atr_value: Optional[float],
    stop_pct: float = 0.05,
    take_profit_pct: float = 0.10,
) -> Optional[TradeSignal]:
    """Build a synthetic long signal with ATR-based stop where possible.

    Entry = next bar's open. Stop = entry - 2×ATR (fall back to entry × (1-stop_pct)).
    Take-profit = entry × (1 + take_profit_pct).
    """
    if len(bars) < 2:
        return None
    entry_price = bars[1].open
    if entry_price is None or entry_price <= 0:
        return None

    if atr_value is not None and atr_value > 0:
        stop_loss = round(entry_price - atr_value * 2.0, 4)
    else:
        stop_loss = round(entry_price * (1.0 - stop_pct), 4)

    if stop_loss <= 0 or stop_loss >= entry_price:
        stop_loss = round(entry_price * (1.0 - stop_pct), 4)

    take_profit = round(entry_price * (1.0 + take_profit_pct), 4)

    return TradeSignal(
        direction="long",
        entry_price=float(entry_price),
        stop_loss=float(stop_loss),
        take_profit=float(take_profit),
        signal_source="diagnostic",
    )


def _extract_rule_names(algo: dict) -> List[str]:
    triggered = algo.get("triggered_rules") or []
    names: List[str] = []
    for r in triggered:
        if isinstance(r, dict):
            name = r.get("name")
            if name:
                names.append(str(name))
        elif isinstance(r, str):
            names.append(r)
    return names


def _extract_atr(algo: dict, raw_result: Optional[str]) -> Optional[float]:
    """Best-effort: pull ATR from raw_result trend_analysis if present."""
    val = algo.get("atr") if isinstance(algo, dict) else None
    if val:
        try:
            f = float(val)
            if f > 0:
                return f
        except (TypeError, ValueError):
            pass

    parsed = _safe_json(raw_result)
    if not parsed:
        return None
    ta = parsed.get("trend_analysis")
    if not isinstance(ta, dict):
        return None
    for key in ("atr", "atr_14"):
        v = ta.get(key)
        if v is None:
            continue
        try:
            f = float(v)
            if f > 0:
                return f
        except (TypeError, ValueError):
            continue
    return None


# ── main aggregation ───────────────────────────────────────────────────────────

def run_diagnostics(
    db: DatabaseManager,
    eval_window_days: int = 10,
    market_filter: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> Dict[str, Any]:
    with db.get_session() as session:
        from sqlalchemy import and_, func, select
        q = select(AnalysisHistory).where(AnalysisHistory.algorithm_signal.isnot(None))
        conditions = []
        if start_date:
            conditions.append(func.date(AnalysisHistory.created_at) >= start_date)
        if end_date:
            conditions.append(func.date(AnalysisHistory.created_at) <= end_date)
        if conditions:
            q = q.where(and_(*conditions))
        records = list(session.execute(q).scalars().all())

    rule_returns: Dict[str, List[float]] = defaultdict(list)
    rule_returns_by_market: Dict[str, Dict[str, List[float]]] = {
        "cn": defaultdict(list),
        "hk": defaultdict(list),
        "us": defaultdict(list),
    }
    pair_counts: Dict[Tuple[str, str], int] = defaultdict(int)
    single_rule_counts: Dict[str, int] = defaultdict(int)
    total_evaluated = 0
    total_completed = 0
    total_untestable = 0
    cooccurrence_records: List[Dict[str, Any]] = []
    market_counts: Dict[str, int] = defaultdict(int)

    for record in records:
        code = record.code or ""
        market = _market_for(code)
        if market_filter and market != market_filter:
            continue
        market_counts[market] += 1

        algo = _safe_json(record.algorithm_signal)
        if not algo:
            continue
        rule_names = _extract_rule_names(algo)
        if not rule_names:
            continue

        analysis_date = _to_date(record.created_at)
        if analysis_date is None:
            continue

        bars = _load_forward_bars(db, code, analysis_date, eval_window_days)
        atr_value = _extract_atr(algo, record.raw_result)
        signal = _build_synthetic_signal(bars, atr_value)

        # Pair co-trigger statistics (independent of trade simulation)
        unique_rules = sorted(set(rule_names))
        for r in unique_rules:
            single_rule_counts[r] += 1
        for i, r1 in enumerate(unique_rules):
            for r2 in unique_rules[i + 1:]:
                pair_counts[(r1, r2)] += 1

        # Detect known mutex violations
        mutex_pairs = [
            ("BOLLINGER_OVERSOLD", "BOLLINGER_OVERBOUGHT"),
            ("KDJ_OVERSOLD", "KDJ_OVERBOUGHT"),
            ("MA_BULLISH_ALIGNMENT", "MA_BEARISH_ALIGNMENT"),
        ]
        for r1, r2 in mutex_pairs:
            if r1 in unique_rules and r2 in unique_rules:
                cooccurrence_records.append({
                    "record_id": record.id,
                    "code": code,
                    "analysis_date": analysis_date.isoformat(),
                    "mutex_pair": [r1, r2],
                })

        if signal is None:
            total_untestable += 1
            continue

        total_evaluated += 1
        sim = TradeSimulator.simulate_or_untestable(
            signal,
            bars,
            _cost_model_for(market),
            eval_window_days,
        )
        if sim.get("eval_status") != "completed":
            total_untestable += 1
            continue

        trade = sim.get("trade")
        if trade is None or trade.net_return_pct is None:
            total_untestable += 1
            continue

        total_completed += 1
        ret = float(trade.net_return_pct)
        for rule in unique_rules:
            rule_returns[rule].append(ret)
            rule_returns_by_market[market][rule].append(ret)

    rule_stats = _summarize_rules(rule_returns, single_rule_counts)
    rule_stats_by_market = {
        m: _summarize_rules(rule_returns_by_market[m], _market_single_counts(rule_returns_by_market[m]))
        for m in ("cn", "hk", "us")
    }

    pair_summary = sorted(
        (
            {
                "rule_a": k[0],
                "rule_b": k[1],
                "co_trigger_count": v,
                "rule_a_count": single_rule_counts.get(k[0], 0),
                "rule_b_count": single_rule_counts.get(k[1], 0),
                "lift_a_given_b": round(v / single_rule_counts[k[1]], 3) if single_rule_counts.get(k[1]) else None,
                "lift_b_given_a": round(v / single_rule_counts[k[0]], 3) if single_rule_counts.get(k[0]) else None,
            }
            for k, v in pair_counts.items()
            if v >= 5
        ),
        key=lambda d: -d["co_trigger_count"],
    )

    return {
        "config": {
            "eval_window_days": eval_window_days,
            "market_filter": market_filter,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        },
        "totals": {
            "records_scanned": len(records),
            "records_with_rules": sum(market_counts.values()),
            "by_market": dict(market_counts),
            "total_evaluated": total_evaluated,
            "total_completed": total_completed,
            "total_untestable": total_untestable,
            "completion_rate_pct": round(total_completed / max(total_evaluated, 1) * 100, 1),
        },
        "rule_stats": rule_stats,
        "rule_stats_by_market": rule_stats_by_market,
        "pair_cotrigger": pair_summary,
        "mutex_violations": {
            "count": len(cooccurrence_records),
            "samples": cooccurrence_records[:20],
        },
    }


def _market_single_counts(
    rule_returns: Dict[str, List[float]],
) -> Dict[str, int]:
    return {k: len(v) for k, v in rule_returns.items()}


def _summarize_rules(
    rule_returns: Dict[str, List[float]],
    rule_counts: Dict[str, int],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rule, returns in rule_returns.items():
        if not returns:
            continue
        n = len(returns)
        wins = [r for r in returns if r > 0]
        losses = [r for r in returns if r < 0]
        win_rate = len(wins) / n if n else 0.0
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        if gross_loss > 0:
            pf = gross_profit / gross_loss
        elif gross_profit > 0:
            pf = 99.0
        else:
            pf = 0.0
        avg_ret = sum(returns) / n
        # Expectancy with calibrated weight suggestion:
        # base weight 0.5 scaled by (expectancy / typical_expectancy_floor),
        # bounded to [-1.0, +1.0]. This is advisory only.
        expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)
        sigma = (
            (sum((r - avg_ret) ** 2 for r in returns) / max(n - 1, 1)) ** 0.5
            if n >= 2 else 0.0
        )
        sharpe_like = avg_ret / sigma if sigma > 1e-9 else 0.0
        # Suggested weight: positive for bullish-favoring rules, negative for bearish-flagging rules.
        # Map expectancy linearly: every 1 pct/window ≈ 0.2 weight, clipped at ±1.0.
        suggested_weight = max(-1.0, min(1.0, round(expectancy * 0.2, 3)))
        out.append({
            "rule": rule,
            "trigger_count": rule_counts.get(rule, n),
            "completed_count": n,
            "win_rate_pct": round(win_rate * 100, 1),
            "avg_return_pct": round(avg_ret, 3),
            "avg_win_pct": round(avg_win, 3),
            "avg_loss_pct": round(avg_loss, 3),
            "profit_factor": round(pf, 3),
            "expectancy_pct": round(expectancy, 3),
            "sharpe_like": round(sharpe_like, 3),
            "suggested_weight": suggested_weight,
        })
    out.sort(key=lambda r: r["expectancy_pct"], reverse=True)
    return out


# ── pretty printer ─────────────────────────────────────────────────────────────

def _print_report(report: Dict[str, Any]) -> None:
    cfg = report["config"]
    totals = report["totals"]
    print("=" * 80)
    print("SignalEngine 规则诊断 (Q0.1)")
    print(f"评估窗口: {cfg['eval_window_days']} 交易日 | 市场过滤: {cfg['market_filter'] or 'all'}")
    print("=" * 80)
    print(
        f"扫描: {totals['records_scanned']} 条 | 含规则: {totals['records_with_rules']} | "
        f"已评估: {totals['total_evaluated']} | 完成: {totals['total_completed']} | "
        f"untestable: {totals['total_untestable']} | "
        f"完成率: {totals['completion_rate_pct']}%"
    )
    print(f"市场分布: {totals['by_market']}")

    print("\n── 单规则真实表现 (按 expectancy 降序) ──")
    print(
        f"{'rule':<28} {'n':>5} {'win%':>7} {'avg_ret':>8} {'avg_win':>8} "
        f"{'avg_loss':>9} {'PF':>6} {'E':>7} {'sharpe~':>7} {'sug_w':>7}"
    )
    for r in report["rule_stats"]:
        print(
            f"{r['rule']:<28} {r['completed_count']:>5} {r['win_rate_pct']:>7.1f} "
            f"{r['avg_return_pct']:>8.3f} {r['avg_win_pct']:>8.3f} "
            f"{r['avg_loss_pct']:>9.3f} {r['profit_factor']:>6.2f} "
            f"{r['expectancy_pct']:>7.3f} {r['sharpe_like']:>7.3f} "
            f"{r['suggested_weight']:>7.3f}"
        )

    print("\n── 两两共触发 (count ≥ 5, 按频次降序) ──")
    print(f"{'rule_a':<28} {'rule_b':<28} {'count':>6} {'P(A|B)':>8} {'P(B|A)':>8}")
    for p in report["pair_cotrigger"][:30]:
        print(
            f"{p['rule_a']:<28} {p['rule_b']:<28} {p['co_trigger_count']:>6} "
            f"{(p['lift_a_given_b'] or 0):>8.3f} {(p['lift_b_given_a'] or 0):>8.3f}"
        )

    mv = report["mutex_violations"]
    print(f"\n── 互斥违例 ── 总数 {mv['count']}")
    for s in mv["samples"][:10]:
        print(f"  {s['analysis_date']} {s['code']} → {s['mutex_pair']}  (record_id={s['record_id']})")

    print("\n── 三市场分项 expectancy top-5 ──")
    for market in ("cn", "hk", "us"):
        rs = report["rule_stats_by_market"].get(market) or []
        print(f"\n  [{market}] (rules={len(rs)})")
        for r in rs[:5]:
            print(
                f"    {r['rule']:<28} n={r['completed_count']:>4} "
                f"win%={r['win_rate_pct']:>5.1f} E={r['expectancy_pct']:>6.3f} "
                f"sug_w={r['suggested_weight']:>6.3f}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="SignalEngine 规则诊断 (Q0.1)")
    parser.add_argument("--eval-window-days", type=int, default=10)
    parser.add_argument("--market", type=str, default=None, choices=["cn", "hk", "us"])
    parser.add_argument("--start", type=str, default=None, help="YYYY-MM-DD")
    parser.add_argument("--end", type=str, default=None, help="YYYY-MM-DD")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", type=str, default=None,
                        help="可选: 把 JSON 写入指定路径")
    args = parser.parse_args()

    start_date = None
    end_date = None
    if args.start:
        from datetime import datetime as _dt
        start_date = _dt.strptime(args.start, "%Y-%m-%d").date()
    if args.end:
        from datetime import datetime as _dt
        end_date = _dt.strptime(args.end, "%Y-%m-%d").date()

    db = DatabaseManager.get_instance()
    report = run_diagnostics(
        db,
        eval_window_days=args.eval_window_days,
        market_filter=args.market,
        start_date=start_date,
        end_date=end_date,
    )

    if args.json or args.out:
        payload = json.dumps(report, ensure_ascii=False, indent=2, default=str)
        if args.out:
            Path(args.out).write_text(payload, encoding="utf-8")
        if args.json and not args.out:
            print(payload)
    if not args.json:
        _print_report(report)


if __name__ == "__main__":
    main()
