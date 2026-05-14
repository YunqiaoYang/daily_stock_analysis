#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线 SignalEngine 重放脚本 (P0.5 — DSA 信号质量重构).

对历史 AnalysisHistory 记录回填 algorithm_signal:

  1. 截止 record.created_at - 1 day 的所有 StockDaily（避免 look-ahead）
  2. 跑 StockTrendAnalyzer 得到 TrendAnalysisResult
  3. 调 SignalEngine.generate_signal，得到 TradeSignal
  4. 写回 algorithm_signal JSON，带 `_replay: true` 标记

设计原则:
  - 默认 --dry-run，不写库
  - fail-open: 单条记录异常不阻断批量
  - 不覆盖现有非空 algorithm_signal（避免冲突 forward 路径写入的真实信号）
  - 字段追加: algorithm_signal 列已存在，只写值不改 schema
  - 三市场 cost_model 通过 SignalContext.market 区分

Usage:
    python scripts/replay_signal_engine.py --dry-run --limit 20
    python scripts/replay_signal_engine.py --stocks 600519,AAPL,00700.HK --limit 100
    python scripts/replay_signal_engine.py --commit --start 2025-01-01 --end 2025-06-30
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.analysis_config import load_signal_engine_config
from src.services.signal_engine import SignalContext, SignalEngine
from src.stock_analyzer import StockTrendAnalyzer
from src.storage import AnalysisHistory, DatabaseManager, StockDaily

logger = logging.getLogger("replay_signal_engine")


# ---------------------------------------------------------------------------
# Helpers (mirror scripts/backtest_compare_v2.py to avoid divergence)
# ---------------------------------------------------------------------------

def _market_for(code: str) -> str:
    if not code:
        return "cn"
    upper = code.upper()
    if upper.startswith("HK") or upper.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


def _bars_to_dataframe(rows: List[StockDaily]) -> pd.DataFrame:
    """Convert StockDaily rows (ordered by date asc) into the OHLCV DataFrame
    that StockTrendAnalyzer.analyze expects."""
    records = []
    for r in rows:
        d = r.date if isinstance(r.date, date) else None
        if d is None:
            continue
        records.append({
            "date": d,
            "open": float(r.open) if r.open is not None else None,
            "high": float(r.high) if r.high is not None else None,
            "low": float(r.low) if r.low is not None else None,
            "close": float(r.close) if r.close is not None else None,
            "volume": float(r.volume) if r.volume is not None else 0.0,
        })
    return pd.DataFrame(records)


def _load_bars_before(
    db: DatabaseManager,
    code: str,
    cutoff: date,
    lookback_days: int = 250,
) -> List[StockDaily]:
    """Load StockDaily rows where date < cutoff (strictly before, no leakage)."""
    from sqlalchemy import and_, select
    with db.get_session() as session:
        rows = list(
            session.execute(
                select(StockDaily)
                .where(
                    and_(
                        StockDaily.code == code,
                        StockDaily.date < cutoff,
                        StockDaily.date >= cutoff - timedelta(days=lookback_days * 2),
                    )
                )
                .order_by(StockDaily.date)
                .limit(lookback_days + 50)
            ).scalars().all()
        )
    return rows


# ---------------------------------------------------------------------------
# Single-record replay
# ---------------------------------------------------------------------------

def replay_one(
    db: DatabaseManager,
    record: AnalysisHistory,
    analyzer: StockTrendAnalyzer,
    engine: SignalEngine,
    lookback_days: int,
    force: bool = False,
) -> Dict[str, Any]:
    """Compute algorithm_signal for one AnalysisHistory record.

    Returns dict with keys: status ('ok'/'skip'/'error'), reason, algorithm_signal
    """
    code = record.code or ""
    if not code:
        return {"status": "skip", "reason": "missing_code"}

    if record.algorithm_signal and not force:
        return {"status": "skip", "reason": "already_has_signal"}

    created = record.created_at
    if isinstance(created, datetime):
        cutoff_date = created.date()
    elif isinstance(created, date):
        cutoff_date = created
    else:
        return {"status": "skip", "reason": "invalid_created_at"}

    try:
        bars = _load_bars_before(db, code, cutoff_date, lookback_days)
    except Exception as exc:
        return {"status": "error", "reason": f"bar_load_failed: {exc}"}

    if len(bars) < 20:
        return {"status": "skip", "reason": "insufficient_bars"}

    df = _bars_to_dataframe(bars)
    if df.empty or len(df) < 20:
        return {"status": "skip", "reason": "empty_dataframe"}

    try:
        trend_result = analyzer.analyze(df, code)
    except Exception as exc:
        return {"status": "error", "reason": f"trend_analysis_failed: {exc}"}

    trend_dict = trend_result.to_dict()
    market = _market_for(code)

    ctx = SignalContext(
        code=code,
        market=market,
        trend_analysis=trend_dict,
        patterns=None,
        market_sentiment=None,
        chip_data=None,
        chan_result=None,
    )

    try:
        signal = engine.generate_signal(code, ctx)
    except Exception as exc:
        return {"status": "error", "reason": f"signal_engine_failed: {exc}"}

    signal_dict: Dict[str, Any] = {
        "direction": signal.direction,
        "entry_price": signal.entry_price,
        "stop_loss": signal.stop_loss,
        "take_profit": signal.take_profit,
        "confidence": signal.confidence,
        "signal_source": signal.signal_source,
        "triggered_rules": signal.triggered_rules,
        "_replay": True,
        "_replayed_at": datetime.now().isoformat(),
        "_replay_market": market,
        "_replay_bar_count": len(bars),
    }
    return {"status": "ok", "algorithm_signal": signal_dict}


# ---------------------------------------------------------------------------
# Batch driver
# ---------------------------------------------------------------------------

