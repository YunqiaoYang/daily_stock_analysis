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


# ── Layer 1a: precise OHLCV resample-value assertions (anti-mutation) ─────────


class _OHLCVBar:
    """StockDaily-like bar with fully-controlled OHLCV (for exact value asserts)."""

    def __init__(self, d: date, *, o: float, h: float, l: float, c: float, v: float):
        self._d = d
        self._o, self._h, self._l, self._c, self._v = o, h, l, c, v

    def to_dict(self):
        return {
            "date": self._d,
            "open": self._o,
            "high": self._h,
            "low": self._l,
            "close": self._c,
            "volume": self._v,
        }


# One fully-controlled Mon–Fri week (2024-01-08 .. 2024-01-12). Values are picked
# so the weekly aggregate uniquely pins EACH agg op — in particular high/low peak
# in the MIDDLE of the week (not on Mon/Fri), so first/last vs max/min differ:
#   open  = 100 (Mon open, 'first')
#   high  = 110 (Tue high, 'max' — not the Mon/Fri high → kills max→first/last/min)
#   low   =  90 (Wed low,  'min' — not the Mon/Fri low  → kills min→first/last/max)
#   close = 109 (Fri close, 'last')
#   volume= 150 (10+20+30+40+50, 'sum' — varied per day → kills sum→max/min/first/last)
_CONTROLLED_WEEK_ANCHOR = date(2024, 1, 12)  # W-FRI bucket end (Friday)
_CONTROLLED_WEEK_EXPECTED = {
    "open": 100.0,
    "high": 110.0,
    "low": 90.0,
    "close": 109.0,
    "volume": 150.0,
}
_CONTROLLED_WEEK_BARS = [
    _OHLCVBar(date(2024, 1, 8), o=100, h=105, l=95, c=101, v=10),  # Mon
    _OHLCVBar(date(2024, 1, 9), o=101, h=110, l=93, c=102, v=20),  # Tue (max high)
    _OHLCVBar(date(2024, 1, 10), o=102, h=108, l=90, c=103, v=30),  # Wed (min low)
    _OHLCVBar(date(2024, 1, 11), o=103, h=106, l=94, c=104, v=40),  # Thu
    _OHLCVBar(date(2024, 1, 12), o=104, h=107, l=96, c=109, v=50),  # Fri
]


def _filler_weeks(start_monday: date, n_weeks: int) -> list:
    """n flat Mon–Fri filler weeks (lets the controlled week clear the ≥20 threshold)."""
    bars = []
    for w in range(n_weeks):
        for off in range(5):  # Mon..Fri
            d = start_monday + timedelta(days=w * 7 + off)
            bars.append(_OHLCVBar(d, o=50, h=51, l=49, c=50, v=1000))
    return bars


