# -*- coding: utf-8 -*-
"""Portfolio API schemas."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class PortfolioAccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    broker: Optional[str] = Field(None, max_length=64)
    market: Literal["cn", "hk", "us"] = "cn"
    base_currency: str = Field("CNY", min_length=3, max_length=8)
    owner_id: Optional[str] = Field(None, max_length=64)


class PortfolioAccountUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=64)
    broker: Optional[str] = Field(None, max_length=64)
    market: Optional[Literal["cn", "hk", "us"]] = None
    base_currency: Optional[str] = Field(None, min_length=3, max_length=8)
    owner_id: Optional[str] = Field(None, max_length=64)
    is_active: Optional[bool] = None


class PortfolioAccountItem(BaseModel):
    id: int
    owner_id: Optional[str] = None
    name: str
    broker: Optional[str] = None
    market: str
    base_currency: str
    is_active: bool
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class PortfolioAccountListResponse(BaseModel):
    accounts: List[PortfolioAccountItem] = Field(default_factory=list)


class PortfolioTradeCreateRequest(BaseModel):
    account_id: int
    symbol: str = Field(..., min_length=1, max_length=16)
    trade_date: date
    side: Literal["buy", "sell"]
    quantity: float = Field(..., gt=0)
    price: float = Field(..., gt=0)
    fee: float = Field(0.0, ge=0)
    tax: float = Field(0.0, ge=0)
    market: Optional[Literal["cn", "hk", "us"]] = None
    currency: Optional[str] = Field(None, min_length=3, max_length=8)
    trade_uid: Optional[str] = Field(None, max_length=128)
    note: Optional[str] = Field(None, max_length=255)


class PortfolioCashLedgerCreateRequest(BaseModel):
    account_id: int
    event_date: date
    direction: Literal["in", "out"]
    amount: float = Field(..., gt=0)
    currency: Optional[str] = Field(None, min_length=3, max_length=8)
    note: Optional[str] = Field(None, max_length=255)


class PortfolioCorporateActionCreateRequest(BaseModel):
    account_id: int
    symbol: str = Field(..., min_length=1, max_length=16)
    effective_date: date
    action_type: Literal["cash_dividend", "split_adjustment"]
    market: Optional[Literal["cn", "hk", "us"]] = None
    currency: Optional[str] = Field(None, min_length=3, max_length=8)
    cash_dividend_per_share: Optional[float] = Field(None, ge=0)
    split_ratio: Optional[float] = Field(None, gt=0)
    note: Optional[str] = Field(None, max_length=255)


class PortfolioEventCreatedResponse(BaseModel):
    id: int


class PortfolioDeleteResponse(BaseModel):
    deleted: int


class PortfolioTradeListItem(BaseModel):
    id: int
    account_id: int
    trade_uid: Optional[str] = None
    symbol: str
    market: str
    currency: str
    trade_date: str
    side: str
    quantity: float
    price: float
    fee: float
    tax: float
    note: Optional[str] = None
    created_at: Optional[str] = None
    # P1-B — Senior Trader Persona M1 links each trade back to the
    # analysis_history row that informed it. Surfacing both lets the
    # frontend jump to the originating report without an extra round-trip.
    analysis_history_id: Optional[int] = None
    analysis_query_id: Optional[str] = None


class PortfolioTradeListResponse(BaseModel):
    items: List[PortfolioTradeListItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int


class PortfolioCashLedgerListItem(BaseModel):
    id: int
    account_id: int
    event_date: str
    direction: str
    amount: float
    currency: str
    note: Optional[str] = None
    created_at: Optional[str] = None


class PortfolioCashLedgerListResponse(BaseModel):
    items: List[PortfolioCashLedgerListItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int


class PortfolioCorporateActionListItem(BaseModel):
    id: int
    account_id: int
    symbol: str
    market: str
    currency: str
    effective_date: str
    action_type: str
    cash_dividend_per_share: Optional[float] = None
    split_ratio: Optional[float] = None
    note: Optional[str] = None
    created_at: Optional[str] = None


class PortfolioCorporateActionListResponse(BaseModel):
    items: List[PortfolioCorporateActionListItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int


class PortfolioPositionItem(BaseModel):
    symbol: str
    market: str
    currency: str
    quantity: float
    avg_cost: float
    total_cost: float
    last_price: float
    # last_price expressed in the account base currency. Same FX path as
    # market_value_base so the position table never mixes raw foreign price
    # with base-currency market value.
    last_price_base: float = 0.0
    market_value_base: float
    unrealized_pnl_base: float
    unrealized_pnl_pct: Optional[float] = None
    valuation_currency: str
    market_value_base_reliable: bool = True
    unrealized_pnl_base_reliable: bool = True
    price_source: str = "unknown"
    price_provider: Optional[str] = None
    price_date: Optional[str] = None
    price_stale: bool = False
    price_available: bool = True
    # P0-2 (M6): Latest analysis-derived risk levels for this position.
    # Populated by the enrichment lookup against analysis_history.
    # Null when no matching report exists within the lookback window or
    # the lookup fails (fail-soft).
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    ideal_buy: Optional[float] = None
    last_analysis_at: Optional[str] = None
    last_analysis_history_id: Optional[int] = None


class PortfolioAccountSnapshot(BaseModel):
    account_id: int
    account_name: str
    owner_id: Optional[str] = None
    broker: Optional[str] = None
    market: str
    base_currency: str
    as_of: str
    cost_method: str
    total_cash: float
    total_market_value: float
    total_equity: float
    realized_pnl: float
    unrealized_pnl: float
    fee_total: float
    tax_total: float
    fx_stale: bool
    positions: List[PortfolioPositionItem] = Field(default_factory=list)


class PortfolioSnapshotMetadata(BaseModel):
    """P1-3 (M6): observability counters for silent-degradation paths.

    Surfaced on PortfolioSnapshotResponse.metadata so the client can
    show a small badge ("FX 降级 3 次", "未取价: AAPL, MU") without
    having to scrape the position table itself.
    """

    fx_fallback_count: int = 0
    missing_price_symbols: List[str] = Field(default_factory=list)
    data_source_fallback_count: int = 0


class PortfolioSnapshotResponse(BaseModel):
    as_of: str
    cost_method: str
    currency: str
    account_count: int
    total_cash: float
    total_market_value: float
    total_equity: float
    realized_pnl: float
    unrealized_pnl: float
    fee_total: float
    tax_total: float
    fx_stale: bool
    accounts: List[PortfolioAccountSnapshot] = Field(default_factory=list)
    # P1-3 (M6): observability metadata. Optional so legacy clients can
    # ignore it and pre-P1-3 backends keep validating cleanly.
    metadata: Optional[PortfolioSnapshotMetadata] = None


class PortfolioImportTradeItem(BaseModel):
    trade_date: str
    symbol: str
    side: Literal["buy", "sell"]
    quantity: float
    price: float
    fee: float
    tax: float
    trade_uid: Optional[str] = None
    dedup_hash: str
    currency: Optional[str] = None


class PortfolioImportParseResponse(BaseModel):
    broker: str
    record_count: int
    skipped_count: int
    error_count: int
    records: List[PortfolioImportTradeItem] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


class PortfolioImportCommitResponse(BaseModel):
    account_id: int
    record_count: int
    inserted_count: int
    duplicate_count: int
    failed_count: int
    dry_run: bool
    errors: List[str] = Field(default_factory=list)


class PortfolioImportBrokerItem(BaseModel):
    broker: str
    aliases: List[str] = Field(default_factory=list)
    display_name: Optional[str] = None


class PortfolioImportBrokerListResponse(BaseModel):
    brokers: List[PortfolioImportBrokerItem] = Field(default_factory=list)


class PortfolioFutuSyncRequest(BaseModel):
    account_id: int
    as_of: Optional[date] = Field(None, description="仅允许当天日期；留空则默认今天")


# P0-1 (M6) — correlation / VaR / max-drawdown risk snapshot
class PortfolioCorrelationItem(BaseModel):
    symbol_a: str
    symbol_b: str
    correlation: float
    same_sector: bool = False


class PortfolioCorrelationRiskResponse(BaseModel):
    """Combined correlation + VaR + max-drawdown summary for an account.

    Every numeric field is optional so the API stays fail-soft: when the
    sample window is too short or price data is missing the service
    returns Nones plus a structured ``alerts`` list rather than 4xx-ing.
    """

    as_of: str
    account_id: Optional[int] = None
    sample_days: int = 0
    var_95_pct: Optional[float] = None
    max_drawdown_pct: Optional[float] = None
    top_correlations: List[PortfolioCorrelationItem] = Field(default_factory=list)
    alerts: List[str] = Field(default_factory=list)
    fx_stale: bool = False


class PortfolioFutuCashItem(BaseModel):
    currency: str
    cash: float = 0.0
    frozen_cash: float = 0.0
    avl_withdrawal_cash: float = 0.0
    power: float = 0.0


class PortfolioFutuSyncResponse(BaseModel):
    account_id: int
    as_of: str
    connected: bool
    positions_count: int
    seed_trade_count: int
    removed_trade_count: int
    removed_cash_count: int
    cash_amount: float
    cash_currency: str
    cash_direction: Optional[str] = None
    cash_entry_count: int
    summary_currency: Optional[str] = None
    cash_items: List[PortfolioFutuCashItem] = Field(default_factory=list)
    quotes_updated_count: int
    skipped_positions: int
    total_assets: Optional[float] = None
    market_val: Optional[float] = None
    warnings: List[str] = Field(default_factory=list)
    message: str


class PortfolioFutuBackfillRequest(BaseModel):
    account_id: int
    start: date = Field(..., description="拉取历史成交的起始日期（含）")
    end: date = Field(..., description="拉取历史成交的结束日期（含）")


class PortfolioFutuBackfillResponse(BaseModel):
    account_id: int
    start: str
    end: str
    fetched_count: int
    inserted_count: int
    duplicate_count: int
    skipped_count: int
    warnings: List[str] = Field(default_factory=list)


class PortfolioFxRefreshResponse(BaseModel):
    as_of: str
    account_count: int
    refresh_enabled: bool
    disabled_reason: Optional[str] = None
    pair_count: int
    updated_count: int
    stale_count: int
    error_count: int


class PortfolioRiskResponse(BaseModel):
    as_of: str
    account_id: Optional[int] = None
    cost_method: str
    currency: str
    thresholds: Dict[str, Any] = Field(default_factory=dict)
    concentration: Dict[str, Any] = Field(default_factory=dict)
    sector_concentration: Dict[str, Any] = Field(default_factory=dict)
    drawdown: Dict[str, Any] = Field(default_factory=dict)
    stop_loss: Dict[str, Any] = Field(default_factory=dict)
