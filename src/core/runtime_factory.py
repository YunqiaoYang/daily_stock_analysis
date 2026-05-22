"""Shared runtime builders for analysis and market-review entrypoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from src.config import Config, get_config

if TYPE_CHECKING:
    from data_provider import DataFetcherManager
    from src.analyzer import GeminiAnalyzer
    from src.notification import NotificationService
    from src.search_service import SearchService
    from src.services.market_sentiment_service import MarketSentimentService
    from src.services.social_sentiment_service import SocialSentimentService


@dataclass(frozen=True)
class MarketReviewRuntime:
    """Bundle the services required to run a market review."""

    config: Config
    notifier: NotificationService
    analyzer: GeminiAnalyzer
    search_service: SearchService


def build_fetcher_manager() -> DataFetcherManager:
    """Create a market data fetcher manager."""
    from data_provider import DataFetcherManager

    return DataFetcherManager()


def build_search_service(config: Optional[Config] = None) -> SearchService:
    """Create a search service from the active config."""
    from src.search_service import SearchService

    active_config = config or get_config()
    return SearchService(
        bocha_keys=getattr(active_config, "bocha_api_keys", None),
        tavily_keys=getattr(active_config, "tavily_api_keys", None),
        brave_keys=getattr(active_config, "brave_api_keys", None),
        serpapi_keys=getattr(active_config, "serpapi_keys", None),
        minimax_keys=getattr(active_config, "minimax_api_keys", None),
        searxng_base_urls=getattr(active_config, "searxng_base_urls", None),
        searxng_public_instances_enabled=getattr(
            active_config,
            "searxng_public_instances_enabled",
            True,
        ),
        news_max_age_days=getattr(active_config, "news_max_age_days", 3),
        news_strategy_profile=getattr(active_config, "news_strategy_profile", "short"),
        enable_relevance_filter=getattr(active_config, "enable_relevance_filter", True),
        min_relevance_score=getattr(active_config, "min_relevance_score", 0.3),
    )


def build_analyzer(config: Optional[Config] = None) -> GeminiAnalyzer:
    """Create an analyzer bound to the active config."""
    from src.analyzer import GeminiAnalyzer

    active_config = config or get_config()
    return GeminiAnalyzer(config=active_config)


def build_notification_service(*, source_message: Optional[Any] = None) -> NotificationService:
    """Create a notification service."""
    from src.notification import NotificationService

    return NotificationService(source_message=source_message)


def build_social_sentiment_service(config: Optional[Config] = None) -> SocialSentimentService:
    """Create the optional social sentiment client."""
    from src.services.social_sentiment_service import SocialSentimentService

    active_config = config or get_config()
    return SocialSentimentService(
        api_key=getattr(active_config, "social_sentiment_api_key", None),
        api_url=getattr(active_config, "social_sentiment_api_url", None),
    )


def build_market_sentiment_service(
    config: Optional[Config] = None,
    *,
    fetcher_manager: Optional[Any] = None,
) -> MarketSentimentService:
    """Create the optional market sentiment service with configurable weights.

    P1: when ``futu_iv_enabled`` is set in ``market_sentiment`` config and a
    ``fetcher_manager`` is supplied, the service uses Futu option-chain ATM IV +
    OI-based put/call (US/HK) to improve the temperature signal, with fail-soft
    degradation back to yfinance/akshare. ``fetcher_manager`` is passed by the
    caller (pipeline reuses its shared manager) to avoid a duplicate instance.
    """
    from src.services.market_sentiment_service import MarketSentimentService
    from src.analysis_config import load_market_sentiment_config

    active_config = config or get_config()
    ms_cfg = load_market_sentiment_config()
    weights = ms_cfg.fear_greed_weights if ms_cfg else None
    sector_enabled = ms_cfg.sector_sentiment_enabled if ms_cfg else False
    futu_iv_enabled = ms_cfg.futu_iv_enabled if ms_cfg else False
    us_underlying = ms_cfg.futu_us_option_underlying if ms_cfg else "US.SPY"
    hk_underlying = ms_cfg.futu_hk_option_underlying if ms_cfg else "HK.800000"

    return MarketSentimentService(
        enabled=getattr(active_config, "market_sentiment_enabled", True),
        cache_ttl=getattr(active_config, "market_sentiment_cache_ttl", 300),
        weights=weights,
        sector_sentiment_enabled=sector_enabled,
        fetcher_manager=fetcher_manager,
        futu_iv_enabled=futu_iv_enabled,
        futu_us_option_underlying=us_underlying,
        futu_hk_option_underlying=hk_underlying,
    )


def build_sector_sentiment_service(config: Optional[Config] = None):
    """Create the optional sector sentiment service (T-018)."""
    from src.services.sector_sentiment_service import SectorSentimentService
    from src.analysis_config import load_market_sentiment_config

    ms_cfg = load_market_sentiment_config()
    enabled = ms_cfg.sector_sentiment_enabled if ms_cfg else False
    return SectorSentimentService(enabled=enabled)


def build_position_sizer(config: Optional[Config] = None):
    """Create the optional position sizer service (T-019)."""
    from src.services.position_sizer import PositionSizer
    from src.analysis_config import load_position_sizer_config

    ps_cfg = load_position_sizer_config()
    return PositionSizer(ps_cfg)


def build_capital_flow_service(config: Optional[Config] = None):
    """Create the optional capital flow service (T-020)."""
    from src.services.capital_flow_service import CapitalFlowService
    from src.analysis_config import load_capital_flow_config

    cf_cfg = load_capital_flow_config()
    return CapitalFlowService(cf_cfg)


def build_market_review_runtime(
    config: Optional[Config] = None,
    *,
    source_message: Optional[Any] = None,
) -> MarketReviewRuntime:
    """Create the runtime services shared by CLI and bot market review flows."""
    active_config = config or get_config()
    return MarketReviewRuntime(
        config=active_config,
        notifier=build_notification_service(source_message=source_message),
        analyzer=build_analyzer(active_config),
        search_service=build_search_service(active_config),
    )
