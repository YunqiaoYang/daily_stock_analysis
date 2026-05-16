# -*- coding: utf-8 -*-
"""M2 — Senior Trader Persona: deterministic trading-style metrics.

Reads ``portfolio_trades`` + ``portfolio_positions`` + ``analysis_history``
(joined via the M1 link) and computes 7 personality-shaped metrics. **No
LLM is involved** — these numbers are the factual base the persona prompt
sits on top of, designed to keep the LLM honest.

Output: ``TradingStyleProfile`` dataclass + JSON snapshot persistence to a
new ``trading_style_snapshots`` table (so we can later show evolution).

Metrics (see docs/senior-trader-persona-plan.md §5.2 for definitions):

- ``disposition_ratio``: count(sell_winners) / count(sell_losers). Ratio > 1
  means the user is more likely to realize gains than losses — classic
  loss-aversion.
- ``hold_asymmetry``: median(hold_days on winning closed lots) ÷
  median(hold_days on losing closed lots). < 1 means user sells winners
  early and holds losers (Disposition Effect).
- ``fomo_score``: fraction of buys where the symbol's price gapped up by
  ≥ ``fomo_threshold_pct`` (default 8%) in the 5 trading days prior.
- ``plan_adherence``: fraction of buy trades whose price is within ±3%
  of the paired analysis_history.ideal_buy (or stop_loss as a fallback).
  Excludes trades with no analysis link.
- ``revenge_gap_hours``: median hours between a losing sell and the very
  next buy (any symbol). < 24h is a documented impulse marker.
- ``concentration_herfindahl``: ∑(weight²) of current positions weighted
  by market_value_base. Single position = 1.0, perfectly even = 1/n.
- ``sizing_dispersion``: coefficient of variation (std/mean) of buy-trade
  notional sizes (quantity × price), normalized for fair compare.

All metrics return ``None`` when sample size is below the minimum threshold
documented per-metric — the persona will then say "样本不足以判断" rather
than hallucinate a value.
"""

from __future__ import annotations

import json
import logging
import math
import statistics
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select

from src.storage import (
    AnalysisHistory,
    DatabaseManager,
    PortfolioPosition,
    PortfolioPositionLot,
    PortfolioTrade,
)

logger = logging.getLogger(__name__)


# Per-metric sample-size floors. Below these, the metric is None.
_MIN_SAMPLE_DISPOSITION = 5
_MIN_SAMPLE_HOLD_ASYMMETRY = 5
_MIN_SAMPLE_FOMO = 5
_MIN_SAMPLE_PLAN_ADHERENCE = 5
_MIN_SAMPLE_REVENGE = 3
_MIN_SAMPLE_SIZING = 5

# Plan adherence is true when |trade.price - analysis.ideal_buy| ÷
# analysis.ideal_buy ≤ this threshold.
_PLAN_ADHERENCE_TOLERANCE_PCT = 3.0

# FOMO buys: prior-5-day cumulative pct change ≥ this threshold.
_FOMO_PRIOR_DAYS = 5
_DEFAULT_FOMO_THRESHOLD_PCT = 8.0


@dataclass(frozen=True)
class MetricValue:
    """A single metric with its computation context."""
    value: Optional[float]
    sample_size: int
    confidence: str  # "ok" / "low_sample" / "no_data"
    notes: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TradingStyleProfile:
    """Aggregate trading-style fingerprint computed at a point in time."""
    account_id: int
    snapshot_date: date
    sample_window_days: Optional[int]  # None means "all-time"
    total_trades_considered: int
    disposition_ratio: MetricValue
    hold_asymmetry: MetricValue
    fomo_score: MetricValue
    plan_adherence: MetricValue
    revenge_gap_hours: MetricValue
    concentration_herfindahl: MetricValue
    sizing_dispersion: MetricValue
    # Short prose summary auto-derived from the metrics — feeds straight
    # into the persona prompt. Always present, even with low samples.
    summary: str
    computed_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["snapshot_date"] = self.snapshot_date.isoformat()
        d["computed_at"] = self.computed_at.isoformat()
        return d


