# -*- coding: utf-8 -*-
"""P1③ — pipeline → SignalContext 接线测试 (sector_sentiment).

防「prompt-only 休眠覆辙」: sector_sentiment 必须**真的传进** SignalContext 构造
（进决策核 SignalEngine），而不是只挂 enhanced_context（prompt-only）。

测试分层（仿 tests/test_pipeline_capital_flow_wiring.py）：
1. ``_build_sector_sentiment_dict`` 抽出的可测单元 — 用已 fetch 的
   enhanced_context['sector_sentiment'] 原始 dict，断言聚合成市场级 dict（无再 fetch）；
   异常 → fail-soft None；不可用 → None；可用率写进监测块。
2. 构造点 spy — 用 ``drive_decision_core`` 真正驱动 ``analyze_stock`` 跑到生产构造点，
   spy 捕获**生产代码实际传入**的 kwargs；删 ``sector_sentiment=`` kwarg 即变红。
3. 端到端 — sector_sentiment 进 SignalContext 后，SECTOR_LEADING 规则能命中（非休眠）。
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from src.core.pipeline import StockAnalysisPipeline
from src.services.sector_sentiment_service import SectorSentiment


# ── fixtures ───────────────────────────────────────────────────────────────


def _leading_sectors() -> dict:
    """A market with one leading sector (available)."""
    return {
        "technology": SectorSentiment(
            sector="technology", heat="leading", strength_z=1.5,
            source_notes=["akshare:sector"]),
        "finance": SectorSentiment(sector="finance"),
        "energy": SectorSentiment(sector="energy"),
        "consumer": SectorSentiment(sector="consumer"),
    }


def _empty_sectors() -> dict:
    """All neutral, no source_notes → unavailable."""
    from src.services.sector_sentiment_service import SectorSentimentService
    return SectorSentimentService._empty_result()


def _pipeline_shell() -> StockAnalysisPipeline:
    """Bare pipeline shell (bypass heavy __init__)."""
    return StockAnalysisPipeline.__new__(StockAnalysisPipeline)


# ── Layer 1: _build_sector_sentiment_dict 单元 ──────────────────────────────


class TestBuildSectorSentimentDict:
    @pytest.mark.unit
    def test_leading_returns_aggregate_dict(self):
        pipe = _pipeline_shell()
        ctx = {"sector_sentiment": _leading_sectors()}

        result = pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        assert result is not None
        assert result.get("leading_count") == 1
        assert result.get("available") is True

    @pytest.mark.unit
    def test_unavailable_returns_none(self):
        pipe = _pipeline_shell()
        ctx = {"sector_sentiment": _empty_sectors()}

        result = pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        assert result is None

    @pytest.mark.unit
    def test_missing_sector_key_returns_none(self):
        """enhanced_context 无 sector_sentiment → None（数据未 fetch）."""
        pipe = _pipeline_shell()
        result = pipe._build_sector_sentiment_dict("hk00700", enhanced_context={})
        assert result is None

    @pytest.mark.unit
    def test_no_enhanced_context_returns_none(self):
        pipe = _pipeline_shell()
        assert pipe._build_sector_sentiment_dict("hk00700") is None

    @pytest.mark.unit
    def test_does_not_refetch(self):
        """无再 fetch：聚合只读 enhanced_context，不调任何 service。"""
        pipe = _pipeline_shell()
        # pipe has no sector_sentiment_service attribute set — if the helper
        # tried to re-fetch it would AttributeError. Reading enhanced_context only.
        ctx = {"sector_sentiment": _leading_sectors()}
        result = pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)
        assert result is not None


# ── Layer 1b: availability monitoring ───────────────────────────────────────


class TestSectorSentimentAvailabilityMonitoring:
    @pytest.mark.unit
    def test_available_writes_monitoring_block(self):
        pipe = _pipeline_shell()
        ctx: dict = {"sector_sentiment": _leading_sectors()}

        pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        avail = ctx.get("data_source_availability", {}).get("sector_sentiment")
        assert avail is not None
        assert avail["available"] is True
        assert avail["leading_count"] == 1
        assert avail.get("error") is False

    @pytest.mark.unit
    def test_unavailable_writes_monitoring_block(self):
        pipe = _pipeline_shell()
        ctx: dict = {"sector_sentiment": _empty_sectors()}

        pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        avail = ctx.get("data_source_availability", {}).get("sector_sentiment")
        assert avail is not None
        assert avail["available"] is False
        assert avail.get("error") is False

    @pytest.mark.unit
    def test_monitoring_is_append_only(self):
        pipe = _pipeline_shell()
        ctx = {"existing": "keep-me",
               "sector_sentiment": _leading_sectors(),
               "data_source_availability": {"x": 1}}

        pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        assert ctx["existing"] == "keep-me"
        assert ctx["data_source_availability"]["x"] == 1
        assert "sector_sentiment" in ctx["data_source_availability"]

    @pytest.mark.unit
    def test_exception_marks_error_true_and_logs_stack(self, caplog):
        """聚合内部异常 → error=True + 带栈 ERROR 日志（区别于正常无数据）."""
        pipe = _pipeline_shell()
        # A non-dict sector_sentiment that breaks as_market_signal_dict's .values()
        ctx: dict = {"sector_sentiment": object()}

        with caplog.at_level(logging.ERROR, logger="src.core.pipeline"):
            result = pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        assert result is None
        avail = ctx["data_source_availability"]["sector_sentiment"]
        assert avail["available"] is False
        assert avail.get("error") is True
        assert any(r.levelno >= logging.ERROR and r.exc_info for r in caplog.records)


# ── Layer 2: SignalContext 构造 spy（核心防休眠断言）─────────────────────────


class TestSignalContextSectorSentimentWiring:
    """证明 sector_sentiment 真的进了**生产代码** SignalContext 构造参数。

    用 ``drive_decision_core`` 真正驱动 ``analyze_stock`` 跑到生产构造点；spy 捕获
    生产代码实际传入的 kwargs；删 pipeline.py ``sector_sentiment=sector_sentiment_dict``
    即变红（防 prompt-only 休眠回归）。
    """

    @pytest.mark.unit
    def test_sector_sentiment_passed_into_signal_context_kwargs(self, decision_core_driver):
        capture = decision_core_driver(
            code="600519",
            sector_sentiment=_leading_sectors(),
            sector_sentiment_enabled=True,
        )

        kwargs = capture.signal_context_kwargs
        assert "sector_sentiment" in kwargs, (
            "生产代码必须把 sector_sentiment 作为 SignalContext kwarg 传入"
            "（删该 kwarg 复现 prompt-only 休眠 bug）"
        )
        assert kwargs["sector_sentiment"] is not None
        assert kwargs["sector_sentiment"].get("leading_count") == 1

    @pytest.mark.unit
    def test_signal_context_sector_reaches_engine_rule(self):
        """端到端：sector_sentiment 进 SignalContext 后，SECTOR_LEADING 规则命中（非休眠）。"""
        from src.services.signal_engine import SignalContext, SignalEngine

        pipe = _pipeline_shell()
        ctx = {"sector_sentiment": _leading_sectors()}
        ss_dict = pipe._build_sector_sentiment_dict("hk00700", enhanced_context=ctx)

        sig_ctx = SignalContext(code="hk00700", market="hk", sector_sentiment=ss_dict)
        signal = SignalEngine().generate_signal("hk00700", sig_ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}

        assert "SECTOR_LEADING" in names


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
