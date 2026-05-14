# -*- coding: utf-8 -*-
"""市场情绪 API 端点 — T-018

GET /api/v1/sentiment?market=cn → 市场情绪完整数据（含 z-score / 分位数）
GET /api/v1/sentiment/sectors?market=cn → 板块情绪数据
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, HTTPException

from api.deps import get_config_dep

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("")
async def get_market_sentiment(
    market: str = Query("cn", description="Market: cn / hk / us"),
    config=Depends(get_config_dep),
):
    """Get current market sentiment with z-score and percentiles (T-018)."""
    market = market.lower()
    if market not in ("cn", "hk", "us"):
        raise HTTPException(status_code=400, detail=f"Unsupported market: {market}")

    try:
        from src.core.runtime_factory import build_market_sentiment_service
        svc = build_market_sentiment_service()
        sentiment = svc.get_sentiment(market)
    except Exception as exc:
        logger.warning("Failed to fetch market sentiment for %s: %s", market, exc)
        return {
            "market": market,
            "available": False,
            "error": str(exc),
        }

    if sentiment is None or not sentiment.is_available:
        return {
            "market": market,
            "available": False,
            "temperature": sentiment.temperature if sentiment else None,
            "source_notes": sentiment.source_notes if sentiment else [],
        }

    return {
        "market": sentiment.market,
        "available": True,
        "temperature": sentiment.temperature,
        "fear_greed_score": sentiment.fear_greed_score,
        "temperature_score": sentiment.temperature_score,
        "fear_greed_z": sentiment.fear_greed_z,
        "fear_greed_percentile_1y": sentiment.fear_greed_percentile_1y,
        "fear_greed_percentile_3y": sentiment.fear_greed_percentile_3y,
        "breadth_health": sentiment.breadth_health,
        "regime": sentiment.regime,
        "vix_or_equivalent": sentiment.vix_or_equivalent,
        "advance_decline_ratio": sentiment.advance_decline_ratio,
        "new_high_new_low_ratio": sentiment.new_high_new_low_ratio,
        "put_call_ratio": sentiment.put_call_ratio,
        "source_notes": sentiment.source_notes,
    }


@router.get("/sectors")
async def get_sector_sentiment(
    market: str = Query("cn", description="Market: cn / hk / us"),
    config=Depends(get_config_dep),
):
    """Get sector-level sentiment: technology, finance, energy, consumer (T-018)."""
    market = market.lower()
    if market not in ("cn", "hk", "us"):
        raise HTTPException(status_code=400, detail=f"Unsupported market: {market}")

    try:
        from src.core.runtime_factory import build_sector_sentiment_service
        svc = build_sector_sentiment_service()
        data = svc.get_sector_sentiment(market)
    except Exception as exc:
        logger.warning("Failed to fetch sector sentiment for %s: %s", market, exc)
        return {"market": market, "available": False, "sectors": []}

    items = []
    for s in data.values():
        items.append({
            "sector": s.sector,
            "strength_z": s.strength_z,
            "breadth_ratio": s.breadth_ratio,
            "volume_ratio_vs_20d": s.volume_ratio_vs_20d,
            "leading_stocks": s.leading_stocks,
            "heat": s.heat,
            "source_notes": s.source_notes,
        })

    return {"market": market, "available": True, "sectors": items}