def _none_metric(reason: str = "no_data") -> MetricValue:
    """Convenience for "metric not computable" outcomes.

    ``confidence`` is always the canonical ``"no_data"`` label; the human-
    readable reason goes into ``notes`` so callers can render it without
    pattern-matching on the confidence field.
    """
    if reason == "no_data":
        return MetricValue(value=None, sample_size=0, confidence="no_data")
    return MetricValue(value=None, sample_size=0, confidence="no_data", notes=reason)


def _low_sample(n: int, note: str = "") -> MetricValue:
    return MetricValue(value=None, sample_size=n, confidence="low_sample", notes=note or None)


# ── individual metrics ──────────────────────────────────────────────────


def _compute_disposition_ratio(closed_lots: List[Dict[str, Any]]) -> MetricValue:
    """count(sell_winners) / count(sell_losers).

    ``closed_lots`` items must carry ``realized_pnl`` (float).
    """
    sells = [lot for lot in closed_lots if lot.get("realized_pnl") is not None]
    n = len(sells)
    if n < _MIN_SAMPLE_DISPOSITION:
        return _low_sample(n, "<5 closed lots")
    winners = [lot for lot in sells if lot["realized_pnl"] > 0]
    losers = [lot for lot in sells if lot["realized_pnl"] < 0]
    if not losers:
        return MetricValue(
            value=None, sample_size=n,
            confidence="ok", notes="all_winners — no losers to compare",
        )
    ratio = len(winners) / len(losers)
    return MetricValue(value=round(ratio, 3), sample_size=n, confidence="ok")


def _compute_hold_asymmetry(closed_lots: List[Dict[str, Any]]) -> MetricValue:
    """median(hold_days on winners) / median(hold_days on losers).

    < 1 is the classic disposition-effect signature.
    """
    sells = [
        lot for lot in closed_lots
        if lot.get("realized_pnl") is not None
        and lot.get("hold_days") is not None
    ]
    n = len(sells)
    if n < _MIN_SAMPLE_HOLD_ASYMMETRY:
        return _low_sample(n, "<5 closed lots")
    winners = [lot["hold_days"] for lot in sells if lot["realized_pnl"] > 0]
    losers = [lot["hold_days"] for lot in sells if lot["realized_pnl"] < 0]
    if not winners or not losers:
        return MetricValue(
            value=None, sample_size=n,
            confidence="ok",
            notes="need both winners and losers to compute asymmetry",
        )
    win_median = statistics.median(winners)
    lose_median = statistics.median(losers)
    if lose_median <= 0:
        return MetricValue(value=None, sample_size=n,
                           confidence="ok", notes="loser median ≤ 0")
    ratio = win_median / lose_median
    return MetricValue(value=round(ratio, 3), sample_size=n, confidence="ok")


def _compute_fomo_score(
    buys: List[PortfolioTrade],
    price_lookback: Dict[tuple, Optional[float]],
    threshold_pct: float = _DEFAULT_FOMO_THRESHOLD_PCT,
) -> MetricValue:
    """Fraction of buys where prior-5-day pct gain ≥ threshold_pct.

    ``price_lookback`` maps (symbol, trade_date) → pct change in the prior
    5 trading days, or None if we couldn't compute it.
    """
    n = len(buys)
    if n < _MIN_SAMPLE_FOMO:
        return _low_sample(n, "<5 buys")

    measured = 0
    fomo = 0
    for t in buys:
        chg = price_lookback.get((t.symbol, t.trade_date))
        if chg is None:
            continue
        measured += 1
        if chg >= threshold_pct:
            fomo += 1
    if measured < _MIN_SAMPLE_FOMO:
        return _low_sample(measured, "prior-5d return unavailable for too many buys")
    score = fomo / measured
    return MetricValue(value=round(score, 3), sample_size=measured, confidence="ok")


