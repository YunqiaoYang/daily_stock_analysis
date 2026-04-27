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


if __name__ == "__main__":
    unittest.main()
