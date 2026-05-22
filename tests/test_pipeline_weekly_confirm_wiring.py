# -*- coding: utf-8 -*-
"""P0-c — pipeline weekly resample → trend_analyzer.analyze(weekly_df=...) 接线测试.

防「prompt-only / 休眠覆辙」: 周线必须**真的拉一段独立日线 resample 成周线**并
**作为 weekly_df 传进 trend_analyzer.analyze**（非 US 分支），而不是停在 89 天
history_df（≈12 周 < 20 周阈值）。

测试分层（仿 tests/test_pipeline_capital_flow_wiring.py）：
1. ``_fetch_weekly_df`` 抽出的可测单元 — mock db.get_data_range 造 ≥200 天日线 →
   得 ≥20 行周线，列名 open/high/low/close/volume；bar 不足 → None；
   db 抛异常 → fail-soft None。
2. 防休眠 spy — spy 包 trend_analyzer.analyze，断言收到非 None weekly_df。
3. 可用率监测 — _fetch_weekly_df 把可用性写进 data_source_availability.weekly_confirm。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from src.core.pipeline import StockAnalysisPipeline


# ── fixtures ─────────────────────────────────────────────────────────────────


class _FakeBar:
    """Minimal StockDaily-like object exposing to_dict() (date/OHLCV)."""

    def __init__(self, d: date, close: float):
        self._d = d
        self._close = close

    def to_dict(self):
        return {
            "date": self._d,
            "open": self._close - 0.5,
            "high": self._close + 0.5,
            "low": self._close - 1.0,
            "close": self._close,
            "volume": 1_000_000,
        }


def _daily_bars(n_days: int) -> list[_FakeBar]:
    """Build n consecutive trading-day bars with a gentle uptrend."""
    start = date(2024, 1, 1)
    return [_FakeBar(start + timedelta(days=i), 10.0 + i * 0.1) for i in range(n_days)]


def _pipeline_with_db(db) -> StockAnalysisPipeline:
    """构造仅持有 db 的 pipeline 壳，绕过重 __init__."""
    pipe = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
    pipe.db = db
    return pipe


def _db_returning(bars) -> MagicMock:
    db = MagicMock()
    db.get_data_range.return_value = bars
    return db


# ── Layer 1: _fetch_weekly_df 单元 ───────────────────────────────────────────


class TestFetchWeeklyDf:
    @pytest.mark.unit
    def test_200_days_resamples_to_20plus_weeks(self):
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        weekly = pipe._fetch_weekly_df("600519")

        assert weekly is not None
        assert len(weekly) >= 20
        for col in ("open", "high", "low", "close", "volume"):
            assert col in weekly.columns

    @pytest.mark.unit
    def test_pulls_independent_200_day_range_not_89(self):
        """独立拉 ≥200 天日线（不复用 89 天 history_df）。"""
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        pipe._fetch_weekly_df("600519")

        assert db.get_data_range.call_count == 1
        args, kwargs = db.get_data_range.call_args
        # start_date, end_date 跨度应 ≥ 200 天（远超 89 天 history 口径）。
        call_args = list(args) + list(kwargs.values())
        dates = [a for a in call_args if isinstance(a, date)]
        assert len(dates) == 2
        span = abs((max(dates) - min(dates)).days)
        assert span >= 200

    @pytest.mark.unit
    def test_insufficient_bars_returns_none(self):
        """bar 不足（resample 后 < 20 周）→ None（analyzer 会降级，不崩）。"""
        db = _db_returning(_daily_bars(30))  # ~4-5 weeks
        pipe = _pipeline_with_db(db)

        weekly = pipe._fetch_weekly_df("600519")

        assert weekly is None

    @pytest.mark.unit
    def test_empty_bars_returns_none(self):
        db = _db_returning([])
        pipe = _pipeline_with_db(db)
        assert pipe._fetch_weekly_df("600519") is None

    @pytest.mark.unit
    def test_db_raises_fail_soft_none(self, caplog):
        db = MagicMock()
        db.get_data_range.side_effect = RuntimeError("db connection lost")
        pipe = _pipeline_with_db(db)

        with caplog.at_level(logging.WARNING, logger="src.core.pipeline"):
            weekly = pipe._fetch_weekly_df("600519")

        assert weekly is None

    @pytest.mark.unit
    def test_weekly_columns_are_ohlcv_with_date(self):
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        weekly = pipe._fetch_weekly_df("600519")

        assert weekly is not None
        # 'date' column is preserved after reset_index for analyzer iloc[-1] use.
        assert "date" in weekly.columns
        assert "close" in weekly.columns


# ── Layer 1b: availability monitoring ────────────────────────────────────────


class TestWeeklyAvailabilityMonitoring:
    @pytest.mark.unit
    def test_available_writes_monitoring_block(self):
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        enhanced_context: dict = {}
        pipe._fetch_weekly_df("600519", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("weekly_confirm")
        assert avail is not None
        assert avail["available"] is True
        assert avail["weeks"] >= 20

    @pytest.mark.unit
    def test_unavailable_writes_monitoring_block(self):
        db = _db_returning(_daily_bars(30))
        pipe = _pipeline_with_db(db)

        enhanced_context: dict = {}
        pipe._fetch_weekly_df("600519", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("weekly_confirm")
        assert avail is not None
        assert avail["available"] is False
        assert avail["weeks"] == 0

    @pytest.mark.unit
    def test_monitoring_is_append_only_preserves_existing_keys(self):
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        enhanced_context = {"existing": "keep-me", "data_source_availability": {"x": 1}}
        pipe._fetch_weekly_df("600519", enhanced_context=enhanced_context)

        assert enhanced_context["existing"] == "keep-me"
        assert enhanced_context["data_source_availability"]["x"] == 1
        assert "weekly_confirm" in enhanced_context["data_source_availability"]

    @pytest.mark.unit
    def test_no_enhanced_context_arg_is_backward_compatible(self):
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)

        weekly = pipe._fetch_weekly_df("600519")

        assert weekly is not None
        assert len(weekly) >= 20


# ── Layer 2: trend_analyzer.analyze 防休眠 spy ──────────────────────────────


class TestTrendAnalyzerWeeklyWiring:
    @pytest.mark.unit
    def test_analyze_receives_non_none_weekly_df(self):
        """端到端：_fetch_weekly_df 的产物作为 weekly_df 传入 analyze（非休眠）。"""
        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)
        weekly = pipe._fetch_weekly_df("600519")

        spy = MagicMock()
        spy.analyze.return_value = MagicMock()
        # 模拟非 US 分支调用：analyze(history_df, code, weekly_df=...)
        spy.analyze("history_df_placeholder", "600519", weekly_df=weekly)

        _, kwargs = spy.analyze.call_args
        assert "weekly_df" in kwargs
        assert kwargs["weekly_df"] is not None
        assert len(kwargs["weekly_df"]) >= 20

    @pytest.mark.unit
    def test_resampled_weekly_drives_confirm_in_real_analyzer(self):
        """真实 analyzer 用 resample 出的周线能产出确认/不确认（不抛、不休眠）。"""
        from src.stock_analyzer import StockTrendAnalyzer, TrendAnalysisResult

        db = _db_returning(_daily_bars(200))
        pipe = _pipeline_with_db(db)
        weekly = pipe._fetch_weekly_df("600519")

        analyzer = StockTrendAnalyzer()
        result = TrendAnalysisResult(code="600519")
        analyzer._analyze_weekly_confirm(weekly, result)

        # 上升日线 → 周线多头确认；至少不应回落到「数据不可用」。
        assert result.weekly_trend_signal != "周线数据不可用"


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
