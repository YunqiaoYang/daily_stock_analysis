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


def build_market_sentiment_service(config: Optional[Config] = None) -> MarketSentimentService:
    """Create the optional market sentiment service."""
    from src.services.market_sentiment_service import MarketSentimentService

    active_config = config or get_config()
    return MarketSentimentService(
        enabled=getattr(active_config, "market_sentiment_enabled", True),
        cache_ttl=getattr(active_config, "market_sentiment_cache_ttl", 300),
    )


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
