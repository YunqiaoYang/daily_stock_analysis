# -*- coding: utf-8 -*-
"""P0-4 (M6): UNIQUE(account_id, trade_uid) + account-prefixed Futu UIDs.

The unique constraint already lives in src/storage.py (see
``uix_portfolio_trade_uid``); these tests pin the data-integrity
contract so a future migration can't silently regress it. They also
prove the new ``make_seed_trade_uid`` / ``make_real_deal_trade_uid``
helpers embed the account_id, while the legacy uid shape still
classifies as a seed trade (so existing rows remain replay-safe until
the migration script ports them).
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.config import Config
from src.repositories.portfolio_repo import (
    DuplicateTradeUidError,
    PortfolioRepository,
)
from src.services.portfolio_futu_sync_service import (
    FUTU_REAL_DEAL_UID_PREFIX,
    FUTU_SYNC_TRADE_UID_PREFIX,
    PortfolioFutuSyncService,
    make_real_deal_trade_uid,
    make_seed_trade_uid,
)
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager, PortfolioTrade


class _TradeUidTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "uid_uniqueness.db"
        self.env_path.write_text(
            "\n".join(
                [
                    "STOCK_LIST=600519",
                    "GEMINI_API_KEY=test",
                    "ADMIN_AUTH_ENABLED=false",
                    f"DATABASE_PATH={self.db_path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        os.environ["ENV_FILE"] = str(self.env_path)
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()
        self.service = PortfolioService()
        self.repo = PortfolioRepository()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _make_account(self, name: str = "Demo") -> int:
        acct = self.service.create_account(name=name, broker="Demo", market="us", base_currency="USD")
        self.service.record_cash_ledger(
            account_id=acct["id"],
            event_date=date(2026, 1, 1),
            direction="in",
            amount=100_000,
            currency="USD",
        )
        return acct["id"]


class TradeUidUniquenessTest(_TradeUidTestBase):
    def test_same_account_same_uid_is_rejected(self) -> None:
        aid = self._make_account()
        with self.repo.portfolio_write_session() as session:
            self.repo.add_trade_in_session(
                session=session,
                account_id=aid,
                trade_uid="dupe:test:1",
                symbol="AAPL",
                market="us",
                currency="USD",
                trade_date=date(2026, 1, 5),
                side="buy",
                quantity=10,
                price=100,
                fee=0,
                tax=0,
            )
        with self.assertRaises(DuplicateTradeUidError):
            with self.repo.portfolio_write_session() as session:
                self.repo.add_trade_in_session(
                    session=session,
                    account_id=aid,
                    trade_uid="dupe:test:1",
                    symbol="AAPL",
                    market="us",
                    currency="USD",
                    trade_date=date(2026, 1, 6),
                    side="buy",
                    quantity=5,
                    price=110,
                    fee=0,
                    tax=0,
                )

    def test_different_accounts_can_share_uid(self) -> None:
        aid_a = self._make_account(name="A")
        aid_b = self._make_account(name="B")
        # account A gets the uid first
        with self.repo.portfolio_write_session() as session:
            self.repo.add_trade_in_session(
                session=session,
                account_id=aid_a,
                trade_uid="shared:uid:1",
                symbol="AAPL",
                market="us",
                currency="USD",
                trade_date=date(2026, 1, 5),
                side="buy",
                quantity=10,
                price=100,
                fee=0,
                tax=0,
            )
        # account B can reuse the same uid (UNIQUE is per-account)
        with self.repo.portfolio_write_session() as session:
            self.repo.add_trade_in_session(
                session=session,
                account_id=aid_b,
                trade_uid="shared:uid:1",
                symbol="AAPL",
                market="us",
                currency="USD",
                trade_date=date(2026, 1, 5),
                side="buy",
                quantity=5,
                price=110,
                fee=0,
                tax=0,
            )


class TradeUidHelpersTest(unittest.TestCase):
    """The new helpers embed the account id and stay backward-compatible
    with the legacy prefix shape."""

    def test_make_seed_trade_uid_embeds_account_id(self) -> None:
        uid = make_seed_trade_uid(account_id=42, market="us", symbol="NVDA")
        self.assertIn(":42:", uid)
        self.assertTrue(uid.startswith(FUTU_SYNC_TRADE_UID_PREFIX))

    def test_make_real_deal_trade_uid_embeds_account_id(self) -> None:
        uid = make_real_deal_trade_uid(account_id=7, deal_id="abc-123")
        self.assertIn(":7:", uid)
        self.assertTrue(uid.startswith(FUTU_REAL_DEAL_UID_PREFIX))
        self.assertTrue(uid.endswith("abc-123"))

    def test_is_seed_trade_recognises_both_old_and_new_prefixes(self) -> None:
        legacy = PortfolioTrade(
            account_id=1,
            trade_uid="futu_sync_seed:trade:us:NVDA",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=date(2026, 1, 5),
            side="buy",
            quantity=1,
            price=1,
        )
        new_style = PortfolioTrade(
            account_id=1,
            trade_uid=make_seed_trade_uid(account_id=1, market="us", symbol="NVDA"),
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=date(2026, 1, 5),
            side="buy",
            quantity=1,
            price=1,
        )
        self.assertTrue(PortfolioFutuSyncService._is_seed_trade(legacy))
        self.assertTrue(PortfolioFutuSyncService._is_seed_trade(new_style))

    def test_is_real_deal_trade_recognises_both_old_and_new_prefixes(self) -> None:
        legacy = PortfolioTrade(
            account_id=1,
            trade_uid="futu_real:deal:DEAL_ABC",
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=date(2026, 1, 5),
            side="buy",
            quantity=1,
            price=1,
        )
        new_style = PortfolioTrade(
            account_id=1,
            trade_uid=make_real_deal_trade_uid(account_id=1, deal_id="DEAL_ABC"),
            symbol="NVDA",
            market="us",
            currency="USD",
            trade_date=date(2026, 1, 5),
            side="buy",
            quantity=1,
            price=1,
        )
        self.assertTrue(PortfolioFutuSyncService._is_real_deal_trade(legacy))
        self.assertTrue(PortfolioFutuSyncService._is_real_deal_trade(new_style))


if __name__ == "__main__":
    unittest.main()
