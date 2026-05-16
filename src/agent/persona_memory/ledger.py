# -*- coding: utf-8 -*-
"""Ledger layer — deterministic SQL joins over the main analysis DB.

Never vector-indexed. Always returns ground-truth rows. Used by the
post-LLM validator to confirm the agent's references to past trades
are real, and by the agent's prompt builder to surface recent activity.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, asdict
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, desc, select

from src.storage import (
    AnalysisHistory,
    DatabaseManager,
    PortfolioTrade,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinkedTrade:
    """A trade with the analysis it was paired with (via M1 link)."""
    trade_id: int
    symbol: str
    side: str
    quantity: float
    price: float
    trade_date: date
    fee: float
    tax: float
    note: Optional[str]
    analysis_history_id: Optional[int]
    analysis_query_id: Optional[str]
    # Selected analysis snapshot fields (None when no link)
    analysis_sentiment_score: Optional[int]
    analysis_operation_advice: Optional[str]
    analysis_trend_prediction: Optional[str]
    analysis_summary: Optional[str]
    analysis_ideal_buy: Optional[float]
    analysis_stop_loss: Optional[float]
    analysis_take_profit: Optional[float]
    analysis_created_at: Optional[datetime]

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["trade_date"] = self.trade_date.isoformat()
        if self.analysis_created_at is not None:
            d["analysis_created_at"] = self.analysis_created_at.isoformat()
        return d


class PersonaLedger:
    """Read-only joined view of trades + paired analyses for the persona."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    def get_recent_trades(
        self,
        *,
        account_id: int,
        limit: int = 10,
    ) -> List[LinkedTrade]:
        """Return the most recent trades with their paired analysis (if any).

        Uses a LEFT OUTER JOIN so trades without a link still surface —
        the persona may still want to mention them, but cannot fabricate
        analysis details.
        """
        with self.db.get_session() as s:
            stmt = (
                select(PortfolioTrade, AnalysisHistory)
                .outerjoin(
                    AnalysisHistory,
                    PortfolioTrade.analysis_history_id == AnalysisHistory.id,
                )
                .where(PortfolioTrade.account_id == account_id)
                .order_by(desc(PortfolioTrade.trade_date), desc(PortfolioTrade.id))
                .limit(limit)
            )
            rows = list(s.execute(stmt).all())
        out: List[LinkedTrade] = []
        for trade, analysis in rows:
            out.append(LinkedTrade(
                trade_id=trade.id,
                symbol=trade.symbol,
                side=trade.side,
                quantity=float(trade.quantity or 0),
                price=float(trade.price or 0),
                trade_date=trade.trade_date,
                fee=float(trade.fee or 0),
                tax=float(trade.tax or 0),
                note=trade.note,
                analysis_history_id=trade.analysis_history_id,
                analysis_query_id=trade.analysis_query_id,
                analysis_sentiment_score=(
                    analysis.sentiment_score if analysis is not None else None
                ),
                analysis_operation_advice=(
                    analysis.operation_advice if analysis is not None else None
                ),
                analysis_trend_prediction=(
                    analysis.trend_prediction if analysis is not None else None
                ),
                analysis_summary=(
                    analysis.analysis_summary if analysis is not None else None
                ),
                analysis_ideal_buy=(
                    float(analysis.ideal_buy) if analysis is not None and analysis.ideal_buy is not None else None
                ),
                analysis_stop_loss=(
                    float(analysis.stop_loss) if analysis is not None and analysis.stop_loss is not None else None
                ),
                analysis_take_profit=(
                    float(analysis.take_profit) if analysis is not None and analysis.take_profit is not None else None
                ),
                analysis_created_at=(
                    analysis.created_at if analysis is not None else None
                ),
            ))
        return out

    def get_trade(self, trade_id: int) -> Optional[LinkedTrade]:
        """Look up a single trade by id — used by the validator to confirm
        the agent's references point at real rows."""
        if trade_id is None or trade_id <= 0:
            return None
        with self.db.get_session() as s:
            stmt = (
                select(PortfolioTrade, AnalysisHistory)
                .outerjoin(
                    AnalysisHistory,
                    PortfolioTrade.analysis_history_id == AnalysisHistory.id,
                )
                .where(PortfolioTrade.id == trade_id)
                .limit(1)
            )
            result = s.execute(stmt).first()
            if not result:
                return None
            trade, analysis = result
            return LinkedTrade(
                trade_id=trade.id,
                symbol=trade.symbol,
                side=trade.side,
                quantity=float(trade.quantity or 0),
                price=float(trade.price or 0),
                trade_date=trade.trade_date,
                fee=float(trade.fee or 0),
                tax=float(trade.tax or 0),
                note=trade.note,
                analysis_history_id=trade.analysis_history_id,
                analysis_query_id=trade.analysis_query_id,
                analysis_sentiment_score=(
                    analysis.sentiment_score if analysis is not None else None
                ),
                analysis_operation_advice=(
                    analysis.operation_advice if analysis is not None else None
                ),
                analysis_trend_prediction=(
                    analysis.trend_prediction if analysis is not None else None
                ),
                analysis_summary=(
                    analysis.analysis_summary if analysis is not None else None
                ),
                analysis_ideal_buy=(
                    float(analysis.ideal_buy) if analysis is not None and analysis.ideal_buy is not None else None
                ),
                analysis_stop_loss=(
                    float(analysis.stop_loss) if analysis is not None and analysis.stop_loss is not None else None
                ),
                analysis_take_profit=(
                    float(analysis.take_profit) if analysis is not None and analysis.take_profit is not None else None
                ),
                analysis_created_at=(
                    analysis.created_at if analysis is not None else None
                ),
            )

    def trade_ids_for_account(self, account_id: int) -> List[int]:
        """All trade IDs for an account — used by the validator to check
        whether the agent referenced a real (own) trade."""
        with self.db.get_session() as s:
            rows = list(
                s.execute(
                    select(PortfolioTrade.id).where(PortfolioTrade.account_id == account_id)
                ).scalars().all()
            )
        return [int(r) for r in rows]
