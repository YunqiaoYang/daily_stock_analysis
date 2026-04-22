# -*- coding: utf-8 -*-
"""Schemas for stock screener APIs."""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from src.services.stock_screener_service import (
    ScreenerMarket,
    ScreenerStrategy,
    ScreenerUniverseType,
)


class StockScreenerRunRequest(BaseModel):
    """Run a stock screener against a candidate pool."""

    strategy: ScreenerStrategy = Field(..., description="选股策略")
    market: ScreenerMarket = Field(ScreenerMarket.ALL, description="市场范围")
    universe_type: ScreenerUniverseType = Field(
        ScreenerUniverseType.STOCK_LIST,
        description="股票池来源",
    )
    codes: List[str] = Field(default_factory=list, description="自定义股票池，universe_type=custom 时使用")
    watchlist_group: Optional[str] = Field(None, description="富途自选分组名称，仅 watchlist 模式生效")
    candidate_limit: int = Field(30, ge=1, le=200, description="最大评估候选数")
    result_limit: int = Field(10, ge=1, le=50, description="返回结果数量")
    include_news: bool = Field(True, description="是否为前排候选补充新闻评分")
    news_top_k: int = Field(8, ge=0, le=30, description="按数据分排序后，补新闻的候选数量")
    news_per_stock: int = Field(3, ge=0, le=10, description="每只股票保留的新闻条数")
    async_mode: bool = Field(False, description="是否使用后台异步模式")

    class Config:
        json_schema_extra = {
            "example": {
                "strategy": "hot_theme",
                "market": "cn",
                "universe_type": "watchlist",
                "watchlist_group": "美股自选",
                "candidate_limit": 30,
                "result_limit": 10,
                "include_news": True,
                "news_top_k": 8,
                "news_per_stock": 3,
                "async_mode": False,
            }
        }


class StockScreenerUniverseSummary(BaseModel):
    """Resolved candidate pool metadata."""

    requested_type: str
    resolved_type: str
    pool_size: int
    message: str
    watchlist_group: Optional[str] = None


class StockScreenerSummary(BaseModel):
    """Execution summary for a screener run."""

    evaluated_count: int
    returned_count: int
    include_news: bool
    news_enriched_count: int
    market_breakdown: Dict[str, int] = Field(default_factory=dict)


class StockScreenerNewsItem(BaseModel):
    """News evidence attached to a screened stock."""

    title: Optional[str] = None
    source: Optional[str] = None
    url: Optional[str] = None
    published_date: Optional[str] = None
    snippet: Optional[str] = None


class StockScreenerMetrics(BaseModel):
    """Compact factor snapshot behind each ranked stock."""

    current_price: Optional[float] = None
    change_pct: Optional[float] = None
    volume_ratio: Optional[float] = None
    turnover_rate: Optional[float] = None
    amplitude: Optional[float] = None
    return_5d_pct: Optional[float] = None
    return_20d_pct: Optional[float] = None
    return_60d_pct: Optional[float] = None
    distance_to_20d_high_pct: Optional[float] = None
    distance_to_52w_high_pct: Optional[float] = None
    distance_to_52w_low_pct: Optional[float] = None
    ma_gap_5_pct: Optional[float] = None
    ma_gap_10_pct: Optional[float] = None
    ma_gap_20_pct: Optional[float] = None
    atr_ratio: Optional[float] = None
    technical_signal_score: Optional[float] = None
    pe_ratio: Optional[float] = None
    pb_ratio: Optional[float] = None
    dividend_yield_pct: Optional[float] = None
    revenue_yoy: Optional[float] = None
    net_profit_yoy: Optional[float] = None
    roe: Optional[float] = None
    main_net_inflow: Optional[float] = None
    dragon_tiger: Optional[float] = None


class StockScreenerItem(BaseModel):
    """Single ranked stock returned by the screener."""

    rank: int
    stock_code: str
    stock_name: str
    market: str
    strategy: str
    signal: str
    data_score: float
    news_score: float
    total_score: float
    tags: List[str] = Field(default_factory=list)
    rationale: List[str] = Field(default_factory=list)
    risks: List[str] = Field(default_factory=list)
    coverage: Dict[str, str] = Field(default_factory=dict)
    metrics: StockScreenerMetrics
    news_support: List[StockScreenerNewsItem] = Field(default_factory=list)


class StockScreenerResponse(BaseModel):
    """Response payload for a screener run."""

    strategy: str
    strategy_description: str
    market: str
    generated_at: str
    universe: StockScreenerUniverseSummary
    summary: StockScreenerSummary
    items: List[StockScreenerItem] = Field(default_factory=list)
