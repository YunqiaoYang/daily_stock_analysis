# -*- coding: utf-8 -*-
"""Q3.1 — Persist v2 backtest evaluations into the BacktestResult /
BacktestSummary tables so downstream metrics + Kelly inputs have a
durable source of truth instead of re-computing on every run.

`scripts/backtest_compare_v2.py` currently produces an in-memory report.
This service reuses `evaluate_both_tracks` from that script but writes
each evaluated record into `BacktestResult` (engine_version='v2') and
recomputes a `BacktestSummary` row keyed on (scope, code, window, engine).

Design constraints:
  - Fail-open: a single record's failure does not abort the run.
  - Idempotent: UniqueConstraint on
    `(analysis_history_id, eval_window_days, engine_version)` lets the
    persistence service safely re-run; we update rather than duplicate.
  - Provider-agnostic: reuses the same Track A / Track B extraction
    logic as the existing v2 backtest, so semantics stay aligned.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


@dataclass
class PersistenceCounters:
    scanned: int = 0
    persisted: int = 0
    skipped: int = 0
    errors: int = 0
    upserted: int = 0
    inserted: int = 0


class BacktestPersistenceService:
    """Write Track A + Track B evaluations into BacktestResult.

    Usage:
        svc = BacktestPersistenceService(db_manager)
        result = svc.persist_range(start_date, end_date, codes=None,
                                   eval_window_days=10)
    """

    def __init__(self, db_manager: Any):
        self.db = db_manager

    # ── public API ────────────────────────────────────────────────────────

    def persist_range(
        self,
        start_date: date,
        end_date: date,
        codes: Optional[List[str]] = None,
        eval_window_days: int = 10,
        engine_version: str = "v2",
    ) -> Dict[str, Any]:
        """Persist every comparable record in the range; return counters dict."""
        counters = PersistenceCounters()

        # Local imports to keep service import-graph small.
        from scripts.backtest_compare_v2 import evaluate_both_tracks  # type: ignore
        from src.storage import AnalysisHistory, BacktestResult

        with self.db.get_session() as session:
            q = select(AnalysisHistory).where(
                and_(
                    func.date(AnalysisHistory.created_at) >= start_date,
                    func.date(AnalysisHistory.created_at) <= end_date,
                )
            )
            if codes:
                q = q.where(AnalysisHistory.code.in_(codes))
            records = list(session.execute(q.order_by(AnalysisHistory.created_at)).scalars().all())

        counters.scanned = len(records)

        for record in records:
            try:
                evaluation = evaluate_both_tracks(self.db, record, eval_window_days)
                if evaluation is None or evaluation.get("untestable"):
                    counters.skipped += 1
                    continue
                self._persist_result(
                    record_id=record.id,
                    code=record.code,
                    analysis_date=self._coerce_date(record.created_at),
                    eval_window_days=eval_window_days,
                    engine_version=engine_version,
                    evaluation=evaluation,
                    counters=counters,
                )
                counters.persisted += 1
            except Exception:
                counters.errors += 1
                logger.warning(
                    "BacktestPersistenceService: error on record %s/%s",
                    record.id, record.code, exc_info=True,
                )

        # Refresh summaries scoped on (overall + per-code)
        try:
            self._refresh_summaries(eval_window_days, engine_version)
        except Exception:
            logger.warning("Summary refresh failed (non-fatal)", exc_info=True)

        return {
            "scanned": counters.scanned,
            "persisted": counters.persisted,
            "skipped": counters.skipped,
            "errors": counters.errors,
            "inserted": counters.inserted,
            "upserted": counters.upserted,
            "as_of": datetime.now().isoformat(),
            "eval_window_days": eval_window_days,
            "engine_version": engine_version,
        }

    # ── helpers ───────────────────────────────────────────────────────────

    def _persist_result(
        self,
        record_id: int,
        code: str,
        analysis_date: Optional[date],
        eval_window_days: int,
        engine_version: str,
        evaluation: Dict[str, Any],
        counters: PersistenceCounters,
    ) -> None:
        from src.storage import BacktestResult

        # Prefer Track B (algorithm) when present; fall back to Track A (LLM).
        track = evaluation.get("track_b") or evaluation.get("track_a") or {}
        net_return = track.get("net_return_pct")
        total_cost = track.get("total_cost_pct")
        signal_source = track.get("signal_source", "unknown")
        exit_reason = track.get("exit_reason")
        eval_status = track.get("eval_status", "unknown")

        outcome = self._infer_outcome(net_return)

        with self.db.get_session() as session:
            existing = session.execute(
                select(BacktestResult).where(
                    and_(
                        BacktestResult.analysis_history_id == record_id,
                        BacktestResult.eval_window_days == eval_window_days,
                        BacktestResult.engine_version == engine_version,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                existing.evaluated_at = datetime.now()
                existing.net_return_pct = net_return
                existing.total_cost_pct = total_cost
                existing.signal_source = signal_source
                existing.exit_reason = exit_reason
                existing.eval_status = eval_status
                existing.outcome = outcome
                counters.upserted += 1
            else:
                row = BacktestResult(
                    analysis_history_id=record_id,
                    code=code,
                    analysis_date=analysis_date,
                    eval_window_days=eval_window_days,
                    engine_version=engine_version,
                    eval_status=eval_status,
                    operation_advice=None,
                    position_recommendation=None,
                    net_return_pct=net_return,
                    total_cost_pct=total_cost,
                    exit_reason=exit_reason,
                    signal_source=signal_source,
                    outcome=outcome,
                )
                session.add(row)
                counters.inserted += 1
            session.commit()

    @staticmethod
    def _infer_outcome(net_return: Optional[float]) -> Optional[str]:
        if net_return is None:
            return None
        if net_return > 0.05:
            return "win"
        if net_return < -0.05:
            return "loss"
        return "neutral"

    @staticmethod
    def _coerce_date(value: Any) -> Optional[date]:
        if value is None:
            return None
        if isinstance(value, date) and not hasattr(value, "hour"):
            return value
        if hasattr(value, "date"):
            return value.date()
        return None

    # ── summary refresh ───────────────────────────────────────────────────

    def _refresh_summaries(
        self, eval_window_days: int, engine_version: str
    ) -> None:
        """Recompute overall + per-code BacktestSummary rows for this version."""
        from src.storage import BacktestResult, BacktestSummary

        with self.db.get_session() as session:
            rows = list(
                session.execute(
                    select(BacktestResult).where(
                        and_(
                            BacktestResult.eval_window_days == eval_window_days,
                            BacktestResult.engine_version == engine_version,
                            BacktestResult.net_return_pct.isnot(None),
                        )
                    )
                ).scalars().all()
            )

            grouped: Dict[Optional[str], List[Any]] = {None: []}  # None = overall
            for r in rows:
                grouped[None].append(r)
                grouped.setdefault(r.code, []).append(r)

            for code, group in grouped.items():
                scope = "overall" if code is None else "stock"
                self._upsert_summary(
                    session=session,
                    scope=scope,
                    code=code,
                    eval_window_days=eval_window_days,
                    engine_version=engine_version,
                    rows=group,
                )
            session.commit()

    def _upsert_summary(
        self,
        session: Session,
        scope: str,
        code: Optional[str],
        eval_window_days: int,
        engine_version: str,
        rows: List[Any],
    ) -> None:
        from src.storage import BacktestSummary

        n = len(rows)
        if n == 0:
            return
        net_returns = [
            float(r.net_return_pct) for r in rows
            if r.net_return_pct is not None
        ]
        wins = [r for r in net_returns if r > 0]
        losses = [r for r in net_returns if r < 0]
        win_count = len(wins)
        loss_count = len(losses)
        neutral_count = len(net_returns) - win_count - loss_count
        win_rate_pct = win_count / max(len(net_returns), 1) * 100
        avg_win = sum(wins) / max(len(wins), 1) if wins else 0.0
        avg_loss = abs(sum(losses) / max(len(losses), 1)) if losses else 0.0
        gross_profit = sum(wins) if wins else 0.0
        gross_loss = abs(sum(losses)) if losses else 0.0
        pf = gross_profit / gross_loss if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
        total = sum(net_returns)
        mean = total / max(len(net_returns), 1)
        sigma = 0.0
        if len(net_returns) >= 2:
            sigma = (
                sum((r - mean) ** 2 for r in net_returns) / (len(net_returns) - 1)
            ) ** 0.5
        sharpe = mean / sigma if sigma > 1e-12 else 0.0

        # Equity-curve drawdown
        peak = 0.0
        equity = 0.0
        max_dd = 0.0
        for r in net_returns:
            equity += r
            if equity > peak:
                peak = equity
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd

        existing = session.execute(
            select(BacktestSummary).where(
                and_(
                    BacktestSummary.scope == scope,
                    BacktestSummary.code == code,
                    BacktestSummary.eval_window_days == eval_window_days,
                    BacktestSummary.engine_version == engine_version,
                )
            )
        ).scalar_one_or_none()

        fields = {
            "computed_at": datetime.now(),
            "total_evaluations": n,
            "completed_count": len(net_returns),
            "win_count": win_count,
            "loss_count": loss_count,
            "neutral_count": neutral_count,
            "win_rate_pct": round(win_rate_pct, 2),
            "avg_win_pct": round(avg_win, 4),
            "avg_loss_pct": round(avg_loss, 4),
            "profit_factor": round(pf, 4),
            "sharpe_ratio": round(sharpe, 4),
            "max_drawdown_pct": round(max_dd, 4),
            "total_net_return_pct": round(total, 4),
            "profitable_count": win_count,
            "unprofitable_count": loss_count,
        }

        if existing is None:
            session.add(BacktestSummary(
                scope=scope,
                code=code,
                eval_window_days=eval_window_days,
                engine_version=engine_version,
                **fields,
            ))
        else:
            for k, v in fields.items():
                setattr(existing, k, v)


# ── Kelly input adapter (Q3 closeup) ─────────────────────────────────────────


def kelly_inputs_from_summary(
    db_manager: Any,
    code: Optional[str] = None,
    eval_window_days: int = 10,
    engine_version: str = "v2",
    min_samples: int = 20,
) -> Optional[Dict[str, Any]]:
    """Read recent BacktestSummary to feed PositionSizer Kelly inputs.

    Returns None when sample count is below `min_samples` (callers should
    keep using cold-start defaults).
    """
    from src.storage import BacktestSummary

    scope = "stock" if code else "overall"
    with db_manager.get_session() as session:
        row = session.execute(
            select(BacktestSummary).where(
                and_(
                    BacktestSummary.scope == scope,
                    BacktestSummary.code == code,
                    BacktestSummary.eval_window_days == eval_window_days,
                    BacktestSummary.engine_version == engine_version,
                )
            )
        ).scalar_one_or_none()
    if row is None or (row.completed_count or 0) < min_samples:
        return None
    return {
        "win_rate": (row.win_rate_pct or 0.0) / 100.0,
        "avg_win_pct": row.avg_win_pct or 0.0,
        "avg_loss_pct": row.avg_loss_pct or 0.0,
        "n_samples": row.completed_count or 0,
    }