class TestWeeklyResampleExactOHLCV:
    """精确 OHLC 值断言：W-FRI 周锚定 + open=首日开盘 / high=周内最高 /
    low=周内最低 / close=周末收盘 / volume=周内求和。改坏任一 agg（如 max→min /
    last→first / sum→max）必须红。

    Mutation 自验（本地，已恢复）：把 pipeline.py resample agg 的
    ``'high':'max'→'min'`` 与 ``'close':'last'→'first'`` 改坏后，本类断言
    分别得到 105.0 / 101.0（≠ 期望 110.0 / 109.0）→ 红。
    """

    def _resample(self):
        # 26 filler 周 + 1 受控周 → ≥20 周阈值满足，受控周可被精确断言。
        bars = list(_CONTROLLED_WEEK_BARS) + _filler_weeks(date(2024, 1, 15), 26)
        db = _db_returning(bars)
        pipe = _pipeline_with_db(db)
        weekly = pipe._fetch_weekly_df("600519")
        assert weekly is not None
        return weekly

    def _controlled_row(self):
        import pandas as pd

        weekly = self._resample()
        anchor = pd.Timestamp(_CONTROLLED_WEEK_ANCHOR)
        match = weekly[weekly["date"] == anchor]
        assert len(match) == 1, "受控周应恰好聚合成一行（W-FRI 锚定到 2024-01-12 周五）"
        return match.iloc[0]

    @pytest.mark.unit
    def test_open_is_week_first_day_open(self):
        row = self._controlled_row()
        assert float(row["open"]) == _CONTROLLED_WEEK_EXPECTED["open"]

    @pytest.mark.unit
    def test_high_is_week_max_not_first_or_last(self):
        """high='max' 取周内最高（Tue 110），非首/末日 high（105/107）。"""
        row = self._controlled_row()
        assert float(row["high"]) == _CONTROLLED_WEEK_EXPECTED["high"]

    @pytest.mark.unit
    def test_low_is_week_min_not_first_or_last(self):
        """low='min' 取周内最低（Wed 90），非首/末日 low（95/96）。"""
        row = self._controlled_row()
        assert float(row["low"]) == _CONTROLLED_WEEK_EXPECTED["low"]

    @pytest.mark.unit
    def test_close_is_week_last_day_close(self):
        row = self._controlled_row()
        assert float(row["close"]) == _CONTROLLED_WEEK_EXPECTED["close"]

    @pytest.mark.unit
    def test_volume_is_week_sum(self):
        row = self._controlled_row()
        assert float(row["volume"]) == _CONTROLLED_WEEK_EXPECTED["volume"]

    @pytest.mark.unit
    def test_week_is_anchored_to_friday(self):
        """W-FRI：周线锚定到周五（weekday()==4）。"""
        row = self._controlled_row()
        assert row["date"].weekday() == 4  # Friday
        assert row["date"].date() == _CONTROLLED_WEEK_ANCHOR


class TestWeeklyResampleKeepsPartialLastWeek:
    """Pin 当前设计：最后一根未收盘的部分周**被保留**（非 ``[:-1]`` 丢弃）。

    若未来有人改成丢弃最后一根残缺周，周线计数与最后一行收盘会变 → 本类红。
    """

    @pytest.mark.unit
    def test_partial_final_week_is_kept_with_partial_aggregate(self):
        # 21 完整 Mon–Fri 周 + 1 部分周（仅 Mon/Tue/Wed，周中结束未收盘）。
        full = _filler_weeks(date(2024, 1, 1), 21)  # 2024-01-01 是周一
        partial_monday = date(2024, 1, 1) + timedelta(days=21 * 7)
        partial = [
            _OHLCVBar(partial_monday + timedelta(days=0), o=99, h=100, l=98, c=99, v=10),
            _OHLCVBar(partial_monday + timedelta(days=1), o=99, h=101, l=98, c=100, v=10),
            _OHLCVBar(partial_monday + timedelta(days=2), o=100, h=102, l=99, c=101, v=10),
        ]
        db = _db_returning(full + partial)
        pipe = _pipeline_with_db(db)

        weekly = pipe._fetch_weekly_df("600519")

        assert weekly is not None
        # 21 完整周 + 1 部分周 = 22 行（部分周被保留，未被 [:-1] 丢弃）。
        assert len(weekly) == 22
        last = weekly.iloc[-1]
        # 部分周锚定到该周周五，但只聚合到了 Wed（最后可得 bar）。
        assert last["date"].weekday() == 4  # Friday anchor
        assert float(last["open"]) == 99.0  # Mon open of the partial week
        assert float(last["close"]) == 101.0  # Wed close (last available bar, not Fri)
        assert float(last["volume"]) == 30.0  # only 3 days summed (10+10+10)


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


# ── Layer 1c: bug-vs-outage distinguishability (审查修复 1) ─────────────────────


