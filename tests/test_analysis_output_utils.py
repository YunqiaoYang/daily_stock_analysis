# -*- coding: utf-8 -*-
"""Tests for analysis output rounding and strategy extraction helpers."""

import unittest

from src.utils.analysis_output import extract_strategy_payload, round_numeric_payload


class AnalysisOutputUtilsTestCase(unittest.TestCase):
    def test_round_numeric_payload_recursively_rounds_floats(self) -> None:
        payload = {
            "price": 123.4567,
            "change_pct": 1.239,
            "nested": {
                "support": 98.7654,
                "unchanged_int": 3,
                "flag": True,
            },
            "items": [1.999, "2.555", {"atr": 0.4567}],
        }

        rounded = round_numeric_payload(payload)

        self.assertEqual(rounded["price"], 123.46)
        self.assertEqual(rounded["change_pct"], 1.24)
        self.assertEqual(rounded["nested"]["support"], 98.77)
        self.assertEqual(rounded["nested"]["unchanged_int"], 3)
        self.assertTrue(rounded["nested"]["flag"])
        self.assertEqual(rounded["items"][0], 2.0)
        self.assertEqual(rounded["items"][1], "2.555")
        self.assertEqual(rounded["items"][2]["atr"], 0.46)

    def test_round_numeric_payload_can_round_numeric_strings_when_requested(self) -> None:
        payload = {
            "price": "123.4567",
            "stock_code": "600519",
            "nested": {"support_level": "98.7654"},
        }

        rounded = round_numeric_payload(payload, coerce_numeric_strings=True)

        self.assertEqual(rounded["price"], 123.46)
        self.assertEqual(rounded["stock_code"], "600519")
        self.assertEqual(rounded["nested"]["support_level"], 98.77)

    def test_extract_strategy_payload_splits_point_reasons_and_decision_reason(self) -> None:
        payload = {
            "dashboard": {
                "battle_plan": {
                    "sniper_points": {
                        "ideal_buy": "102.10-103.00（MA5附近承接）",
                        "secondary_buy": "99.50（回踩 MA10 再确认）",
                        "stop_loss": "97.80（跌破 MA20 失效）",
                        "take_profit": "110.00（前高阻力位）",
                    },
                    "position_strategy": {
                        "suggested_position": "3成",
                        "entry_plan": "分两笔低吸，不追高。",
                        "risk_control": "跌破 MA20 立即减仓。",
                    },
                    "action_checklist": ["确认量能放大", "回踩不破 MA5"],
                },
            },
            "buy_reason": "量价配合改善，回踩后仍有承接。",
        }

        strategy = extract_strategy_payload(payload)

        self.assertEqual(strategy["ideal_buy"], "102.10-103.00")
        self.assertEqual(strategy["secondary_buy"], "99.50")
        self.assertEqual(strategy["stop_loss"], "97.80")
        self.assertEqual(strategy["take_profit"], "110.00")
        self.assertEqual(strategy["ideal_buy_reason"], "MA5附近承接")
        self.assertEqual(strategy["secondary_buy_reason"], "回踩 MA10 再确认")
        self.assertEqual(strategy["stop_loss_reason"], "跌破 MA20 失效")
        self.assertEqual(strategy["take_profit_reason"], "前高阻力位")
        self.assertEqual(strategy["decision_reason"], "量价配合改善，回踩后仍有承接。")
        self.assertEqual(strategy["position_strategy"]["suggested_position"], "3成")
        self.assertEqual(strategy["position_strategy"]["entry_plan"], "分两笔低吸，不追高。")
        self.assertEqual(strategy["action_checklist"], ["确认量能放大", "回踩不破 MA5"])

    def test_extract_strategy_payload_preserves_reason_fields_from_strategy_payload(self) -> None:
        payload = {
            "strategy": {
                "ideal_buy": "178.20",
                "ideal_buy_reason": "EMA8 附近承接",
                "stop_loss": "171.80",
                "stop_loss_reason": "跌破 EMA21",
                "decision_reason": "等待回踩确认，不追高。",
            }
        }

        strategy = extract_strategy_payload(payload)

        self.assertEqual(strategy["ideal_buy"], "178.20")
        self.assertEqual(strategy["ideal_buy_reason"], "EMA8 附近承接")
        self.assertEqual(strategy["stop_loss_reason"], "跌破 EMA21")
        self.assertEqual(strategy["decision_reason"], "等待回踩确认，不追高。")

    def test_extract_strategy_payload_preserves_decision_process(self) -> None:
        payload = {
            "dashboard": {
                "battle_plan": {
                    "decision_process": [
                        "技术面：价格站上 EMA21，支撑位 180。",
                        "消息面：2026-04-25 新品催化，但 2026-04-26 监管风险仍需观察。",
                        "综合：暂不追高，等待回踩确认。",
                    ],
                }
            }
        }

        strategy = extract_strategy_payload(payload)

        self.assertEqual(
            strategy["decision_process"],
            [
                "技术面：价格站上 EMA21，支撑位 180。",
                "消息面：2026-04-25 新品催化，但 2026-04-26 监管风险仍需观察。",
                "综合：暂不追高，等待回踩确认。",
            ],
        )

    def test_extract_strategy_payload_falls_back_to_price_position(self) -> None:
        """When ATR stop is available, the fallback path remains usable.

        P0-4 follow-up: support-only fallback (no atr_stop_loss) is covered by
        ``test_extract_strategy_payload_blocks_breakout_eq_stop_fallback`` —
        that case must not produce ``ideal_buy == stop_loss``.
        """
        payload = {
            "report_language": "zh",
            "dashboard": {
                "data_perspective": {
                    "price_position": {
                        "current_price": "123.4567",
                        "support_level": "120.234",
                        "resistance_level": "130.987",
                        # P0-4 — independent ATR stop avoids the support-collapse.
                        "atr_stop_loss": "118.000",
                    }
                },
                "battle_plan": {
                    "sniper_points": {
                        "ideal_buy": "N/A",
                        "secondary_buy": "",
                        "stop_loss": "待补充",
                        "take_profit": None,
                    }
                },
            },
            "buy_reason": "等待回踩确认后再执行。",
        }

        strategy = extract_strategy_payload(payload)

        self.assertEqual(strategy["ideal_buy"], "120.23")
        self.assertEqual(strategy["secondary_buy"], "123.46")
        self.assertEqual(strategy["stop_loss"], "118.00")
        self.assertEqual(strategy["take_profit"], "130.99")
        self.assertIn("关键支撑位", strategy["ideal_buy_reason"])
        self.assertIn("当前价", strategy["secondary_buy_reason"])
        self.assertIn("118.00", strategy["position_strategy"]["risk_control"])

    def test_extract_strategy_payload_blocks_breakout_eq_stop_fallback(self) -> None:
        """P0-4 — when the only support data would make ideal_buy == stop_loss,
        the renderer must NOT fabricate matching levels; it must mark them as
        待补充 instead so users see a clear failure (not silent garbage).
        """
        payload = {
            "report_language": "zh",
            "dashboard": {
                "data_perspective": {
                    "price_position": {
                        "current_price": "478.1",
                        "support_level": "358.47",
                        "resistance_level": "525.15",
                        # No atr_stop_loss → previously ideal_buy and stop_loss
                        # both collapsed to support_level (358.47).
                    }
                },
                "battle_plan": {
                    "sniper_points": {
                        "ideal_buy": "N/A",
                        "secondary_buy": "",
                        "stop_loss": "待补充",
                        "take_profit": None,
                    }
                },
            },
        }

        strategy = extract_strategy_payload(payload)

        # Either both are placeholder, or they must differ.
        if strategy["ideal_buy"] not in (None, "", "—", "待补充") and strategy["stop_loss"] not in (None, "", "—", "待补充"):
            self.assertNotEqual(
                strategy["ideal_buy"],
                strategy["stop_loss"],
                "ideal_buy must not equal stop_loss when both are present",
            )


if __name__ == "__main__":
    unittest.main()
