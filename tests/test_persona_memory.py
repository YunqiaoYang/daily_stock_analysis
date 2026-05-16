# -*- coding: utf-8 -*-
"""M3 — Senior Trader Persona memory layer.

Three layers, each independently tested:
1. CorePersonaMemory: markdown read / write / default / reset.
2. ArchivalPersonaMemory: insert + FTS recall + tag filter + count.
3. PersonaLedger: trade lookup, recent trades, trade_ids_for_account.

End-to-end smoke through ``PersonaMemory`` composite.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from src.agent.persona_memory import (
    ArchivalPersonaMemory,
    CorePersonaMemory,
    Observation,
    PersonaLedger,
    PersonaMemory,
)
from src.repositories.portfolio_repo import PortfolioRepository
from src.storage import (
    AnalysisHistory,
    DatabaseManager,
    PortfolioAccount,
    PortfolioTrade,
)


def _tmp_dir() -> Path:
    return Path(tempfile.mkdtemp())


class TestCorePersonaMemory(unittest.TestCase):
    def setUp(self):
        self.dir = _tmp_dir()
        self.path = self.dir / "core.md"

    def test_first_read_creates_default_file(self):
        core = CorePersonaMemory(path=self.path)
        content = core.read()
        self.assertTrue(self.path.exists())
        self.assertIn("资深交易员对你的认知", content)

    def test_write_round_trips(self):
        core = CorePersonaMemory(path=self.path)
        core.write("# My custom persona\n\n- prefers semiconductors")
        self.assertIn("semiconductors", core.read())

    def test_atomic_write_no_partial_state(self):
        core = CorePersonaMemory(path=self.path)
        core.write("first")
        # Even after write, no .core_*.md tmp leftover in the dir
        for f in self.dir.iterdir():
            self.assertFalse(f.name.startswith(".core_"))

    def test_reset_restores_default(self):
        core = CorePersonaMemory(path=self.path)
        core.write("garbage")
        core.reset()
        self.assertIn("资深交易员对你的认知", core.read())


class TestArchivalPersonaMemory(unittest.TestCase):
    def setUp(self):
        self.path = _tmp_dir() / "archival.db"
        self.arch = ArchivalPersonaMemory(db_path=self.path)

    def test_empty_recall_returns_nothing(self):
        self.assertEqual(self.arch.recall(account_id=1), [])
        self.assertEqual(self.arch.count(account_id=1), 0)

    def test_record_and_recall_recent(self):
        n = self.arch.record(
            account_id=1,
            observations=[
                Observation(text="用户偏好半导体板块", tags=["sector", "preference"]),
                Observation(text="账户单笔风险接受 0.5%", tags=["risk"]),
            ],
        )
        self.assertEqual(n, 2)
        out = self.arch.recall(account_id=1)
        self.assertEqual(len(out), 2)
        # Most recent first
        self.assertIn("半导体", out[0].text + out[1].text)

    def test_fts_match_query(self):
        self.arch.record(
            account_id=1,
            observations=[
                Observation(text="用户偏好半导体板块", tags=["sector"]),
                Observation(text="账户单笔风险接受 0.5%", tags=["risk"]),
            ],
        )
        # FTS5 tokeniser default is unicode61; Chinese tokenisation falls
        # back to bigram-ish behaviour. Test the matching path works.
        out = self.arch.recall(account_id=1, query="风险")
        self.assertTrue(any("风险" in o.text for o in out))

    def test_tag_filter(self):
        self.arch.record(
            account_id=1,
            observations=[
                Observation(text="A", tags=["x"]),
                Observation(text="B", tags=["y"]),
                Observation(text="C", tags=["x", "z"]),
            ],
        )
        out = self.arch.recall(account_id=1, tags=["x"])
        self.assertEqual(sorted(o.text for o in out), ["A", "C"])

    def test_min_confidence_filter(self):
        self.arch.record(
            account_id=1,
            observations=[
                Observation(text="A", confidence=0.9),
                Observation(text="B", confidence=0.3),
            ],
        )
        out = self.arch.recall(account_id=1, min_confidence=0.5)
        self.assertEqual([o.text for o in out], ["A"])

    def test_blank_observation_skipped(self):
        n = self.arch.record(
            account_id=1,
            observations=[
                Observation(text="   "),
                Observation(text=""),
                Observation(text="real"),
            ],
        )
        self.assertEqual(n, 1)

    def test_account_isolation(self):
        self.arch.record(
            account_id=1,
            observations=[Observation(text="for account 1")],
        )
        self.arch.record(
            account_id=2,
            observations=[Observation(text="for account 2")],
        )
        out1 = self.arch.recall(account_id=1)
        out2 = self.arch.recall(account_id=2)
        self.assertEqual([o.text for o in out1], ["for account 1"])
        self.assertEqual([o.text for o in out2], ["for account 2"])


def _make_db() -> DatabaseManager:
    DatabaseManager.reset_instance()
    return DatabaseManager(db_url=f"sqlite:///{_tmp_dir() / 'lg.db'}")


class TestPersonaLedger(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        with self.db.get_session() as s:
            s.add(PortfolioAccount(
                owner_id="t", name="t", broker="manual",
                market="us", base_currency="USD", is_active=True,
            ))
            s.commit()
        self.repo = PortfolioRepository(self.db)
        self.ledger = PersonaLedger(self.db)

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_get_recent_trades_empty(self):
        out = self.ledger.get_recent_trades(account_id=1)
        self.assertEqual(out, [])

    def test_get_recent_trades_with_link(self):
        with self.db.get_session() as s:
            s.add(AnalysisHistory(
                query_id="q-1", code="MU", name="MU",
                report_type="full", sentiment_score=70,
                operation_advice="买入", trend_prediction="看多",
                analysis_summary="...", ideal_buy=100.0, stop_loss=90.0,
                created_at=datetime(2026, 5, 14, 9, 0),
            ))
            s.commit()
        self.repo.add_trade(
            account_id=1, trade_uid="t-1", symbol="MU", market="us",
            currency="USD", trade_date=date(2026, 5, 16), side="buy",
            quantity=10, price=99.5, fee=0, tax=0, dedup_hash="h-1",
        )
        out = self.ledger.get_recent_trades(account_id=1)
        self.assertEqual(len(out), 1)
        lt = out[0]
        self.assertEqual(lt.symbol, "MU")
        self.assertEqual(lt.analysis_query_id, "q-1")
        self.assertAlmostEqual(lt.analysis_ideal_buy, 100.0)

    def test_get_recent_trades_without_link(self):
        # Trade with no in-window analysis → link columns NULL but row
        # still surfaces (LEFT JOIN).
        self.repo.add_trade(
            account_id=1, trade_uid="t-1", symbol="MU", market="us",
            currency="USD", trade_date=date(2026, 5, 16), side="buy",
            quantity=10, price=99.5, fee=0, tax=0, dedup_hash="h-1",
            auto_link_analysis=False,
        )
        out = self.ledger.get_recent_trades(account_id=1)
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0].analysis_history_id)
        self.assertIsNone(out[0].analysis_summary)

    def test_get_trade_by_id(self):
        self.repo.add_trade(
            account_id=1, trade_uid="t-1", symbol="MU", market="us",
            currency="USD", trade_date=date(2026, 5, 16), side="buy",
            quantity=10, price=99.5, fee=0, tax=0, dedup_hash="h-1",
            auto_link_analysis=False,
        )
        all_ids = self.ledger.trade_ids_for_account(account_id=1)
        self.assertEqual(len(all_ids), 1)
        trade = self.ledger.get_trade(all_ids[0])
        self.assertIsNotNone(trade)
        self.assertEqual(trade.symbol, "MU")

    def test_get_trade_nonexistent_returns_none(self):
        self.assertIsNone(self.ledger.get_trade(99999))
        self.assertIsNone(self.ledger.get_trade(0))


class TestPersonaMemoryComposite(unittest.TestCase):
    """End-to-end: build a PersonaMemory pointing at temp paths, do a
    full agent-style flow (write observation, recall it, look up trade).
    """

    def setUp(self):
        self.workdir = _tmp_dir()
        self.db = _make_db()
        with self.db.get_session() as s:
            s.add(PortfolioAccount(
                owner_id="t", name="t", broker="manual",
                market="us", base_currency="USD", is_active=True,
            ))
            s.commit()
        self.memory = PersonaMemory(
            core_path=self.workdir / "core.md",
            archival_db_path=self.workdir / "archival.db",
            db_manager=self.db,
        )

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_full_flow(self):
        # Core: read default + edit
        self.assertIn("资深交易员", self.memory.read_core())
        self.memory.write_core("# My persona\n- swing trader\n- 0.5% per trade")
        self.assertIn("swing trader", self.memory.read_core())

        # Archival: insert observation, recall it
        n = self.memory.add_observations(
            account_id=1,
            observations=[
                Observation(text="用户对储能板块的偏好持续",
                            tags=["sector", "preference"], confidence=0.8),
            ],
        )
        self.assertEqual(n, 1)
        out = self.memory.recall(account_id=1, tags=["sector"])
        self.assertEqual(len(out), 1)

        # Ledger: empty for this account at this stage
        recent = self.memory.recent_trades(account_id=1)
        self.assertEqual(recent, [])

        # Count grows over time
        self.memory.add_observations(
            account_id=1,
            observations=[Observation(text="另一条")],
        )
        self.assertEqual(self.memory.archival_count(account_id=1), 2)


if __name__ == "__main__":
    unittest.main()
