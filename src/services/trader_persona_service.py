# -*- coding: utf-8 -*-
"""M3 — Senior Trader Persona orchestration service.

External entry point that callers (M4 markdown renderer, weekly job,
API endpoint) use. Pipes data through these stages:

  1. Gather: read core memory + style profile + positions + recent
     trades + relevant archival recall.
  2. Cool-down detect: from M2 ``revenge_gap_hours``.
  3. Call: ``SeniorTraderAgent.review(ctx)`` → raw LLM JSON.
  4. Validate: ``validate_review(...)`` → cleaned + violations.
  5. Persist: write new_observations to archival memory.
  6. Return: structured response (validated review + violations
     metadata) for the caller to render or push.

This is the only file the rest of the codebase should import. The
agent + memory + validator stay private implementation details.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.agent.agents.senior_trader_agent import (
    SeniorTraderAgent,
    TraderReviewContext,
)
from src.agent.persona_memory import (
    Observation,
    PersonaMemory,
)
from src.services.trader_review_validator import (
    REVENGE_COOL_DOWN_HOURS,
    ValidationOutcome,
    validate_review,
)
from src.services.trading_style_service import (
    TradingStyleProfile,
    TradingStyleService,
)
from src.storage import (
    DatabaseManager,
    PortfolioPosition,
)
from sqlalchemy import select

logger = logging.getLogger(__name__)


# Maximum new_observations to retain per run (caps prompt growth + DB bloat).
_MAX_OBSERVATIONS_PER_RUN = 8


@dataclass(frozen=True)
class TraderReviewResult:
    """What the service returns to the caller."""
    review: Dict[str, Any]
    validation: Dict[str, Any]
    style_profile: Dict[str, Any]
    cool_down_required: bool
    observations_recorded: int
    generated_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["generated_at"] = self.generated_at.isoformat()
        return d


class TraderPersonaService:
    """Public orchestrator. One-shot 'do a persona review for this account'.

    Designed to be safe to call from the daily pipeline tail — never
    raises during a normal flow; returns a result with empty review +
    a violation entry if anything mid-pipe breaks.
    """

    def __init__(
        self,
        *,
        db_manager: Optional[DatabaseManager] = None,
        memory: Optional[PersonaMemory] = None,
        style_service: Optional[TradingStyleService] = None,
        agent: Optional[SeniorTraderAgent] = None,
    ):
        self.db = db_manager or DatabaseManager.get_instance()
        self.memory = memory or PersonaMemory(db_manager=self.db)
        self.style_service = style_service or TradingStyleService(db_manager=self.db)
        self.agent = agent or SeniorTraderAgent()

    # ── public API ──────────────────────────────────────────────────────

    def run_review(
        self,
        *,
        account_id: int,
        recent_trade_limit: int = 10,
        recall_limit: int = 5,
        persist_style_snapshot: bool = False,
    ) -> TraderReviewResult:
        """End-to-end pipe. Always returns a TraderReviewResult."""
        # 1. Gather deterministic context
        try:
            profile = self.style_service.compute_profile(account_id=account_id)
            if persist_style_snapshot:
                try:
                    self.style_service.persist_snapshot(profile)
                except Exception as exc:
                    logger.warning("persist_snapshot failed: %s", exc)
        except Exception as exc:
            logger.warning("compute style profile failed: %s", exc)
            profile = None

        positions = self._load_positions(account_id)
        recent_trades = [
            t.to_dict() for t in self.memory.recent_trades(
                account_id=account_id, limit=recent_trade_limit,
            )
        ]
        relevant_memory = [
            o.to_dict() for o in self.memory.recall(
                account_id=account_id, limit=recall_limit, min_confidence=0.4,
            )
        ]

        # 2. Cool-down detect
        revenge_gap_hours = self._extract_revenge_gap(profile)
        cool_down_required = (
            revenge_gap_hours is not None and revenge_gap_hours < REVENGE_COOL_DOWN_HOURS
        )

        # 3. Call agent (failure → empty review, downstream still validates)
        try:
            ctx = TraderReviewContext(
                account_id=account_id,
                core_memory=self.memory.read_core(),
                style_profile=profile.to_dict() if profile is not None else {},
                positions=positions,
                recent_trades=recent_trades,
                relevant_memory=relevant_memory,
                cool_down_required=cool_down_required,
            )
            raw_review = self.agent.review(ctx)
        except Exception as exc:
            logger.warning("SeniorTraderAgent.review failed: %s", exc, exc_info=True)
            raw_review = {}

        # 4. Validate (strips hallucinated trade_ids etc.)
        valid_trade_ids = self.memory.trade_ids_for_account(account_id)
        outcome = validate_review(
            review=raw_review,
            valid_trade_ids=valid_trade_ids,
            revenge_gap_hours=revenge_gap_hours,
        )

        # 5. Persist new_observations
        observations_recorded = self._persist_observations(
            account_id=account_id,
            review=outcome.cleaned,
        )

        return TraderReviewResult(
            review=outcome.cleaned,
            validation=outcome.to_dict(),
            style_profile=profile.to_dict() if profile is not None else {},
            cool_down_required=cool_down_required,
            observations_recorded=observations_recorded,
        )

    # ── helpers ─────────────────────────────────────────────────────────

    def _load_positions(self, account_id: int) -> List[Dict[str, Any]]:
        with self.db.get_session() as s:
            rows = list(
                s.execute(
                    select(PortfolioPosition).where(
                        PortfolioPosition.account_id == account_id
                    )
                ).scalars().all()
            )
        out: List[Dict[str, Any]] = []
        for p in rows:
            out.append({
                "symbol": p.symbol,
                "market": p.market,
                "quantity": float(p.quantity or 0),
                "avg_cost": float(p.avg_cost or 0),
                "total_cost": float(p.total_cost or 0),
                "last_price": float(p.last_price or 0),
                "market_value_base": float(p.market_value_base or 0),
                "unrealized_pnl_base": float(p.unrealized_pnl_base or 0),
                "currency": p.currency,
            })
        return out

    def _extract_revenge_gap(self, profile: Optional[TradingStyleProfile]) -> Optional[float]:
        if profile is None:
            return None
        metric = profile.revenge_gap_hours
        try:
            return float(metric.value) if metric and metric.value is not None else None
        except (TypeError, ValueError):
            return None

    def _persist_observations(
        self,
        *,
        account_id: int,
        review: Dict[str, Any],
    ) -> int:
        raw = review.get("new_observations") if isinstance(review, dict) else None
        if not isinstance(raw, list):
            return 0
        observations: List[Observation] = []
        for entry in raw[:_MAX_OBSERVATIONS_PER_RUN]:
            if not isinstance(entry, dict):
                continue
            text = (entry.get("text") or "").strip()
            if not text:
                continue
            tags = entry.get("tags")
            if not isinstance(tags, list):
                tags = []
            try:
                confidence = float(entry.get("confidence") or 0.5)
            except (TypeError, ValueError):
                confidence = 0.5
            observations.append(Observation(
                text=text,
                tags=[str(t) for t in tags if isinstance(t, (str, int))],
                confidence=max(0.0, min(1.0, confidence)),
                observed_at=datetime.now(),
            ))
        if not observations:
            return 0
        try:
            return self.memory.add_observations(
                account_id=account_id, observations=observations,
            )
        except Exception as exc:
            logger.warning("Persisting new_observations failed: %s", exc)
            return 0
