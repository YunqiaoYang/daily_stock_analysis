#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0-4 (M6) — migrate portfolio_trades to enforce UNIQUE(account_id, trade_uid).

History
-------
The ``UniqueConstraint('account_id', 'trade_uid')`` was already declared
in ``src/storage.py`` when this script was written, so any database
created from a fresh schema is already safe. The script exists for
**rescue** scenarios: a database that was created with an older schema
revision may carry pre-existing duplicate rows (e.g. two concurrent
``backfill_trades`` runs landed the same Futu deal_id twice before the
constraint shipped). Applying the constraint via Alembic would fail
hard against that data, so this helper:

  1. Lists duplicate ``(account_id, trade_uid)`` pairs (dry-run mode).
  2. With ``--apply`` it renames every duplicate beyond the oldest row
     to ``<uid>::dup<n>`` so the unique constraint can be created.
  3. Calls ``CREATE UNIQUE INDEX IF NOT EXISTS`` to install the
     constraint (no-op when SQLAlchemy already created it).

The script is idempotent — run it twice and the second pass reports
zero duplicates.

Usage
-----

    # See what would change (default mode).
    python scripts/migrate_portfolio_trade_uid_unique.py

    # Actually rename duplicates and install the index.
    python scripts/migrate_portfolio_trade_uid_unique.py --apply

The DB path is read from the same ``DATABASE_PATH`` env var the rest
of the project uses; defaults to ``./data/stock_analysis.db``.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from src.storage import DatabaseManager, PortfolioTrade  # noqa: E402

logger = logging.getLogger("migrate_portfolio_trade_uid_unique")


def _gather_duplicates(db: DatabaseManager) -> list[tuple[int, str, list[int]]]:
    """Return a list of (account_id, trade_uid, [duplicate_row_ids])."""

    groups: dict[tuple[int, str], list[int]] = {}
    with db.get_session() as session:
        rows = session.execute(
            select(
                PortfolioTrade.id,
                PortfolioTrade.account_id,
                PortfolioTrade.trade_uid,
            ).order_by(PortfolioTrade.id)
        ).all()
    for row_id, account_id, trade_uid in rows:
        if not trade_uid:
            continue
        key = (int(account_id), str(trade_uid))
        groups.setdefault(key, []).append(int(row_id))

    duplicates: list[tuple[int, str, list[int]]] = []
    for (account_id, trade_uid), row_ids in groups.items():
        if len(row_ids) > 1:
            # Preserve the oldest (smallest id) — rename the rest.
            duplicates.append((account_id, trade_uid, row_ids[1:]))
    return duplicates


def _rename_duplicates(db: DatabaseManager, duplicates: list[tuple[int, str, list[int]]]) -> int:
    renamed = 0
    with db.get_session() as session:
        for account_id, trade_uid, ids_to_rename in duplicates:
            for offset, row_id in enumerate(ids_to_rename, start=1):
                new_uid = f"{trade_uid}::dup{offset}"
                session.execute(
                    PortfolioTrade.__table__.update()
                    .where(PortfolioTrade.id == row_id)
                    .values(trade_uid=new_uid)
                )
                renamed += 1
                logger.info(
                    "renamed trade_uid id=%s account_id=%s old=%s new=%s",
                    row_id,
                    account_id,
                    trade_uid,
                    new_uid,
                )
        session.commit()
    return renamed


def _ensure_unique_index(db: DatabaseManager) -> bool:
    """CREATE UNIQUE INDEX IF NOT EXISTS — idempotent."""

    with db.get_session() as session:
        # SQLite + Postgres both support this. SQLAlchemy's UniqueConstraint
        # is named ``uix_portfolio_trade_uid``; we create the index with the
        # same name so no duplicate object is created.
        session.execute(
            __import__("sqlalchemy").text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uix_portfolio_trade_uid ON portfolio_trades(account_id, trade_uid)"
            )
        )
        session.commit()
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually rename duplicates and install the unique index. "
        "Default is dry-run: only report what would change.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Verbose logging.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    db_path = os.environ.get("DATABASE_PATH", str(ROOT / "data" / "stock_analysis.db"))
    if not Path(db_path).exists():
        logger.error("database not found at %s — set DATABASE_PATH or run from repo root", db_path)
        return 2

    db = DatabaseManager.get_instance()

    duplicates = _gather_duplicates(db)
    if not duplicates:
        logger.info("no duplicate (account_id, trade_uid) pairs found — database is already safe")
        if args.apply:
            _ensure_unique_index(db)
            logger.info("unique index re-asserted (no-op when already present)")
        return 0

    total_extra = sum(len(ids) for _, _, ids in duplicates)
    logger.info(
        "found %d duplicate groups covering %d extra rows",
        len(duplicates),
        total_extra,
    )
    for account_id, trade_uid, ids in duplicates:
        logger.info(
            "  account_id=%s trade_uid=%s would rename row_ids=%s",
            account_id,
            trade_uid,
            ids,
        )

    if not args.apply:
        logger.info("dry-run complete — re-run with --apply to perform the renames")
        return 1

    renamed = _rename_duplicates(db, duplicates)
    logger.info("renamed %d rows", renamed)
    _ensure_unique_index(db)
    logger.info("unique index installed (or already present)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