def _compute_plan_adherence(
    linked_buys: List[Dict[str, Any]],
) -> MetricValue:
    """Fraction of linked buys whose price is within ±tolerance of
    analysis.ideal_buy (or stop_loss as fallback).
    """
    n = len(linked_buys)
    if n < _MIN_SAMPLE_PLAN_ADHERENCE:
        return _low_sample(n, "<5 linked buys")
    hits = 0
    measured = 0
    for row in linked_buys:
        trade_price = row.get("trade_price")
        target = row.get("analysis_ideal_buy") or row.get("analysis_stop_loss")
        if trade_price is None or target is None or target <= 0:
            continue
        measured += 1
        deviation_pct = abs(trade_price - target) / target * 100.0
        if deviation_pct <= _PLAN_ADHERENCE_TOLERANCE_PCT:
            hits += 1
    if measured < _MIN_SAMPLE_PLAN_ADHERENCE:
        return _low_sample(measured, "analysis target missing on too many")
    return MetricValue(value=round(hits / measured, 3), sample_size=measured, confidence="ok")


def _compute_revenge_gap_hours(closed_lots: List[Dict[str, Any]], buys: List[PortfolioTrade]) -> MetricValue:
    """Median hours between a losing realized exit and the next buy
    (across any symbol). Low values flag impulse re-entry.

    Uses ``loss_realized_at`` (datetime) on losing closed lots and the
    ``trade_date`` (date, treated as 16:00 close) of buys.
    """
    losers = sorted(
        [lot for lot in closed_lots
         if lot.get("realized_pnl") is not None and lot["realized_pnl"] < 0
         and lot.get("loss_realized_at") is not None],
        key=lambda r: r["loss_realized_at"],
    )
    if not losers:
        return _none_metric("no losing closed lots yet")
    buy_times = sorted(
        [(datetime.combine(t.trade_date, datetime.min.time().replace(hour=16)), t)
         for t in buys],
        key=lambda x: x[0],
    )
    gaps: List[float] = []
    for lot in losers:
        loss_at = lot["loss_realized_at"]
        # Next buy strictly after loss_at
        next_buy = next((bt for bt, _ in buy_times if bt > loss_at), None)
        if next_buy is None:
            continue
        gaps.append((next_buy - loss_at).total_seconds() / 3600.0)
    if len(gaps) < _MIN_SAMPLE_REVENGE:
        return _low_sample(len(gaps), "<3 measurable loss→buy gaps")
    return MetricValue(value=round(statistics.median(gaps), 2),
                       sample_size=len(gaps), confidence="ok")


def _compute_concentration(positions: List[PortfolioPosition]) -> MetricValue:
    """Herfindahl index of current holdings, value-weighted.

    Single position = 1.0, perfectly even N positions = 1/N.
    """
    nonzero = [p for p in positions
               if (p.market_value_base or 0) > 0 and (p.quantity or 0) > 0]
    n = len(nonzero)
    if n == 0:
        return _none_metric("no open positions")
    total = sum(p.market_value_base for p in nonzero)
    if total <= 0:
        return _none_metric("total market value is zero")
    weights = [(p.market_value_base / total) for p in nonzero]
    herfindahl = sum(w * w for w in weights)
    return MetricValue(value=round(herfindahl, 4),
                       sample_size=n, confidence="ok")


def _compute_sizing_dispersion(buys: List[PortfolioTrade]) -> MetricValue:
    """Coefficient of variation (std/mean) of buy notional sizes.

    Higher CV = more inconsistent sizing, often a sign of emotion-driven
    bumps after wins or losses.
    """
    notionals = [
        (t.quantity or 0) * (t.price or 0)
        for t in buys
        if (t.quantity or 0) > 0 and (t.price or 0) > 0
    ]
    n = len(notionals)
    if n < _MIN_SAMPLE_SIZING:
        return _low_sample(n, "<5 buys with non-zero notional")
    mean = statistics.mean(notionals)
    if mean <= 0:
        return _none_metric("mean notional ≤ 0")
    if n == 1:
        return _low_sample(n, "single observation, no variance")
    std = statistics.stdev(notionals)
    return MetricValue(value=round(std / mean, 3),
                       sample_size=n, confidence="ok")


# ── prose summary ──────────────────────────────────────────────────────


