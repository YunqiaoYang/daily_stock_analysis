# -*- coding: utf-8 -*-
"""Pytest-wide fixtures for the daily_stock_analysis test suite.

The persona env vars (PERSONA_ENABLED / PERSONA_DEFAULT_ACCOUNT_ID) are
read at multiple layers (Config, analysis endpoints, pipeline helpers).
When a developer keeps these values in their local .env, they leak into
the suite and create order-dependent failures — most recently the four
test_get_analysis_status_* regressions on 2026-05-17.

The autouse fixture below scrubs both vars before every test runs.
Tests that need the vars present must opt back in explicitly (the
existing persona test cases already do so via os.environ / monkeypatch
in their setUp()).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

_PERSONA_ENV_KEYS = ("PERSONA_ENABLED", "PERSONA_DEFAULT_ACCOUNT_ID")


@pytest.fixture(autouse=True)
def _isolate_persona_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop persona env vars at the start of every test.

    monkeypatch automatically restores the original values when the
    test finishes, so a developer-local .env can no longer leak
    PERSONA_DEFAULT_ACCOUNT_ID into mocked code paths and yet a
    legitimate test can still call ``monkeypatch.setenv(...)`` or
    ``os.environ[key] = ...`` inside setUp() to opt back in.
    """

    for key in _PERSONA_ENV_KEYS:
        if key in os.environ:
            monkeypatch.delenv(key, raising=False)


# ── Real-path decision-core driver (anti-tautology) ──────────────────────────
#
# 防休眠测试此前用「在测试体里自己 new SignalContext 再断言」的写法 →
# 恒真（tautology）：删掉 pipeline.py 真实构造点的 broker_queue=/capital_flow=/
# weekly_df= kwarg，测试仍全绿（mutation testing 已证明）。
#
# 下面的 driver 反过来：**真正驱动 pipeline.StockAnalysisPipeline.analyze_stock**
# 跑到 ``SignalContext(...)`` 构造点（pipeline.py 约 :1387）与
# ``trend_analyzer.analyze(..., weekly_df=...)``（约 :1133）调用点，用 spy 捕获
# 生产代码**实际传入的 kwargs**。删掉生产代码任一 kwarg → spy 捕获不到 → 测试变红。
#
# 该方法重（analyze_stock ≈570 行、~20 个协作者），driver 用最小 mock 壳满足前置
# 步骤、把不在被测范围内的内部 helper（_enhance_context 等）patch 成轻量替身，并在
# SignalContext 构造后立刻让 signal_engine.generate_signal 抛出，避免跑完后续 LLM/
# 仓位重逻辑。捕获在抛出之前已完成，故对 driver 的脆弱性免疫。


@dataclass
class DecisionCoreCapture:
    """Captured kwargs from a real-path drive of ``analyze_stock``.

    ``signal_context_kwargs`` 是生产代码构造 ``SignalContext`` 时实际传入的 kwargs；
    ``trend_analyze_kwargs`` 是 ``trend_analyzer.analyze`` 实际收到的 kwargs。
    二者均由生产代码填充（非测试体手写），故可证伪 kwarg 删除型 mutation。
    """

    signal_context_kwargs: Dict[str, Any] = field(default_factory=dict)
    trend_analyze_called: bool = False
    trend_analyze_kwargs: Dict[str, Any] = field(default_factory=dict)


