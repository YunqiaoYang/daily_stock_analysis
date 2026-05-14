# -*- coding: utf-8 -*-
"""市场情绪 API Schema — T-018"""

from typing import Optional
from pydantic import BaseModel, Field


class MarketSentimentResponse(BaseModel):
    """Market sentiment API response."""

    market: str = Field(..., description="Market code: cn / hk / us")
    temperature: str = Field(..., description="Convenience label: risk_on / neutral / risk_off")
    fear_greed_score: Optional[float] = Field(None, description="Fear & Greed score 0-100")
    temperature_score: Optional[float] = Field(None, description="Continuous temperature score 0-100")
    fear_greed_z: Optional[float] = Field(None, description="Z-score of current sentiment")
    fear_greed_percentile_1y: Optional[float] = Field(None, description="1-year rolling percentile")
    fear_greed_percentile_3y: Optional[float] = Field(None, description="3-year rolling percentile")
    breadth_health: Optional[str] = Field(None, description="Market breadth: expanding / contracting / neutral")
    regime: Optional[str] = Field(None, description="Market regime: trending_up / ranging / correction / crash")
    advance_decline_ratio: Optional[float] = Field(None, description="Advance/decline ratio")
    new_high_new_low_ratio: Optional[float] = Field(None, description="New high / new low ratio")
    vix_or_equivalent: Optional[float] = Field(None, description="VIX or equivalent volatility index")
    put_call_ratio: Optional[float] = Field(None, description="Put/Call ratio")
    source_notes: list[str] = Field(default_factory=list, description="Data source notes")


class SectorSentimentItem(BaseModel):
    """Single sector sentiment item."""

    sector: str = Field(..., description="Sector key: technology / finance / energy / consumer")
    strength_z: Optional[float] = Field(None, description="Sector strength z-score relative to broad market")
    breadth_ratio: Optional[float] = Field(None, description="Sector advance/decline ratio")
    volume_ratio_vs_20d: Optional[float] = Field(None, description="Sector volume vs 20-day average")
    leading_stocks: list[str] = Field(default_factory=list, description="Leading stocks in sector")
    heat: str = Field("neutral", description="Sector heat: leading / lagging / neutral / rotating_out")
    source_notes: list[str] = Field(default_factory=list, description="Data source notes")


class SectorsResponse(BaseModel):
    """Sector sentiment API response."""

    market: str = Field(..., description="Market code")
    sectors: list[SectorSentimentItem] = Field(default_factory=list, description="Sector sentiment data")
