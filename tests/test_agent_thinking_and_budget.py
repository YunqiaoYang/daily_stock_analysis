# -*- coding: utf-8 -*-
"""Tests covering agent LLM budget / reasoning-effort settings.

Two safety nets against report_20260516_0054 regression:
1. deepseek-v4-pro must opt into ``reasoning_effort: high`` so the gateway
   model thinks before emitting the dashboard JSON.
2. Fast-path dashboard calls must request ≥ 16K output tokens; the previous
   4096 cap silently truncated the schema tail and produced "决策未生成 ·
   请重跑" for 4/5 stocks.
"""

from __future__ import annotations

import re
import unittest

from src.agent.llm_adapter import (
    _OPT_IN_THINKING_MODELS,
    get_thinking_extra_body,
)


class TestThinkingExtraBody(unittest.TestCase):
    def test_deepseek_v4_pro_opts_in_with_high_reasoning_effort(self) -> None:
        payload = get_thinking_extra_body("deepseek-v4-pro")
        self.assertIsNotNone(payload, "deepseek-v4-pro must opt into thinking mode")
        assert payload is not None  # type narrowing
        self.assertEqual(payload.get("reasoning_effort"), "high")

    def test_deepseek_v4_pro_version_suffix_still_matches(self) -> None:
        # Future variants (e.g. deepseek-v4-pro-20260601) must keep the opt-in.
        payload = get_thinking_extra_body("deepseek-v4-pro-20260601")
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload.get("reasoning_effort"), "high")

    def test_opt_in_table_lists_deepseek_v4_pro(self) -> None:
        self.assertIn("deepseek-v4-pro", _OPT_IN_THINKING_MODELS)

    def test_unrelated_models_unaffected(self) -> None:
        self.assertIsNone(get_thinking_extra_body("gpt-5.5"))
        self.assertIsNone(get_thinking_extra_body("MiniMax-M2.7"))


class TestFastDashboardMaxTokens(unittest.TestCase):
    """Static guard: source files must request ≥ 16K tokens for dashboard mode.

    These tests are intentionally string-level so they catch regressions even
    when the change is buried in a refactor that wires through a helper.
    """

    def _read(self, path: str) -> str:
        with open(path, "r", encoding="utf-8") as fp:
            return fp.read()

    def test_orchestrator_fast_dashboard_uses_at_least_16k_tokens(self) -> None:
        source = self._read("src/agent/orchestrator.py")
        match = re.search(r"max_tokens\s*=\s*(\d+)\s*if\s*parse_dashboard", source)
        self.assertIsNotNone(match, "orchestrator dashboard max_tokens setting missing")
        assert match is not None
        self.assertGreaterEqual(
            int(match.group(1)),
            16384,
            "Dashboard mode must request ≥ 16K tokens (was 4096 in 2026-05-16 "
            "regression). Lower budgets truncate the schema tail and produce "
            "'决策未生成 · 请重跑' on multi-paragraph LLM outputs.",
        )

    def test_executor_fast_dashboard_uses_at_least_16k_tokens(self) -> None:
        source = self._read("src/agent/executor.py")
        match = re.search(r"max_tokens\s*=\s*(\d+)\s*if\s*parse_dashboard", source)
        self.assertIsNotNone(match, "executor dashboard max_tokens setting missing")
        assert match is not None
        self.assertGreaterEqual(int(match.group(1)), 16384)


class TestFastPathPromptCarriesSchema(unittest.TestCase):
    """The fast-path system prompts in orchestrator.py / executor.py must
    embed the explicit JSON schema. Without it, deepseek-v4-pro invents field
    names (e.g. ``decision_dashboard``) and the pipeline integrity check
    drops every required field — root cause of report_20260516_0216 (16/16
    failures).
    """

    def _read(self, path: str) -> str:
        with open(path, "r", encoding="utf-8") as fp:
            return fp.read()

    def test_orchestrator_fast_prompt_embeds_schema(self) -> None:
        src = self._read("src/agent/orchestrator.py")
        self.assertIn("DASHBOARD_JSON_SCHEMA_BLOCK", src)
        # Must reference both the zh and en blocks
        self.assertIn("DASHBOARD_JSON_SCHEMA_BLOCK_EN", src)

    def test_executor_fast_prompt_embeds_schema(self) -> None:
        src = self._read("src/agent/executor.py")
        self.assertIn("DASHBOARD_JSON_SCHEMA_BLOCK", src)

    def test_schema_block_warns_against_inventing_field_names(self) -> None:
        from src.agent.executor import (
            DASHBOARD_JSON_SCHEMA_BLOCK,
            DASHBOARD_JSON_SCHEMA_BLOCK_EN,
        )
        # zh
        self.assertIn("不要发明新字段名", DASHBOARD_JSON_SCHEMA_BLOCK)
        self.assertIn("decision_dashboard", DASHBOARD_JSON_SCHEMA_BLOCK)
        self.assertIn('"dashboard"', DASHBOARD_JSON_SCHEMA_BLOCK)
        # en
        self.assertIn("Do not invent", DASHBOARD_JSON_SCHEMA_BLOCK_EN)
        self.assertIn('"dashboard"', DASHBOARD_JSON_SCHEMA_BLOCK_EN)

    def test_orchestrator_runtime_prompt_includes_schema(self) -> None:
        # Light smoke at runtime: build the actual fast-path prompt for both
        # languages and assert ``dashboard`` schema is in there.
        from unittest.mock import MagicMock
        from src.agent.orchestrator import AgentOrchestrator

        orch = AgentOrchestrator.__new__(AgentOrchestrator)
        orch.skill_instructions = ""
        ctx = MagicMock()
        ctx.meta = {"report_language": "zh"}
        ctx.stock_code = "SNDK"

        prompt_zh = orch._build_fast_system_prompt(ctx, chat_mode=False)
        self.assertIn('"dashboard"', prompt_zh)
        self.assertIn("one_sentence", prompt_zh)
        self.assertIn("不要发明新字段名", prompt_zh)
        self.assertIn("analysis_summary", prompt_zh)

        ctx.meta = {"report_language": "en"}
        prompt_en = orch._build_fast_system_prompt(ctx, chat_mode=False)
        self.assertIn('"dashboard"', prompt_en)
        self.assertIn("one_sentence", prompt_en)


if __name__ == "__main__":
    unittest.main()
