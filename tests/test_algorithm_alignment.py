# -*- coding: utf-8 -*-
"""Unit tests for algorithm signal alignment (T-021 Gate 0)."""

import unittest

from src.analyzer import AnalysisResult, align_result_with_algorithm


def _make_result(**overrides):
    """Build a minimal AnalysisResult for testing."""
    defaults = {
        "code": "600519",
        "name": "贵州茅台",
        "sentiment_score": 70,
        "trend_prediction": "看多",
        "operation_advice": "买入",
        "decision_type": "buy",
        "report_language": "zh",
    }
    defaults.update(overrides)
    return AnalysisResult(**defaults)


def _make_algo(**overrides):
    """Build a minimal algorithm_signal dict."""
    d = {
        "direction": "long",
        "entry_price": 1500.0,
        "stop_loss": 1450.0,
        "take_profit": None,
        "signal_source": "algorithm",
        "confidence": 0.75,
    }
    d.update(overrides)
    return d


class AlignmentDirectionTest(unittest.TestCase):
    """Tests for direction enforcement."""

    def test_cash_algo_blocks_bullish_llm(self):
        """When algorithm says cash, LLM '买入' must be forced to hold."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        algo = _make_algo(direction="cash")
        aligned = align_result_with_algorithm(result, algo)
        self.assertEqual(aligned.operation_advice, "持有")
        self.assertEqual(aligned.decision_type, "hold")

    def test_cash_algo_blocks_buy_english(self):
        """When algorithm says cash, LLM 'Buy' must be forced to hold (en)."""
        result = _make_result(
            operation_advice="Buy", decision_type="buy", report_language="en",
        )
        algo = _make_algo(direction="cash")
        aligned = align_result_with_algorithm(result, algo)
        self.assertEqual(aligned.operation_advice, "Hold")
        self.assertEqual(aligned.decision_type, "hold")

    def test_cash_algo_records_override(self):
        """BULLish LLM blocked by cash algo should record llm_override."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        algo = _make_algo(direction="cash")
        aligned = align_result_with_algorithm(result, algo)
        self.assertIsNotNone(aligned.signal_override)
        self.assertIn("forced to hold", aligned.signal_override.get("reason", ""))

    def test_long_algo_blocks_sell_llm(self):
        """When algorithm says long, LLM '卖出' must be forced to buy."""
        result = _make_result(operation_advice="卖出", decision_type="sell")
        aligned = align_result_with_algorithm(result, _make_algo())
        self.assertEqual(aligned.operation_advice, "买入")
        self.assertEqual(aligned.decision_type, "buy")

    def test_long_algo_allows_hold(self):
        """Hold should be allowed (not forcefully overridden) for long algo.
        '持有' is a neutral/passive stance, not contra-algorithm."""
        result = _make_result(operation_advice="持有", decision_type="hold")
        aligned = align_result_with_algorithm(result, _make_algo())
        # Should be unchanged — hold is not actively bearish
        self.assertEqual(aligned.operation_advice, "持有")
        self.assertEqual(aligned.decision_type, "hold")

    def test_long_matching_bullish_llm_no_override(self):
        """When both algo and LLM agree on long, no override should be recorded."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(result, _make_algo())
        self.assertIsNone(aligned.signal_override)


class AgentAuthorityModeTest(unittest.TestCase):
    """共存 Step B — agent_authority_mode：Agent 管线为方向权威.

    Agent 路径用 agent_authority_mode=True：算法 long 时，**不**强拉 buy，保留
    Agent（含 RiskAgent）看跌/持有结论，冲突记为有证据的 llm_override（可审计）。
    普通模式 agent_authority_mode=False（默认），行为不变（强制对齐）。
    注意：该模式不读取具体 veto 信号，只是把方向权威让给 Agent 管线整体。
    """

    def test_authority_keeps_sell_when_algo_long(self):
        """权威模式 + 算法 long + Agent 卖出 → 保留卖出(不强拉 buy)."""
        result = _make_result(operation_advice="卖出", decision_type="sell")
        aligned = align_result_with_algorithm(
            result, _make_algo(), agent_authority_mode=True)
        self.assertEqual(aligned.decision_type, "sell")
        self.assertEqual(aligned.operation_advice, "卖出")

    def test_authority_records_evidenced_override(self):
        """权威模式冲突仍记为 llm_override(可审计)，文案诚实不假称 veto."""
        result = _make_result(operation_advice="卖出", decision_type="sell")
        aligned = align_result_with_algorithm(
            result, _make_algo(), agent_authority_mode=True)
        self.assertIsNotNone(aligned.signal_override)
        reason = aligned.signal_override.get("reason", "")
        self.assertIn("Agent authority kept over algorithm long", reason)
        # F1: 文案不得假称具体 RiskAgent veto（审计诚实性）
        self.assertNotIn("veto", reason.lower())

    def test_without_authority_still_forces_buy(self):
        """对照：默认(普通模式)算法 long 仍强拉 buy."""
        result = _make_result(operation_advice="卖出", decision_type="sell")
        aligned = align_result_with_algorithm(result, _make_algo())
        self.assertEqual(aligned.decision_type, "buy")
        self.assertEqual(aligned.operation_advice, "买入")

    def test_authority_keeps_advice_bearish_when_decision_type_not_sell(self):
        """F6: is_bearish(建议"清仓") 但 decision_type≠sell + 权威模式 → 保留, 不强拉."""
        result = _make_result(operation_advice="清仓", decision_type="hold")
        aligned = align_result_with_algorithm(
            result, _make_algo(), agent_authority_mode=True)
        # 保留 Agent 的看跌建议（不被算法 long 强拉成 buy）
        self.assertEqual(aligned.operation_advice, "清仓")
        self.assertEqual(aligned.decision_type, "hold")
        self.assertIsNotNone(aligned.signal_override)

    def test_authority_noop_when_agent_already_agrees_buy(self):
        """F6-LOW: 权威模式 + 算法 long + Agent 已买入 → 无 override(一致不记冲突)."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(
            result, _make_algo(), agent_authority_mode=True)
        self.assertEqual(aligned.decision_type, "buy")
        self.assertIsNone(aligned.signal_override)

    def test_authority_does_not_stamp_buy_sniper_points(self):
        """权威模式保留看跌时，不把算法买入 entry/stop 盖进 sniper_points."""
        dash = {"battle_plan": {"sniper_points": {"ideal_buy": 999.0, "stop_loss": 980.0}}}
        result = _make_result(
            operation_advice="卖出", decision_type="sell", dashboard=dash)
        aligned = align_result_with_algorithm(
            result, _make_algo(entry_price=1500.0, stop_loss=1450.0),
            agent_authority_mode=True)
        sp = aligned.dashboard["battle_plan"]["sniper_points"]
        # ideal_buy 未被算法 entry(1500) 覆盖（权威模式跳过 sniper 对齐）
        self.assertEqual(sp["ideal_buy"], 999.0)

    def test_authority_irrelevant_when_algo_cash(self):
        """算法 cash 时权威模式无影响：看多 LLM 仍被拦成 hold（与该模式无关）."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(
            result, _make_algo(direction="cash"), agent_authority_mode=True)
        self.assertEqual(aligned.decision_type, "hold")

    def test_no_algo_signal_passthrough(self):
        """When algorithm_signal is None, result should be unchanged."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        aligned = align_result_with_algorithm(result, None)
        self.assertEqual(aligned.operation_advice, "买入")

    def test_empty_algo_dict_passthrough(self):
        """Empty dict should pass through unchanged."""
        result = _make_result()
        aligned = align_result_with_algorithm(result, {})
        self.assertEqual(aligned.operation_advice, "买入")


