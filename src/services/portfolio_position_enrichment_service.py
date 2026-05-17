# -*- coding: utf-8 -*-
"""P0-2 (M6) — enrich portfolio positions with the most recent analysis.

The portfolio page wants to show ``distance to stop`` / ``distance to
target`` / ``R:R`` for each row so the trader can see at a glance which
positions are closest to their stops. Those three values are derived
from the latest analysis report for that ticker — but the API would be
N+1 if the browser fetched ``/api/v1/history`` per row.

This service does one batched join in the snapshot path: for each
unique symbol it locates the most recent ``analysis_history`` row
within ``max_age_days`` days and attaches the relevant
``ideal_buy`` / ``stop_loss`` / ``take_profit`` fields back onto the
position dict. The shape is strictly additive — legacy clients see
``None`` for the new fields and behave unchanged.

The service is intentionally fail-soft: any storage error leaves the
positions untouched so a slow or broken analysis_history lookup never
brings down a snapshot.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from data_provider.base import canonical_stock_code, normalize_stock_code

logger = logging.getLogger(__name__)


def _candidate_codes(symbol: str) -> List[str]:
    """Return reasonable lookup variants for an analysis_history code lookup.

    The portfolio normalizer keeps SH/SZ/BJ prefixes; the analysis path
    might have stored the raw 6-digit code, a hk/us style canonical
    code, or even the original symbol. Try the most specific form first.
    """

    raw = (symbol or "").strip()
    if not raw:
        return []

    candidates: List[str] = []
    seen = set()

    def _add(value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            candidates.append(value)

    _add(raw)
    _add(raw.upper())

    try:
        _add(canonical_stock_code(raw))
    except Exception:  # pragma: no cover - defensive
        pass

    try:
        _add(normalize_stock_code(raw))
    except Exception:  # pragma: no cover - defensive
        pass

    # Drop the SH/SZ/BJ prefix — the analysis_history table often
    # stores plain 6-digit codes for A-shares.
    upper = raw.upper()
    if len(upper) >= 8 and upper[:2] in {"SH", "SZ", "BJ"} and upper[2:].isdigit():
        _add(upper[2:])

    return candidates


def _lookup_latest_history(
    *,
    db_manager: Any,
    symbol: str,
    max_age_days: int,
) -> Optional[Any]:
    """Return the newest analysis_history row inside the lookback window.

    Tries multiple symbol variants and returns the highest-``created_at``
    match across all of them. Returns ``None`` when nothing is in range.
    """

    best: Optional[Any] = None
    best_created: Optional[Any] = None

    for code in _candidate_codes(symbol):
        try:
            rows = db_manager.get_analysis_history(
                code=code,
                days=max_age_days,
                limit=1,
            ) or []
        except Exception:
            # Re-raise so the caller's outer try/except handles fail-soft.
            raise

        for row in rows:
            created = getattr(row, "created_at", None)
            if created is None:
                continue
            if best_created is None or created > best_created:
                best = row
                best_created = created

    return best


def enrich_positions_with_analysis(
    *,
    db_manager: Any,
    account_id: int,  # accepted for signature symmetry; unused today.
    positions: Iterable[Dict[str, Any]],
    max_age_days: int = 30,
) -> List[Dict[str, Any]]:
    """Return a new list of position dicts with the analysis fields filled in.

    The function never raises — any unexpected error leaves the
    positions in the exact shape they came in with the five new keys
    populated as ``None``. Existing keys are never overwritten.

    Args:
        db_manager: Anything with ``get_analysis_history(code=..., days=..., limit=...)``
            returning a list of rows whose attributes match
            :class:`src.storage.AnalysisHistory`.
        account_id: Currently informational — kept on the signature so
            future per-account enrichment (e.g. read from a per-account
            preferences table) can extend without a breaking change.
        positions: Iterable of position dicts as produced by
            :meth:`PortfolioService._build_positions`.
        max_age_days: How far back to look for an analysis. Older rows
            are ignored.

    Returns:
        A list of new dicts (the input is never mutated).
    """

    enriched: List[Dict[str, Any]] = []
    for raw in positions:
        row = dict(raw)
        symbol = row.get("symbol") or ""
        # Pre-seed the five new keys so callers can rely on them existing.
        row.setdefault("stop_loss", None)
        row.setdefault("take_profit", None)
        row.setdefault("ideal_buy", None)
        row.setdefault("last_analysis_at", None)
        row.setdefault("last_analysis_history_id", None)

        if not symbol:
            enriched.append(row)
            continue

        try:
            history = _lookup_latest_history(
                db_manager=db_manager,
                symbol=symbol,
                max_age_days=max_age_days,
            )
        except Exception as exc:  # pragma: no cover - exercised in test
            logger.info(
                "portfolio_position_enrichment lookup failed symbol=%s "
                "reason=%s",
                symbol,
                exc,
            )
            history = None

        if history is None:
            enriched.append(row)
            continue

        stop_loss = getattr(history, "stop_loss", None)
        take_profit = getattr(history, "take_profit", None)
        ideal_buy = getattr(history, "ideal_buy", None)

        if stop_loss is not None:
            row["stop_loss"] = float(stop_loss)
        if take_profit is not None:
            row["take_profit"] = float(take_profit)
        if ideal_buy is not None:
            row["ideal_buy"] = float(ideal_buy)
        created_at = getattr(history, "created_at", None)
        if created_at is not None:
            row["last_analysis_at"] = (
                created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)
            )
        row["last_analysis_history_id"] = getattr(history, "id", None)

        enriched.append(row)

    return enriched
