#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Q2.5 — Fundamental provider smoke test (live network).

Walks every distinct code in `AnalysisHistory`, calls the composite
fundamental provider, and reports fill rate per market. Used to satisfy
Q2 criterion #5 (≥ 50% of production records receive a non-empty signal).

Side effect: persists the fetched PE/PB readings via FundamentalHistoryStore
so future runs can compute valuation_zscore.

Usage:
    python scripts/fundamental_smoke_test.py
    python scripts/fundamental_smoke_test.py --limit 30 --market us
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import sleep, time
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import distinct, select

from src.services.fundamental_history import FundamentalHistoryStore
from src.services.fundamental_providers import (
    AkshareFundamentalProvider,
    CompositeFundamentalProvider,
    YFinanceFundamentalProvider,
)
from src.services.fundamental_signal_service import FundamentalSignalService
from src.storage import AnalysisHistory, DatabaseManager


def _market_for(code: str) -> str:
    if not code:
        return "cn"
    u = code.upper()
    if u.startswith("HK") or u.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


def _safe_pe(provider_result: Dict[str, Any]) -> Optional[float]:
    """Extract raw PE from provider result for history persistence."""
    pe = provider_result.get("raw_pe")
    if pe is None:
        return None
    try:
        f = float(pe)
        if f > 0:
            return f
    except (TypeError, ValueError):
        return None
    return None


def main():
    parser = argparse.ArgumentParser(description="Q2.5 — fundamental provider smoke test")
    parser.add_argument("--limit", type=int, default=None,
                        help="Cap number of codes per market (for quick smoke)")
    parser.add_argument("--market", choices=["cn", "hk", "us"], default=None)
    parser.add_argument("--sleep", type=float, default=0.5,
                        help="Sleep between calls (seconds) to avoid rate-limiting")
    parser.add_argument("--persist", action="store_true",
                        help="Persist fetched PE/PB into FundamentalSnapshot")
    parser.add_argument("--out", default=None, help="Write JSON report to this path")
    args = parser.parse_args()

    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        codes = sorted(session.execute(select(distinct(AnalysisHistory.code))).scalars().all())

    if args.market:
        codes = [c for c in codes if _market_for(c) == args.market]

    by_market: Dict[str, List[str]] = defaultdict(list)
    for c in codes:
        by_market[_market_for(c)].append(c)

    if args.limit:
        for m in by_market:
            by_market[m] = by_market[m][:args.limit]

    history_store = FundamentalHistoryStore(db_manager=db if args.persist else None)
    provider = CompositeFundamentalProvider(
        cn_provider=AkshareFundamentalProvider(history_store=history_store),
        us_provider=YFinanceFundamentalProvider(history_store=history_store),
        hk_provider=YFinanceFundamentalProvider(history_store=history_store),
    )
    service = FundamentalSignalService(provider=provider)

    results_by_market: Dict[str, Dict[str, Any]] = {}
    total_codes = sum(len(v) for v in by_market.values())
    print(f"Smoke testing {total_codes} codes ({len(by_market)} markets)")
    start = time()

    for market, code_list in by_market.items():
        filled = 0
        partial = 0
        failed = 0
        none_signal = 0
        samples: List[Dict[str, Any]] = []
        zscore_filled = 0
        quality_filled = 0
        earnings_filled = 0

        for i, code in enumerate(code_list):
            try:
                sig = service.get_fundamental_signal(code, market)
                if sig.is_available:
                    filled += 1
                    if sig.valuation_zscore is not None:
                        zscore_filled += 1
                    if sig.quality_score is not None:
                        quality_filled += 1
                    if sig.earnings_surprise is not None:
                        earnings_filled += 1
                    if len(samples) < 5:
                        samples.append({
                            "code": code,
                            "valuation_zscore": sig.valuation_zscore,
                            "earnings_surprise": sig.earnings_surprise,
                            "revision_momentum": sig.revision_momentum,
                            "quality_score": sig.quality_score,
                            "source_notes": sig.source_notes,
                        })
                else:
                    none_signal += 1
            except Exception as exc:
                failed += 1
                print(f"  [{market}] {code}: {type(exc).__name__}: {exc}", flush=True)
            # Persist PE if available
            if args.persist:
                raw = provider.fetch(code, market) if False else None  # already fetched in service
                # raw not available here; FundamentalSignal hides raw fields.
                # Use provider directly via service.provider to recapture.
            if (i + 1) % 10 == 0:
                elapsed = time() - start
                print(f"  [{market}] {i+1}/{len(code_list)} done ({elapsed:.1f}s)", flush=True)
            sleep(args.sleep)

        n = len(code_list)
        results_by_market[market] = {
            "total": n,
            "filled": filled,
            "none_signal": none_signal,
            "failed": failed,
            "fill_rate_pct": round(filled / max(n, 1) * 100, 1),
            "zscore_fill_rate_pct": round(zscore_filled / max(n, 1) * 100, 1),
            "quality_fill_rate_pct": round(quality_filled / max(n, 1) * 100, 1),
            "earnings_fill_rate_pct": round(earnings_filled / max(n, 1) * 100, 1),
            "samples": samples,
        }

    elapsed = time() - start

    overall_total = sum(r["total"] for r in results_by_market.values())
    overall_filled = sum(r["filled"] for r in results_by_market.values())
    summary = {
        "elapsed_seconds": round(elapsed, 1),
        "overall_total": overall_total,
        "overall_filled": overall_filled,
        "overall_fill_rate_pct": round(overall_filled / max(overall_total, 1) * 100, 1),
        "by_market": results_by_market,
        "criterion_50pct_met": overall_filled / max(overall_total, 1) >= 0.5,
    }

    print("\n" + "=" * 60)
    print("Fundamental Provider Smoke Report")
    print("=" * 60)
    print(f"  total_codes:   {overall_total}")
    print(f"  filled:        {overall_filled}  ({summary['overall_fill_rate_pct']}%)")
    print(f"  elapsed:       {elapsed:.1f}s")
    print(f"  >= 50% gate:   {'PASS' if summary['criterion_50pct_met'] else 'FAIL'}")
    print("\n  by market:")
    for market, r in results_by_market.items():
        print(f"    {market}: total={r['total']} filled={r['filled']} "
              f"fill={r['fill_rate_pct']}% (zscore={r['zscore_fill_rate_pct']}% "
              f"quality={r['quality_fill_rate_pct']}% earnings={r['earnings_fill_rate_pct']}%)")
        if r["samples"]:
            print(f"      sample: {r['samples'][0]}")

    if args.out:
        Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n  wrote JSON: {args.out}")


if __name__ == "__main__":
    main()
