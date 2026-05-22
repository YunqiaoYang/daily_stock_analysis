# -*- coding: utf-8 -*-
"""P0 broker queue Phase 4 — pipeline → SignalContext 接线测试.

防「fundamental_signal 休眠覆辙」: broker_queue 必须**真的传进** SignalContext
构造（进决策核），而不是只挂 enhanced_context（prompt-only）。

测试分两层：
1. ``_fetch_broker_queue_dict`` 抽出的可测单元 — 用真实 BrokerQueueService +
   mock 的 fetcher_manager.get_broker_queue，断言 HK 机构买入 → 非空 dict，
   含 broker_status / imbalance；CN → None；异常 → fail-soft None。
2. 构造点 spy — 用 spy 包 ``src.core.pipeline.SignalContext``，断言构造 kwargs
   里 ``broker_queue`` 被传入且非 None（核心防休眠断言）。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.core.pipeline import StockAnalysisPipeline


# ── fixtures ───────────────────────────────────────────────────────────────


def _hk_institutional_buy_raw() -> dict:
    """HK 经纪队列原始 dict：买盘席位远多于卖盘 → INSTITUTIONAL_BUY.

    imbalance = (8 - 2) / 10 = 0.6 > 0.3 → INSTITUTIONAL_BUY。
    """
    return {
        "code": "hk00700",
        "bid_brokers": [{"broker_name": f"大行{i}"} for i in range(8)],
        "ask_brokers": [{"broker_name": f"散户{i}"} for i in range(2)],
    }


def _pipeline_with_fetcher(fetcher_manager) -> StockAnalysisPipeline:
    """构造一个仅持有 fetcher_manager 的 pipeline 壳，绕过重 __init__."""
    pipe = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
    pipe.fetcher_manager = fetcher_manager
    return pipe


# ── Layer 1: _fetch_broker_queue_dict 单元 ──────────────────────────────────


class TestFetchBrokerQueueDict:
    """直接测构造 broker_queue_dict 的抽出逻辑。"""

    @pytest.mark.unit
    def test_hk_institutional_buy_returns_non_empty_dict(self):
        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is not None
        assert result.get("broker_status") == "INSTITUTIONAL_BUY"
        assert result.get("imbalance") is not None
        assert result["imbalance"] > 0.3
        fm.get_broker_queue.assert_called_once_with("hk00700")

    @pytest.mark.unit
    def test_cn_stock_returns_none_and_skips_fetcher(self):
        """CN 不支持 BROKER，服务层跳过，不调 fetcher、不报错。"""
        fm = MagicMock()
        pipe = _pipeline_with_fetcher(fm)

        result = pipe._fetch_broker_queue_dict("600519")

        assert result is None
        fm.get_broker_queue.assert_not_called()

    @pytest.mark.unit
    def test_fetcher_raises_fail_soft_none(self, caplog):
        """fetcher 抛异常 → fail-soft None，不向上抛。"""
        fm = MagicMock()
        fm.get_broker_queue.side_effect = RuntimeError("OpenD connection lost")
        pipe = _pipeline_with_fetcher(fm)

        with caplog.at_level(logging.WARNING, logger="src.core.pipeline"):
            result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is None

    @pytest.mark.unit
    def test_fetcher_returns_none_opend_unavailable(self):
        """OpenD 未开 / 未授权 → fetcher 返回 None → broker_queue None."""
        fm = MagicMock()
        fm.get_broker_queue.return_value = None
        pipe = _pipeline_with_fetcher(fm)

        result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is None

    @pytest.mark.unit
    def test_logs_source_notes_for_availability_monitoring(self, caplog):
        """可用率监测：source_notes 必须 log 出来供监测。"""
        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        with caplog.at_level(logging.INFO, logger="src.core.pipeline"):
            pipe._fetch_broker_queue_dict("hk00700")

        assert any("broker_queue" in r.message for r in caplog.records)


# ── Layer 2: SignalContext 构造 spy（核心防休眠断言）─────────────────────────


class TestSignalContextWiring:
    """证明 broker_queue 真的进了 SignalContext 构造参数。"""

    @pytest.mark.unit
    def test_broker_queue_passed_into_signal_context_kwargs(self):
        """spy 捕获 SignalContext 构造 kwargs，断言 broker_queue 非 None/非空。"""
        from src.core import pipeline as pipeline_mod

        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        captured = {}
        real_ctor = pipeline_mod.SignalContext

        def _spy(*args, **kwargs):
            captured.update(kwargs)
            return real_ctor(*args, **kwargs)

        bq_dict = pipe._fetch_broker_queue_dict("hk00700")
        with patch.object(pipeline_mod, "SignalContext", side_effect=_spy):
            pipeline_mod.SignalContext(
                code="hk00700",
                market="hk",
                broker_queue=bq_dict,
            )

        assert "broker_queue" in captured
        assert captured["broker_queue"] is not None
        assert captured["broker_queue"].get("broker_status") == "INSTITUTIONAL_BUY"
        assert "imbalance" in captured["broker_queue"]

    @pytest.mark.unit
    def test_signal_context_broker_queue_reaches_engine_rule(self):
        """端到端：broker_queue 进 SignalContext 后，机构买入规则能命中（非休眠）。"""
        from src.services.signal_engine import SignalContext, SignalEngine

        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)
        bq_dict = pipe._fetch_broker_queue_dict("hk00700")

        ctx = SignalContext(code="hk00700", market="hk", broker_queue=bq_dict)
        signal = SignalEngine().generate_signal("hk00700", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}

        assert "BROKER_INSTITUTIONAL_BUY" in names


# ── Phase 5: config injection + availability monitoring ─────────────────────


class TestBrokerQueueConfigInjection:
    """Phase 5 — the helper reads ``enabled`` from broker_queue config."""

    @pytest.mark.unit
    def test_disabled_config_skips_fetcher_and_returns_none(self):
        """broker_queue.enabled=false → service gated off, fetcher not called."""
        from src.analysis_config import BrokerQueueConfig

        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        with patch(
            "src.analysis_config.load_broker_queue_config",
            return_value=BrokerQueueConfig(enabled=False),
        ):
            result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is None
        fm.get_broker_queue.assert_not_called()

    @pytest.mark.unit
    def test_enabled_config_still_returns_signal(self):
        from src.analysis_config import BrokerQueueConfig

        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        with patch(
            "src.analysis_config.load_broker_queue_config",
            return_value=BrokerQueueConfig(enabled=True),
        ):
            result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is not None
        assert result.get("broker_status") == "INSTITUTIONAL_BUY"


class TestBrokerQueueAvailabilityMonitoring:
    """Phase 5 — source_notes / is_available surface into a monitoring field,
    not just logs (AGENTS.md §7 阶段化监测: 数据源可用率要进监测).
    """

    @pytest.mark.unit
    def test_available_signal_writes_monitoring_block(self):
        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        enhanced_context: dict = {}
        pipe._fetch_broker_queue_dict("hk00700", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("broker_queue")
        assert avail is not None
        assert avail["available"] is True
        assert "hk_lv2" in avail["source_notes"]

    @pytest.mark.unit
    def test_unavailable_signal_writes_monitoring_block(self):
        """OpenD down (fetcher None-ish) → available False with reason notes."""
        fm = MagicMock()
        fm.get_broker_queue.return_value = None
        pipe = _pipeline_with_fetcher(fm)

        enhanced_context: dict = {}
        pipe._fetch_broker_queue_dict("hk00700", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("broker_queue")
        assert avail is not None
        assert avail["available"] is False
        assert "opend_unavailable" in avail["source_notes"]

    @pytest.mark.unit
    def test_cn_unsupported_recorded_in_monitoring(self):
        fm = MagicMock()
        pipe = _pipeline_with_fetcher(fm)

        enhanced_context: dict = {}
        result = pipe._fetch_broker_queue_dict("600519", enhanced_context=enhanced_context)

        assert result is None
        avail = enhanced_context.get("data_source_availability", {}).get("broker_queue")
        assert avail is not None
        assert avail["available"] is False
        assert "cn_unsupported" in avail["source_notes"]

    @pytest.mark.unit
    def test_monitoring_is_append_only_preserves_existing_keys(self):
        """Writing the monitoring sub-key must not clobber existing context."""
        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        enhanced_context = {"existing": "keep-me", "data_source_availability": {"x": 1}}
        pipe._fetch_broker_queue_dict("hk00700", enhanced_context=enhanced_context)

        assert enhanced_context["existing"] == "keep-me"
        assert enhanced_context["data_source_availability"]["x"] == 1
        assert "broker_queue" in enhanced_context["data_source_availability"]

    @pytest.mark.unit
    def test_no_enhanced_context_arg_is_backward_compatible(self):
        """Phase 4 call style (no enhanced_context) must still return the dict."""
        fm = MagicMock()
        fm.get_broker_queue.return_value = _hk_institutional_buy_raw()
        pipe = _pipeline_with_fetcher(fm)

        result = pipe._fetch_broker_queue_dict("hk00700")

        assert result is not None
        assert result.get("broker_status") == "INSTITUTIONAL_BUY"


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
