#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Daily Futu portfolio sync — backfill historical deals + refresh seed snapshot.

The original Futu sync (``PortfolioFutuSyncService.sync_account``) only writes
*today's* position snapshot as a synthetic buy. Between two manual runs the
real trade history stays invisible to the analysis pipeline. This script
plugs the gap:

1. Read the latest seed trade_date for the account (anchor point).
2. ``backfill_trades(start=anchor+1, end=today)`` to ingest real Futu deals
   into ``portfolio_trades`` (idempotent by deal_id).
3. ``sync_account(account_id, as_of=today)`` to refresh the current seed
   snapshot.
4. Optionally call ``refresh_fx_rates`` so the snapshot's HKD/USD
   conversions are not stuck on the 1:1 fallback.

Intended to be invoked from cron / GitHub Actions:

    python scripts/futu_daily_sync.py --account 1
    python scripts/futu_daily_sync.py --account 1 --start 2026-05-06

It always exits 0 unless an explicit ``--strict`` is set so a transient
Futu OpenD outage never blocks the daily analysis pipeline.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import desc, select  # noqa: E402

from src.repositories.portfolio_repo import PortfolioRepository  # noqa: E402
from src.services.portfolio_futu_sync_service import (  # noqa: E402
    FUTU_SYNC_TRADE_UID_PREFIX,
    PortfolioFutuSyncService,
)
from src.services.portfolio_service import PortfolioService  # noqa: E402
from src.storage import DatabaseManager, PortfolioTrade  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _latest_seed_trade_date(*, account_id: int) -> Optional[date]:
    """Return the trade_date of the most recent seed (synthetic) trade.

    Falls back to ``None`` when the account has never been synced — the
    caller should default to a conservative start date in that case.
    """
    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        row = session.execute(
            select(PortfolioTrade)
            .where(PortfolioTrade.account_id == account_id)
            .where(PortfolioTrade.trade_uid.like(f"{FUTU_SYNC_TRADE_UID_PREFIX}%"))
            .order_by(desc(PortfolioTrade.trade_date), desc(PortfolioTrade.id))
            .limit(1)
        ).scalar_one_or_none()
    if row is None:
        return None
    return row.trade_date


def run_daily_sync(
    *,
    account_id: int,
    start: Optional[date] = None,
    end: Optional[date] = None,
    refresh_fx: bool = True,
    strict: bool = False,
) -> int:
    """Pull historical deals + refresh today's seed snapshot. Returns 0 / 1."""
    today = end or date.today()
    if start is None:
        last = _latest_seed_trade_date(account_id=account_id)
        # When no seed exists yet, default to a 7-day lookback so the first
        # run still captures something useful but never hits the 90-day cap.
        start = (last + timedelta(days=1)) if last is not None else (today - timedelta(days=7))
    if start > today:
        logger.info("No backfill needed (start %s already >= today %s)", start, today)
        start = today

    sync_service = PortfolioFutuSyncService()
    exit_code = 0

    logger.info("Backfilling Futu deals account=%s start=%s end=%s", account_id, start, today)
    try:
        backfill = sync_service.backfill_trades(account_id=account_id, start=start, end=today)
        logger.info(
            "Backfill done: fetched=%s inserted=%s duplicates=%s skipped=%s",
            backfill["fetched_count"],
            backfill["inserted_count"],
            backfill["duplicate_count"],
            backfill["skipped_count"],
        )
        for warning in backfill.get("warnings", []):
            logger.warning("backfill: %s", warning)
    except Exception as exc:
        logger.error("Futu backfill failed: %s", exc, exc_info=True)
        exit_code = 1 if strict else 0

    logger.info("Refreshing seed snapshot account=%s as_of=%s", account_id, today)
    try:
        sync = sync_service.sync_account(account_id=account_id, as_of=today)
        logger.info(
            "Sync done: positions=%s cash_entries=%s warnings=%s",
            sync["seed_trade_count"],
            sync["cash_entry_count"],
            len(sync.get("warnings", [])),
        )
        for warning in sync.get("warnings", []):
            logger.warning("sync: %s", warning)
    except Exception as exc:
        logger.error("Futu sync_account failed: %s", exc, exc_info=True)
        exit_code = 1 if strict else 0

    if refresh_fx:
        logger.info("Refreshing FX rates account=%s", account_id)
        try:
            portfolio_service = PortfolioService(repo=PortfolioRepository())
            fx = portfolio_service.refresh_fx_rates(account_id=account_id, as_of=today)
            logger.info(
                "FX refresh: pairs=%s updated=%s stale=%s errors=%s",
                fx["pair_count"],
                fx["updated_count"],
                fx["stale_count"],
                fx["error_count"],
            )
        except Exception as exc:
            logger.warning("FX refresh failed (non-fatal): %s", exc)

    return exit_code


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Daily Futu portfolio sync (backfill deals + refresh snapshot)"
    )
    parser.add_argument("--account", type=int, required=True, help="Portfolio account id")
    parser.add_argument(
        "--start",
        type=_parse_date,
        default=None,
        help="Backfill start date (YYYY-MM-DD); defaults to the day after the last seed sync",
    )
    parser.add_argument(
        "--end",
        type=_parse_date,
        default=None,
        help="Backfill end date (YYYY-MM-DD); defaults to today",
    )
    parser.add_argument(
        "--no-fx",
        action="store_true",
        help="Skip the FX refresh step",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on any sub-step failure (default: fail-soft for cron use)",
    )
    args = parser.parse_args()
    return run_daily_sync(
        account_id=args.account,
        start=args.start,
        end=args.end,
        refresh_fx=not args.no_fx,
        strict=args.strict,
    )


if __name__ == "__main__":
    sys.exit(main())