class AlignmentSniperPointsTest(unittest.TestCase):
    """Tests for sniper_points enforcement."""

    def test_algo_entry_overrides_llm_ideal_buy(self):
        """When algo entry differs from LLM ideal_buy by >3%, use algo value.

        P0-2 — keep LLM stop within the 1% reconcile window so battle_plan is not hidden.
        """
        result = _make_result(dashboard={
            "battle_plan": {
                "sniper_points": {
                    "ideal_buy": 1400.0,    # 6.7% below algo entry 1500
                    "stop_loss": 1455.0,    # within 1% of algo stop 1450
                    "take_profit": 1700.0,
                }
            }
        })
        aligned = align_result_with_algorithm(result, _make_algo(entry_price=1500.0))
        sp = aligned.dashboard["battle_plan"]["sniper_points"]
        self.assertEqual(sp["ideal_buy"], 1500.0)
        # P0-2 — final stop = min(algorithmic_stop, llm_stop_loss)
        self.assertEqual(sp["stop_loss"], 1450.0)

    def test_algo_entry_within_3pct_not_overridden(self):
        """When LLM ideal_buy is within 3% of algo entry, no panic override."""
        result = _make_result(dashboard={
            "battle_plan": {
                "sniper_points": {
                    "ideal_buy": 1470.0,  # 2% below algo entry 1500
                    "stop_loss": 1450.0,
                }
            }
        })
        # Even with <3% deviation, algo values are still used for entry/stop
        aligned = align_result_with_algorithm(result, _make_algo(entry_price=1500.0, stop_loss=1450.0))
        sp = aligned.dashboard["battle_plan"]["sniper_points"]
        self.assertEqual(sp["ideal_buy"], 1500.0)

    def test_no_dashboard_no_error(self):
        """Alignment should not crash when result has no dashboard."""
        result = _make_result(dashboard=None)
        aligned = align_result_with_algorithm(result, _make_algo())
        self.assertIsNotNone(aligned)
        self.assertIsNone(aligned.dashboard)

    def test_llm_override_merges_with_existing(self):
        """Existing signal_override should merge with alignment info."""
        result = _make_result(
            operation_advice="买入", decision_type="buy",
            signal_override={"reason": "LLM thinks strong breakout"},
        )
        algo = _make_algo(direction="cash")
        aligned = align_result_with_algorithm(result, algo)
        self.assertIsNotNone(aligned.signal_override)
        self.assertIn("LLM thinks strong breakout", aligned.signal_override["reason"])
        self.assertIn("forced to hold", aligned.signal_override["reason"])


class AlignmentImmutabilityTest(unittest.TestCase):
    """Verify alignment does not mutate the input result."""

    def test_original_result_unchanged(self):
        """Original AnalysisResult should not be mutated by alignment."""
        result = _make_result(operation_advice="买入", decision_type="buy")
        original_advice = result.operation_advice
        _ = align_result_with_algorithm(result, _make_algo(direction="cash"))
        self.assertEqual(result.operation_advice, original_advice)
        self.assertEqual(result.decision_type, "buy")


if __name__ == "__main__":
    unittest.main()
