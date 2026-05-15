#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Q3.2 — Daily backtest persistence job.

Runs the BacktestPersistenceService over a recent window so the BacktestResult
and BacktestSummary tables accumulate v2-engine evaluations for downstream
metrics + Kelly inputs.

Usage:
    python scripts/daily_backtest_persistence.py --start 2026-04-01 --end 2026-05-08
    python scripts/daily_backtest_persistence.py --days-back 14 --eval-window-days 10
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.services.backtest_persistence_service import BacktestPersistenceService
from src.storage import DatabaseManager


def main() -> int:
    parser = argparse.ArgumentParser(description="Q3.2 — daily backtest persistence")
    parser.add_argument("--start", type=str, default=None, help="YYYY-MM-DD")
    parser.add_argument("--end", type=str, default=None, help="YYYY-MM-DD")
    parser.add_argument("--days-back", type=int, default=14,
                        help="Used when --start/--end not set: persist the last N days")
    parser.add_argument("--eval-window-days", type=int, default=10)
    parser.add_argument("--engine-version", type=str, default="v2")
    parser.add_argument("--stocks", type=str, default=None,
                        help="Optional comma-separated code list filter")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.start and args.end:
        start = datetime.strptime(args.start, "%Y-%m-%d").date()
        end = datetime.strptime(args.end, "%Y-%m-%d").date()
    else:
        end = date.today()
        start = end - timedelta(days=args.days_back)

    codes = None
    if args.stocks:
        codes = [c.strip() for c in args.stocks.split(",") if c.strip()]

    db = DatabaseManager.get_instance()
    svc = BacktestPersistenceService(db)
    result = svc.persist_range(
        start_date=start,
        end_date=end,
        codes=codes,
        eval_window_days=args.eval_window_days,
        engine_version=args.engine_version,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print("=" * 60)
        print("Daily backtest persistence")
        print("=" * 60)
        print(f"  range:           {start} ~ {end}")
        print(f"  eval_window:     {args.eval_window_days}  engine: {args.engine_version}")
        print(f"  scanned:         {result['scanned']}")
        print(f"  persisted:       {result['persisted']}  "
              f"(inserted={result['inserted']} upserted={result['upserted']})")
        print(f"  skipped:         {result['skipped']}")
        print(f"  errors:          {result['errors']}")
        print(f"  as_of:           {result['as_of']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
