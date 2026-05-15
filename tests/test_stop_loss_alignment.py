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


# ── P0-3 — R:R gate integration ──────────────────────────────────────────────


def test_rr_gate_block_strips_entry_and_target_when_rr_below_one():
    # entry=100, stop=95 (risk=5), target=103 (reward=3) → R:R=0.6 < 1.0 → block
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "secondary_buy": 99.0,
                "stop_loss": 95.0,
                "take_profit": 103.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 103.0,
    })
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp.get("rr_gate") == "block"
    assert sp.get("rr_ratio") == 0.6
    # 突破买点和止盈位被清除
    assert sp.get("ideal_buy") is None
    assert sp.get("secondary_buy") is None
    assert sp.get("take_profit") is None
    assert sp.get("stop_loss") == 95.0
    # 操作建议降级为观望
    assert aligned.decision_type == "hold"
    assert aligned.operation_advice == "观望"
    # signal_override 写入 R:R 原因
    assert aligned.signal_override is not None
    assert "R:R=0.6" in aligned.signal_override.get("reason", "")


def test_rr_gate_warn_keeps_prices_but_downgrades_advice():
    # entry=100, stop=95 (risk=5), target=107 (reward=7) → R:R=1.4 → warn
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.0,
                "take_profit": 107.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 107.0,
    })
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp.get("rr_gate") == "warn"
    assert sp.get("rr_ratio") == 1.4
    # 价格保留
    assert sp.get("ideal_buy") == 100.0
    assert sp.get("take_profit") == 107.0
    # 操作建议降级为减仓
    assert aligned.decision_type == "hold"
    assert aligned.operation_advice == "减仓"


def test_rr_gate_ok_when_rr_ge_two():
    # entry=100, stop=95, target=115 → R:R=3 → ok
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.0,
                "take_profit": 115.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 115.0,
    })
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp.get("rr_gate") == "ok"
    assert sp.get("rr_ratio") == 3.0
    assert sp.get("ideal_buy") == 100.0
    assert aligned.decision_type == "buy"
    assert aligned.operation_advice == "买入"


def test_alignment_stamps_breakout_price_from_algo_signal():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.0,
                "take_profit": 115.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 115.0,
        "breakout_price": 110.3,
    })
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp.get("breakout_price") == 110.3


def test_alignment_fails_loud_when_breakout_equals_stop():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.0,
                "take_profit": 115.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 115.0,
        "breakout_price": 95.0,  # 与 stop_loss 相同 → 违反 P0-4 校验
    })
    # battle_plan must be hidden when level violation fires
    assert "battle_plan" not in aligned.dashboard
    assert "battle_plan_hidden_reason" in aligned.dashboard
    assert "breakout_price" in aligned.dashboard["battle_plan_hidden_reason"]
    alerts = aligned.dashboard.get("risk_alerts") or []
    assert any(a.get("type") == "stop_loss_conflict" for a in alerts)


def test_rr_alignment_stamps_account_risk_and_risk_per_share():
    dash = {
        "battle_plan": {
            "sniper_points": {
                "ideal_buy": 100.0,
                "stop_loss": 95.0,
                "take_profit": 115.0,
            }
        }
    }
    result = _base_result(dash)
    aligned = align_result_with_algorithm(result, {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "take_profit": 115.0,
    })
    sp = aligned.dashboard["battle_plan"]["sniper_points"]
    assert sp.get("account_risk_pct") == 0.5
    assert sp.get("risk_per_share") == 5.0
