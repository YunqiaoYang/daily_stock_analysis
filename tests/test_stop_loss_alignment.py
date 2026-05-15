# -*- coding: utf-8 -*-
"""P0-2 — Integration tests for stop-loss conflict in align_result_with_algorithm."""

from __future__ import annotations

from src.analyzer import AnalysisResult, align_result_with_algorithm


def _base_result(dashboard):
    return AnalysisResult(
        code="MU",
        name="Micron",
        sentiment_score=70,
        trend_prediction="看多",
        operation_advice="买入",
        decision_type="buy",
        dashboard=dashboard,
    )


def test_alignment_picks_min_when_within_threshold():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.5,  # LLM 止损更宽松
                "take_profit": 110.0,
            }
        }
    }
    result = _base_result(dash)
    algo = {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,  # 算法止损更严
        "take_profit": 110.0,
    }
    aligned = align_result_with_algorithm(result, algo)
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp["stop_loss"] == 95.0  # min(95.0, 95.5)
    assert "stop_loss_conflict" not in sp
    assert "battle_plan_hidden_reason" not in aligned.dashboard


def test_alignment_fails_loud_when_stop_diff_exceeds_one_percent():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 96.5,
                "take_profit": 110.0,
            }
        }
    }
    result = _base_result(dash)
    algo = {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 94.0,  # 2.5% diff
        "take_profit": 110.0,
    }
    aligned = align_result_with_algorithm(result, algo)
    dash_out = aligned.dashboard
    # battle_plan must be hidden when conflict
    assert "battle_plan" not in dash_out
    assert "battle_plan_hidden_reason" in dash_out
    assert "止损口径冲突" in dash_out["battle_plan_hidden_reason"]
    # risk_alerts surfaces the conflict for downstream
    alerts = dash_out.get("risk_alerts") or []
    assert any(a.get("type") == "stop_loss_conflict" for a in alerts)
    # signal_override carries the conflict reason
    assert aligned.signal_override is not None
    assert "止损口径冲突" in aligned.signal_override.get("reason", "")


def test_alignment_keeps_battle_plan_when_only_algo_stop_available():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": None,  # LLM 无止损
                "take_profit": 110.0,
            }
        }
    }
    result = _base_result(dash)
    algo = {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 94.0,
        "take_profit": 110.0,
    }
    aligned = align_result_with_algorithm(result, algo)
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp["stop_loss"] == 94.0
    assert "battle_plan_hidden_reason" not in aligned.dashboard