def _summarize(profile_fields: Dict[str, MetricValue]) -> str:
    """One-paragraph human-readable summary used by both reports and the
    persona prompt. Mentions only metrics that have a real value.
    """
    parts: List[str] = []

    disp = profile_fields["disposition_ratio"]
    if disp.value is not None:
        if disp.value > 1.5:
            parts.append(f"明显损失厌恶（disposition_ratio={disp.value:.2f}，倾向于过早兑现盈利）")
        elif disp.value < 0.7:
            parts.append(f"敢于止损但容易过快放弃盈利（disposition_ratio={disp.value:.2f}）")
        else:
            parts.append(f"盈亏处置较为平衡（disposition_ratio={disp.value:.2f}）")

    asym = profile_fields["hold_asymmetry"]
    if asym.value is not None:
        if asym.value < 0.8:
            parts.append(f"持亏久持盈短（hold_asymmetry={asym.value:.2f}，典型 disposition effect）")
        elif asym.value > 1.5:
            parts.append(f"让利润奔跑（hold_asymmetry={asym.value:.2f}）")

    fomo = profile_fields["fomo_score"]
    if fomo.value is not None and fomo.value >= 0.3:
        parts.append(f"FOMO 倾向中等以上（{fomo.value:.0%} 的买入发生在前 5 日 ≥ 8% 急涨之后）")

    plan = profile_fields["plan_adherence"]
    if plan.value is not None:
        if plan.value >= 0.7:
            parts.append(f"对计划执行较强（{plan.value:.0%} 买入价在分析 ±3% 内）")
        elif plan.value < 0.4:
            parts.append(f"经常偏离原计划（仅 {plan.value:.0%} 买入价贴近分析建议）")

    revenge = profile_fields["revenge_gap_hours"]
    if revenge.value is not None and revenge.value < 24:
        parts.append(f"亏损后 {revenge.value:.0f}h 内即重新开仓 — 复仇交易风险偏高")

    conc = profile_fields["concentration_herfindahl"]
    if conc.value is not None:
        if conc.value > 0.4:
            parts.append(f"持仓高度集中（Herfindahl={conc.value:.2f}）")
        elif conc.value < 0.15:
            parts.append(f"持仓相对分散（Herfindahl={conc.value:.2f}）")

    sizing = profile_fields["sizing_dispersion"]
    if sizing.value is not None and sizing.value > 0.8:
        parts.append(f"仓位金额波动较大（CV={sizing.value:.2f}）")

    if not parts:
        return "样本不足，暂无法形成稳定的交易风格画像。"
    return "；".join(parts) + "。"


# ── data assembly helpers ──────────────────────────────────────────────


def _load_buys(
    db: DatabaseManager,
    account_id: int,
    since: Optional[date],
) -> List[PortfolioTrade]:
    stmt = select(PortfolioTrade).where(
        and_(PortfolioTrade.account_id == account_id,
             PortfolioTrade.side == "buy")
    )
    if since is not None:
        stmt = stmt.where(PortfolioTrade.trade_date >= since)
    stmt = stmt.order_by(PortfolioTrade.trade_date)
    with db.get_session() as s:
        rows = list(s.execute(stmt).scalars().all())
        for r in rows:
            s.expunge(r)
    return rows


def _load_positions(db: DatabaseManager, account_id: int) -> List[PortfolioPosition]:
    with db.get_session() as s:
        rows = list(
            s.execute(select(PortfolioPosition).where(PortfolioPosition.account_id == account_id))
            .scalars().all()
        )
        for r in rows:
            s.expunge(r)
    return rows


def _load_linked_buys_with_analysis(
    db: DatabaseManager,
    account_id: int,
    since: Optional[date],
) -> List[Dict[str, Any]]:
    """Buy trades that have an analysis_history link, joined with the
    analysis's ideal_buy / stop_loss for plan-adherence computation.
    """
    stmt = (
        select(PortfolioTrade, AnalysisHistory)
        .join(AnalysisHistory, PortfolioTrade.analysis_history_id == AnalysisHistory.id)
        .where(and_(
            PortfolioTrade.account_id == account_id,
            PortfolioTrade.side == "buy",
        ))
    )
    if since is not None:
        stmt = stmt.where(PortfolioTrade.trade_date >= since)
    rows: List[Dict[str, Any]] = []
    with db.get_session() as s:
        for trade, analysis in s.execute(stmt).all():
            rows.append({
                "trade_id": trade.id,
                "trade_price": trade.price,
                "trade_date": trade.trade_date,
                "analysis_ideal_buy": analysis.ideal_buy,
                "analysis_stop_loss": analysis.stop_loss,
            })
    return rows


