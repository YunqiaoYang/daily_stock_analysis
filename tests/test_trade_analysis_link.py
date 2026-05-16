# -*- coding: utf-8 -*-
"""M1 — Senior Trader Persona: trade ↔ analysis_history linking.

Covers four contracts:
1. ``PortfolioTrade.analysis_history_id`` / ``analysis_query_id`` columns
   exist and round-trip through SQLAlchemy.
2. ``_apply_schema_upgrades`` adds the two columns to an existing
   ``portfolio_trades`` table that was created before the migration.
3. ``AnalysisRepository.find_latest_before`` returns the most recent
   AnalysisHistory row inside the configured time window and returns
   ``None`` outside it.
4. ``PortfolioRepository.add_trade`` auto-binds the analysis link by
   default; respects explicit IDs; and leaves the columns NULL when no
   analysis is in window.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from src.repositories.analysis_repo import AnalysisRepository
from src.repositories.portfolio_repo import PortfolioRepository
from src.storage import (
    AnalysisHistory,
    Base,
    DatabaseManager,
    PortfolioAccount,
    PortfolioTrade,
    TRADE_ANALYSIS_LINK_WINDOW_DAYS,
)


def _new_db_manager(path: str) -> DatabaseManager:
    """Reset the singleton and bind it to a fresh sqlite file."""
    DatabaseManager.reset_instance()
    return DatabaseManager(db_url=f"sqlite:///{path}")


def _seed_account(db: DatabaseManager) -> int:
    with db.get_session() as session:
        account = PortfolioAccount(
            owner_id="tester",
            name="test",
            broker="manual",
            market="us",
            base_currency="USD",
            is_active=True,
        )
        session.add(account)
        session.commit()
        return account.id


def _seed_analysis(
    db: DatabaseManager,
    *,
    code: str,
    created_at: datetime,
    query_id: str,
) -> int:
    """Insert one AnalysisHistory row and return its id."""
    with db.get_session() as session:
        row = AnalysisHistory(
            query_id=query_id,
            code=code,
            name=code,
            report_type="full",
            sentiment_score=60,
            operation_advice="持有",
            trend_prediction="看多",
            analysis_summary="test analysis",
            created_at=created_at,
        )
        session.add(row)
        session.commit()
        return row.id


class TestPortfolioTradeColumns(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        self._db_path = os.path.join(self._tmpdir, "test.db")
        self.db = _new_db_manager(self._db_path)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def test_new_columns_exist_on_fresh_schema(self) -> None:
        inspector = inspect(self.db._engine)
        cols = {c["name"] for c in inspector.get_columns("portfolio_trades")}
        self.assertIn("analysis_history_id", cols)
        self.assertIn("analysis_query_id", cols)


class TestSchemaUpgradeAddsColumns(unittest.TestCase):
    """Simulates an old DB where portfolio_trades existed before the link
    columns were added — the schema upgrade path must ALTER TABLE to
    add them in place, not silently leave them missing.
    """

    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        self._db_path = os.path.join(self._tmpdir, "old.db")
        # Build an OLD portfolio_trades table missing the link columns.
        engine = create_engine(f"sqlite:///{self._db_path}")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                """
                CREATE TABLE portfolio_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id VARCHAR(64),
                    name VARCHAR(64),
                    broker VARCHAR(32),
                    market VARCHAR(8),
                    base_currency VARCHAR(8),
                    is_active BOOLEAN
                )
                """
            )
            conn.exec_driver_sql(
                """
                CREATE TABLE portfolio_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    trade_uid VARCHAR(128),
                    symbol VARCHAR(16) NOT NULL,
                    market VARCHAR(8) NOT NULL DEFAULT 'cn',
                    currency VARCHAR(8) NOT NULL DEFAULT 'CNY',
                    trade_date DATE NOT NULL,
                    side VARCHAR(8) NOT NULL,
                    quantity FLOAT NOT NULL,
                    price FLOAT NOT NULL,
                    fee FLOAT,
                    tax FLOAT,
                    note VARCHAR(255),
                    dedup_hash VARCHAR(64),
                    created_at DATETIME
                )
                """
            )
        engine.dispose()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def test_upgrade_adds_link_columns(self) -> None:
        # Loading the DatabaseManager should trigger _apply_schema_upgrades
        # which ALTERs portfolio_trades to add the two new columns.
        db = _new_db_manager(self._db_path)
        inspector = inspect(db._engine)
        cols = {c["name"] for c in inspector.get_columns("portfolio_trades")}
        self.assertIn("analysis_history_id", cols)
        self.assertIn("analysis_query_id", cols)


class TestFindLatestBefore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        self.db = _new_db_manager(os.path.join(self._tmpdir, "fb.db"))

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def test_returns_latest_within_window(self) -> None:
        trade_day = date(2026, 5, 16)
        # 3 analyses for SNDK, ordered by created_at desc:
        # day -5 (in window), day -2 (in window, latest), day -10 (out of window)
        _ = _seed_analysis(self.db, code="SNDK",
                           created_at=datetime(2026, 5, 11, 10, 0),
                           query_id="q-5")
        latest_id = _seed_analysis(self.db, code="SNDK",
                                   created_at=datetime(2026, 5, 14, 18, 0),
                                   query_id="q-2")
        _ = _seed_analysis(self.db, code="SNDK",
                           created_at=datetime(2026, 5, 6, 10, 0),
                           query_id="q-10")

        repo = AnalysisRepository(self.db)
        row = repo.find_latest_before(
            code="SNDK", before=trade_day,
            window_days=TRADE_ANALYSIS_LINK_WINDOW_DAYS,
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.id, latest_id)
        self.assertEqual(row.query_id, "q-2")

    def test_returns_none_when_only_out_of_window(self) -> None:
        # Single analysis 30 days before the trade — out of 7-day window
        _seed_analysis(self.db, code="SNDK",
                       created_at=datetime(2026, 4, 16, 10, 0),
                       query_id="q-old")
        repo = AnalysisRepository(self.db)
        row = repo.find_latest_before(
            code="SNDK", before=date(2026, 5, 16),
            window_days=7,
        )
        self.assertIsNone(row)

    def test_returns_none_for_other_code(self) -> None:
        _seed_analysis(self.db, code="MU",
                       created_at=datetime(2026, 5, 14, 10, 0),
                       query_id="q-mu")
        repo = AnalysisRepository(self.db)
        row = repo.find_latest_before(
            code="SNDK", before=date(2026, 5, 16),
            window_days=7,
        )
        self.assertIsNone(row)

    def test_same_day_analysis_is_included(self) -> None:
        # Morning analysis on trade day should match an afternoon trade.
        _seed_analysis(self.db, code="SNDK",
                       created_at=datetime(2026, 5, 16, 9, 30),
                       query_id="q-today")
        repo = AnalysisRepository(self.db)
        row = repo.find_latest_before(
            code="SNDK", before=date(2026, 5, 16),
            window_days=7,
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.query_id, "q-today")


class TestAddTradeAutoLink(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        self.db = _new_db_manager(os.path.join(self._tmpdir, "at.db"))
        self.account_id = _seed_account(self.db)
        self.repo = PortfolioRepository(self.db)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def test_auto_binds_to_recent_analysis(self) -> None:
        analysis_id = _seed_analysis(self.db, code="SNDK",
                                     created_at=datetime(2026, 5, 14, 18, 0),
                                     query_id="q-near")
        row = self.repo.add_trade(
            account_id=self.account_id,
            trade_uid="t-1",
            symbol="SNDK",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 16),
            side="buy",
            quantity=10,
            price=1400.0,
            fee=0.0,
            tax=0.0,
            dedup_hash="d-1",
        )
        self.assertEqual(row.analysis_history_id, analysis_id)
        self.assertEqual(row.analysis_query_id, "q-near")

    def test_leaves_link_null_when_no_analysis_in_window(self) -> None:
        # No analysis_history rows at all → link stays NULL
        row = self.repo.add_trade(
            account_id=self.account_id,
            trade_uid="t-1",
            symbol="SNDK",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 16),
            side="buy",
            quantity=10,
            price=1400.0,
            fee=0.0,
            tax=0.0,
            dedup_hash="d-1",
        )
        self.assertIsNone(row.analysis_history_id)
        self.assertIsNone(row.analysis_query_id)

    def test_explicit_ids_override_auto_link(self) -> None:
        # Even though there's an in-window analysis, an explicit caller-
        # supplied id wins (used by backfill / manual import).
        auto_id = _seed_analysis(self.db, code="SNDK",
                                 created_at=datetime(2026, 5, 14, 18, 0),
                                 query_id="q-auto")
        explicit_id = _seed_analysis(self.db, code="SNDK",
                                     created_at=datetime(2026, 5, 13, 18, 0),
                                     query_id="q-explicit")
        # Re-confirm IDs differ
        self.assertNotEqual(auto_id, explicit_id)
        row = self.repo.add_trade(
            account_id=self.account_id,
            trade_uid="t-1",
            symbol="SNDK",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 16),
            side="buy",
            quantity=10,
            price=1400.0,
            fee=0.0,
            tax=0.0,
            dedup_hash="d-1",
            analysis_history_id=explicit_id,
            analysis_query_id="q-explicit",
        )
        self.assertEqual(row.analysis_history_id, explicit_id)
        self.assertEqual(row.analysis_query_id, "q-explicit")

    def test_auto_link_disabled(self) -> None:
        _seed_analysis(self.db, code="SNDK",
                       created_at=datetime(2026, 5, 14, 18, 0),
                       query_id="q-near")
        row = self.repo.add_trade(
            account_id=self.account_id,
            trade_uid="t-1",
            symbol="SNDK",
            market="us",
            currency="USD",
            trade_date=date(2026, 5, 16),
            side="buy",
            quantity=10,
            price=1400.0,
            fee=0.0,
            tax=0.0,
            dedup_hash="d-1",
            auto_link_analysis=False,
        )
        self.assertIsNone(row.analysis_history_id)
        self.assertIsNone(row.analysis_query_id)


class TestBackfillScript(unittest.TestCase):
    """Functional test of the backfill helper."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        self.db = _new_db_manager(os.path.join(self._tmpdir, "bf.db"))
        self.account_id = _seed_account(self.db)
        self.repo = PortfolioRepository(self.db)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def _insert_trade_without_link(self, symbol: str, trade_date: date, uid: str) -> int:
        return self.repo.add_trade(
            account_id=self.account_id,
            trade_uid=uid,
            symbol=symbol,
            market="us",
            currency="USD",
            trade_date=trade_date,
            side="buy",
            quantity=10,
            price=100.0,
            fee=0.0,
            tax=0.0,
            dedup_hash=uid + "-hash",
            auto_link_analysis=False,  # simulate legacy trades pre-M1
        ).id

    def test_backfill_links_eligible_trades(self) -> None:
        from scripts.backfill_trade_analysis_link import backfill

        # Trade 1: in window → should link
        analysis_id = _seed_analysis(self.db, code="SNDK",
                                     created_at=datetime(2026, 5, 14, 18, 0),
                                     query_id="q-link")
        t1 = self._insert_trade_without_link("SNDK", date(2026, 5, 16), "u-1")

        # Trade 2: no matching analysis → should remain NULL
        t2 = self._insert_trade_without_link("MU", date(2026, 5, 16), "u-2")

        stats = backfill(account_id=self.account_id, dry_run=False)
        self.assertEqual(stats["scanned"], 2)
        self.assertEqual(stats["linked"], 1)
        self.assertEqual(stats["skipped_no_candidate"], 1)

        # Verify DB state
        with self.db.get_session() as session:
            t1_row = session.get(PortfolioTrade, t1)
            t2_row = session.get(PortfolioTrade, t2)
            self.assertEqual(t1_row.analysis_history_id, analysis_id)
            self.assertEqual(t1_row.analysis_query_id, "q-link")
            self.assertIsNone(t2_row.analysis_history_id)
            self.assertIsNone(t2_row.analysis_query_id)

    def test_backfill_dry_run_does_not_write(self) -> None:
        from scripts.backfill_trade_analysis_link import backfill

        _seed_analysis(self.db, code="SNDK",
                       created_at=datetime(2026, 5, 14, 18, 0),
                       query_id="q-link")
        t1 = self._insert_trade_without_link("SNDK", date(2026, 5, 16), "u-1")

        stats = backfill(account_id=self.account_id, dry_run=True)
        self.assertEqual(stats["linked"], 1)  # would-have

        with self.db.get_session() as session:
            t1_row = session.get(PortfolioTrade, t1)
            self.assertIsNone(t1_row.analysis_history_id)  # not actually written

    def test_backfill_is_idempotent(self) -> None:
        from scripts.backfill_trade_analysis_link import backfill

        _seed_analysis(self.db, code="SNDK",
                       created_at=datetime(2026, 5, 14, 18, 0),
                       query_id="q-link")
        self._insert_trade_without_link("SNDK", date(2026, 5, 16), "u-1")

        first = backfill(account_id=self.account_id, dry_run=False)
        self.assertEqual(first["linked"], 1)

        # Second run should find no work — the trade is already linked.
        second = backfill(account_id=self.account_id, dry_run=False)
        self.assertEqual(second["scanned"], 0)
        self.assertEqual(second["linked"], 0)


if __name__ == "__main__":
    unittest.main()
