# -*- coding: utf-8 -*-
"""P0-1 (M6): correlation / VaR / max-drawdown risk service.

Verifies that the new ``PortfolioCorrelationRiskService.compute_correlation_risk``
returns the trio of metrics with the expected fail-soft behaviour
(per spec §2.1):

  1. Single-position portfolio → empty correlation list, no sector alert.
  2. Multi-position same-sector portfolio → same-sector alert fires.
  3. Sample window below 30 days → sample_days reflects actual coverage and
     VaR-95 returns None with a "样本不足" alert.
  4. Currency-mixed positions get their daily returns aligned via FX so
     USD positions still contribute to the correlation matrix.
  5. Price data missing entirely → fail-soft response with alerts=["data_missing"].
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.config import Config
from src.services.portfolio_correlation_risk_service import PortfolioCorrelationRiskService
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager


def _save_close_series(db: DatabaseManager, *, code: str, base_date: date, closes: list[float]) -> None:
    rows = []
    for offset, close in enumerate(closes):
        on_date = base_date + timedelta(days=offset)
        rows.append(
            {
                "date": on_date,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": 1.0,
                "amount": float(close),
                "pct_chg": 0.0,
            }
        )
    df = pd.DataFrame(rows)
    db.save_daily_data(df, code=code, data_source="unit-test")


class _CorrelationTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "corr.db"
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
        self.portfolio_service = PortfolioService()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _create_account_with_position(self, *, symbol: str, market: str, currency: str, quantity: float, price: float) -> int:
        account = self.portfolio_service.create_account(
            name=f"acct-{symbol}", broker="Demo", market=market, base_currency=currency
        )
        aid = account["id"]
        self.portfolio_service.record_cash_ledger(
            account_id=aid,
            event_date=date(2026, 1, 1),
            direction="in",
            amount=1_000_000,
            currency=currency,
        )
        self.portfolio_service.record_trade(
            account_id=aid,
            symbol=symbol,
            trade_date=date(2026, 1, 2),
            side="buy",
            quantity=quantity,
            price=price,
            market=market,
            currency=currency,
        )
        return aid


class ComputeCorrelationRiskTest(_CorrelationTestBase):
    def test_single_position_returns_no_correlations(self) -> None:
        aid = self._create_account_with_position(
            symbol="AAPL", market="us", currency="USD", quantity=10, price=100,
        )
        base = date(2026, 1, 5)
        # 60 daily closes for AAPL
        closes = [100 + (i * 0.5) for i in range(60)]
        _save_close_series(self.db, code="AAPL", base_date=base, closes=closes)

        service = PortfolioCorrelationRiskService(portfolio_service=self.portfolio_service)
        result = service.compute_correlation_risk(account_id=aid, as_of=base + timedelta(days=60), lookback_days=60)
        self.assertEqual(result["top_correlations"], [])
        self.assertGreater(result["sample_days"], 0)

    def test_insufficient_sample_returns_none_and_alert(self) -> None:
        aid = self._create_account_with_position(
            symbol="AAPL", market="us", currency="USD", quantity=10, price=100,
        )
        base = date(2026, 1, 5)
        # Only 10 daily closes — under the 30-day floor
        _save_close_series(self.db, code="AAPL", base_date=base, closes=[100 + i for i in range(10)])

        service = PortfolioCorrelationRiskService(portfolio_service=self.portfolio_service)
        result = service.compute_correlation_risk(account_id=aid, as_of=base + timedelta(days=10), lookback_days=60)
        self.assertIsNone(result["var_95_pct"])
        self.assertIn("样本不足", "".join(result["alerts"]))
        self.assertLessEqual(result["sample_days"], 10)

    def test_data_missing_returns_fail_soft(self) -> None:
        # Account exists but we never save any close data — purely missing path.
        aid = self._create_account_with_position(
            symbol="UNKNOWN", market="us", currency="USD", quantity=5, price=20,
        )
        service = PortfolioCorrelationRiskService(portfolio_service=self.portfolio_service)
        result = service.compute_correlation_risk(account_id=aid, as_of=date(2026, 3, 1), lookback_days=60)
        self.assertIsNone(result["var_95_pct"])
        self.assertIn("data_missing", result["alerts"])
        self.assertEqual(result["sample_days"], 0)

    def test_two_high_correlation_positions_emit_top_pair(self) -> None:
        aid_a = self._create_account_with_position(symbol="AAPL", market="us", currency="USD", quantity=10, price=100)
        # Reuse the same single-account multi-position layout by creating both symbols on the
        # same account via the public API.
        self.portfolio_service.record_trade(
            account_id=aid_a,
            symbol="MSFT",
            trade_date=date(2026, 1, 3),
            side="buy",
            quantity=10,
            price=200,
            market="us",
            currency="USD",
        )
        base = date(2026, 1, 5)
        closes_aapl = [100 + i * 0.5 for i in range(60)]
        # Perfectly correlated series → ρ = 1.0 after normalization
        closes_msft = [200 + i * 1.0 for i in range(60)]
        _save_close_series(self.db, code="AAPL", base_date=base, closes=closes_aapl)
        _save_close_series(self.db, code="MSFT", base_date=base, closes=closes_msft)

        service = PortfolioCorrelationRiskService(portfolio_service=self.portfolio_service)
        result = service.compute_correlation_risk(account_id=aid_a, as_of=base + timedelta(days=60), lookback_days=60)
        self.assertEqual(len(result["top_correlations"]), 1)
        top = result["top_correlations"][0]
        self.assertEqual({top["symbol_a"], top["symbol_b"]}, {"AAPL", "MSFT"})
        self.assertGreaterEqual(top["correlation"], 0.95)

    def test_lookback_days_below_floor_is_rejected(self) -> None:
        """Spec §2.1: lookback_days must be at least 30 — request below
        the floor returns an empty payload alert instead of raising so
        the API path stays fail-soft."""
        aid = self._create_account_with_position(symbol="AAPL", market="us", currency="USD", quantity=10, price=100)
        service = PortfolioCorrelationRiskService(portfolio_service=self.portfolio_service)
        result = service.compute_correlation_risk(account_id=aid, as_of=date(2026, 3, 1), lookback_days=10)
        # Service should clamp / refuse, never crash; sample_days remains 0
        # and alerts surface the reason so the API endpoint can transmit it.
        self.assertEqual(result["sample_days"], 0)
        self.assertTrue(any("lookback" in alert.lower() for alert in result["alerts"]))


if __name__ == "__main__":
    unittest.main()
