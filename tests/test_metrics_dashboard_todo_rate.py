# -*- coding: utf-8 -*-
"""P0-1 — Tests for the metrics_dashboard 待补充率 gate."""

from __future__ import annotations

from scripts.metrics_dashboard import _is_todo_value, todo_rate_check


def test_is_todo_value_handles_empty_and_placeholder() -> None:
    assert _is_todo_value(None) is True
    assert _is_todo_value("") is True
    assert _is_todo_value("   ") is True
    assert _is_todo_value("—") is True
    assert _is_todo_value("--") is True
    assert _is_todo_value("待补充") is True
    assert _is_todo_value("操作建议：待补充") is True
    assert _is_todo_value("尚未给出结论") is True
    assert _is_todo_value("Unknown") is True
    assert _is_todo_value("TBD") is True
    assert _is_todo_value("n/a") is True


def test_is_todo_value_accepts_real_content() -> None:
    assert _is_todo_value("买入") is False
    assert _is_todo_value("观察 178.20 附近回踩") is False
    assert _is_todo_value("Hold and watch RSI") is False


def test_is_todo_value_non_string_returns_false() -> None:
    # Non-string scalar fields should not be flagged.
    assert _is_todo_value(123) is False
    assert _is_todo_value(0.0) is False
    assert _is_todo_value(True) is False


def test_todo_rate_check_passes_when_no_records() -> None:
    metrics = {"todo_rate": {"records_total": 0, "rate_pct": 0.0}}
    assert todo_rate_check(metrics, max_pct=10.0) == 0


def test_todo_rate_check_passes_when_under_ceiling() -> None:
    metrics = {"todo_rate": {"records_total": 100, "rate_pct": 5.0}}
    assert todo_rate_check(metrics, max_pct=10.0) == 0


def test_todo_rate_check_trips_when_over_ceiling() -> None:
    metrics = {"todo_rate": {"records_total": 100, "rate_pct": 15.0}}
    assert todo_rate_check(metrics, max_pct=10.0) == 3


def test_todo_rate_check_trips_exactly_above_threshold() -> None:
    metrics = {"todo_rate": {"records_total": 50, "rate_pct": 10.01}}
    assert todo_rate_check(metrics, max_pct=10.0) == 3
