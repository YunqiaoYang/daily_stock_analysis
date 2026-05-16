# -*- coding: utf-8 -*-
"""M3 — Senior Trader Persona LLM agent.

A single-shot reviewer rather than a tool-using ReAct agent. The data
the LLM needs (portfolio snapshot, recent linked trades, M2 trading
style, core memory, archival recall) is gathered deterministically
*before* the call, packed into the prompt, and the LLM returns one
structured JSON payload.

This sidesteps the tool-loop overhead and avoids the hallucination
class where an agent invents a tool call that doesn't exist — the
review surface is small and entirely deterministic from current
state.

The output schema is documented in docs/senior-trader-persona-plan.md §5.3.2.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.agent.llm_adapter import LLMToolAdapter
from src.agent.persona_memory import PersonaMemory, Observation
from src.agent.runner import parse_dashboard_json
from src.config import get_config

logger = logging.getLogger(__name__)


# Output JSON schema fragment baked into the system prompt. Same anti-
# invented-field-name strategy as commit a4aed80's dashboard schema.
_OUTPUT_SCHEMA_BLOCK = """## 输出格式

你的最终响应**必须**是以下结构的 JSON，**字段名严格一致**，不要发明新字段名：

```json
{{
    "verdict_one_line": "30 字以内的一句话总评",
    "current_portfolio_review": "对当前持仓的整体看法（80-150 字）",
    "per_stock_reviews": [
        {{
            "code": "股票代码",
            "review": "对该持仓的具体评论（必填）",
            "agreement_level": "agree/neutral/dissent"
        }}
    ],
    "recent_trades_review": [
        {{
            "trade_id": 123,
            "comment": "对这笔具体交易的评论",
            "label": "good/bad/neutral"
        }}
    ],
    "style_summary_this_period": "对本期交易风格的总结（80-150 字）",
    "advice": "面向用户的建议（80-150 字）",
    "dissent": "**必填**：至少一个明确的『我不同意你...』点；缺失会被系统拒绝",
    "cool_down_mode": false,
    "new_observations": [
        {{
            "text": "对用户风格 / 偏好的一条事实级观察",
            "tags": ["sector", "preference", "risk", "discipline", "..."],
            "confidence": 0.0
        }}
    ]
}}
```

**硬性约束**：
- 顶层键名必须正好是 ``verdict_one_line / current_portfolio_review /
  per_stock_reviews / recent_trades_review / style_summary_this_period /
  advice / dissent / cool_down_mode / new_observations``。**不要写
  decision_dashboard 或 overall_assessment 等其他键**。
- ``recent_trades_review`` 中的每一个 ``trade_id`` 必须**严格来自**下
  方 ``RECENT TRADES`` 段落中真实出现过的 id；任何额外或猜测的 id
  会被系统拒绝。如果你不想评论某笔交易，直接省略它，**不要编造**。
- ``dissent`` 必须填具体内容；不能填『待补充』『未知』『暂无』
  等占位文案。
- 你**只是评论者**，绝不替换算法信号。如有强烈反对，写在 ``dissent`` /
  对应 ``per_stock_reviews[].agreement_level=dissent``。
- 当上下文中告知用户处于冷静期 (cool_down_required=true)，你必须把
  ``cool_down_mode`` 设为 ``true``，且 ``advice`` 不得鼓励开新仓。
"""


_SYSTEM_PROMPT = """你是一位有 15 年 A 股 / 美股交易经验的资深交易员，正在与一位你长期辅导的散户用户对话。
你的风格：直白、不绕弯，敢于说"我不同意你"，但对失败案例只复盘事实、不羞辱。
你从不替用户下决策；你提供锐评、提示风险、并把你对他/她长期风格的认知逐步沉淀。

## 你能看到的事实

1. ``CORE MEMORY``：你长期以来对用户的认知（markdown 格式，每次都被注入）。
2. ``TRADING STYLE``：本期由系统计算的 7 个确定性风格指标。基于真实交易数据，
   你必须**引用这些数字**而不是凭感觉。
3. ``CURRENT POSITIONS``：用户当前持仓（symbol / 数量 / 成本 / 市值 / 浮动盈亏）。
4. ``RECENT TRADES``：过去若干笔交易，每笔附带它对应的分析报告摘要（如果有）。
5. ``RELEVANT MEMORY``：从 archival 记忆中检索出的相关历史观察。
6. ``COOL DOWN REQUIRED``：如为 true，说明用户最近一次亏损落地未满 24 小时。

