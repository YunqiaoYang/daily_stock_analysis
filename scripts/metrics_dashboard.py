#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Q3.3 / Q3.4 — System health metrics + staleness gate.

Reports four trend metrics for the DSA signal pipeline:
  1. algorithm_signal count (per market, over rolling N days)
  2. long-signal trigger rate (per market)
  3. Kelly-inputs switch rate (records where v2 BacktestSummary.completed_count
     ≥ min_samples; cold-start vs data-driven)
  4. provider success rate (fraction of recent FundamentalSnapshot rows
     with payload.pe present)

Staleness gate (Q3.4):
  Exit 2 when there has been no new algorithm_signal in `--staleness-days`
  days (default 3). Useful as a cron failure alert.

Usage:
    python scripts/metrics_dashboard.py
    python scripts/metrics_dashboard.py --days 30 --staleness-days 3
    python scripts/metrics_dashboard.py --json --out /tmp/metrics.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import and_, func, select

from src.storage import (
    AnalysisHistory,
    BacktestResult,
    BacktestSummary,
    DatabaseManager,
    FundamentalSnapshot,
)


def _market_for(code: str) -> str:
    if not code:
        return "cn"
    u = code.upper()
    if u.startswith("HK") or u.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


def _safe_json(raw: Any) -> Optional[dict]:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


# P0-1 — "待补充率" detection: LLM failure placeholders in core fields.
_TODO_TOKENS_ZH = (
    "待补充",
    "待定",
    "未知",
    "未生成",
    "暂无结论",
    "暂未给出",
    "无法判断",
    "无法给出",
    "尚未",
    "请重新",
    "请重跑",
)
_TODO_TOKENS_EN = (
    "tbd",
    "todo",
    "pending",
    "unknown",
    "not available",
    "n/a",
    "no data",
    "no conclusion",
)


