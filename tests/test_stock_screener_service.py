# -*- coding: utf-8 -*-
"""Tests for the stock screener service."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
import unittest

import pandas as pd

from src.search_service import SearchResponse, SearchResult
from src.services.stock_screener_service import (
    ScreenerMarket,
    ScreenerStrategy,
    ScreenerUniverseType,
    StockScreenerService,
)


def _build_history(*, start: float, step: float, days: int = 80, volume_base: float = 1_000_000) -> pd.DataFrame:
    today = date(2026, 4, 21)
    rows = []
    price = start
    for index in range(days):
        current_day = today - timedelta(days=days - index)
        open_price = price * 0.99
        high_price = price * 1.01
        low_price = price * 0.985
        close_price = price
        rows.append(
            {
                "date": pd.Timestamp(current_day),
                "open": round(open_price, 2),
                "high": round(high_price, 2),
                "low": round(low_price, 2),
                "close": round(close_price, 2),
                "volume": volume_base + index * 20_000,
                "amount": (volume_base + index * 20_000) * close_price,
                "pct_chg": 0.0 if index == 0 else round(step / max(close_price - step, 0.01) * 100, 2),
            }
        )
        price += step
    return pd.DataFrame(rows)


class _FakeFetcherManager:
    def __init__(self, daily_data, quotes, fundamentals):
        self._daily_data = daily_data
        self._quotes = quotes
        self._fundamentals = fundamentals

    def get_daily_data(self, stock_code: str, days: int = 260):
        value = self._daily_data[stock_code]
        if isinstance(value, Exception):
            raise value
        return value, "mock"

    def get_realtime_quote(self, stock_code: str):
        value = self._quotes[stock_code]
        if isinstance(value, Exception):
            raise value
        return value

    def get_stock_name(self, stock_code: str, allow_realtime: bool = True) -> str:
        quote = self.get_realtime_quote(stock_code)
        return getattr(quote, "name", stock_code)

    def get_fundamental_context(self, stock_code: str, budget_seconds=None):
        value = self._fundamentals.get(stock_code, {"status": "not_supported"})
        if isinstance(value, Exception):
            raise value
        return value


class _FakeSearchService:
    def __init__(self, responses):
        self._responses = responses

    def search_stock_news(self, stock_code: str, stock_name: str, max_results: int = 3):
        return self._responses.get(
            stock_code,
            SearchResponse(query=stock_code, results=[], provider="mock", success=True),
        )


class _FakeStockRepo:
    def list_codes(self, min_rows: int = 20, limit: int | None = None):
        return []


class _TrackingStockRepo:
    def __init__(self, codes):
        self._codes = list(codes)
        self.requested_limits: list[int | None] = []

    def list_codes(self, min_rows: int = 20, limit: int | None = None):
        self.requested_limits.append(limit)
        if limit is None:
            return list(self._codes)
        return list(self._codes[:limit])


class StockScreenerServiceTestCase(unittest.TestCase):
    def test_short_term_screener_uses_trend_and_news_to_rank_candidates(self) -> None:
        fetcher = _FakeFetcherManager(
            daily_data={
                "AAPL": _build_history(start=120, step=1.2, volume_base=1_500_000),
                "TSLA": _build_history(start=180, step=0.1, volume_base=800_000),
            },
            quotes={
                "AAPL": SimpleNamespace(
                    code="AAPL",
                    name="Apple",
                    price=216.0,
                    change_pct=3.2,
                    volume_ratio=2.4,
                    turnover_rate=6.8,
                    amplitude=5.2,
                    pe_ratio=29.0,
                    pb_ratio=11.0,
                    total_mv=3_000_000_000_000,
                    circ_mv=2_900_000_000_000,
                    high_52w=220.0,
                    low_52w=110.0,
                ),
                "TSLA": SimpleNamespace(
                    code="TSLA",
                    name="Tesla",
                    price=188.0,
                    change_pct=-0.6,
                    volume_ratio=0.8,
                    turnover_rate=2.1,
                    amplitude=2.3,
                    pe_ratio=55.0,
                    pb_ratio=12.0,
                    total_mv=700_000_000_000,
                    circ_mv=680_000_000_000,
                    high_52w=250.0,
                    low_52w=150.0,
                ),
            },
            fundamentals={},
        )
        search = _FakeSearchService(
            responses={
                "AAPL": SearchResponse(
                    query="AAPL",
                    provider="mock",
                    success=True,
                    results=[
                        SearchResult(
                            title="Apple analyst upgrade after record AI device demand",
                            snippet="Broker upgrades Apple and lifts target price after upbeat demand data.",
                            url="https://example.com/apple-upgrade",
                            source="Example",
                            published_date="2026-04-21",
                        )
                    ],
                ),
                "TSLA": SearchResponse(
                    query="TSLA",
                    provider="mock",
                    success=True,
                    results=[
                        SearchResult(
                            title="Tesla faces new lawsuit over autopilot claims",
                            snippet="The company disclosed another lawsuit and softer delivery expectations.",
                            url="https://example.com/tesla-lawsuit",
                            source="Example",
                            published_date="2026-04-21",
                        )
                    ],
                ),
            }
        )

        service = StockScreenerService(
            fetcher_manager=fetcher,
            search_service=search,
            stock_repo=_FakeStockRepo(),
            config=SimpleNamespace(stock_list=[], max_workers=1),
        )

        payload = service.run_screener(
            strategy=ScreenerStrategy.SHORT_TERM,
            market=ScreenerMarket.ALL,
            universe_type=ScreenerUniverseType.CUSTOM,
            codes=["AAPL", "TSLA"],
            candidate_limit=2,
            result_limit=2,
            include_news=True,
            news_top_k=2,
            news_per_stock=2,
        )

        self.assertEqual(payload["summary"]["evaluated_count"], 2)
        self.assertEqual(payload["items"][0]["stock_code"], "AAPL")
        self.assertGreater(payload["items"][0]["total_score"], payload["items"][1]["total_score"])
        self.assertTrue(payload["items"][0]["news_support"])
        self.assertEqual(payload["items"][0]["coverage"]["news"], "ok")
        self.assertIn("upgrade", " ".join(payload["items"][0]["rationale"]).lower())

    def test_undervalued_screener_prefers_low_valuation_with_quality_floor(self) -> None:
        fetcher = _FakeFetcherManager(
            daily_data={
                "600519": _build_history(start=100, step=0.5, volume_base=1_200_000),
                "300750": _build_history(start=100, step=0.3, volume_base=1_100_000),
            },
            quotes={
                "600519": SimpleNamespace(
                    code="600519",
                    name="价值样本",
                    price=140.0,
                    change_pct=1.1,
                    volume_ratio=1.2,
                    turnover_rate=3.5,
                    amplitude=2.4,
                    pe_ratio=11.5,
                    pb_ratio=1.6,
                    total_mv=300_000_000_000,
                    circ_mv=260_000_000_000,
                    high_52w=155.0,
                    low_52w=96.0,
                ),
                "300750": SimpleNamespace(
                    code="300750",
                    name="高估样本",
                    price=124.0,
                    change_pct=0.4,
                    volume_ratio=1.1,
                    turnover_rate=3.1,
                    amplitude=2.0,
                    pe_ratio=48.0,
                    pb_ratio=9.2,
                    total_mv=320_000_000_000,
                    circ_mv=300_000_000_000,
                    high_52w=138.0,
                    low_52w=92.0,
                ),
            },
            fundamentals={
                "600519": {
                    "status": "ok",
                    "growth": {"data": {"revenue_yoy": 12.0, "net_profit_yoy": 9.0, "roe": 18.0}},
                    "earnings": {"data": {"dividend": {"ttm_dividend_yield_pct": 3.8}}},
                    "capital_flow": {"data": {"stock_flow": {"main_net_inflow": 15_000_000}}},
                    "boards": {"data": {"top": [{"name": "白酒", "change_pct": 2.5}], "bottom": []}},
                },
                "300750": {
                    "status": "ok",
                    "growth": {"data": {"revenue_yoy": 3.0, "net_profit_yoy": -8.0, "roe": 6.0}},
                    "earnings": {"data": {"dividend": {"ttm_dividend_yield_pct": 0.1}}},
                    "capital_flow": {"data": {"stock_flow": {"main_net_inflow": -10_000_000}}},
                    "boards": {"data": {"top": [], "bottom": [{"name": "新能源", "change_pct": -1.8}]}},
                },
            },
        )

        service = StockScreenerService(
            fetcher_manager=fetcher,
            search_service=_FakeSearchService({}),
            stock_repo=_FakeStockRepo(),
            config=SimpleNamespace(stock_list=[], max_workers=1),
        )

        payload = service.run_screener(
            strategy=ScreenerStrategy.UNDERVALUED,
            market=ScreenerMarket.CN,
            universe_type=ScreenerUniverseType.CUSTOM,
            codes=["600519", "300750"],
            candidate_limit=2,
            result_limit=2,
            include_news=False,
            news_top_k=0,
            news_per_stock=0,
        )

        self.assertEqual(payload["items"][0]["stock_code"], "600519")
        self.assertGreater(payload["items"][0]["data_score"], payload["items"][1]["data_score"])
        self.assertAlmostEqual(payload["items"][0]["metrics"]["pe_ratio"], 11.5)
        self.assertAlmostEqual(payload["items"][0]["metrics"]["dividend_yield_pct"], 3.8)
        self.assertIn("低估值", "".join(payload["items"][0]["tags"]))

    def test_hk_suffix_codes_survive_hk_market_filter(self) -> None:
        service = StockScreenerService(
            fetcher_manager=_FakeFetcherManager(
                daily_data={
                    "00700.HK": _build_history(start=320, step=1.6, volume_base=1_300_000),
                },
                quotes={
                    "00700.HK": SimpleNamespace(
                        code="00700.HK",
                        name="腾讯控股",
                        price=448.0,
                        change_pct=2.8,
                        volume_ratio=1.7,
                        turnover_rate=1.4,
                        amplitude=2.9,
                        pe_ratio=24.0,
                        pb_ratio=4.8,
                        total_mv=4_100_000_000_000,
                        circ_mv=4_000_000_000_000,
                        high_52w=470.0,
                        low_52w=260.0,
                    ),
                },
                fundamentals={},
            ),
            search_service=_FakeSearchService({}),
            stock_repo=_FakeStockRepo(),
            config=SimpleNamespace(stock_list=[], max_workers=1),
        )

        payload = service.run_screener(
            strategy=ScreenerStrategy.SHORT_TERM,
            market=ScreenerMarket.HK,
            universe_type=ScreenerUniverseType.CUSTOM,
            codes=["00700.HK"],
            candidate_limit=1,
            result_limit=1,
            include_news=False,
            news_top_k=0,
            news_per_stock=0,
        )

        self.assertEqual(payload["universe"]["pool_size"], 1)
        self.assertEqual(payload["items"][0]["stock_code"], "00700.HK")
        self.assertEqual(payload["items"][0]["market"], "HK")
        self.assertEqual(payload["summary"]["market_breakdown"], {"HK": 1})

    def test_screener_skips_symbols_with_fetch_errors(self) -> None:
        service = StockScreenerService(
            fetcher_manager=_FakeFetcherManager(
                daily_data={
                    "AAPL": _build_history(start=120, step=1.0, volume_base=1_500_000),
                    "BROKEN": RuntimeError("provider unavailable"),
                },
                quotes={
                    "AAPL": SimpleNamespace(
                        code="AAPL",
                        name="Apple",
                        price=210.0,
                        change_pct=1.9,
                        volume_ratio=1.6,
                        turnover_rate=5.5,
                        amplitude=3.2,
                        pe_ratio=28.0,
                        pb_ratio=10.5,
                        total_mv=3_100_000_000_000,
                        circ_mv=3_000_000_000_000,
                        high_52w=220.0,
                        low_52w=130.0,
                    ),
                },
                fundamentals={},
            ),
            search_service=_FakeSearchService({}),
            stock_repo=_FakeStockRepo(),
            config=SimpleNamespace(stock_list=[], max_workers=1),
        )

        payload = service.run_screener(
            strategy=ScreenerStrategy.SHORT_TERM,
            market=ScreenerMarket.ALL,
            universe_type=ScreenerUniverseType.CUSTOM,
            codes=["AAPL", "BROKEN"],
            candidate_limit=2,
            result_limit=2,
            include_news=False,
            news_top_k=0,
            news_per_stock=0,
        )

        self.assertEqual(payload["summary"]["evaluated_count"], 1)
        self.assertEqual([item["stock_code"] for item in payload["items"]], ["AAPL"])

    def test_local_history_market_filter_scans_beyond_initial_limit(self) -> None:
        hk_codes = ["00700.HK", "00941.HK"]
        repo = _TrackingStockRepo(
            [f"{600000 + index}" for index in range(55)] + hk_codes
        )
        service = StockScreenerService(
            fetcher_manager=_FakeFetcherManager(
                daily_data={
                    "00700.HK": _build_history(start=320, step=1.4, volume_base=1_250_000),
                    "00941.HK": _build_history(start=60, step=0.2, volume_base=950_000),
                },
                quotes={
                    "00700.HK": SimpleNamespace(
                        code="00700.HK",
                        name="腾讯控股",
                        price=446.0,
                        change_pct=2.4,
                        volume_ratio=1.6,
                        turnover_rate=1.2,
                        amplitude=2.8,
                        pe_ratio=24.0,
                        pb_ratio=4.7,
                        total_mv=4_000_000_000_000,
                        circ_mv=3_900_000_000_000,
                        high_52w=470.0,
                        low_52w=260.0,
                    ),
                    "00941.HK": SimpleNamespace(
                        code="00941.HK",
                        name="中国移动",
                        price=72.0,
                        change_pct=0.8,
                        volume_ratio=1.1,
                        turnover_rate=0.5,
                        amplitude=1.6,
                        pe_ratio=11.0,
                        pb_ratio=1.2,
                        total_mv=1_500_000_000_000,
                        circ_mv=1_400_000_000_000,
                        high_52w=78.0,
                        low_52w=58.0,
                    ),
                },
                fundamentals={},
            ),
            search_service=_FakeSearchService({}),
            stock_repo=repo,
            config=SimpleNamespace(stock_list=[], max_workers=1),
        )

        payload = service.run_screener(
            strategy=ScreenerStrategy.SHORT_TERM,
            market=ScreenerMarket.HK,
            universe_type=ScreenerUniverseType.LOCAL_HISTORY,
            candidate_limit=2,
            result_limit=2,
            include_news=False,
            news_top_k=0,
            news_per_stock=0,
        )

        self.assertEqual(repo.requested_limits, [50, 100])
        self.assertEqual(payload["universe"]["pool_size"], 2)
        self.assertEqual({item["stock_code"] for item in payload["items"]}, set(hk_codes))
        self.assertEqual(payload["summary"]["market_breakdown"], {"HK": 2})

    def test_stock_list_market_mismatch_explains_empty_candidates(self) -> None:
        service = StockScreenerService(
            fetcher_manager=_FakeFetcherManager(daily_data={}, quotes={}, fundamentals={}),
            search_service=_FakeSearchService({}),
            stock_repo=_FakeStockRepo(),
            config=SimpleNamespace(stock_list=["HK00100", "HK02513"], max_workers=1),
        )

        with self.assertRaises(ValueError) as context:
            service.run_screener(
                strategy=ScreenerStrategy.HOT_THEME,
                market=ScreenerMarket.CN,
                universe_type=ScreenerUniverseType.STOCK_LIST,
                candidate_limit=30,
                result_limit=10,
                include_news=False,
                news_top_k=0,
                news_per_stock=0,
            )

        self.assertIn("没有匹配 CN 市场的股票", str(context.exception))
        self.assertIn("全部市场", str(context.exception))


if __name__ == "__main__":
    unittest.main()
