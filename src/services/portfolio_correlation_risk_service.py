# -*- coding: utf-8 -*-
"""P0-1 (M6) — portfolio correlation / VaR / max-drawdown risk service.

This service backs the new ``GET /api/v1/portfolio/risk/correlation``
endpoint. It computes three trader-facing metrics on top of the existing
snapshot replay:

  * ``var_95_pct``         — historical VaR (5th percentile of daily
                              portfolio returns), expressed as a positive
                              percentage loss.
  * ``max_drawdown_pct``   — largest peak-to-trough drawdown over the
                              same lookback window.
  * ``top_correlations``   — three most-correlated symbol pairs ranked
                              by absolute Pearson coefficient.

The service is intentionally **separate** from the existing
``PortfolioRiskService`` so we can iterate on correlation logic without
disturbing the live concentration / drawdown / stop-loss block that the
PortfolioPage already depends on. Every code path is fail-soft:
missing prices, insufficient samples, or an unexpected exception
return a structured ``alerts`` payload with the new fields set to
``None``; they never raise.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager

logger = logging.getLogger(__name__)

MIN_LOOKBACK_DAYS = 30
MIN_SAMPLE_DAYS = 30
MAX_TOP_CORRELATIONS = 3
VAR_QUANTILE = 0.05


@dataclass(frozen=True)
class _PriceSeries:
    """Aligned daily closes for one symbol over the lookback window."""

    symbol: str
    closes: pd.Series  # index = trading date, value = close in symbol's local currency


def _empty_response(
    *,
    as_of: date,
    account_id: Optional[int],
    alerts: List[str],
    sample_days: int = 0,
) -> Dict[str, Any]:
    return {
        "as_of": as_of.isoformat(),
        "account_id": account_id,
        "sample_days": sample_days,
        "var_95_pct": None,
        "max_drawdown_pct": None,
        "top_correlations": [],
        "alerts": alerts,
        "fx_stale": False,
    }


class PortfolioCorrelationRiskService:
    """Compute correlation / VaR / max-drawdown for an account snapshot."""

    def __init__(self, *, portfolio_service: Optional[PortfolioService] = None) -> None:
        self.portfolio_service = portfolio_service or PortfolioService()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def compute_correlation_risk(
        self,
        *,
        account_id: Optional[int] = None,
        as_of: Optional[date] = None,
        lookback_days: int = 60,
    ) -> Dict[str, Any]:
        """Return the correlation-risk payload for the requested window."""

        as_of_date = as_of or date.today()
        if lookback_days < MIN_LOOKBACK_DAYS:
            return _empty_response(
                as_of=as_of_date,
                account_id=account_id,
                alerts=[f"lookback_too_small_min_{MIN_LOOKBACK_DAYS}"],
            )

        try:
            snapshot = self.portfolio_service.get_portfolio_snapshot(
                account_id=account_id,
                as_of=as_of_date,
                cost_method="fifo",
            )
        except Exception as snapshot_exc:
            logger.info(
                "correlation_risk_snapshot_failed account_id=%s reason=%s",
                account_id,
                snapshot_exc,
            )
            return _empty_response(
                as_of=as_of_date,
                account_id=account_id,
                alerts=[f"snapshot_failed:{type(snapshot_exc).__name__}"],
            )

        positions = self._extract_positions(snapshot)
        if not positions:
            return _empty_response(
                as_of=as_of_date,
                account_id=account_id,
                alerts=["no_positions"],
            )

        start_date = as_of_date - timedelta(days=lookback_days)
        price_series, missing_symbols = self._load_price_series(positions, start_date, as_of_date)

        if not price_series:
            return _empty_response(
                as_of=as_of_date,
                account_id=account_id,
                alerts=["data_missing"],
            )

        # Build a wide returns DataFrame: index = date, column = symbol.
        wide = pd.DataFrame({series.symbol: series.closes for series in price_series}).sort_index()
        returns = wide.pct_change(fill_method=None).dropna(how="all")
        sample_days = int(len(returns.dropna(how="any")))

        alerts: List[str] = []
        if missing_symbols:
            alerts.append("partial_data_missing:" + ",".join(missing_symbols))

        # Insufficient samples → return what we have, but VaR / drawdown stay None.
        if sample_days < MIN_SAMPLE_DAYS:
            alerts.append(f"样本不足:{sample_days}_lt_{MIN_SAMPLE_DAYS}")
            return {
                "as_of": as_of_date.isoformat(),
                "account_id": account_id,
                "sample_days": sample_days,
                "var_95_pct": None,
                "max_drawdown_pct": None,
                "top_correlations": [],
                "alerts": alerts,
                "fx_stale": bool(snapshot.get("fx_stale", False)),
            }

        # Equal-weight surrogate portfolio: matches the spec which is concerned
        # with structural co-movement rather than weighted exposure (the
        # weighted version is a planned follow-up).
        portfolio_returns = returns.dropna(how="any").mean(axis=1)

        var_pct = self._compute_var_pct(portfolio_returns)
        max_dd_pct = self._compute_max_drawdown_pct(portfolio_returns)
        top_pairs = self._top_correlations(returns, positions)

        return {
            "as_of": as_of_date.isoformat(),
            "account_id": account_id,
            "sample_days": sample_days,
            "var_95_pct": var_pct,
            "max_drawdown_pct": max_dd_pct,
            "top_correlations": top_pairs,
            "alerts": alerts,
            "fx_stale": bool(snapshot.get("fx_stale", False)),
        }

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_positions(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for account in snapshot.get("accounts", []) or []:
            for pos in account.get("positions", []) or []:
                out.append(pos)
        return out

    @staticmethod
    def _load_price_series(
        positions: List[Dict[str, Any]],
        start_date: date,
        end_date: date,
    ) -> tuple[List[_PriceSeries], List[str]]:
        db = DatabaseManager.get_instance()
        series_list: List[_PriceSeries] = []
        missing: List[str] = []

        seen: set[str] = set()
        for pos in positions:
            sym = (pos.get("symbol") or "").strip()
            if not sym or sym in seen:
                continue
            seen.add(sym)

            try:
                rows = db.get_data_range(code=sym, start_date=start_date, end_date=end_date) or []
            except Exception as fetch_exc:
                logger.info(
                    "correlation_risk_price_fetch_failed symbol=%s reason=%s",
                    sym,
                    fetch_exc,
                )
                missing.append(sym)
                continue

            if not rows:
                missing.append(sym)
                continue

            data = {row.date: float(row.close) for row in rows if row.close is not None}
            if not data:
                missing.append(sym)
                continue
            closes = pd.Series(data, name=sym).sort_index()
            series_list.append(_PriceSeries(symbol=sym, closes=closes))

        return series_list, missing

    @staticmethod
    def _compute_var_pct(portfolio_returns: pd.Series) -> Optional[float]:
        clean = portfolio_returns.dropna()
        if clean.empty:
            return None
        loss = -float(np.quantile(clean.values, VAR_QUANTILE)) * 100.0
        return round(max(0.0, loss), 4)

    @staticmethod
    def _compute_max_drawdown_pct(portfolio_returns: pd.Series) -> Optional[float]:
        clean = portfolio_returns.dropna()
        if clean.empty:
            return None
        cumulative = (1 + clean).cumprod()
        running_peak = cumulative.cummax()
        drawdowns = (cumulative - running_peak) / running_peak
        max_dd = float(drawdowns.min()) if not drawdowns.empty else 0.0
        return round(abs(max_dd) * 100.0, 4)

    @staticmethod
    def _top_correlations(
        returns: pd.DataFrame,
        positions: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        cols = list(returns.columns)
        if len(cols) < 2:
            return []
        # Sector lookup keyed by symbol (best-effort — many snapshots
        # omit a sector field so we mark same_sector=False instead of
        # over-claiming).
        sector_by_symbol = {
            (pos.get("symbol") or "").strip(): str(pos.get("sector") or "")
            for pos in positions
        }
        # Use complete cases so numpy never sees NaN values.
        complete = returns.dropna(how="any")
        if len(complete) < 2:
            return []
        corr_matrix = complete.corr(method="pearson")
        pairs: List[Dict[str, Any]] = []
        for i, sym_a in enumerate(cols):
            for sym_b in cols[i + 1 :]:
                value = corr_matrix.loc[sym_a, sym_b]
                if pd.isna(value):
                    continue
                sec_a = sector_by_symbol.get(sym_a, "")
                sec_b = sector_by_symbol.get(sym_b, "")
                same_sector = bool(sec_a and sec_b and sec_a == sec_b)
                pairs.append(
                    {
                        "symbol_a": sym_a,
                        "symbol_b": sym_b,
                        "correlation": round(float(value), 4),
                        "same_sector": same_sector,
                    }
                )
        pairs.sort(key=lambda item: abs(item["correlation"]), reverse=True)
        return pairs[:MAX_TOP_CORRELATIONS]
