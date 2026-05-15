# -*- coding: utf-8 -*-
"""Q2.4 — FundamentalHistoryStore for valuation_zscore.

Persists daily PE/PB readings for each (code, market) so that the
FundamentalProvider can compute rolling z-scores. Storage is the
existing `FundamentalSnapshot` table (write-append) plus an in-memory
LRU cache to amortise repeated reads.

This module is intentionally narrow: write_pe / recent_pe only.
The full FundamentalSnapshot row may carry additional data, but for
zscore computation we only need PE.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def _market_for(code: str) -> str:
    if not code:
        return "cn"
    u = code.upper()
    if u.startswith("HK") or u.endswith(".HK"):
        return "hk"
    if code.isalpha():
        return "us"
    return "cn"


class FundamentalHistoryStore:
    """Persist + read PE history for valuation z-score.

    Storage strategy (fail-open):
      - On write, append a `FundamentalSnapshot` row whose payload is JSON:
        {pe, pb, market, recorded_for}.
      - On read, query the last `lookback_days` rows for this code and
        deserialise.

    A small in-memory LRU keeps recent reads cheap inside one process.
    """

    _CACHE_MAX = 128

    def __init__(self, db_manager: Any = None):
        self.db = db_manager
        self._cache: "OrderedDict[Tuple[str, str], Tuple[datetime, List[float]]]" = OrderedDict()

    # ── public API ────────────────────────────────────────────────────────

    def write_pe(self, code: str, market: str, pe: float, pb: Optional[float] = None) -> bool:
        """Persist one PE reading. Returns True on success, False on no-op."""
        if pe is None or pe <= 0 or self.db is None:
            return False
        try:
            from src.storage import FundamentalSnapshot
            payload = json.dumps({
                "pe": float(pe),
                "pb": float(pb) if pb is not None else None,
                "market": market,
                "recorded_for": date.today().isoformat(),
                "kind": "pe_pb_snapshot",
            })
            with self.db.get_session() as session:
                snap = FundamentalSnapshot(
                    query_id=f"valuation:{code}",
                    code=code,
                    payload=payload,
                    source_chain="valuation_history",
                    coverage="pe_pb",
                )
                session.add(snap)
                session.commit()
        except Exception:
            logger.warning("FundamentalHistoryStore.write_pe failed for %s", code, exc_info=True)
            return False
        # Invalidate cache
        self._cache.pop((code, market), None)
        return True

    def recent_pe(
        self,
        code: str,
        market: str,
        lookback_days: int = 365,
    ) -> List[float]:
        """Return chronologically ordered PE readings for the last N days.

        Empty list when no history or DB unavailable.
        """
        cached = self._cache.get((code, market))
        if cached is not None and (datetime.now() - cached[0]).total_seconds() < 600:
            return list(cached[1])
        if self.db is None:
            return []
        try:
            from src.storage import FundamentalSnapshot
            from sqlalchemy import and_, select
            cutoff = datetime.now() - timedelta(days=lookback_days)
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(FundamentalSnapshot)
                        .where(
                            and_(
                                FundamentalSnapshot.code == code,
                                FundamentalSnapshot.created_at >= cutoff,
                                FundamentalSnapshot.coverage == "pe_pb",
                            )
                        )
                        .order_by(FundamentalSnapshot.created_at)
                    ).scalars().all()
                )
        except Exception:
            logger.warning("FundamentalHistoryStore.recent_pe DB error for %s", code, exc_info=True)
            return []

        out: List[float] = []
        for r in rows:
            try:
                payload = json.loads(r.payload) if r.payload else {}
                pe = payload.get("pe")
                if pe is None:
                    continue
                pe_f = float(pe)
                if pe_f > 0:
                    out.append(pe_f)
            except Exception:
                continue

        # LRU cache
        self._cache[(code, market)] = (datetime.now(), list(out))
        if len(self._cache) > self._CACHE_MAX:
            self._cache.popitem(last=False)
        return out

    # ── batched bulk writes (smoke-test helper) ───────────────────────────

    def bulk_write_pe(
        self,
        readings: List[Dict[str, Any]],
    ) -> Dict[str, int]:
        """Write multiple readings. Input: [{code, market, pe, pb?}, ...]

        Returns counters {written, skipped, errors}.
        """
        counters = {"written": 0, "skipped": 0, "errors": 0}
        for r in readings:
            try:
                code = str(r.get("code") or "")
                market = str(r.get("market") or _market_for(code))
                pe = r.get("pe")
                pb = r.get("pb")
                if pe is None:
                    counters["skipped"] += 1
                    continue
                ok = self.write_pe(code, market, float(pe), float(pb) if pb is not None else None)
                if ok:
                    counters["written"] += 1
                else:
                    counters["skipped"] += 1
            except Exception:
                counters["errors"] += 1
        return counters
