# -*- coding: utf-8 -*-
"""Tests for shared runtime builders and dependency injection."""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from bot.commands.market import MarketCommand
from bot.models import BotMessage, ChatType
from src.core.pipeline import StockAnalysisPipeline


class MarketCommandRuntimeTestCase(unittest.TestCase):
    def test_market_command_uses_shared_runtime_runner(self) -> None:
        command = MarketCommand()
        message = BotMessage(
            platform="feishu",
            message_id="msg-1",
            user_id="user-1",
            user_name="tester",
            chat_id="chat-1",
            chat_type=ChatType.GROUP,
            content="/market",
            timestamp=datetime.now(),
        )
        config = SimpleNamespace()
        runtime = SimpleNamespace(
            notifier=MagicMock(),
            analyzer=MagicMock(),
            search_service=MagicMock(),
        )

        with patch("src.config.get_config", return_value=config), \
             patch("src.core.runtime_factory.build_market_review_runtime", return_value=runtime) as build_runtime, \
             patch("src.core.market_review.run_market_review", return_value="review") as run_market_review:
            command._run_market_review(message)

        build_runtime.assert_called_once_with(config=config, source_message=message)
        run_market_review.assert_called_once_with(
            notifier=runtime.notifier,
            analyzer=runtime.analyzer,
            search_service=runtime.search_service,
            config=config,
        )


class PipelineDependencyInjectionTestCase(unittest.TestCase):
    def test_pipeline_uses_injected_runtime_services(self) -> None:
        config = SimpleNamespace(
            max_workers=2,
            save_context_snapshot=True,
            enable_chan_theory=True,
            enable_realtime_quote=False,
            realtime_source_priority=[],
            enable_chip_distribution=False,
            news_cache_hours=4,
            enable_news_cache=True,
        )
        fetcher_manager = MagicMock()
        analyzer = MagicMock()
        notifier = MagicMock()
        search_service = SimpleNamespace(is_available=False)
        social_sentiment_service = SimpleNamespace(is_available=False)

        with patch("src.core.pipeline.get_db", return_value=MagicMock()), \
             patch("src.core.pipeline.StockTrendAnalyzer"), \
             patch("src.core.pipeline.USStockMomentumAnalyzer"), \
             patch("src.core.pipeline.ChanTheoryAnalyzer"), \
             patch("src.core.pipeline.get_stock_logger", return_value=MagicMock()), \
             patch("src.core.pipeline.build_fetcher_manager") as build_fetcher_manager, \
             patch("src.core.pipeline.build_analyzer") as build_analyzer, \
             patch("src.core.pipeline.build_notification_service") as build_notification_service, \
             patch("src.core.pipeline.build_search_service") as build_search_service, \
             patch("src.core.pipeline.build_social_sentiment_service") as build_social_sentiment_service:
            pipeline = StockAnalysisPipeline(
                config=config,
                fetcher_manager=fetcher_manager,
                analyzer=analyzer,
                notifier=notifier,
                search_service=search_service,
                social_sentiment_service=social_sentiment_service,
            )

        self.assertIs(pipeline.fetcher_manager, fetcher_manager)
        self.assertIs(pipeline.analyzer, analyzer)
        self.assertIs(pipeline.notifier, notifier)
        self.assertIs(pipeline.search_service, search_service)
        self.assertIs(pipeline.social_sentiment_service, social_sentiment_service)
        build_fetcher_manager.assert_not_called()
        build_analyzer.assert_not_called()
        build_notification_service.assert_not_called()
        build_search_service.assert_not_called()
        build_social_sentiment_service.assert_not_called()


if __name__ == "__main__":
    unittest.main()
