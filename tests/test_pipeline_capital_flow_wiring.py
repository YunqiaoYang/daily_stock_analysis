# -*- coding: utf-8 -*-
"""P0-b — pipeline → SignalContext 接线测试 (capital_flow).

防「prompt-only 休眠覆辙」: capital_flow 必须**真的传进** SignalContext 构造
（进决策核 SignalEngine），而不是只挂 enhanced_context（prompt-only）。

测试分层（仿 tests/test_pipeline_broker_queue_wiring.py）：
1. ``_fetch_capital_flow_dict`` 抽出的可测单元 — 用 mock 的 capital_flow_service，
   断言 inflow → 非空 dict 含 main_force_direction；service 抛异常 → fail-soft None；
   不可用 → None；可用率写进监测块。
2. 构造点 spy — spy 包 ``src.core.pipeline.SignalContext``，断言构造 kwargs 里
   ``capital_flow`` 被传入且非 None 含 main_force_direction（核心防休眠断言）。
3. 无双 fetch — 在一次取数里 capital_flow_service.get_capital_flow 只调用一次。
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from src.core.pipeline import StockAnalysisPipeline
from src.services.capital_flow_service import CapitalFlow


# ── fixtures ───────────────────────────────────────────────────────────────


def _cn_inflow_flow() -> CapitalFlow:
    return CapitalFlow(
        code="600519",
        market="cn",
        main_force_direction="inflow",
        main_force_net_flow_5d=12.0,
        north_bound_flow_5d=3.0,
        large_order_ratio_5d=40.0,
        source_notes=["main_force", "north_bound"],
    )


def _unavailable_flow() -> CapitalFlow:
    return CapitalFlow(code="600519", market="cn")  # no source_notes → is_available False


def _service_returning(flow: CapitalFlow) -> MagicMock:
    svc = MagicMock()
    svc.enabled = True
    svc.get_capital_flow.return_value = flow
    return svc


def _pipeline_with_capital_flow_service(service) -> StockAnalysisPipeline:
    """构造仅持有 capital_flow_service 的 pipeline 壳，绕过重 __init__."""
    pipe = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
    pipe.capital_flow_service = service
    return pipe


# ── Layer 1: _fetch_capital_flow_dict 单元 ──────────────────────────────────


class TestFetchCapitalFlowDict:
    @pytest.mark.unit
    def test_cn_inflow_returns_non_empty_dict(self):
        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        result = pipe._fetch_capital_flow_dict("600519")

        assert result is not None
        assert result.get("main_force_direction") == "inflow"
        assert result.get("main_force_net_flow_5d") == 12.0

    @pytest.mark.unit
    def test_unavailable_flow_returns_none(self):
        svc = _service_returning(_unavailable_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        result = pipe._fetch_capital_flow_dict("600519")

        assert result is None

    @pytest.mark.unit
    def test_service_raises_fail_soft_none(self, caplog):
        svc = MagicMock()
        svc.enabled = True
        svc.get_capital_flow.side_effect = RuntimeError("akshare timeout")
        pipe = _pipeline_with_capital_flow_service(svc)

        with caplog.at_level(logging.WARNING, logger="src.core.pipeline"):
            result = pipe._fetch_capital_flow_dict("600519")

        assert result is None

    @pytest.mark.unit
    def test_no_service_returns_none(self):
        pipe = _pipeline_with_capital_flow_service(None)
        assert pipe._fetch_capital_flow_dict("600519") is None

    @pytest.mark.unit
    def test_disabled_service_returns_none_and_skips_fetch(self):
        svc = MagicMock()
        svc.enabled = False
        pipe = _pipeline_with_capital_flow_service(svc)

        result = pipe._fetch_capital_flow_dict("600519")

        assert result is None
        svc.get_capital_flow.assert_not_called()

    @pytest.mark.unit
    def test_get_capital_flow_called_exactly_once(self):
        """无双 fetch: 一次 _fetch 只触发一次 get_capital_flow."""
        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        pipe._fetch_capital_flow_dict("600519")

        assert svc.get_capital_flow.call_count == 1


# ── Layer 1b: availability monitoring ───────────────────────────────────────


class TestCapitalFlowAvailabilityMonitoring:
    @pytest.mark.unit
    def test_available_flow_writes_monitoring_block(self):
        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        enhanced_context: dict = {}
        pipe._fetch_capital_flow_dict("600519", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("capital_flow")
        assert avail is not None
        assert avail["available"] is True
        assert "main_force" in avail["source_notes"]
        # source_notes is normalized to a tuple (list → tuple).
        assert isinstance(avail["source_notes"], tuple)

    @pytest.mark.unit
    def test_unavailable_flow_writes_monitoring_block(self):
        svc = _service_returning(_unavailable_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        enhanced_context: dict = {}
        pipe._fetch_capital_flow_dict("600519", enhanced_context=enhanced_context)

        avail = enhanced_context.get("data_source_availability", {}).get("capital_flow")
        assert avail is not None
        assert avail["available"] is False

    @pytest.mark.unit
    def test_monitoring_is_append_only_preserves_existing_keys(self):
        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        enhanced_context = {"existing": "keep-me", "data_source_availability": {"x": 1}}
        pipe._fetch_capital_flow_dict("600519", enhanced_context=enhanced_context)

        assert enhanced_context["existing"] == "keep-me"
        assert enhanced_context["data_source_availability"]["x"] == 1
        assert "capital_flow" in enhanced_context["data_source_availability"]

    @pytest.mark.unit
    def test_no_enhanced_context_arg_is_backward_compatible(self):
        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        result = pipe._fetch_capital_flow_dict("600519")

        assert result is not None
        assert result.get("main_force_direction") == "inflow"


class TestCapitalFlowErrorMarkerDistinguishesBugFromOutage:
    """异常路径必须在监测里打 ``error=True`` 区别于「正常无数据」(error=False)，
    并带栈 ERROR 日志，避免代码 bug 被静默降级成「数据不可用」(审查修复 1)。
    """

    @pytest.mark.unit
    def test_normal_unavailable_marks_error_false(self):
        svc = _service_returning(_unavailable_flow())
        pipe = _pipeline_with_capital_flow_service(svc)

        enhanced_context: dict = {}
        pipe._fetch_capital_flow_dict("600519", enhanced_context=enhanced_context)

        avail = enhanced_context["data_source_availability"]["capital_flow"]
        assert avail["available"] is False
        assert avail.get("error") is False

    @pytest.mark.unit
    def test_exception_marks_error_true_and_logs_stack(self, caplog):
        svc = MagicMock()
        svc.enabled = True
        svc.get_capital_flow.side_effect = RuntimeError("akshare timeout")
        pipe = _pipeline_with_capital_flow_service(svc)

        enhanced_context: dict = {}
        with caplog.at_level(logging.ERROR, logger="src.core.pipeline"):
            result = pipe._fetch_capital_flow_dict(
                "600519", enhanced_context=enhanced_context
            )

        assert result is None
        avail = enhanced_context["data_source_availability"]["capital_flow"]
        assert avail["available"] is False
        assert avail.get("error") is True
        assert any(r.levelno >= logging.ERROR and r.exc_info for r in caplog.records)


# ── Layer 2: SignalContext 构造 spy（核心防休眠断言）─────────────────────────


class TestSignalContextCapitalFlowWiring:
    """证明 capital_flow 真的进了**生产代码** SignalContext 构造参数。

    反 tautology：旧测试在测试体内自己 ``new SignalContext(capital_flow=...)`` 再
    断言，删掉 pipeline.py 真实构造点的 ``capital_flow=`` kwarg 也照样绿（mutation
    testing 已证明）。本测试改为用 ``drive_decision_core`` 真正驱动
    ``analyze_stock`` 跑到生产构造点（pipeline.py 约 :1387），spy 捕获**生产代码
    实际传入**的 kwargs；删 ``capital_flow=capital_flow_dict`` 即变红。
    """

    @pytest.mark.unit
    def test_capital_flow_passed_into_signal_context_kwargs(self, decision_core_driver):
        """驱动真实 analyze_stock：生产代码必须把 capital_flow 传进 SignalContext.

        Mutation 自验（本地，已恢复）：删掉 pipeline.py
        ``capital_flow=capital_flow_dict`` 后，``signal_context_kwargs`` 不再含
        ``capital_flow`` → 本断言失败（红）。
        """
        # Arrange + Act: 真实路径（real _fetch_capital_flow_dict 处理 CapitalFlow）。
        capture = decision_core_driver(
            code="600519",
            capital_flow=_cn_inflow_flow(),
            capital_flow_enabled=True,
        )

        # Assert: 断言的是**生产代码构造点实际收到的 kwarg**，非测试体手写。
        kwargs = capture.signal_context_kwargs
        assert "capital_flow" in kwargs, (
            "生产代码必须把 capital_flow 作为 SignalContext kwarg 传入"
            "（删该 kwarg 复现 prompt-only 休眠 bug）"
        )
        assert kwargs["capital_flow"] is not None
        assert kwargs["capital_flow"].get("main_force_direction") == "inflow"

    @pytest.mark.unit
    def test_signal_context_capital_flow_reaches_engine_rule(self):
        """端到端：capital_flow 进 SignalContext 后，inflow 规则能命中（非休眠）。"""
        from src.services.signal_engine import SignalContext, SignalEngine

        svc = _service_returning(_cn_inflow_flow())
        pipe = _pipeline_with_capital_flow_service(svc)
        cf_dict = pipe._fetch_capital_flow_dict("600519")

        ctx = SignalContext(code="600519", market="cn", capital_flow=cf_dict)
        signal = SignalEngine().generate_signal("600519", ctx)
        names = {r["name"] for r in (signal.triggered_rules or [])}

        assert "CAPITAL_INFLOW_STRONG" in names


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
