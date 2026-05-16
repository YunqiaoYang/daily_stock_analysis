# -*- coding: utf-8 -*-
"""M3 — TraderPersonaService end-to-end (LLM mocked).

Verifies the orchestrator wires memory + style + agent + validator
correctly:
- Empty account → service still returns a result with empty review.
- Real persona pipeline: agent fixture returns a valid review →
  observations are persisted → validator decisions are reflected.
- Hallucinated trade_id stripped + dissent forced when LLM mis-behaves.
- Cool-down forced when revenge_gap_hours < threshold.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock

from src.agent.agents.senior_trader_agent import SeniorTraderAgent
from src.agent.persona_memory import PersonaMemory
from src.repositories.portfolio_repo import PortfolioRepository
from src.services.trader_persona_service import TraderPersonaService
from src.services.trading_style_service import (
    MetricValue,
    TradingStyleProfile,
    TradingStyleService,
)
from src.storage import (
    AnalysisHistory,
    DatabaseManager,
    PortfolioAccount,
    PortfolioPosition,
    PortfolioTrade,
)


def _new_db() -> DatabaseManager:
    DatabaseManager.reset_instance()
    tmpdir = tempfile.mkdtemp()
    return DatabaseManager(db_url=f"sqlite:///{tmpdir}/p.db")


def _seed_account(db) -> int:
    with db.get_session() as s:
        a = PortfolioAccount(
            owner_id="t", name="t", broker="manual",
            market="us", base_currency="USD", is_active=True,
        )
        s.add(a)
        s.commit()
        return a.id


def _fake_review(**overrides):
    base = {
        "verdict_one_line": "整体偏多头但需消化",
        "current_portfolio_review": "持仓集中在科技股，集中度中等。",
        "per_stock_reviews": [
            {"code": "MU", "review": "短期承压", "agreement_level": "neutral"},
        ],
        "recent_trades_review": [],  # filled per test
        "style_summary_this_period": "执行偏纪律但 FOMO 占比偏高。",
        "advice": "等待回踩再加仓，避免追高。",
        "dissent": "我不同意你『回调结束』的判断，量能远没有恢复。",
        "cool_down_mode": False,
        "new_observations": [
            {"text": "用户在半导体板块表现出持续偏好",
             "tags": ["sector", "preference"], "confidence": 0.8},
            {"text": "近期 FOMO 倾向偏高（5 日急涨后买入占比 31%）",
             "tags": ["fomo"], "confidence": 0.9},
        ],
    }
    base.update(overrides)
    return base


class _FixedAgent(SeniorTraderAgent):
    """Test double that ignores the LLM and returns a fixture."""

    def __init__(self, fixture):
        super().__init__()
        self._fixture = fixture

    def review(self, ctx):
        # Hold on to the context so tests can assert what we passed in
        self.last_ctx = ctx
        return self._fixture


def _make_service(db, agent: SeniorTraderAgent, workdir: Path) -> TraderPersonaService:
    memory = PersonaMemory(
        core_path=workdir / "core.md",
        archival_db_path=workdir / "archival.db",
        db_manager=db,
    )
    return TraderPersonaService(
        db_manager=db,
        memory=memory,
        style_service=TradingStyleService(db_manager=db),
        agent=agent,
    )


class TestEmptyAccount(unittest.TestCase):
    def setUp(self):
        self.db = _new_db()
        self.account_id = _seed_account(self.db)
        self.workdir = Path(tempfile.mkdtemp())
        self.agent = _FixedAgent(_fake_review())
        self.svc = _make_service(self.db, self.agent, self.workdir)

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_no_positions_or_trades_still_returns_result(self):
        result = self.svc.run_review(account_id=self.account_id)
        self.assertIsNotNone(result.review)
        self.assertIn("verdict_one_line", result.review)
        # Style profile present but mostly low_sample
        self.assertEqual(result.observations_recorded, 2)
        self.assertFalse(result.cool_down_required)


class TestRealisticPipeline(unittest.TestCase):
    def setUp(self):
        self.db = _new_db()
        self.account_id = _seed_account(self.db)
        self.workdir = Path(tempfile.mkdtemp())
        # Seed the analysis history first, then the trade (which triggers
        # M1 auto-link via add_trade()).
        with self.db.get_session() as s:
            s.add(AnalysisHistory(
                query_id="q-1", code="MU", name="MU", report_type="full",
                sentiment_score=70, operation_advice="买入",
                trend_prediction="看多", analysis_summary="...",
                ideal_buy=100.0, stop_loss=90.0,
                created_at=datetime(2026, 5, 14, 9, 0),
            ))
            s.commit()
        self.repo = PortfolioRepository(self.db)
        self.trade_id = self.repo.add_trade(
            account_id=self.account_id, trade_uid="t-1", symbol="MU", market="us",
            currency="USD", trade_date=date(2026, 5, 16), side="buy",
            quantity=10, price=99.5, fee=0, tax=0, dedup_hash="h-1",
        ).id
        # PortfolioRepository.add_trade() wipes portfolio_positions for the
        # account (positions are normally re-derived by replay). Insert the
        # snapshot row AFTER the trade so the persona context sees it.
        with self.db.get_session() as s:
            s.add(PortfolioPosition(
                account_id=self.account_id, symbol="MU", market="us", currency="USD",
                quantity=10, avg_cost=99, total_cost=990,
                last_price=120, market_value_base=1200,
                unrealized_pnl_base=210,
            ))
            s.commit()

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_review_kept_when_trade_id_valid(self):
        agent = _FixedAgent(_fake_review(
            recent_trades_review=[
                {"trade_id": self.trade_id, "comment": "买点贴近分析", "label": "good"},
            ],
        ))
        svc = _make_service(self.db, agent, self.workdir)
        result = svc.run_review(account_id=self.account_id)
        self.assertTrue(result.validation["is_valid"],
                        f"violations: {result.validation['violations']}")
        self.assertEqual(len(result.review["recent_trades_review"]), 1)
        self.assertEqual(
            result.review["recent_trades_review"][0]["trade_id"],
            self.trade_id,
        )

    def test_hallucinated_trade_id_stripped(self):
        agent = _FixedAgent(_fake_review(
            recent_trades_review=[
                {"trade_id": self.trade_id, "comment": "real", "label": "good"},
                {"trade_id": 99999, "comment": "fake", "label": "bad"},
            ],
        ))
        svc = _make_service(self.db, agent, self.workdir)
        result = svc.run_review(account_id=self.account_id)
        self.assertFalse(result.validation["is_valid"])
        self.assertEqual(len(result.review["recent_trades_review"]), 1)
        # Only the real one survived
        self.assertEqual(
            result.review["recent_trades_review"][0]["trade_id"],
            self.trade_id,
        )

    def test_missing_dissent_flagged(self):
        agent = _FixedAgent(_fake_review(dissent=""))
        svc = _make_service(self.db, agent, self.workdir)
        result = svc.run_review(account_id=self.account_id)
        self.assertFalse(result.validation["is_valid"])
        self.assertIn(
            "系统标记", result.review["dissent"],
        )

    def test_observations_persisted_to_archival(self):
        agent = _FixedAgent(_fake_review())
        svc = _make_service(self.db, agent, self.workdir)
        result = svc.run_review(account_id=self.account_id)
        self.assertEqual(result.observations_recorded, 2)
        # Retrieve them back via memory
        recalled = svc.memory.recall(account_id=self.account_id)
        self.assertEqual(len(recalled), 2)
        self.assertTrue(any("半导体" in o.text for o in recalled))

    def test_agent_context_has_positions_and_trades(self):
        agent = _FixedAgent(_fake_review())
        svc = _make_service(self.db, agent, self.workdir)
        svc.run_review(account_id=self.account_id)
        ctx = agent.last_ctx
        self.assertEqual(len(ctx.positions), 1)
        self.assertEqual(ctx.positions[0]["symbol"], "MU")
        self.assertGreaterEqual(len(ctx.recent_trades), 1)
        # Trade has the link populated (M1 auto-bind)
        self.assertEqual(
            ctx.recent_trades[0]["analysis_query_id"], "q-1",
        )
        self.assertFalse(ctx.cool_down_required)


class TestCoolDownForced(unittest.TestCase):
    """Inject a TradingStyleService whose revenge_gap_hours < 24h."""

    def setUp(self):
        self.db = _new_db()
        self.account_id = _seed_account(self.db)
        self.workdir = Path(tempfile.mkdtemp())
        self.repo = PortfolioRepository(self.db)
        # Add a real trade so trade_ids_for_account isn't empty
        self.trade_id = self.repo.add_trade(
            account_id=self.account_id, trade_uid="t-1", symbol="MU", market="us",
            currency="USD", trade_date=date(2026, 5, 16), side="buy",
            quantity=10, price=99.5, fee=0, tax=0, dedup_hash="h-1",
            auto_link_analysis=False,
        ).id

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_revenge_gap_4h_forces_cool_down(self):
        agent = _FixedAgent(_fake_review(
            cool_down_mode=False,
            advice="抓住反弹机会，可加仓 NVDA",  # would-be-bad
        ))

        # Build a stub style service that returns a profile with
        # revenge_gap_hours = 4.0
        stub_style = MagicMock(spec=TradingStyleService)
        profile = TradingStyleProfile(
            account_id=self.account_id, snapshot_date=date.today(),
            sample_window_days=None, total_trades_considered=10,
            disposition_ratio=MetricValue(None, 0, "low_sample"),
            hold_asymmetry=MetricValue(None, 0, "low_sample"),
            fomo_score=MetricValue(None, 0, "low_sample"),
            plan_adherence=MetricValue(None, 0, "low_sample"),
            revenge_gap_hours=MetricValue(4.0, 5, "ok"),
            concentration_herfindahl=MetricValue(None, 0, "low_sample"),
            sizing_dispersion=MetricValue(None, 0, "low_sample"),
            summary="测试样本",
        )
        stub_style.compute_profile.return_value = profile
        stub_style.persist_snapshot.return_value = 0

        memory = PersonaMemory(
            core_path=self.workdir / "core.md",
            archival_db_path=self.workdir / "archival.db",
            db_manager=self.db,
        )
        svc = TraderPersonaService(
            db_manager=self.db, memory=memory,
            style_service=stub_style, agent=agent,
        )

        result = svc.run_review(account_id=self.account_id)
        self.assertTrue(result.cool_down_required)
        self.assertTrue(result.review["cool_down_mode"])
        self.assertIn("冷静期", result.review["advice"])


class TestAgentFailureFailsSoft(unittest.TestCase):
    """When the agent itself throws or returns garbage the service must
    still return a TraderReviewResult — never bubble up to the caller.
    """

    def setUp(self):
        self.db = _new_db()
        self.account_id = _seed_account(self.db)
        self.workdir = Path(tempfile.mkdtemp())

    def tearDown(self):
        DatabaseManager.reset_instance()

    def test_exception_is_swallowed(self):
        class _ExplodingAgent(SeniorTraderAgent):
            def review(self, ctx):
                raise RuntimeError("LLM timed out")

        svc = _make_service(self.db, _ExplodingAgent(), self.workdir)
        result = svc.run_review(account_id=self.account_id)
        # dissent rewritten by validator
        self.assertIn("系统标记", result.review.get("dissent", ""))
        self.assertFalse(result.validation["is_valid"])


if __name__ == "__main__":
    unittest.main()
