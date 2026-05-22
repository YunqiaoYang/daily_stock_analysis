# -*- coding: utf-8 -*-
"""Step A — _compute_algorithm_signal / _compute_position_sizing 抽取单元测试.

锁定「决策核计算抽成方法」后的契约（为共存方案 Step B 打基础）：
- 两个方法存在且签名稳定；
- _compute_algorithm_signal 把 algorithm_signal 写进 enhanced_context 并返回同一 dict；
- _compute_position_sizing 把 position_sizing/atr_levels 写进 enhanced_context；
- signal_engine / position_sizer 缺失或异常时 fail-soft（不抛、不写）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.core.pipeline import StockAnalysisPipeline


def _shell() -> StockAnalysisPipeline:
    return StockAnalysisPipeline.__new__(StockAnalysisPipeline)


# ── _compute_algorithm_signal ───────────────────────────────────────────────


class TestComputeAlgorithmSignal:
    @pytest.mark.unit
    def test_returns_none_when_no_signal_engine(self):
        pipe = _shell()
        pipe.signal_engine = None
        ec: dict = {}
        out = pipe._compute_algorithm_signal(
            "AAPL", "Apple", None, None, [], None, None, None, ec)
        assert out is None
        assert "algorithm_signal" not in ec

    @pytest.mark.unit
    def test_writes_and_returns_algorithm_signal(self):
        pipe = _shell()
        engine = MagicMock()
        engine.generate_signal.return_value = SimpleNamespace(
            direction="long", confidence=0.7, entry_price=100.0,
            stop_loss=95.0, take_profit=110.0, breakout_price=102.0,
            signal_source="algorithm",
            triggered_rules=[{"name": "MA_BULLISH_ALIGNMENT", "category": "trend"}],
        )
        pipe.signal_engine = engine
        # fail-soft helpers: stub the three aggregate fetchers to no-data
        pipe._fetch_broker_queue_dict = lambda code, enhanced_context=None: None
        pipe._fetch_capital_flow_dict = lambda code, enhanced_context=None: None
        pipe._build_sector_sentiment_dict = lambda code, enhanced_context=None: None

        ec: dict = {}
        trend = SimpleNamespace(to_dict=lambda: {"ma5": 1}, resistance_levels=[])
        out = pipe._compute_algorithm_signal(
            "AAPL", "Apple", trend, None, [], None, None, {"profit_ratio": 0.5}, ec)

        assert out is not None
        assert out["direction"] == "long"
        assert out["signal_source"] == "algorithm"
        assert ec["algorithm_signal"] is out  # same dict written into context
        assert out["triggered_rules"][0]["name"] == "MA_BULLISH_ALIGNMENT"

    @pytest.mark.unit
    def test_fail_soft_when_engine_raises(self):
        pipe = _shell()
        engine = MagicMock()
        engine.generate_signal.side_effect = RuntimeError("boom")
        pipe.signal_engine = engine
        pipe._fetch_broker_queue_dict = lambda code, enhanced_context=None: None
        pipe._fetch_capital_flow_dict = lambda code, enhanced_context=None: None
        pipe._build_sector_sentiment_dict = lambda code, enhanced_context=None: None

        ec: dict = {}
        trend = SimpleNamespace(to_dict=lambda: {}, resistance_levels=[])
        out = pipe._compute_algorithm_signal(
            "AAPL", "Apple", trend, None, [], None, None, None, ec)

        assert out is None
        assert "algorithm_signal" not in ec


# ── _compute_position_sizing ────────────────────────────────────────────────


class TestComputePositionSizing:
    @pytest.mark.unit
    def test_noop_when_no_position_sizer(self):
        pipe = _shell()
        pipe.position_sizer = None
        ec: dict = {}
        pipe._compute_position_sizing("AAPL", "Apple", None, 100.0, ec)
        assert "position_sizing" not in ec

    @pytest.mark.unit
    def test_fail_soft_when_sizer_raises(self):
        pipe = _shell()
        sizer = MagicMock()
        sizer.config = SimpleNamespace()
        sizer.calculate_atr_stop_loss.side_effect = RuntimeError("boom")
        pipe.position_sizer = sizer
        pipe.db = MagicMock()
        ec: dict = {}
        # must not raise
        pipe._compute_position_sizing("AAPL", "Apple", None, 100.0, ec)
        assert "position_sizing" not in ec


class TestComputeDecisionCoreForAgent:
    """共存 Step B — _compute_decision_core_for_agent 在隔离 context 跑决策核."""

    @pytest.mark.unit
    def test_returns_algorithm_signal_in_payload(self):
        pipe = _shell()
        pipe.market_sentiment_service = None
        pipe.sector_sentiment_service = None
        pipe.position_sizer = None
        engine = MagicMock()
        engine.generate_signal.return_value = SimpleNamespace(
            direction="long", confidence=0.6, entry_price=100.0,
            stop_loss=95.0, take_profit=110.0, breakout_price=None,
            signal_source="algorithm", triggered_rules=[{"name": "X", "category": "trend"}],
        )
        pipe.signal_engine = engine
        pipe._fetch_broker_queue_dict = lambda code, enhanced_context=None: None
        pipe._fetch_capital_flow_dict = lambda code, enhanced_context=None: None
        pipe._build_sector_sentiment_dict = lambda code, enhanced_context=None: None

        trend = SimpleNamespace(to_dict=lambda: {}, resistance_levels=[])
        rq = SimpleNamespace(price=100.0)
        out = pipe._compute_decision_core_for_agent(
            "AAPL", "Apple", trend, None, [], None, rq, {"profit_ratio": 0.5})

        assert out["algorithm_signal"] is not None
        assert out["algorithm_signal"]["direction"] == "long"
        # payload shape stable (keys present even when None)
        for k in ("position_sizing", "atr_levels", "broker_queue",
                  "capital_flow", "market_sentiment", "sector_sentiment"):
            assert k in out

    @pytest.mark.unit
    def test_isolated_context_no_signal_engine(self):
        """无 signal_engine → algorithm_signal None，但 payload 形状稳定，不抛."""
        pipe = _shell()
        pipe.market_sentiment_service = None
        pipe.sector_sentiment_service = None
        pipe.position_sizer = None
        pipe.signal_engine = None
        trend = SimpleNamespace(to_dict=lambda: {}, resistance_levels=[])
        out = pipe._compute_decision_core_for_agent(
            "AAPL", "Apple", trend, None, [], None, SimpleNamespace(price=0), None)
        assert out["algorithm_signal"] is None


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
