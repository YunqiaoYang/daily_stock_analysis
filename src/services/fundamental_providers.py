# -*- coding: utf-8 -*-
"""Q2 — FundamentalProvider implementations.

These adapters wrap the various third-party data sources behind a single
Protocol that FundamentalSignalService can call. All implementations are
fail-open: any exception during fetch logs a warning and returns `None`,
allowing the analysis pipeline to continue.

Providers:
  - `AkshareFundamentalProvider`   — A-share via the existing
    `AkshareFundamentalAdapter` + `stock_individual_info_em` PE lookup.
  - `YFinanceFundamentalProvider`  — US (and HK fallback) via yfinance.
  - `CompositeFundamentalProvider` — dispatches by market with fail-over.

valuation_zscore is computed against persisted history (see
`src/services/fundamental_history.py`); when history is too short,
returns None to keep callers from acting on a single data point.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


# ── Protocol ──────────────────────────────────────────────────────────────────


@runtime_checkable
class FundamentalProvider(Protocol):
    """Q2.1 — contract every fundamental data source must satisfy.

    Implementations must NEVER raise; they should return None for
    unavailable data and a dict with the four float fields when present.
    """

    def fetch(self, code: str, market: str) -> Optional[Dict[str, Any]]:
        """Return raw fields keyed by:
            valuation_zscore: float | None
            earnings_surprise: float | None  (percent, e.g. 5.2)
            revision_momentum: float | None  (percent, e.g. 3.0)
            quality_score: float | None      (0-100)
            source_notes: str  (free text, e.g. 'akshare:stock_financial_em')
        Or None on full failure.
        """
        ...


# ── helpers ───────────────────────────────────────────────────────────────────


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        return f if not (math.isnan(f) or math.isinf(f)) else None
    try:
        s = str(value).strip().replace(",", "").replace("%", "")
        if not s:
            return None
        f = float(s)
        return f if not (math.isnan(f) or math.isinf(f)) else None
    except (TypeError, ValueError):
        return None


def _quality_score(
    roe: Optional[float],
    profit_margin: Optional[float],
    debt_to_equity: Optional[float],
    gross_margin: Optional[float] = None,
) -> Optional[float]:
    """Composite 0-100 quality score from ROE / margins / leverage.

    Returns None when no input is available.
    Each component scaled to [0,100]:
        ROE: clip(roe * 4, 0, 100)  (25% ROE → 100)
        Margins: clip(margin * 200, 0, 100)  (50% margin → 100)
        Leverage: clip(100 - debt_to_equity, 0, 100)  (0 leverage → 100)
    Mean of available components.
    """
    parts: List[float] = []
    if roe is not None:
        # ROE may come as 0.15 (15%) or 15.0. Normalise to percent.
        v = roe * 100 if abs(roe) < 1.5 else roe
        parts.append(max(0.0, min(100.0, v * 4.0)))
    if profit_margin is not None:
        v = profit_margin * 100 if abs(profit_margin) < 1.5 else profit_margin
        parts.append(max(0.0, min(100.0, v * 2.0)))
    if gross_margin is not None:
        v = gross_margin if gross_margin > 1.5 else gross_margin * 100
        parts.append(max(0.0, min(100.0, v)))
    if debt_to_equity is not None:
        parts.append(max(0.0, min(100.0, 100.0 - debt_to_equity)))
    if not parts:
        return None
    return round(sum(parts) / len(parts), 2)


# ── yfinance (US + HK fallback) ───────────────────────────────────────────────


class YFinanceFundamentalProvider:
    """Q2.3 — fetches PE / PB / ROE / profitMargins / EPS surprise via yfinance."""

    def __init__(self, history_store: Any = None):
        """history_store may be a FundamentalHistoryStore used to compute zscore."""
        self.history_store = history_store

    def fetch(self, code: str, market: str) -> Optional[Dict[str, Any]]:
        try:
            import yfinance as yf
        except Exception:
            logger.debug("yfinance unavailable")
            return None

        try:
            ticker_symbol = self._to_yf_symbol(code, market)
            if not ticker_symbol:
                return None
            ticker = yf.Ticker(ticker_symbol)
            info = getattr(ticker, "info", None) or {}
        except Exception:
            logger.warning("yfinance fetch failed for %s/%s", code, market, exc_info=True)
            return None

        if not info:
            return None

        pe = _safe_float(info.get("trailingPE") or info.get("forwardPE"))
        pb = _safe_float(info.get("priceToBook"))
        roe = _safe_float(info.get("returnOnEquity"))
        pm = _safe_float(info.get("profitMargins"))
        de = _safe_float(info.get("debtToEquity"))
        eps_growth = _safe_float(info.get("earningsQuarterlyGrowth"))
        revenue_growth = _safe_float(info.get("revenueGrowth"))

        valuation_z = self._compute_valuation_zscore(code, market, pe)
        eps_surprise = (
            eps_growth * 100.0 if eps_growth is not None else None
        )
        revision_momentum = (
            revenue_growth * 100.0 if revenue_growth is not None else None
        )
        quality = _quality_score(roe, pm, de)

        return {
            "valuation_zscore": valuation_z,
            "earnings_surprise": eps_surprise,
            "revision_momentum": revision_momentum,
            "quality_score": quality,
            "source_notes": f"yfinance:{ticker_symbol}",
            "raw_pe": pe,
            "raw_pb": pb,
            "raw_roe": roe,
        }

    @staticmethod
    def _to_yf_symbol(code: str, market: str) -> Optional[str]:
        """Convert internal code to a yfinance ticker."""
        if not code:
            return None
        if market == "us":
            return code.upper()
        if market == "hk":
            # 00700.HK or HK00700 → 0700.HK
            digits = "".join(ch for ch in code if ch.isdigit())
            if not digits:
                return None
            return f"{digits.lstrip('0').zfill(4)}.HK"
        # A-share: 600519 → 600519.SS; 000858 → 000858.SZ
        digits = "".join(ch for ch in code if ch.isdigit())
        if not digits or len(digits) < 6:
            return None
        if digits.startswith(("60", "68", "9")):
            return f"{digits[:6]}.SS"
        return f"{digits[:6]}.SZ"

    def _compute_valuation_zscore(
        self, code: str, market: str, current_pe: Optional[float]
    ) -> Optional[float]:
        if current_pe is None or current_pe <= 0:
            return None
        if self.history_store is None:
            return None
        try:
            history = self.history_store.recent_pe(code, market, lookback_days=365)
        except Exception:
            logger.debug("history_store.recent_pe failed", exc_info=True)
            return None
        if not history or len(history) < 30:
            return None
        # Simple z-score against rolling history
        mean = sum(history) / len(history)
        var = sum((p - mean) ** 2 for p in history) / max(len(history) - 1, 1)
        std = math.sqrt(var)
        if std < 1e-6:
            return None
        return round((current_pe - mean) / std, 3)


# ── Akshare (CN primary, HK secondary) ────────────────────────────────────────


class AkshareFundamentalProvider:
    """Q2.2 — A-share fundamentals via the existing AkshareFundamentalAdapter."""

    def __init__(self, history_store: Any = None, adapter: Any = None):
        self.history_store = history_store
        self._adapter = adapter  # lazy-injected for testing

    def _get_adapter(self):
        if self._adapter is not None:
            return self._adapter
        try:
            from data_provider.fundamental_adapter import AkshareFundamentalAdapter
        except Exception:
            return None
        self._adapter = AkshareFundamentalAdapter()
        return self._adapter

    def fetch(self, code: str, market: str) -> Optional[Dict[str, Any]]:
        adapter = self._get_adapter()
        if adapter is None:
            return None
        try:
            # Strip any prefix/suffix; adapter expects a 6-digit code for A shares
            stock_code = "".join(ch for ch in code if ch.isdigit())[:6] or code
            bundle = adapter.get_fundamental_bundle(stock_code)
        except Exception:
            logger.warning("AkshareFundamentalProvider fetch failed for %s", code, exc_info=True)
            return None
        if not bundle:
            return None

        growth = bundle.get("growth") or {}
        earnings = bundle.get("earnings") or {}

        roe = _safe_float(growth.get("roe"))
        gross_margin = _safe_float(growth.get("gross_margin"))
        revenue_yoy = _safe_float(growth.get("revenue_yoy"))
        profit_yoy = _safe_float(growth.get("net_profit_yoy"))

        # earnings_surprise — use profit_yoy as proxy (没有真正的 surprise 数据；用 yoy 作为代理)
        earnings_surprise = profit_yoy if profit_yoy is not None else None
        # revision_momentum — use revenue_yoy as proxy
        revision_momentum = revenue_yoy if revenue_yoy is not None else None
        quality = _quality_score(roe, None, None, gross_margin)

        valuation_z = self._compute_valuation_zscore(code, market)

        return {
            "valuation_zscore": valuation_z,
            "earnings_surprise": earnings_surprise,
            "revision_momentum": revision_momentum,
            "quality_score": quality,
            "source_notes": f"akshare:{','.join(bundle.get('source_chain', []))}",
            "raw_roe": roe,
            "raw_gross_margin": gross_margin,
        }

    def _compute_valuation_zscore(self, code: str, market: str) -> Optional[float]:
        # CN valuation needs historical PE series. Without a real-time PE source
        # plumbed here, we delegate to history_store.recent_pe and return None
        # when the series is too short.
        if self.history_store is None:
            return None
        try:
            hist = self.history_store.recent_pe(code, market, lookback_days=365)
        except Exception:
            logger.debug("akshare history_store.recent_pe failed", exc_info=True)
            return None
        if not hist or len(hist) < 30:
            return None
        # Use last reading as "current"
        current = hist[-1]
        prior = hist[:-1]
        mean = sum(prior) / len(prior)
        var = sum((p - mean) ** 2 for p in prior) / max(len(prior) - 1, 1)
        std = math.sqrt(var)
        if std < 1e-6:
            return None
        return round((current - mean) / std, 3)


def _has_useful_fields(result: Optional[Dict[str, Any]]) -> bool:
    """True when at least one of the 4 fundamental fields is populated."""
    if not result:
        return False
    keys = ("valuation_zscore", "earnings_surprise", "revision_momentum", "quality_score")
    return any(result.get(k) is not None for k in keys)


# ── Composite (dispatch by market) ────────────────────────────────────────────


class CompositeFundamentalProvider:
    """Q2 composite — dispatches per market, falls back across providers on None."""

    def __init__(
        self,
        cn_provider: Optional[FundamentalProvider] = None,
        us_provider: Optional[FundamentalProvider] = None,
        hk_provider: Optional[FundamentalProvider] = None,
    ):
        self.cn_provider = cn_provider
        self.us_provider = us_provider
        self.hk_provider = hk_provider

    def fetch(self, code: str, market: str) -> Optional[Dict[str, Any]]:
        market = (market or "cn").lower()
        primary = {
            "cn": self.cn_provider,
            "us": self.us_provider,
            "hk": self.hk_provider,
        }.get(market)
        if primary is not None:
            try:
                result = primary.fetch(code, market)
                if _has_useful_fields(result):
                    return result
            except Exception:
                logger.warning(
                    "primary provider failed for %s/%s — trying fallback",
                    code, market, exc_info=True,
                )
        # Fallback: try other providers in priority order
        for fallback in (self.us_provider, self.cn_provider, self.hk_provider):
            if fallback is None or fallback is primary:
                continue
            try:
                result = fallback.fetch(code, market)
                if _has_useful_fields(result):
                    return result
            except Exception:
                continue
        return None


def build_default_composite_provider(history_store: Any = None) -> CompositeFundamentalProvider:
    """Convenience factory: CN/HK via akshare, US/HK fallback via yfinance."""
    return CompositeFundamentalProvider(
        cn_provider=AkshareFundamentalProvider(history_store=history_store),
        us_provider=YFinanceFundamentalProvider(history_store=history_store),
        hk_provider=YFinanceFundamentalProvider(history_store=history_store),
    )