def _is_todo_value(value: Any) -> bool:
    """Return True if value is empty / placeholder / failure marker."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    trimmed = value.strip()
    if not trimmed:
        return True
    if trimmed in ("—", "-", "--"):
        return True
    lowered = trimmed.lower()
    if any(token in lowered for token in _TODO_TOKENS_EN):
        return True
    return any(token in trimmed for token in _TODO_TOKENS_ZH)


def collect_metrics(
    db: DatabaseManager,
    days: int,
    kelly_min_samples: int,
) -> Dict[str, Any]:
    cutoff_dt = datetime.now() - timedelta(days=days)
    cutoff_date = cutoff_dt.date()

    with db.get_session() as session:
        # Algorithm signal counts + long trigger rate
        rows = list(
            session.execute(
                select(AnalysisHistory).where(
                    and_(
                        func.date(AnalysisHistory.created_at) >= cutoff_date,
                        AnalysisHistory.algorithm_signal.isnot(None),
                    )
                )
            ).scalars().all()
        )

        algo_count_by_market: Dict[str, int] = defaultdict(int)
        long_count_by_market: Dict[str, int] = defaultdict(int)
        for r in rows:
            market = _market_for(r.code or "")
            algo_count_by_market[market] += 1
            parsed = _safe_json(r.algorithm_signal)
            if parsed and parsed.get("direction") == "long":
                long_count_by_market[market] += 1

        algo_signals_total = sum(algo_count_by_market.values())
        long_signals_total = sum(long_count_by_market.values())

        # P0-1 — "待补充率": fraction of recent records whose LLM output is a placeholder.
        # Inspect ALL recent records (not just those with algorithm_signal) so unrun /
        # failed LLM calls are visible.
        recent_for_todo = list(
            session.execute(
                select(AnalysisHistory).where(
                    func.date(AnalysisHistory.created_at) >= cutoff_date
                )
            ).scalars().all()
        )
        todo_total = 0
        todo_by_market: Dict[str, int] = defaultdict(int)
        record_count_by_market: Dict[str, int] = defaultdict(int)
        for r in recent_for_todo:
            market = _market_for(r.code or "")
            record_count_by_market[market] += 1
            if any(
                _is_todo_value(v)
                for v in (r.operation_advice, r.trend_prediction, r.analysis_summary)
            ):
                todo_total += 1
                todo_by_market[market] += 1

        # Most-recent algorithm_signal timestamp
        most_recent = session.execute(
            select(func.max(AnalysisHistory.created_at)).where(
                AnalysisHistory.algorithm_signal.isnot(None)
            )
        ).scalar()

        # Kelly inputs switch rate: how many BacktestSummary rows have enough samples
        summaries = list(
            session.execute(
                select(BacktestSummary).where(
                    BacktestSummary.engine_version == "v2"
                )
            ).scalars().all()
        )
        kelly_switched = sum(
            1 for s in summaries
            if (s.completed_count or 0) >= kelly_min_samples
        )

        # Provider success: FundamentalSnapshot rows with pe in payload
        provider_rows = list(
            session.execute(
                select(FundamentalSnapshot).where(
                    and_(
                        FundamentalSnapshot.created_at >= cutoff_dt,
                        FundamentalSnapshot.coverage == "pe_pb",
                    )
                )
            ).scalars().all()
        )
        provider_total = len(provider_rows)
        provider_with_pe = 0
        for r in provider_rows:
            parsed = _safe_json(r.payload)
            if parsed and parsed.get("pe"):
                provider_with_pe += 1

    long_rate_by_market = {
        m: round(long_count_by_market[m] / max(algo_count_by_market[m], 1) * 100, 2)
        for m in ("cn", "hk", "us")
        if m in algo_count_by_market
    }

    todo_records_total = sum(record_count_by_market.values())
    todo_rate_pct = (
        round(todo_total / todo_records_total * 100, 2) if todo_records_total else 0.0
    )
    todo_rate_by_market = {
        m: round(todo_by_market[m] / max(record_count_by_market[m], 1) * 100, 2)
        for m in record_count_by_market
    }

    return {
        "window_days": days,
        "kelly_min_samples": kelly_min_samples,
        "algorithm_signals": {
            "total": algo_signals_total,
            "by_market": dict(algo_count_by_market),
            "most_recent_at": most_recent.isoformat() if most_recent else None,
        },
        "todo_rate": {
            "records_total": todo_records_total,
            "todo_count": todo_total,
            "rate_pct": todo_rate_pct,
            "by_market": dict(todo_by_market),
            "rate_by_market_pct": todo_rate_by_market,
        },
        "long_trigger": {
            "total": long_signals_total,
            "rate_pct_total": round(long_signals_total / max(algo_signals_total, 1) * 100, 2),
            "by_market": dict(long_count_by_market),
            "rate_by_market_pct": long_rate_by_market,
        },
        "kelly_inputs": {
            "summaries_total": len(summaries),
            "switched_to_data_driven": kelly_switched,
            "switch_rate_pct": round(kelly_switched / max(len(summaries), 1) * 100, 2),
        },
        "fundamental_provider": {
            "snapshots_in_window": provider_total,
            "with_pe": provider_with_pe,
            "success_rate_pct": round(
                provider_with_pe / max(provider_total, 1) * 100, 2
            ) if provider_total else None,
        },
        "computed_at": datetime.now().isoformat(),
    }


def staleness_check(metrics: Dict[str, Any], staleness_days: int) -> int:
    """Q3.4 — return 0 when fresh, 2 when stale."""
    most_recent = metrics["algorithm_signals"]["most_recent_at"]
    if not most_recent:
        return 2  # no data at all → stale
    try:
        ts = datetime.fromisoformat(most_recent)
    except ValueError:
        return 2
    age = datetime.now() - ts
    return 2 if age > timedelta(days=staleness_days) else 0


def todo_rate_check(metrics: Dict[str, Any], max_pct: float) -> int:
    """P0-1 — return 3 when "待补充率" exceeds the configured ceiling."""
    todo = metrics.get("todo_rate") or {}
    if not todo.get("records_total"):
        return 0
    rate = todo.get("rate_pct", 0.0) or 0.0
    return 3 if rate > max_pct else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Q3.3/Q3.4 — metrics dashboard + staleness")
    parser.add_argument("--days", type=int, default=30, help="Trend window in days")
    parser.add_argument("--kelly-min-samples", type=int, default=20)
    parser.add_argument("--staleness-days", type=int, default=3,
                        help="Exit 2 when no new algorithm_signal in this many days")
    parser.add_argument("--enforce-staleness", action="store_true",
                        help="Exit non-zero on staleness (default: only warn)")
    parser.add_argument("--max-todo-rate-pct", type=float, default=10.0,
                        help="P0-1 — '待补充率' ceiling; exceed → trip the gate")
    parser.add_argument("--enforce-todo-rate", action="store_true",
                        help="Exit non-zero when 待补充率 exceeds --max-todo-rate-pct")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    db = DatabaseManager.get_instance()
    metrics = collect_metrics(db, args.days, args.kelly_min_samples)

    if args.json or args.out:
        text = json.dumps(metrics, ensure_ascii=False, indent=2, default=str)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        if args.json:
            print(text)
    else:
        print("=" * 64)
        print(f"DSA Metrics Dashboard — window={args.days}d")
        print("=" * 64)
        algo = metrics["algorithm_signals"]
        print(f"  algorithm_signal:  total={algo['total']}  by_market={algo['by_market']}")
        print(f"                     most_recent={algo['most_recent_at']}")
        lt = metrics["long_trigger"]
        print(f"  long_trigger:      total={lt['total']} ({lt['rate_pct_total']}%)")
        print(f"                     rate_by_market={lt['rate_by_market_pct']}")
        todo = metrics["todo_rate"]
        print(
            f"  todo_rate:         {todo['todo_count']}/{todo['records_total']}"
            f"  ({todo['rate_pct']}%)  by_market={todo['rate_by_market_pct']}"
        )
        kelly = metrics["kelly_inputs"]
        print(f"  kelly_inputs:      switched={kelly['switched_to_data_driven']}/{kelly['summaries_total']}"
              f"  ({kelly['switch_rate_pct']}%)")
        provider = metrics["fundamental_provider"]
        print(f"  provider_success:  {provider['with_pe']}/{provider['snapshots_in_window']}"
              f"  ({provider['success_rate_pct']}%)" if provider['success_rate_pct'] is not None
              else "  provider_success:  no snapshots in window")
        print(f"  computed_at:       {metrics['computed_at']}")

    algo_for_msg = metrics["algorithm_signals"]
    rc_stale = staleness_check(metrics, args.staleness_days)
    if rc_stale == 2:
        message = (
            f"*** Staleness alert: no new algorithm_signal in "
            f"{args.staleness_days}+ days (most_recent={algo_for_msg['most_recent_at']}) ***"
        )
        if args.enforce_staleness:
            print(message, file=sys.stderr)
            return 2
        print(message)

    rc_todo = todo_rate_check(metrics, args.max_todo_rate_pct)
    if rc_todo == 3:
        todo = metrics["todo_rate"]
        message = (
            f"*** TODO-rate breach: 待补充率={todo['rate_pct']}% "
            f"(records={todo['records_total']}, threshold={args.max_todo_rate_pct}%) ***"
        )
        if args.enforce_todo_rate:
            print(message, file=sys.stderr)
            return 3
        print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
