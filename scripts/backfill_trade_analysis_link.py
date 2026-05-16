#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M1 — Senior Trader Persona: one-shot backfill for trade ↔ analysis link.

For every PortfolioTrade where analysis_history_id is NULL, look up the most
recent AnalysisHistory row for the same symbol whose created_at falls inside
``TRADE_ANALYSIS_LINK_WINDOW_DAYS`` before the trade_date. If found, write
both ``analysis_history_id`` and ``analysis_query_id`` columns in place.

Idempotent: trades that already carry a link are skipped. Reports a per-
market mapping rate at the end so you can judge how thin the historical
analysis coverage is.

Usage:
    python scripts/backfill_trade_analysis_link.py            # all accounts
    python scripts/backfill_trade_analysis_link.py --account 1
    python scripts/backfill_trade_analysis_link.py --dry-run  # report only

This is safe to re-run — the WHERE clause excludes already-linked rows.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, update

from src.repositories.analysis_repo import AnalysisRepository
from src.storage import (
    DatabaseManager,
    PortfolioTrade,
    TRADE_ANALYSIS_LINK_WINDOW_DAYS,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _backfill_one_trade(
    repo: AnalysisRepository,
    trade: PortfolioTrade,
) -> Optional[tuple]:
    """Return (analysis_history_id, query_id) or None when no candidate."""
    row = repo.find_latest_before(
        code=trade.symbol,
        before=trade.trade_date,
        window_days=TRADE_ANALYSIS_LINK_WINDOW_DAYS,
    )
    if row is None:
        return None
    return (row.id, row.query_id)


def backfill(
    *,
    account_id: Optional[int] = None,
    dry_run: bool = False,
) -> dict:
    """Walk unlinked trades and apply the auto-link. Return a stats dict."""
    db = DatabaseManager.get_instance()
    analysis_repo = AnalysisRepository(db)

    stats = {
        "scanned": 0,
        "linked": 0,
        "skipped_no_candidate": 0,
        "errors": 0,
        "by_market": Counter(),
        "linked_by_market": Counter(),
    }

    with db.get_session() as session:
        stmt = select(PortfolioTrade).where(PortfolioTrade.analysis_history_id.is_(None))
        if account_id is not None:
            stmt = stmt.where(PortfolioTrade.account_id == account_id)
        trades = list(session.execute(stmt).scalars().all())

    logger.info(
        "Backfill scanning %d unlinked trade(s)%s (window=%d days)",
        len(trades),
        f" for account_id={account_id}" if account_id is not None else "",
        TRADE_ANALYSIS_LINK_WINDOW_DAYS,
    )

    updates: list[tuple] = []  # (trade_id, analysis_id, query_id)
    for trade in trades:
        stats["scanned"] += 1
        stats["by_market"][trade.market] += 1
        try:
            resolved = _backfill_one_trade(analysis_repo, trade)
        except Exception as exc:
            logger.warning("Backfill failed for trade_id=%s symbol=%s: %s",
                           trade.id, trade.symbol, exc)
            stats["errors"] += 1
            continue
        if resolved is None:
            stats["skipped_no_candidate"] += 1
            continue
        analysis_id, query_id = resolved
        updates.append((trade.id, analysis_id, query_id))
        stats["linked"] += 1
        stats["linked_by_market"][trade.market] += 1

    if dry_run:
        logger.info("DRY-RUN — would have linked %d trade(s); skipping writes",
                    len(updates))
    else:
        with db.get_session() as session:
            for trade_id, analysis_id, query_id in updates:
                session.execute(
                    update(PortfolioTrade)
                    .where(PortfolioTrade.id == trade_id)
                    .values(
                        analysis_history_id=analysis_id,
                        analysis_query_id=query_id,
                    )
                )
            session.commit()
        logger.info("Backfill wrote %d link(s)", len(updates))

    rate = (stats["linked"] / stats["scanned"] * 100) if stats["scanned"] else 0.0
    logger.info("=== Backfill summary ===")
    logger.info("  scanned: %d", stats["scanned"])
    logger.info("  linked: %d (%.1f%%)", stats["linked"], rate)
    logger.info("  no candidate in window: %d", stats["skipped_no_candidate"])
    logger.info("  errors: %d", stats["errors"])
    for market, total in sorted(stats["by_market"].items()):
        linked_m = stats["linked_by_market"][market]
        pct = (linked_m / total * 100) if total else 0.0
        logger.info("  %s: %d / %d (%.1f%%)", market, linked_m, total, pct)

    # Make Counters JSON-friendly for the caller
    stats["by_market"] = dict(stats["by_market"])
    stats["linked_by_market"] = dict(stats["linked_by_market"])
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill trade↔analysis link")
    parser.add_argument("--account", type=int, default=None,
                        help="Limit to a single account_id")
    parser.add_argument("--dry-run", action="store_true",
                        help="Compute the mapping but do not write to DB")
    args = parser.parse_args()
    backfill(account_id=args.account, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