def _load_closed_lots(
    db: DatabaseManager,
    account_id: int,
) -> List[Dict[str, Any]]:
    """Reconstruct *closed* FIFO lot information.

    A closed lot in this codebase means the open buy was fully consumed by
    one or more later sells. The ``portfolio_position_lots`` table only
    holds remaining quantity, so we can't recover a complete realized-PnL
    history from it alone — but we can use it as a hint plus the trade
    ledger to detect sells.

    For now we emit one row per *sell* trade, FIFO-matched to the earliest
    open lot of the same symbol. Returns []
    when there are no sells (current real DB state).
    """
    # Read all trades for the account, ordered chronologically.
    with db.get_session() as s:
        trades = list(
            s.execute(
                select(PortfolioTrade)
                .where(PortfolioTrade.account_id == account_id)
                .order_by(PortfolioTrade.trade_date, PortfolioTrade.id)
            ).scalars().all()
        )
        for t in trades:
            s.expunge(t)

    # FIFO replay of buy/sell pairing
    open_lots_by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    closed: List[Dict[str, Any]] = []

    for t in trades:
        sym = t.symbol
        if t.side == "buy":
            open_lots_by_symbol.setdefault(sym, []).append({
                "open_date": t.trade_date,
                "qty": float(t.quantity or 0),
                "unit_cost": float(t.price or 0),
            })
        elif t.side == "sell":
            qty_to_close = float(t.quantity or 0)
            sell_price = float(t.price or 0)
            sell_date = t.trade_date
            sell_dt = datetime.combine(sell_date, datetime.min.time().replace(hour=16))
            lots = open_lots_by_symbol.get(sym, [])
            while qty_to_close > 0 and lots:
                lot = lots[0]
                take = min(qty_to_close, lot["qty"])
                realized_pnl = (sell_price - lot["unit_cost"]) * take
                hold_days = (sell_date - lot["open_date"]).days
                closed.append({
                    "symbol": sym,
                    "open_date": lot["open_date"],
                    "close_date": sell_date,
                    "hold_days": max(0, hold_days),
                    "quantity": take,
                    "unit_cost": lot["unit_cost"],
                    "sell_price": sell_price,
                    "realized_pnl": realized_pnl,
                    "loss_realized_at": sell_dt if realized_pnl < 0 else None,
                })
                lot["qty"] -= take
                qty_to_close -= take
                if lot["qty"] <= 0:
                    lots.pop(0)
    return closed


def _build_fomo_lookback(
    db: DatabaseManager,
    buys: List[PortfolioTrade],
    prior_days: int = _FOMO_PRIOR_DAYS,
) -> Dict[tuple, Optional[float]]:
    """For each (symbol, trade_date), compute the % gain from
    (trade_date - prior_days) to trade_date using StockDaily if available.
    Returns None for any pair we can't price.
    """
    lookback: Dict[tuple, Optional[float]] = {}
    try:
        from src.storage import StockDaily
    except Exception:
        return lookback

    with db.get_session() as s:
        for t in buys:
            key = (t.symbol, t.trade_date)
            if key in lookback:
                continue
            # Pull the 6 most recent StockDaily rows up to trade_date.
            start_lower = t.trade_date - timedelta(days=prior_days * 3)  # buffer for non-trading days
            stmt = (
                select(StockDaily)
                .where(and_(
                    StockDaily.code == t.symbol,
                    StockDaily.date <= t.trade_date,
                    StockDaily.date >= start_lower,
                ))
                .order_by(StockDaily.date.desc())
                .limit(prior_days + 1)
            )
            rows = list(s.execute(stmt).scalars().all())
            if len(rows) < 2:
                lookback[key] = None
                continue
            # Use earliest of the lookback window vs trade_date close.
            today_close = rows[0].close
            prior_close = rows[-1].close
            if not today_close or not prior_close or prior_close <= 0:
                lookback[key] = None
                continue
            lookback[key] = (today_close - prior_close) / prior_close * 100.0
    return lookback


