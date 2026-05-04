# -*- coding: utf-8 -*-
"""Regression tests for AgentOrchestrator sniper point fallbacks."""

import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from src.agent.orchestrator import AgentOrchestrator
from src.agent.protocols import AgentContext, AgentOpinion


class TestAgentOrchestratorSniperFallback(unittest.TestCase):
    def test_secondary_buy_does_not_duplicate_ideal_buy(self):
        orch = AgentOrchestrator(
            tool_registry=MagicMock(),
            llm_adapter=MagicMock(),
        )
        ctx = AgentContext(query="test", stock_code="301308", stock_name="江波龙")

        payload = {
            "decision_type": "buy",
            "analysis_summary": "趋势仍强，等待回踩。",
            "dashboard": {
                "key_levels": {
                    "support": 301.61,
                    "stop_loss": 295.0,
                    "resistance": 340.44,
                }
            },
        }

        normalized = orch._normalize_dashboard_payload(payload, ctx)

        self.assertIsNotNone(normalized)
        sniper = normalized["dashboard"]["battle_plan"]["sniper_points"]
        self.assertEqual(sniper["ideal_buy"], 301.61)
        self.assertEqual(sniper["secondary_buy"], "N/A")

    def test_secondary_buy_numeric_string_does_not_duplicate_ideal_buy(self):
        orch = AgentOrchestrator(
            tool_registry=MagicMock(),
            llm_adapter=MagicMock(),
        )
        ctx = AgentContext(query="test", stock_code="301308", stock_name="江波龙")

        payload = {
            "decision_type": "buy",
            "analysis_summary": "趋势仍强，等待回踩。",
            "dashboard": {
                "battle_plan": {
                    "sniper_points": {
                        "secondary_buy": "301.61",
                    }
                },
                "key_levels": {
                    "support": 301.61,
                    "stop_loss": 295.0,
                    "resistance": 340.44,
                },
            },
        }

        normalized = orch._normalize_dashboard_payload(payload, ctx)

        self.assertIsNotNone(normalized)
        sniper = normalized["dashboard"]["battle_plan"]["sniper_points"]
        self.assertEqual(sniper["ideal_buy"], 301.61)
        self.assertEqual(sniper["secondary_buy"], "N/A")

    def test_normalized_dashboard_exposes_technical_and_news_decision_process(self):
        orch = AgentOrchestrator(
            tool_registry=MagicMock(),
            llm_adapter=MagicMock(),
        )
        ctx = AgentContext(query="test", stock_code="AAPL", stock_name="Apple")
        ctx.meta["report_language"] = "zh"
        ctx.add_opinion(
            AgentOpinion(
                agent_name="technical",
                signal="buy",
                confidence=0.72,
                reasoning="价格站上 EMA21，量能温和放大。",
                key_levels={"support": 180.0, "resistance": 195.0, "stop_loss": 176.0},
            )
        )
        ctx.add_opinion(
            AgentOpinion(
                agent_name="intel",
                signal="hold",
                confidence=0.62,
                reasoning="新品发布形成催化，但监管调查仍需观察。",
                raw_data={
                    "risk_alerts": ["2026-04-26 监管调查仍未落地"],
                    "positive_catalysts": ["2026-04-25 AI 产品路线图发布"],
                },
            )
        )

        payload = {
            "decision_type": "hold",
            "analysis_summary": "技术偏强但消息面有约束，等待确认。",
            "dashboard": {"battle_plan": {"sniper_points": {}}},
        }

        normalized = orch._normalize_dashboard_payload(payload, ctx)

        self.assertIsNotNone(normalized)
        process = normalized["dashboard"]["battle_plan"]["decision_process"]
        self.assertTrue(any("技术面" in item for item in process))
        self.assertTrue(any("消息面" in item for item in process))
        self.assertTrue(any("监管调查" in item for item in process))


if __name__ == "__main__":
    unittest.main()
