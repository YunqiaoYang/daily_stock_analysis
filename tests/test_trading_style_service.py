# -*- coding: utf-8 -*-
"""M2 — Senior Trader Persona: TradingStyleService.

Each metric gets independent unit coverage with deterministic fixtures;
end-to-end ``compute_profile`` runs against a fully seeded in-memory DB.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock

from src.repositories.portfolio_repo import PortfolioRepository
from src.services.trading_style_service import (
    TradingStyleService,
    _compute_concentration,
    _compute_disposition_ratio,
    _compute_fomo_score,
    _compute_hold_asymmetry,
    _compute_plan_adherence,
    _compute_revenge_gap_hours,
    _compute_sizing_dispersion,
)
from src.storage import (
    AnalysisHistory,
    DatabaseManager,
    PortfolioAccount,
    PortfolioPosition,
    PortfolioTrade,
    StockDaily,
    TradingStyleSnapshot,
)


def _new_db(name: str = "ts.db") -> DatabaseManager:
    DatabaseManager.reset_instance()
    tmpdir = tempfile.mkdtemp()
    return DatabaseManager(db_url=f"sqlite:///{os.path.join(tmpdir, name)}")


def _make_position(symbol: str, mv: float, qty: float = 10.0) -> PortfolioPosition:
    p = PortfolioPosition(
        account_id=1, symbol=symbol, market="us", currency="USD",
        quantity=qty, avg_cost=mv / qty if qty else 0, total_cost=mv,
        last_price=mv / qty if qty else 0, market_value_base=mv,
        unrealized_pnl_base=0,
    )
    return p


def _make_buy(symbol: str, qty: float, price: float, trade_date: date) -> PortfolioTrade:
    return PortfolioTrade(
        account_id=1, symbol=symbol, market="us", currency="USD",
        trade_date=trade_date, side="buy", quantity=qty, price=price,
        fee=0, tax=0,
    )


# ── unit tests: individual metric pure functions ───────────────────────


class TestDispositionRatio(unittest.TestCase):
    def test_low_sample(self):
        lots = [{"realized_pnl": 1.0}, {"realized_pnl": -1.0}]
        m = _compute_disposition_ratio(lots)
        self.assertIsNone(m.value)
        self.assertEqual(m.confidence, "low_sample")

    def test_ratio_above_one_signals_disposition(self):
        # 6 winners, 2 losers → ratio 3.0, classic disposition effect
        lots = [{"realized_pnl": 1.0}] * 6 + [{"realized_pnl": -1.0}] * 2
        m = _compute_disposition_ratio(lots)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 3.0)
        self.assertEqual(m.sample_size, 8)

    def test_all_winners_marked_specially(self):
        lots = [{"realized_pnl": 1.0}] * 6
        m = _compute_disposition_ratio(lots)
        self.assertIsNone(m.value)
        self.assertIn("all_winners", m.notes)


class TestHoldAsymmetry(unittest.TestCase):
    def test_signature_below_one_means_disposition_effect(self):
        # Winners held 3 days, losers held 30 days → 3/30 = 0.1
        lots = [
            {"realized_pnl": 1.0, "hold_days": 3},
            {"realized_pnl": 1.0, "hold_days": 3},
            {"realized_pnl": 1.0, "hold_days": 3},
            {"realized_pnl": -1.0, "hold_days": 30},
            {"realized_pnl": -1.0, "hold_days": 30},
        ]
        m = _compute_hold_asymmetry(lots)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 0.1, places=2)

    def test_requires_both_winners_and_losers(self):
        lots = [{"realized_pnl": 1.0, "hold_days": 5}] * 5
        m = _compute_hold_asymmetry(lots)
        self.assertIsNone(m.value)
        self.assertIn("winners and losers", m.notes)


class TestFomoScore(unittest.TestCase):
    def test_low_sample(self):
        buys = [_make_buy("X", 1, 1, date(2026, 1, 1))]
        m = _compute_fomo_score(buys, {})
        self.assertEqual(m.confidence, "low_sample")

    def test_threshold_logic(self):
        # 5 buys: 3 with prior 10% rise (fomo), 2 with 2% rise
        buys = [_make_buy(f"X{i}", 1, 1, date(2026, 1, i + 1)) for i in range(5)]
        lookback = {
            ("X0", date(2026, 1, 1)): 10.0,
            ("X1", date(2026, 1, 2)): 12.0,
            ("X2", date(2026, 1, 3)): 15.0,
            ("X3", date(2026, 1, 4)): 2.0,
            ("X4", date(2026, 1, 5)): 3.0,
        }
        m = _compute_fomo_score(buys, lookback, threshold_pct=8.0)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 0.6)
        self.assertEqual(m.sample_size, 5)


class TestPlanAdherence(unittest.TestCase):
    def test_within_tolerance_counts(self):
        # 5 buys, 4 within ±3%, 1 way off
        rows = [
            {"trade_price": 100.0, "analysis_ideal_buy": 99.0, "analysis_stop_loss": 90.0},
            {"trade_price": 100.5, "analysis_ideal_buy": 100.0, "analysis_stop_loss": 90.0},
            {"trade_price": 200.0, "analysis_ideal_buy": 198.0, "analysis_stop_loss": 180.0},
            {"trade_price": 50.0, "analysis_ideal_buy": 50.5, "analysis_stop_loss": 45.0},
            {"trade_price": 120.0, "analysis_ideal_buy": 100.0, "analysis_stop_loss": 90.0},  # 20% off
        ]
        m = _compute_plan_adherence(rows)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 0.8)
        self.assertEqual(m.sample_size, 5)

    def test_falls_back_to_stop_loss(self):
        rows = [
            {"trade_price": 95.0, "analysis_ideal_buy": None, "analysis_stop_loss": 94.0},
        ] * 5
        m = _compute_plan_adherence(rows)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 1.0)  # all within ±3% of 94

    def test_low_sample(self):
        rows = [
            {"trade_price": 100.0, "analysis_ideal_buy": 99.0, "analysis_stop_loss": 90.0},
        ] * 3
        m = _compute_plan_adherence(rows)
        self.assertEqual(m.confidence, "low_sample")


class TestRevengeGapHours(unittest.TestCase):
    def test_immediate_re_entry_detected(self):
        # Losing exit at 2026-01-01 16:00, next buy 2026-01-02 16:00 = 24h
        closed = [
            {"realized_pnl": -10.0, "loss_realized_at": datetime(2026, 1, 1, 16, 0)},
            {"realized_pnl": -10.0, "loss_realized_at": datetime(2026, 1, 3, 16, 0)},
            {"realized_pnl": -10.0, "loss_realized_at": datetime(2026, 1, 5, 16, 0)},
        ]
        buys = [
            _make_buy("X", 1, 1, date(2026, 1, 2)),   # 24h after Jan 1 loss
            _make_buy("Y", 1, 1, date(2026, 1, 4)),   # 24h after Jan 3 loss
            _make_buy("Z", 1, 1, date(2026, 1, 7)),   # 48h after Jan 5 loss
        ]
        m = _compute_revenge_gap_hours(closed, buys)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 24.0)

    def test_no_losing_lots_returns_none(self):
        m = _compute_revenge_gap_hours([], [])
        self.assertIsNone(m.value)
        self.assertEqual(m.confidence, "no_data")


class TestConcentration(unittest.TestCase):
    def test_single_position_is_one(self):
        positions = [_make_position("A", 100.0)]
        m = _compute_concentration(positions)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 1.0)

    def test_even_split_is_one_over_n(self):
        # 4 equal positions → Herfindahl = 4 * (0.25)² = 0.25
        positions = [_make_position(c, 100.0) for c in ("A", "B", "C", "D")]
        m = _compute_concentration(positions)
        self.assertAlmostEqual(m.value, 0.25)
        self.assertEqual(m.sample_size, 4)

    def test_no_positions_returns_none(self):
        m = _compute_concentration([])
        self.assertIsNone(m.value)


class TestSizingDispersion(unittest.TestCase):
    def test_equal_sizes_dispersion_is_zero(self):
        buys = [_make_buy("X", 10, 100, date(2026, 1, i + 1)) for i in range(5)]
        m = _compute_sizing_dispersion(buys)
        self.assertEqual(m.confidence, "ok")
        self.assertAlmostEqual(m.value, 0.0)

    def test_wildly_different_sizes_have_high_cv(self):
        # Notionals: 1000, 1000, 1000, 1000, 50000
        buys = [
            _make_buy("X", 10, 100, date(2026, 1, 1)),
            _make_buy("X", 10, 100, date(2026, 1, 2)),
            _make_buy("X", 10, 100, date(2026, 1, 3)),
            _make_buy("X", 10, 100, date(2026, 1, 4)),
            _make_buy("X", 500, 100, date(2026, 1, 5)),
        ]
        m = _compute_sizing_dispersion(buys)
        self.assertEqual(m.confidence, "ok")
        self.assertGreater(m.value, 1.0)  # CV > 1 = very dispersed

    def test_low_sample(self):
        buys = [_make_buy("X", 10, 100, date(2026, 1, 1))] * 3
        m = _compute_sizing_dispersion(buys)
        self.assertEqual(m.confidence, "low_sample")


# ── integration tests against real DB layer ───────────────────────────


class TestComputeProfileE2E(unittest.TestCase):
    def setUp(self):
        self.db = _new_db()
        with self.db.get_session() as s:
            s.add(PortfolioAccount(
                owner_id="t", name="t", broker="manual",
                market="us", base_currency="USD", is_active=True,
            ))
            s.commit()
        self.repo = PortfolioRepository(self.db)
        self.svc = TradingStyleService(self.db)

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_empty_account_returns_low_sample_everywhere(self):
        profile = self.svc.compute_profile(account_id=1)
        self.assertIsNone(profile.disposition_ratio.value)
        self.assertIsNone(profile.fomo_score.value)
        self.assertIsNone(profile.concentration_herfindahl.value)
        self.assertEqual(profile.total_trades_considered, 0)
        self.assertIn("样本不足", profile.summary)

    def test_concentration_with_positions(self):
        with self.db.get_session() as s:
            s.add(_make_position("A", 100.0))
            s.add(_make_position("B", 100.0))
            s.commit()
        profile = self.svc.compute_profile(account_id=1)
        self.assertAlmostEqual(profile.concentration_herfindahl.value, 0.5)

    def test_plan_adherence_via_real_link(self):
        # Seed analysis with ideal_buy=100, buy at 100.5 (within ±3%)
        for i in range(5):
            d = date(2026, 1, i + 1)
            with self.db.get_session() as s:
                s.add(AnalysisHistory(
                    query_id=f"q-{i}", code="SNDK", name="SNDK",
                    report_type="full", sentiment_score=60,
                    operation_advice="买入", trend_prediction="看多",
                    analysis_summary="x",
                    ideal_buy=100.0, stop_loss=95.0,
                    created_at=datetime(2026, 1, i + 1, 9, 0),
                ))
                s.commit()
            self.repo.add_trade(
                account_id=1, trade_uid=f"u-{i}", symbol="SNDK",
                market="us", currency="USD", trade_date=d, side="buy",
                quantity=1, price=100.5, fee=0, tax=0,
                dedup_hash=f"h-{i}", auto_link_analysis=True,
            )
        profile = self.svc.compute_profile(account_id=1)
        self.assertEqual(profile.plan_adherence.confidence, "ok")
        self.assertAlmostEqual(profile.plan_adherence.value, 1.0)

    def test_fomo_via_real_stock_daily(self):
        # Seed 6 daily bars + 5 buys, each buy follows a 10% rise.
        with self.db.get_session() as s:
            base_price = 100.0
            for i in range(20):
                d = date(2026, 1, i + 1)
                price = base_price * (1.0 + 0.02 * i)
                s.add(StockDaily(
                    code="X", date=d,
                    open=price, high=price, low=price, close=price,
                    volume=1, amount=1,
                ))
            s.commit()
        # 5 buys, each at 2026-01-08..12 — prior 5 days have ~+10% trend
        for i in range(5):
            d = date(2026, 1, 8 + i)
            self.repo.add_trade(
                account_id=1, trade_uid=f"u-{i}", symbol="X",
                market="us", currency="USD", trade_date=d, side="buy",
                quantity=1, price=120.0, fee=0, tax=0,
                dedup_hash=f"h-{i}", auto_link_analysis=False,
            )
        profile = self.svc.compute_profile(account_id=1)
        self.assertEqual(profile.fomo_score.confidence, "ok")
        # Expect all 5 buys flagged as FOMO (prior 5d rise > 8%)
        self.assertGreater(profile.fomo_score.value, 0.5)

    def test_realized_pnl_via_fifo_replay(self):
        # Buy 10 @ 100 on day 1, sell 5 @ 110 on day 5 (winner, 10 days)
        # Buy 5 @ 200 on day 2, sell 5 @ 180 on day 8 (loser)
        # Buy 8 @ 50 on day 3, sell 8 @ 60 on day 4 (winner)
        # Buy 6 @ 30 on day 4, sell 6 @ 25 on day 10 (loser)
        # Buy 3 @ 80 on day 5, sell 3 @ 85 on day 12 (winner)
        # → 3 winners, 2 losers, disposition_ratio = 1.5
        with self.db.get_session() as s:
            trades = [
                ("A", "buy",   10, 100, date(2026, 1, 1)),
                ("B", "buy",    5, 200, date(2026, 1, 2)),
                ("C", "buy",    8,  50, date(2026, 1, 3)),
                ("C", "sell",   8,  60, date(2026, 1, 4)),
                ("D", "buy",    6,  30, date(2026, 1, 4)),
                ("A", "sell",   5, 110, date(2026, 1, 5)),
                ("E", "buy",    3,  80, date(2026, 1, 5)),
                ("B", "sell",   5, 180, date(2026, 1, 8)),
                ("D", "sell",   6,  25, date(2026, 1, 10)),
                ("E", "sell",   3,  85, date(2026, 1, 12)),
            ]
            for i, (sym, side, qty, price, d) in enumerate(trades):
                s.add(PortfolioTrade(
                    account_id=1, symbol=sym, market="us", currency="USD",
                    trade_date=d, side=side, quantity=qty, price=price,
                    fee=0, tax=0, dedup_hash=f"h-{i}",
                ))
            s.commit()
        profile = self.svc.compute_profile(account_id=1)
        self.assertEqual(profile.disposition_ratio.confidence, "ok")
        self.assertAlmostEqual(profile.disposition_ratio.value, 1.5)

    def test_persist_and_list_snapshot(self):
        profile = self.svc.compute_profile(account_id=1)
        row_id = self.svc.persist_snapshot(profile)
        self.assertGreater(row_id, 0)
        snapshots = self.svc.list_snapshots(account_id=1)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["id"], row_id)
        self.assertIn("summary", snapshots[0])


if __name__ == "__main__":
    unittest.main()