# ── public service ─────────────────────────────────────────────────────


class TradingStyleService:
    """Compute and (optionally) persist trading-style profiles.

    Usage:
        svc = TradingStyleService()
        profile = svc.compute_profile(account_id=1)
        # or limit window:
        profile = svc.compute_profile(account_id=1, since=date(2026, 1, 1))
    """

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    def compute_profile(
        self,
        *,
        account_id: int,
        since: Optional[date] = None,
        fomo_threshold_pct: float = _DEFAULT_FOMO_THRESHOLD_PCT,
    ) -> TradingStyleProfile:
        """Compute every metric over the given window (None = all-time)."""
        snapshot_date = date.today()
        sample_window_days = (snapshot_date - since).days if since else None

        buys = _load_buys(self.db, account_id, since)
        positions = _load_positions(self.db, account_id)
        linked_buys = _load_linked_buys_with_analysis(self.db, account_id, since)
        closed_lots = _load_closed_lots(self.db, account_id)
        fomo_lookback = _build_fomo_lookback(self.db, buys)

        metrics = {
            "disposition_ratio": _compute_disposition_ratio(closed_lots),
            "hold_asymmetry": _compute_hold_asymmetry(closed_lots),
            "fomo_score": _compute_fomo_score(buys, fomo_lookback, fomo_threshold_pct),
            "plan_adherence": _compute_plan_adherence(linked_buys),
            "revenge_gap_hours": _compute_revenge_gap_hours(closed_lots, buys),
            "concentration_herfindahl": _compute_concentration(positions),
            "sizing_dispersion": _compute_sizing_dispersion(buys),
        }
        summary = _summarize(metrics)

        return TradingStyleProfile(
            account_id=account_id,
            snapshot_date=snapshot_date,
            sample_window_days=sample_window_days,
            total_trades_considered=len(buys),
            disposition_ratio=metrics["disposition_ratio"],
            hold_asymmetry=metrics["hold_asymmetry"],
            fomo_score=metrics["fomo_score"],
            plan_adherence=metrics["plan_adherence"],
            revenge_gap_hours=metrics["revenge_gap_hours"],
            concentration_herfindahl=metrics["concentration_herfindahl"],
            sizing_dispersion=metrics["sizing_dispersion"],
            summary=summary,
        )

    def persist_snapshot(self, profile: TradingStyleProfile) -> int:
        """Write profile to ``trading_style_snapshots``. Returns row id."""
        from src.storage import TradingStyleSnapshot  # imported lazily — see storage.py M2

        with self.db.get_session() as s:
            row = TradingStyleSnapshot(
                account_id=profile.account_id,
                snapshot_date=profile.snapshot_date,
                sample_window_days=profile.sample_window_days,
                total_trades_considered=profile.total_trades_considered,
                profile_json=json.dumps(profile.to_dict(), ensure_ascii=False),
                summary=profile.summary,
            )
            s.add(row)
            s.commit()
            return row.id

    def list_snapshots(
        self,
        account_id: int,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        from src.storage import TradingStyleSnapshot
        with self.db.get_session() as s:
            stmt = (
                select(TradingStyleSnapshot)
                .where(TradingStyleSnapshot.account_id == account_id)
                .order_by(TradingStyleSnapshot.snapshot_date.desc())
                .limit(limit)
            )
            rows = list(s.execute(stmt).scalars().all())
            return [
                {
                    "id": r.id,
                    "snapshot_date": r.snapshot_date.isoformat(),
                    "sample_window_days": r.sample_window_days,
                    "total_trades_considered": r.total_trades_considered,
                    "summary": r.summary,
                    "profile": json.loads(r.profile_json) if r.profile_json else None,
                }
                for r in rows
            ]