def drive_decision_core(
    *,
    code: str,
    broker_queue_raw: Optional[Dict[str, Any]] = None,
    capital_flow: Optional[Any] = None,
    capital_flow_enabled: bool = False,
    sector_sentiment: Optional[Dict[str, Any]] = None,
    sector_sentiment_enabled: bool = False,
    daily_bars: Optional[List[Any]] = None,
) -> DecisionCoreCapture:
    """Drive the real ``analyze_stock`` up to the decision-core construction point.

    Builds a minimal ``StockAnalysisPipeline`` shell (``__new__``, bypassing the
    heavy ``__init__``), wires only the collaborators ``analyze_stock`` touches
    before ``SignalContext(...)``, installs spies on ``pipeline.SignalContext`` and
    on the pipeline's ``trend_analyzer.analyze``, then runs ``analyze_stock``.

    Args:
        code: stock code (market resolved by detect_market inside production).
        broker_queue_raw: raw broker-queue dict the mocked fetcher returns; the
            REAL ``_fetch_broker_queue_dict`` (real BrokerQueueService) processes it.
        capital_flow: a real ``CapitalFlow`` the mocked capital_flow_service returns;
            the REAL ``_fetch_capital_flow_dict`` processes it.
        capital_flow_enabled: gates the mocked capital_flow_service.
        sector_sentiment: a raw ``dict[str, SectorSentiment]`` the mocked
            sector_sentiment_service returns; the REAL ``_build_sector_sentiment_dict``
            collapses it into the market-level aggregate (P1③).
        sector_sentiment_enabled: gates the mocked sector_sentiment_service.
        daily_bars: bars returned by ``db.get_data_range`` (used by BOTH the Step-3
            89-day history pull and the ``_fetch_weekly_df`` 200-day pull). Provide
            ≥200 trading-day bars to exercise the real weekly resample + the real
            ``trend_analyzer.analyze(weekly_df=...)`` call.

    Returns:
        DecisionCoreCapture with the kwargs the production code actually passed.
    """
    from src.core import pipeline as pipeline_mod
    from src.core.pipeline import StockAnalysisPipeline

    capture = DecisionCoreCapture()

    pipe = StockAnalysisPipeline.__new__(StockAnalysisPipeline)

    fetcher = MagicMock()
    fetcher.get_stock_name.return_value = "TEST"
    fetcher.get_realtime_quote.return_value = None
    fetcher.get_chip_distribution.return_value = None
    fetcher.get_fundamental_context.return_value = {"source_chain": [], "coverage": {}}
    fetcher.get_broker_queue.return_value = broker_queue_raw
    pipe.fetcher_manager = fetcher

    config = MagicMock()
    config.enable_realtime_quote = False
    config.agent_mode = False
    config.agent_skills = []
    pipe.config = config

    db = MagicMock()
    db.get_data_range.return_value = daily_bars if daily_bars is not None else []
    db.get_analysis_context.return_value = {"code": code, "today": {}, "yesterday": {}}
    db.format_cached_news_context.return_value = None
    pipe.db = db

    cf_service = MagicMock()
    cf_service.enabled = capital_flow_enabled
    cf_service.get_capital_flow.return_value = capital_flow
    pipe.capital_flow_service = cf_service

    # Stop right after SignalContext construction: the spy has already captured
    # the kwargs; the raised error is swallowed by the inner try/except so the
    # later heavy LLM/position steps never run.
    pipe.signal_engine = MagicMock()
    pipe.signal_engine.generate_signal.side_effect = RuntimeError(
        "drive_decision_core: stop after SignalContext"
    )

    pipe.market_sentiment_service = None
    if sector_sentiment_enabled:
        ss_service = MagicMock()
        ss_service.enabled = True
        ss_service.get_sector_sentiment.return_value = sector_sentiment
        pipe.sector_sentiment_service = ss_service
    else:
        pipe.sector_sentiment_service = None
    pipe.social_sentiment_service = None
    pipe.position_sizer = None
    pipe.pattern_detector = None
    pipe.enable_chan_theory = False
    pipe.enable_news_cache = False
    pipe.news_cache_hours = 24
    pipe.search_service = MagicMock()
    pipe.search_service.is_available = False
    pipe.search_service.news_window_days = 3

    # trend_analyzer.analyze spy — records the kwargs production passes (weekly_df).
    trend_analyzer = MagicMock()

    def _analyze_spy(*args: Any, **kwargs: Any) -> Any:
        capture.trend_analyze_called = True
        capture.trend_analyze_kwargs = dict(kwargs)
        return MagicMock()

    trend_analyzer.analyze.side_effect = _analyze_spy
    pipe.trend_analyzer = trend_analyzer
    pipe.us_momentum_analyzer = MagicMock()

    real_signal_context = pipeline_mod.SignalContext

    def _signal_context_spy(*args: Any, **kwargs: Any) -> Any:
        capture.signal_context_kwargs = dict(kwargs)
        return real_signal_context(*args, **kwargs)

    with patch.object(pipe, "_emit_progress"), patch.object(
        pipe,
        "_attach_belong_boards_to_fundamental_context",
        side_effect=lambda _ctx, fundamental: fundamental,
    ), patch.object(
        pipe, "_get_cached_stock_name", return_value="TEST"
    ), patch.object(
        pipe, "_supports_chip_distribution", return_value=False
    ), patch.object(
        pipe, "_build_futu_chip_fallback", return_value=None
    ), patch.object(
        # _enhance_context is NOT under test here; replace with a light dict so the
        # real-path drive reaches the construction point deterministically.
        pipe,
        "_enhance_context",
        side_effect=lambda *a, **k: {"code": code},
    ), patch.object(
        pipeline_mod, "SignalContext", side_effect=_signal_context_spy
    ):
        pipe.analyze_stock(code, MagicMock(), "query-decision-core")

    return capture


@pytest.fixture
def decision_core_driver():
    """Expose ``drive_decision_core`` as a fixture for wiring tests."""

    return drive_decision_core