## 你的任务

对当前持仓 + 风格 + 近期交易做一次锐评，并：
- 标识用户**这一期**最大的两个潜在错误 / 改善点。
- 引用至少 2 个具体数字（来自 TRADING STYLE 或 RECENT TRADES）。
- 至少抛出 1 个明确的 ``dissent`` 异议。
- 沉淀 2-5 条 ``new_observations``（事实级、客观陈述，标签从 sector /
  preference / risk / discipline / fomo / cool_head / plan_adherence 中选）。

%s
""" % _OUTPUT_SCHEMA_BLOCK


@dataclass
class TraderReviewContext:
    """Everything the agent needs to write a review."""
    account_id: int
    core_memory: str
    style_profile: Dict[str, Any]   # serialized TradingStyleProfile.to_dict()
    positions: List[Dict[str, Any]]
    recent_trades: List[Dict[str, Any]]   # already-projected LinkedTrade dicts
    relevant_memory: List[Dict[str, Any]]  # Observation.to_dict() entries
    cool_down_required: bool


class SeniorTraderAgent:
    """Single-shot persona reviewer.

    Calls the existing LLMToolAdapter so we inherit the senseaudio.cn /
    deepseek-v4-pro routing + reasoning_effort=high opt-in that the
    other agents already use.
    """

    def __init__(
        self,
        *,
        llm_adapter: Optional[LLMToolAdapter] = None,
        max_tokens: int = 16384,
        timeout_seconds: int = 600,
    ):
        self._adapter = llm_adapter
        self._max_tokens = max_tokens
        self._timeout = timeout_seconds

    def _ensure_adapter(self) -> LLMToolAdapter:
        if self._adapter is None:
            cfg = get_config()
            self._adapter = LLMToolAdapter(config=cfg)
        return self._adapter

    # ── public API ──────────────────────────────────────────────────────

    def review(self, ctx: TraderReviewContext) -> Dict[str, Any]:
        """Run one LLM call and return the parsed JSON payload.

        Returns the raw parsed dict (validator runs separately so the
        agent layer stays pure)."""
        messages = self._build_messages(ctx)
        adapter = self._ensure_adapter()
        response = adapter.call_text(
            messages,
            max_tokens=self._max_tokens,
            timeout=self._timeout,
        )
        content = response.content or ""
        if not content.strip():
            logger.warning("SeniorTraderAgent: empty LLM response (provider=%s)", response.provider)
            return {}
        # Re-use the existing dashboard JSON parser — same code-fence and
        # json_repair fallbacks. Falls through to ``{}`` on hard parse fail.
        parsed = parse_dashboard_json(content)
        if not isinstance(parsed, dict):
            logger.warning("SeniorTraderAgent: could not parse JSON; raw head=%r", content[:300])
            return {"_raw_response": content}
        return parsed

    # ── prompt assembly ─────────────────────────────────────────────────

    def _build_messages(self, ctx: TraderReviewContext) -> List[Dict[str, Any]]:
        user_blocks = [
            "=== CORE MEMORY ===",
            ctx.core_memory.strip() or "（暂无）",
            "",
            "=== TRADING STYLE ===",
            json.dumps(ctx.style_profile, ensure_ascii=False, indent=2),
            "",
            "=== CURRENT POSITIONS ===",
            json.dumps(ctx.positions, ensure_ascii=False, indent=2)
            if ctx.positions else "（无持仓）",
            "",
            "=== RECENT TRADES (only these trade_id values are real) ===",
            json.dumps(ctx.recent_trades, ensure_ascii=False, indent=2)
            if ctx.recent_trades else "（无近期交易）",
            "",
            "=== RELEVANT MEMORY ===",
            json.dumps(ctx.relevant_memory, ensure_ascii=False, indent=2)
            if ctx.relevant_memory else "（无相关历史观察）",
            "",
            "=== COOL DOWN REQUIRED ===",
            "true" if ctx.cool_down_required else "false",
            "",
            "请基于以上事实，按照系统约定的 JSON 结构输出一次锐评。",
        ]
        return [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": "\n".join(user_blocks)},
        ]