def run_replay(
    db: DatabaseManager,
    codes: Optional[List[str]],
    start_date: Optional[date],
    end_date: Optional[date],
    limit: Optional[int],
    lookback_days: int,
    commit: bool,
    force: bool = False,
) -> Dict[str, Any]:
    """Replay SignalEngine across historical AnalysisHistory records."""
    from sqlalchemy import and_, func, select

    analyzer = StockTrendAnalyzer()
    se_config = load_signal_engine_config()
    engine = SignalEngine(config=se_config)

    conditions: List[Any] = []
    if not force:
        conditions.append(AnalysisHistory.algorithm_signal.is_(None))
    if codes:
        conditions.append(AnalysisHistory.code.in_(codes))
    if start_date:
        conditions.append(func.date(AnalysisHistory.created_at) >= start_date)
    if end_date:
        conditions.append(func.date(AnalysisHistory.created_at) <= end_date)

    with db.get_session() as session:
        q = select(AnalysisHistory)
        if conditions:
            q = q.where(and_(*conditions))
        q = q.order_by(AnalysisHistory.created_at)
        if limit:
            q = q.limit(limit)
        records: List[AnalysisHistory] = list(session.execute(q).scalars().all())

    stats: Dict[str, int] = defaultdict(int)
    market_stats: Dict[str, Dict[str, int]] = {
        m: defaultdict(int) for m in ("cn", "hk", "us")
    }
    long_signals = 0
    cash_signals = 0
    skip_reasons: Dict[str, int] = defaultdict(int)
    error_reasons: Dict[str, int] = defaultdict(int)

    for record in records:
        market = _market_for(record.code or "")
        outcome = replay_one(db, record, analyzer, engine, lookback_days, force=force)
        status = outcome.get("status", "error")
        stats[status] += 1
        market_stats[market][status] += 1

        if status == "skip":
            skip_reasons[outcome.get("reason", "unknown")] += 1
            continue
        if status == "error":
            error_reasons[outcome.get("reason", "unknown")] += 1
            continue

        signal = outcome["algorithm_signal"]
        if signal["direction"] == "long":
            long_signals += 1
            market_stats[market]["long"] += 1
        else:
            cash_signals += 1
            market_stats[market]["cash"] += 1

        if commit:
            try:
                with db.get_session() as session:
                    db_record = session.get(AnalysisHistory, record.id)
                    if db_record is None:
                        error_reasons["record_disappeared"] += 1
                        continue
                    if db_record.algorithm_signal and not force:
                        # Re-check after acquiring session
                        stats["ok"] -= 1
                        stats["skip"] += 1
                        skip_reasons["already_has_signal_race"] += 1
                        continue
                    db_record.algorithm_signal = json.dumps(
                        signal, ensure_ascii=False, default=str
                    )
                    session.commit()
            except Exception as exc:
                error_reasons[f"commit_failed: {type(exc).__name__}"] += 1
                stats["ok"] -= 1
                stats["error"] += 1

    return {
        "total_candidates": len(records),
        "counts": dict(stats),
        "by_market": {
            m: dict(market_stats[m]) for m in ("cn", "hk", "us")
        },
        "long_signals": long_signals,
        "cash_signals": cash_signals,
        "skip_reasons": dict(skip_reasons),
        "error_reasons": dict(error_reasons),
        "committed": commit,
        "executed_at": datetime.now().isoformat(),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _date_from_str(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d").date()


def main() -> None:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="离线 SignalEngine 重放，回填 algorithm_signal (P0.5)",
    )
    parser.add_argument("--stocks", type=str, default=None,
                        help="股票代码逗号分隔，默认全部")
    parser.add_argument("--start", type=str, default=None,
                        help="只处理 created_at >= START")
    parser.add_argument("--end", type=str, default=None,
                        help="只处理 created_at <= END")
    parser.add_argument("--limit", type=int, default=None,
                        help="最多处理多少条 (用于 dry-run 验证)")
    parser.add_argument("--lookback-days", type=int, default=250,
                        help="趋势分析所需历史 bar 天数 (default: 250)")
    parser.add_argument("--commit", action="store_true",
                        help="实际写回数据库（默认 dry-run）")
    parser.add_argument("--force", action="store_true",
                        help="覆盖已有 algorithm_signal（P3 重放需要）")
    parser.add_argument("--json", action="store_true",
                        help="JSON 格式输出")
    args = parser.parse_args()

    codes = None
    if args.stocks:
        codes = [c.strip() for c in args.stocks.split(",") if c.strip()]

    db = DatabaseManager.get_instance()
    summary = run_replay(
        db=db,
        codes=codes,
        start_date=_date_from_str(args.start),
        end_date=_date_from_str(args.end),
        limit=args.limit,
        lookback_days=args.lookback_days,
        commit=args.commit,
        force=args.force,
    )

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
        return

    mode = "COMMIT (writes to DB)" if args.commit else "DRY-RUN (no writes)"
    print("=" * 64)
    print(f"SignalEngine Replay — {mode}")
    print("=" * 64)
    print(f"Total candidates (algorithm_signal IS NULL): {summary['total_candidates']}")
    print(f"Counts: {summary['counts']}")
    print(f"Long signals: {summary['long_signals']}")
    print(f"Cash signals: {summary['cash_signals']}")
    print()
    print("By market:")
    for market in ("cn", "hk", "us"):
        m = summary["by_market"].get(market, {})
        print(f"  {market}: {dict(m)}")
    if summary["skip_reasons"]:
        print(f"\nSkip reasons: {summary['skip_reasons']}")
    if summary["error_reasons"]:
        print(f"\nError reasons: {summary['error_reasons']}")
    print(f"\nExecuted at: {summary['executed_at']}")
    print("=" * 64)


if __name__ == "__main__":
    main()