class TestWeeklyErrorMarkerDistinguishesBugFromOutage:
    """异常路径必须在监测里打 ``error=True``，与「正常无数据」(error=False) 区分，
    且异常带栈 (exc_info) ERROR 级日志，避免代码 bug 被静默降级成「数据不可用」。
    """

    @pytest.mark.unit
    def test_normal_unavailable_marks_error_false(self):
        """数据不足（非异常）→ available False 且 error False。"""
        db = _db_returning(_daily_bars(30))
        pipe = _pipeline_with_db(db)

        enhanced_context: dict = {}
        pipe._fetch_weekly_df("600519", enhanced_context=enhanced_context)

        avail = enhanced_context["data_source_availability"]["weekly_confirm"]
        assert avail["available"] is False
        assert avail.get("error") is False

    @pytest.mark.unit
    def test_exception_marks_error_true_and_logs_stack(self, caplog):
        """db/逻辑异常 → available False 但 error True，且 ERROR 级带栈日志。"""
        db = MagicMock()
        db.get_data_range.side_effect = RuntimeError("db connection lost")
        pipe = _pipeline_with_db(db)

        enhanced_context: dict = {}
        with caplog.at_level(logging.ERROR, logger="src.core.pipeline"):
            weekly = pipe._fetch_weekly_df("600519", enhanced_context=enhanced_context)

        assert weekly is None
        avail = enhanced_context["data_source_availability"]["weekly_confirm"]
        assert avail["available"] is False
        assert avail.get("error") is True
        # 异常必须带栈（exc_info），便于区分代码回归 vs 外部 outage。
        assert any(r.levelno >= logging.ERROR and r.exc_info for r in caplog.records)


# ── Layer 2: trend_analyzer.analyze 防休眠 spy ──────────────────────────────


class TestTrendAnalyzerWeeklyWiring:
    """证明 weekly_df 真的进了**生产代码** trend_analyzer.analyze 调用参数。

    反 tautology：旧测试在测试体内自己 ``spy.analyze(..., weekly_df=weekly)`` 再
    断言 call_args 含 weekly_df —— 恒真（自己调自己），删掉 pipeline.py 真实调用点
    （约 :1133）的 ``weekly_df=weekly_df`` 也照样绿（mutation testing 已证明）。
    本测试改为用 ``drive_decision_core`` 真正驱动 ``analyze_stock`` 的非 US 分支跑到
    生产 ``trend_analyzer.analyze(history_df, code, weekly_df=...)`` 调用点，spy 捕获
    **生产代码实际传入**的 kwargs；删 ``weekly_df=weekly_df`` 即变红。
    """

    @pytest.mark.unit
    def test_analyze_receives_non_none_weekly_df(self, decision_core_driver):
        """驱动真实 analyze_stock（非 US 分支）：生产代码必须把 resample 出的周线作为
        ``weekly_df`` 传入 ``trend_analyzer.analyze``.

        Mutation 自验（本地，已恢复）：删掉 pipeline.py
        ``trend_analyzer.analyze(history_df, code, weekly_df=weekly_df)`` 的
        ``weekly_df=weekly_df`` 后，``trend_analyze_kwargs`` 不再含 ``weekly_df`` →
        本断言失败（红）。
        """
        # Arrange + Act: ≥200 日线 → 真实 _fetch_weekly_df resample 出 ≥20 周线。
        # cn code（600519）走非 US 分支（trend_analyzer.analyze，带 weekly_df）。
        capture = decision_core_driver(code="600519", daily_bars=_daily_bars(200))

        # Assert: 断言的是**生产代码调用点实际传入**的 kwarg，非测试体手写。
        assert capture.trend_analyze_called, "非 US 分支必须调用 trend_analyzer.analyze"
        kwargs = capture.trend_analyze_kwargs
        assert "weekly_df" in kwargs, (
            "生产代码必须把 resample 出的周线作为 weekly_df 传入 analyze"
            "（删该 kwarg → 周线确认休眠，永远走 89 天 history < 20 周阈值）"
        )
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
