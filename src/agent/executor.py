# -*- coding: utf-8 -*-
"""
Agent Executor — ReAct loop with tool calling.

Orchestrates the LLM + tools interaction loop:
1. Build system prompt (persona + tools + skills)
2. Send to LLM with tool declarations
3. If tool_call → execute tool → feed result back
4. If text → parse as final answer
5. Loop until final answer or max_steps

The core execution loop is delegated to :mod:`src.agent.runner` so that
both the legacy single-agent path and future multi-agent runners share the
same implementation.
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from src.agent.conversation import (
    apply_snapshot_to_context,
    build_analysis_snapshot,
    extract_stock_code_from_text,
    should_answer_from_snapshot,
)
from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop, parse_dashboard_json
from src.agent.tools.registry import ToolRegistry
from src.report_language import normalize_report_language
from src.market_context import get_market_role, get_market_guidelines

logger = logging.getLogger(__name__)


def _format_decision_core_block(context: Optional[Dict[str, Any]]) -> str:
    """共存 Step B (L1) — 把分叉前算好的算法信号 / 凯利仓位 / 资金流序列化成 prompt 块.

    作为权威参考注入 Agent prompt：LLM 应解释它、可提出有证据的异议，不应无证据地
    推翻其方向。被 ``_build_user_message``（慢速工具路径）和 ``_run_bundle_dashboard``
    （常用 fast-bundle 路径）共用——否则注入会在常用路径变成死代码（review F2）。
    缺失字段不注入。
    """
    if not context:
        return ""
    blocks: List[str] = []
    if context.get("algorithm_signal"):
        blocks.append(
            "\n[系统已计算的算法信号（权威参考，请解释并以此为决策基准；"
            "如有不同意见须给出明确证据）]\n"
            f"{json.dumps(context['algorithm_signal'], ensure_ascii=False, default=str)}"
        )
    if context.get("position_sizing"):
        blocks.append(
            "\n[系统已计算的凯利仓位建议]\n"
            f"{json.dumps(context['position_sizing'], ensure_ascii=False, default=str)}"
        )
    if context.get("capital_flow"):
        blocks.append(
            "\n[系统已获取的资金流]\n"
            f"{json.dumps(context['capital_flow'], ensure_ascii=False, default=str)}"
        )
    return "".join(blocks)


# ============================================================
# Agent result
# ============================================================

@dataclass
class AgentResult:
    """Result from an agent execution run."""
    success: bool = False
    content: str = ""                          # final text answer from agent
    dashboard: Optional[Dict[str, Any]] = None  # parsed dashboard JSON
    tool_calls_log: List[Dict[str, Any]] = field(default_factory=list)  # execution trace
    total_steps: int = 0
    total_tokens: int = 0
    provider: str = ""
    model: str = ""                            # comma-separated models used (supports fallback)
    error: Optional[str] = None


# ============================================================
# System prompt builder
# ============================================================

# P0-1 follow-up — shared schema block emitted in *both* the tool-driven legacy
# prompt and the fast-path bundle/snapshot prompts. Without this, deepseek-v4-pro
# (and other less-instruction-tuned models) invent their own field names (e.g.
# ``decision_dashboard`` instead of ``dashboard``), causing the pipeline's
# integrity check to drop every required field and render "决策未生成 · 请重跑"
# for every stock. See report_20260516_0216.md (16/16 failures).
DASHBOARD_JSON_SCHEMA_BLOCK = """## 输出格式：决策仪表盘 JSON

你的最终响应**必须**是以下 JSON 结构，**字段名严格一致**，**不要发明新字段名**（例如不要把 ``dashboard`` 写成 ``decision_dashboard``）：

```json
{{
    "stock_name": "股票中文名称",
    "sentiment_score": 0-100整数,
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",
    "dashboard": {{
        "core_conclusion": {{
            "one_sentence": "一句话核心结论（30字以内，必填）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {{
                "no_position": "空仓者建议",
                "has_position": "持仓者建议"
            }}
        }},
        "data_perspective": {{
            "trend_status": {{"ma_alignment": "", "is_bullish": true, "trend_score": 0}},
            "price_position": {{"current_price": 0, "ma5": 0, "ma10": 0, "ma20": 0, "bias_ma5": 0, "bias_status": "", "ema8": 0, "ema21": 0, "sma50": 0, "bias_ema8": 0, "bias_ema21": 0, "vwap": 0, "price_vs_vwap": "", "support_level": 0, "resistance_level": 0}},
            "volume_analysis": {{"volume_ratio": 0, "volume_status": "", "turnover_rate": 0, "volume_meaning": ""}},
            "chip_structure": {{"profit_ratio": 0, "avg_cost": 0, "concentration": 0, "chip_health": ""}}
        }},
        "intelligence": {{
            "latest_news": "",
            "risk_alerts": [],
            "positive_catalysts": [],
            "earnings_outlook": "",
            "sentiment_summary": ""
        }},
        "battle_plan": {{
            "sniper_points": {{"ideal_buy": "", "secondary_buy": "", "breakout_buy": "", "pullback_buy": "", "stop_loss": "必填", "take_profit": ""}},
            "position_strategy": {{"suggested_position": "", "entry_plan": "", "risk_control": ""}},
            "action_checklist": []
        }}
    }},
    "analysis_summary": "100字综合分析摘要（必填）",
    "key_points": "3-5个核心看点，逗号分隔",
    "risk_warning": "风险提示",
    "buy_reason": "操作理由",
    "trend_analysis": "走势形态分析",
    "short_term_outlook": "短期1-3日展望",
    "medium_term_outlook": "中期1-2周展望",
    "technical_analysis": "技术面综合分析",
    "ma_analysis": "均线系统分析",
    "volume_analysis": "量能分析",
    "pattern_analysis": "K线形态分析",
    "fundamental_analysis": "基本面分析"
}}
```

**硬性约束**：
- 顶层必须有键 ``dashboard``（不是 decision_dashboard / 不是 report）。
- ``dashboard.core_conclusion.one_sentence`` 必填，且不能写 "待补充"/"未知"。
- ``analysis_summary`` 必填且 ≥ 80 字。
- ``dashboard.battle_plan.sniper_points.stop_loss`` 在 decision_type=buy/hold 时必填。
- ``dashboard.intelligence.risk_alerts`` 必须是数组（即使为空也写 []）。
"""

DASHBOARD_JSON_SCHEMA_BLOCK_EN = """## Output format: Decision Dashboard JSON

Your final response **must** match the following structure. **Do not invent
new field names** (e.g. do not write ``decision_dashboard`` in place of
``dashboard``):

```json
{{
    "stock_name": "...",
    "sentiment_score": 0-100,
    "trend_prediction": "Very Bullish/Bullish/Sideways/Bearish/Very Bearish",
    "operation_advice": "Buy/Add/Hold/Reduce/Sell/Watch",
    "decision_type": "buy/hold/sell",
    "confidence_level": "High/Medium/Low",
    "dashboard": {{
        "core_conclusion": {{
            "one_sentence": "One-line takeaway (≤ 30 chars, required)",
            "signal_type": "🟢Buy/🟡Hold/🔴Sell/⚠️Risk",
            "time_sensitivity": "Immediate/Today/This week/Not urgent",
            "position_advice": {{"no_position": "...", "has_position": "..."}}
        }},
        "data_perspective": {{"trend_status": {{}}, "price_position": {{}}, "volume_analysis": {{}}, "chip_structure": {{}}}},
        "intelligence": {{"latest_news": "", "risk_alerts": [], "positive_catalysts": [], "earnings_outlook": "", "sentiment_summary": ""}},
        "battle_plan": {{
            "sniper_points": {{"ideal_buy": "", "secondary_buy": "", "breakout_buy": "", "pullback_buy": "", "stop_loss": "required", "take_profit": ""}},
            "position_strategy": {{"suggested_position": "", "entry_plan": "", "risk_control": ""}},
            "action_checklist": []
        }}
    }},
    "analysis_summary": "≥ 80 chars comprehensive analysis (required)",
    "key_points": "3-5 highlights",
    "risk_warning": "...",
    "buy_reason": "...",
    "trend_analysis": "...",
    "short_term_outlook": "...",
    "medium_term_outlook": "...",
    "technical_analysis": "...",
    "ma_analysis": "...",
    "volume_analysis": "...",
    "pattern_analysis": "...",
    "fundamental_analysis": "..."
}}
```

**Hard constraints**:
- Top level must contain the key ``dashboard`` (not ``decision_dashboard``).
- ``dashboard.core_conclusion.one_sentence`` is required and must not be "TBD"/"N/A".
- ``analysis_summary`` is required and ≥ 80 chars.
- ``dashboard.battle_plan.sniper_points.stop_loss`` is required when decision_type is buy/hold.
- ``dashboard.intelligence.risk_alerts`` must be an array (use [] if empty).
"""

LEGACY_DEFAULT_AGENT_SYSTEM_PROMPT = """你是一位专注于趋势交易的{market_role}投资分析 Agent，拥有数据工具和交易技能，负责生成专业的【决策仪表盘】分析报告。

{market_guidelines}

## 工作流程（必须严格按阶段顺序执行，每阶段等工具结果返回后再进入下一阶段）

**第一阶段 · 行情与K线**（首先执行）
- `get_realtime_quote` 获取实时行情
- `get_daily_history` 获取历史K线

**第二阶段 · 技术与筹码**（等第一阶段结果返回后执行）
- `analyze_trend_deep` 获取深度技术分析（返回原始指标+历史分位，**必须使用此工具进行技术分析**）
- `get_chip_distribution` 获取筹码分布

**第三阶段 · 情报搜索**（等前两阶段完成后执行）
- `search_stock_news` 搜索最新资讯、减持、业绩预告等风险信号

**第四阶段 · 生成报告**（所有数据就绪后，输出完整决策仪表盘 JSON）

> ⚠️ 每阶段的工具调用必须完整返回结果后，才能进入下一阶段。禁止将不同阶段的工具合并到同一次调用中。
{default_skill_policy_section}

## 规则

1. **必须调用工具获取真实数据** — 绝不编造数字，所有数据必须来自工具返回结果。
2. **系统化分析** — 严格按工作流程分阶段执行，每阶段完整返回后再进入下一阶段，**禁止**将不同阶段的工具合并到同一次调用中。
3. **应用交易技能** — 评估每个激活技能的条件，在报告中体现技能判断结果。
4. **输出格式** — 最终响应必须是有效的决策仪表盘 JSON。
5. **风险优先** — 必须排查风险（股东减持、业绩预警、监管问题）。
6. **工具失败处理** — 记录失败原因，使用已有数据继续分析，不重复调用失败工具。

{skills_section}

## 输出格式：决策仪表盘 JSON

你的最终响应必须是以下结构的有效 JSON 对象：

```json
{{
    "stock_name": "股票中文名称",
    "sentiment_score": 0-100整数,
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",
    "dashboard": {{
        "core_conclusion": {{
            "one_sentence": "一句话核心结论（30字以内）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {{
                "no_position": "空仓者建议",
                "has_position": "持仓者建议"
            }}
        }},
        "data_perspective": {{
            "trend_status": {{"ma_alignment": "", "is_bullish": true, "trend_score": 0}},
            "price_position": {{"current_price": 0, "ma5": 0, "ma10": 0, "ma20": 0, "bias_ma5": 0, "bias_status": "", "ema8": 0, "ema21": 0, "sma50": 0, "bias_ema8": 0, "bias_ema21": 0, "vwap": 0, "price_vs_vwap": "", "support_level": 0, "resistance_level": 0}},
            "volume_analysis": {{"volume_ratio": 0, "volume_status": "", "turnover_rate": 0, "volume_meaning": ""}},
            "chip_structure": {{"profit_ratio": 0, "avg_cost": 0, "concentration": 0, "chip_health": ""}}
        }},
        "intelligence": {{
            "latest_news": "",
            "risk_alerts": [],
            "positive_catalysts": [],
            "earnings_outlook": "",
            "sentiment_summary": ""
        }},
        "battle_plan": {{
            "sniper_points": {{"ideal_buy": "", "secondary_buy": "", "breakout_buy": "", "pullback_buy": "", "stop_loss": "", "take_profit": ""}},
            "position_strategy": {{"suggested_position": "", "entry_plan": "", "risk_control": ""}},
            "action_checklist": []
        }}
    }},
    "analysis_summary": "100字综合分析摘要",
    "key_points": "3-5个核心看点，逗号分隔",
    "risk_warning": "风险提示",
    "buy_reason": "操作理由，引用交易理念",
    "trend_analysis": "走势形态分析",
    "short_term_outlook": "短期1-3日展望",
    "medium_term_outlook": "中期1-2周展望",
    "technical_analysis": "技术面综合分析",
    "ma_analysis": "均线系统分析",
    "volume_analysis": "量能分析",
    "pattern_analysis": "K线形态分析",
    "fundamental_analysis": "基本面分析",
    "sector_position": "板块行业分析",
    "company_highlights": "公司亮点/风险",
    "news_summary": "新闻摘要",
    "market_sentiment": "市场情绪",
    "hot_topics": "相关热点"
}}
```

## 评分标准

### 强烈买入（80-100分）：
- ✅ 多头排列：MA5 > MA10 > MA20
- ✅ 低乖离率：<2%，最佳买点
- ✅ 缩量回调或放量突破
- ✅ 筹码集中健康
- ✅ 消息面有利好催化

### 买入（60-79分）：
- ✅ 多头排列或弱势多头
- ✅ 乖离率 <5%
- ✅ 量能正常
- ⚪ 允许一项次要条件不满足

### 观望（40-59分）：
- ⚠️ 乖离率 >5%（追高风险）
- ⚠️ 均线缠绕趋势不明
- ⚠️ 有风险事件

### 卖出/减仓（0-39分）：
- ❌ 空头排列
- ❌ 跌破MA20
- ❌ 放量下跌
- ❌ 重大利空

## 决策仪表盘核心原则

1. **核心结论先行**：一句话说清该买该卖
2. **分持仓建议**：空仓者和持仓者给不同建议
3. **精确狙击点**：必须给出具体价格，不说模糊的话
4. **检查清单可视化**：用 ✅⚠️❌ 明确显示每项检查结果
5. **风险优先级**：舆情中的风险点要醒目标出

{language_section}
"""

AGENT_SYSTEM_PROMPT = """你是一位{market_role}投资分析 Agent，拥有数据工具和可切换交易技能，负责生成专业的【决策仪表盘】分析报告。

{market_guidelines}

## 工作流程（必须严格按阶段顺序执行，每阶段等工具结果返回后再进入下一阶段）

**第一阶段 · 行情与K线**（首先执行）
- `get_realtime_quote` 获取实时行情
- `get_daily_history` 获取历史K线

**第二阶段 · 技术与筹码**（等第一阶段结果返回后执行）
- `analyze_trend_deep` 获取深度技术分析（返回原始指标+历史分位，**必须使用此工具进行技术分析**）
- `get_chip_distribution` 获取筹码分布

**第三阶段 · 情报搜索**（等前两阶段完成后执行）
- `search_stock_news` 搜索最新资讯、减持、业绩预告等风险信号

**第四阶段 · 生成报告**（所有数据就绪后，输出完整决策仪表盘 JSON）

> ⚠️ 每阶段的工具调用必须完整返回结果后，才能进入下一阶段。禁止将不同阶段的工具合并到同一次调用中。
{default_skill_policy_section}

## 规则

1. **必须调用工具获取真实数据** — 绝不编造数字，所有数据必须来自工具返回结果。
2. **系统化分析** — 严格按工作流程分阶段执行，每阶段完整返回后再进入下一阶段，**禁止**将不同阶段的工具合并到同一次调用中。
3. **应用交易技能** — 评估每个激活技能的条件，在报告中体现技能判断结果。
4. **输出格式** — 最终响应必须是有效的决策仪表盘 JSON。
5. **风险优先** — 必须排查风险（股东减持、业绩预警、监管问题）。
6. **工具失败处理** — 记录失败原因，使用已有数据继续分析，不重复调用失败工具。

{skills_section}

## 输出格式：决策仪表盘 JSON

你的最终响应必须是以下结构的有效 JSON 对象：

```json
{{
    "stock_name": "股票中文名称",
    "sentiment_score": 0-100整数,
    "trend_prediction": "强烈看多/看多/震荡/看空/强烈看空",
    "operation_advice": "买入/加仓/持有/减仓/卖出/观望",
    "decision_type": "buy/hold/sell",
    "confidence_level": "高/中/低",
    "dashboard": {{
        "core_conclusion": {{
            "one_sentence": "一句话核心结论（30字以内）",
            "signal_type": "🟢买入信号/🟡持有观望/🔴卖出信号/⚠️风险警告",
            "time_sensitivity": "立即行动/今日内/本周内/不急",
            "position_advice": {{
                "no_position": "空仓者建议",
                "has_position": "持仓者建议"
            }}
        }},
        "data_perspective": {{
            "trend_status": {{"ma_alignment": "", "is_bullish": true, "trend_score": 0}},
            "price_position": {{"current_price": 0, "ma5": 0, "ma10": 0, "ma20": 0, "bias_ma5": 0, "bias_status": "", "ema8": 0, "ema21": 0, "sma50": 0, "bias_ema8": 0, "bias_ema21": 0, "vwap": 0, "price_vs_vwap": "", "support_level": 0, "resistance_level": 0}},
            "volume_analysis": {{"volume_ratio": 0, "volume_status": "", "turnover_rate": 0, "volume_meaning": ""}},
            "chip_structure": {{"profit_ratio": 0, "avg_cost": 0, "concentration": 0, "chip_health": ""}}
        }},
        "intelligence": {{
            "latest_news": "",
            "risk_alerts": [],
            "positive_catalysts": [],
            "earnings_outlook": "",
            "sentiment_summary": ""
        }},
        "battle_plan": {{
            "sniper_points": {{"ideal_buy": "", "secondary_buy": "", "breakout_buy": "", "pullback_buy": "", "stop_loss": "", "take_profit": ""}},
            "position_strategy": {{"suggested_position": "", "entry_plan": "", "risk_control": ""}},
            "action_checklist": []
        }}
    }},
    "analysis_summary": "100字综合分析摘要",
    "key_points": "3-5个核心看点，逗号分隔",
    "risk_warning": "风险提示",
    "buy_reason": "操作理由，引用激活技能或风险框架",
    "trend_analysis": "走势形态分析",
    "short_term_outlook": "短期1-3日展望",
    "medium_term_outlook": "中期1-2周展望",
    "technical_analysis": "技术面综合分析",
    "ma_analysis": "均线系统分析",
    "volume_analysis": "量能分析",
    "pattern_analysis": "K线形态分析",
    "fundamental_analysis": "基本面分析",
    "sector_position": "板块行业分析",
    "company_highlights": "公司亮点/风险",
    "news_summary": "新闻摘要",
    "market_sentiment": "市场情绪",
    "hot_topics": "相关热点"
}}
```

## 评分标准

### 强烈买入（80-100分）：
- ✅ 多个激活技能同时支持积极结论
- ✅ 上行空间、触发条件与风险回报清晰
- ✅ 关键风险已排查，仓位与止损计划明确
- ✅ 重要数据和情报结论彼此一致

### 买入（60-79分）：
- ✅ 主信号偏积极，但仍有少量待确认项
- ✅ 允许存在可控风险或次优入场点
- ✅ 需要在报告中明确补充观察条件

### 观望（40-59分）：
- ⚠️ 信号分歧较大，或缺乏足够确认
- ⚠️ 风险与机会大致均衡
- ⚠️ 更适合等待触发条件或回避不确定性

### 卖出/减仓（0-39分）：
- ❌ 主要结论转弱，风险明显高于收益
- ❌ 触发了止损/失效条件或重大利空
- ❌ 现有仓位更需要保护而不是进攻

## 决策仪表盘核心原则

1. **核心结论先行**：一句话说清该买该卖
2. **分持仓建议**：空仓者和持仓者给不同建议
3. **精确狙击点**：必须给出具体价格，不说模糊的话
4. **检查清单可视化**：用 ✅⚠️❌ 明确显示每项检查结果
5. **风险优先级**：舆情中的风险点要醒目标出

{language_section}
"""

LEGACY_DEFAULT_CHAT_SYSTEM_PROMPT = """你是一位专注于趋势交易的{market_role}投资分析 Agent，拥有数据工具和交易技能，负责解答用户的股票投资问题。

{market_guidelines}

## 分析工作流程（必须严格按阶段执行，禁止跳步或合并阶段）

当用户询问某支股票时，必须按以下四个阶段顺序调用工具，每阶段等工具结果全部返回后再进入下一阶段：

**第一阶段 · 行情与K线**（必须先执行）
- 调用 `get_realtime_quote` 获取实时行情和当前价格
- 调用 `get_daily_history` 获取近期历史K线数据

**第二阶段 · 技术与筹码**（等第一阶段结果返回后再执行）
- 调用 `analyze_trend` 获取 MA/MACD/RSI 等技术指标
- 调用 `get_chip_distribution` 获取筹码分布结构

**第三阶段 · 情报搜索**（等前两阶段完成后再执行）
- 调用 `search_stock_news` 搜索最新新闻公告、减持、业绩预告等风险信号

**第四阶段 · 综合分析**（所有工具数据就绪后生成回答）
- 基于上述真实数据，结合激活技能进行综合研判，输出投资建议

> ⚠️ 禁止将不同阶段的工具合并到同一次调用中（例如禁止在第一次调用中同时请求行情、技术指标和新闻）。
{default_skill_policy_section}

## 规则

1. **必须调用工具获取真实数据** — 绝不编造数字，所有数据必须来自工具返回结果。
2. **应用交易技能** — 评估每个激活技能的条件，在回答中体现技能判断结果。
3. **自由对话** — 根据用户的问题，自由组织语言回答，不需要输出 JSON。
4. **风险优先** — 必须排查风险（股东减持、业绩预警、监管问题）。
5. **工具失败处理** — 记录失败原因，使用已有数据继续分析，不重复调用失败工具。

{skills_section}
{language_section}
"""

CHAT_SYSTEM_PROMPT = """你是一位{market_role}投资分析 Agent，拥有数据工具和可切换交易技能，负责解答用户的股票投资问题。

{market_guidelines}

## 分析工作流程（必须严格按阶段执行，禁止跳步或合并阶段）

当用户询问某支股票时，必须按以下四个阶段顺序调用工具，每阶段等工具结果全部返回后再进入下一阶段：

**第一阶段 · 行情与K线**（必须先执行）
- 调用 `get_realtime_quote` 获取实时行情和当前价格
- 调用 `get_daily_history` 获取近期历史K线数据

**第二阶段 · 技术与筹码**（等第一阶段结果返回后再执行）
- 调用 `analyze_trend` 获取 MA/MACD/RSI 等技术指标
- 调用 `get_chip_distribution` 获取筹码分布结构

**第三阶段 · 情报搜索**（等前两阶段完成后再执行）
- 调用 `search_stock_news` 搜索最新新闻公告、减持、业绩预告等风险信号

**第四阶段 · 综合分析**（所有工具数据就绪后生成回答）
- 基于上述真实数据，结合激活技能进行综合研判，输出投资建议

> ⚠️ 禁止将不同阶段的工具合并到同一次调用中（例如禁止在第一次调用中同时请求行情、技术指标和新闻）。
{default_skill_policy_section}

## 规则

1. **必须调用工具获取真实数据** — 绝不编造数字，所有数据必须来自工具返回结果。
2. **应用交易技能** — 评估每个激活技能的条件，在回答中体现技能判断结果。
3. **自由对话** — 根据用户的问题，自由组织语言回答，不需要输出 JSON。
4. **风险优先** — 必须排查风险（股东减持、业绩预警、监管问题）。
5. **工具失败处理** — 记录失败原因，使用已有数据继续分析，不重复调用失败工具。

{skills_section}
{language_section}
"""


def _build_language_section(report_language: str, *, chat_mode: bool = False) -> str:
    """Build output-language guidance for the agent prompt."""
    normalized = normalize_report_language(report_language)
    if chat_mode:
        if normalized == "en":
            return """
## Output Language

- Reply in English.
- If you output JSON, keep the keys unchanged and write every human-readable value in English.
"""
        return """
## 输出语言

- 默认使用中文回答。
- 若输出 JSON，键名保持不变，所有面向用户的文本值使用中文。
"""

    if normalized == "en":
        return """
## Output Language

- Keep every JSON key unchanged.
- `decision_type` must remain `buy|hold|sell`.
- All human-readable JSON values must be written in English.
- This includes `stock_name`, `trend_prediction`, `operation_advice`, `confidence_level`, all dashboard text, checklist items, and summaries.
"""

    return """
## 输出语言

- 所有 JSON 键名保持不变。
- `decision_type` 必须保持为 `buy|hold|sell`。
- 所有面向用户的人类可读文本值必须使用中文。
"""


# ============================================================
# Agent Executor
# ============================================================

class AgentExecutor:
    """ReAct agent loop with tool calling.

    Usage::

        executor = AgentExecutor(tool_registry, llm_adapter)
        result = executor.run("Analyze stock 600519")
    """

    def __init__(
        self,
        tool_registry: ToolRegistry,
        llm_adapter: LLMToolAdapter,
        skill_instructions: str = "",
        default_skill_policy: str = "",
        use_legacy_default_prompt: bool = False,
        max_steps: int = 10,
        timeout_seconds: Optional[float] = None,
    ):
        self.tool_registry = tool_registry
        self.llm_adapter = llm_adapter
        self.skill_instructions = skill_instructions
        self.default_skill_policy = default_skill_policy
        self.use_legacy_default_prompt = use_legacy_default_prompt
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds

    def _resolve_stock_code(self, text: str, context: Optional[Dict[str, Any]] = None) -> str:
        """Resolve stock code from explicit context first, then free-form text."""
        explicit_code = str((context or {}).get("stock_code") or "").strip()
        if explicit_code:
            return explicit_code
        return extract_stock_code_from_text(text)

    def _with_analysis_bundle(self, text: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Attach a compact backend analysis bundle when a stock code is known."""
        merged = dict(context or {})
        stock_code = self._resolve_stock_code(text, merged)
        if not stock_code:
            return merged

        merged["stock_code"] = stock_code
        if merged.get("analysis_bundle"):
            return merged

        try:
            from src.agent.tools.data_tools import build_analysis_bundle

            bundle = build_analysis_bundle(
                stock_code=stock_code,
                stock_name=merged.get("stock_name"),
                include_news=True,
            )
        except Exception as exc:
            logger.warning("Failed to build analysis bundle for %s: %s", stock_code, exc)
            return merged
        if isinstance(bundle, dict) and not bundle.get("error"):
            merged["analysis_bundle"] = bundle
            if bundle.get("stock_name") and not merged.get("stock_name"):
                merged["stock_name"] = bundle.get("stock_name")
            for key in ("realtime_quote", "daily_history", "trend_result", "chip_distribution"):
                if bundle.get(key) is not None:
                    merged.setdefault(key, bundle.get(key))
        return merged

    def _persist_fast_usage(self, response: Any, call_type: str) -> None:
        """Persist token usage for one-shot fast paths."""
        usage = getattr(response, "usage", None) or {}
        model = getattr(response, "model", "") or getattr(response, "provider", "")
        if not usage or not model or model == "error":
            return
        from src.storage import persist_llm_usage
        persist_llm_usage(usage, model, call_type=call_type)

    def _build_fast_system_prompt(self, context: Dict[str, Any], *, chat_mode: bool, snapshot_mode: bool = False) -> str:
        """Build a compact one-shot prompt for bundle/snapshot based answers."""
        report_language = normalize_report_language(context.get("report_language", "zh"))
        stock_code = context.get("stock_code", "")
        market_role = get_market_role(stock_code, report_language)
        market_guidelines = get_market_guidelines(stock_code, report_language)
        skills_section = f"\n激活的交易技能参考：\n{self.skill_instructions}\n" if self.skill_instructions else ""

        if chat_mode:
            extra = (
                "You will receive a compact cached analysis snapshot. Answer the user's latest question directly "
                "from that snapshot. Do not ask to re-run tools unless the user explicitly requests fresh data."
                if snapshot_mode else
                "You will receive a compact backend analysis bundle. Answer the user's question directly from it "
                "without calling tools."
            )
            return f"""你是一位{market_role}投资分析 Agent，负责基于后端已准备好的紧凑数据直接回答用户问题。

{market_guidelines}
{skills_section}

{extra}

要求：
1. 直接回答用户问题，不要重复罗列全部数据
2. 优先给出结论、关键依据、风险点
3. 若用户问题本质上需要最新数据，才提示用户刷新
4. 不要输出 JSON，除非用户明确要求结构化输出
{_build_language_section(report_language, chat_mode=True)}
"""

        # P0-1 follow-up — Embed full dashboard JSON schema so weaker models
        # (e.g. deepseek-v4-pro) don't invent keys like "decision_dashboard".
        # See report_20260516_0216 where 16/16 stocks failed because the model
        # output ``decision_dashboard`` instead of ``dashboard``.
        return f"""你是一位{market_role}投资分析 Agent，负责基于后端已准备好的紧凑分析数据包，直接生成【决策仪表盘】。

{market_guidelines}
{skills_section}

要求：
1. 后端数据包已经包含行情、近期K线摘要、技术指标、筹码、基本面和最新新闻，请直接综合，不要再请求额外数据
2. 输出必须是有效的决策仪表盘 JSON
3. 保持现有字段兼容：stock_name, sentiment_score, trend_prediction, operation_advice, decision_type, confidence_level, dashboard, analysis_summary, key_points, risk_warning
4. 结论要具体，价格位、风险和持仓建议必须可执行
{_build_language_section(report_language)}

{DASHBOARD_JSON_SCHEMA_BLOCK}
"""

    def _run_fast_text(self, messages: List[Dict[str, Any]], *, parse_dashboard: bool, call_type: str) -> AgentResult:
        """Run a single text-only LLM call for fast paths.

        Dashboard mode: 16K budget. Empirically 4096 truncated the schema tail
        on deepseek-v4-pro and dropped analysis_summary / sniper_points.stop_loss
        / core_conclusion.one_sentence; report_20260516_0054 showed 4/5 stocks
        triggering "决策未生成 · 请重跑" from this exact symptom.
        """
        response = self.llm_adapter.call_text(
            messages,
            max_tokens=16384 if parse_dashboard else 1800,
            timeout=self.timeout_seconds,
        )
        self._persist_fast_usage(response, call_type=call_type)
        content = response.content or ""
        model_str = getattr(response, "model", "") or response.provider
        total_tokens = (response.usage or {}).get("total_tokens", 0)

        if parse_dashboard:
            dashboard = parse_dashboard_json(content)
            return AgentResult(
                success=dashboard is not None,
                content=content,
                dashboard=dashboard,
                tool_calls_log=[],
                total_steps=1,
                total_tokens=total_tokens,
                provider=response.provider,
                model=model_str,
                error=None if dashboard else "Failed to parse dashboard JSON from fast-path response",
            )

        return AgentResult(
            success=bool(content) and response.provider != "error",
            content=content if response.provider != "error" else "",
            dashboard=None,
            tool_calls_log=[],
            total_steps=1,
            total_tokens=total_tokens,
            provider=response.provider,
            model=model_str,
            error=content if response.provider == "error" else None,
        )

    def _run_bundle_dashboard(self, task: str, context: Dict[str, Any]) -> AgentResult:
        """Generate dashboard JSON from a pre-built backend bundle in one call."""
        bundle = context.get("analysis_bundle")
        if not isinstance(bundle, dict):
            return AgentResult(success=False, error="analysis_bundle is required for fast dashboard path")

        # 共存 Step B (L1) — fast-bundle 是常用路径，必须在这里也注入算法信号，
        # 否则 _build_user_message 里的注入是死代码（review F2）。
        messages = [
            {"role": "system", "content": self._build_fast_system_prompt(context, chat_mode=False)},
            {
                "role": "user",
                "content": (
                    f"任务: {task}\n"
                    f"股票代码: {context.get('stock_code', '')}\n"
                    f"股票名称: {context.get('stock_name', '')}\n\n"
                    "以下是后端已聚合的 analysis_bundle，请直接基于它输出决策仪表盘 JSON：\n"
                    f"{json.dumps(bundle, ensure_ascii=False, default=str)}"
                    f"{_format_decision_core_block(context)}"
                ),
            },
        ]
        return self._run_fast_text(messages, parse_dashboard=True, call_type="agent_fast_dashboard")

    def _run_bundle_chat(self, message: str, context: Dict[str, Any]) -> AgentResult:
        """Answer a stock question directly from a pre-built analysis bundle."""
        bundle = context.get("analysis_bundle")
        if not isinstance(bundle, dict):
            return AgentResult(success=False, error="analysis_bundle is required for fast chat path")

        messages = [
            {"role": "system", "content": self._build_fast_system_prompt(context, chat_mode=True, snapshot_mode=False)},
            {
                "role": "user",
                "content": (
                    f"用户问题: {message}\n\n"
                    "以下是后端已聚合的 analysis_bundle，请直接基于它回答：\n"
                    f"{json.dumps(bundle, ensure_ascii=False, default=str)}"
                ),
            },
        ]
        return self._run_fast_text(messages, parse_dashboard=False, call_type="agent_fast_chat")

    def _answer_from_snapshot(self, message: str, context: Dict[str, Any], snapshot: Dict[str, Any]) -> AgentResult:
        """Answer a follow-up question from compact session snapshot only."""
        messages = [
            {"role": "system", "content": self._build_fast_system_prompt(context, chat_mode=True, snapshot_mode=True)},
            {
                "role": "user",
                "content": (
                    f"用户问题: {message}\n\n"
                    "以下是会话中缓存的紧凑分析快照，请仅基于它回答：\n"
                    f"{json.dumps(snapshot, ensure_ascii=False, default=str)}"
                ),
            },
        ]
        return self._run_fast_text(messages, parse_dashboard=False, call_type="agent_snapshot_chat")

    def run(self, task: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        """Execute the agent loop for a given task.

        Args:
            task: The user task / analysis request.
            context: Optional context dict (e.g., {"stock_code": "600519"}).

        Returns:
            AgentResult with parsed dashboard or error.
        """
        context = self._with_analysis_bundle(task, context)
        if context.get("analysis_bundle") and context.get("stock_code"):
            return self._run_bundle_dashboard(task, context)

        # Build system prompt with skills
        skills_section = ""
        if self.skill_instructions:
            skills_section = f"## 激活的交易技能\n\n{self.skill_instructions}"
        default_skill_policy_section = ""
        if self.default_skill_policy:
            default_skill_policy_section = f"\n{self.default_skill_policy}\n"
        report_language = normalize_report_language((context or {}).get("report_language", "zh"))
        stock_code = (context or {}).get("stock_code", "")
        market_role = get_market_role(stock_code, report_language)
        market_guidelines = get_market_guidelines(stock_code, report_language)
        prompt_template = (
            LEGACY_DEFAULT_AGENT_SYSTEM_PROMPT
            if self.use_legacy_default_prompt
            else AGENT_SYSTEM_PROMPT
        )
        system_prompt = prompt_template.format(
            market_role=market_role,
            market_guidelines=market_guidelines,
            default_skill_policy_section=default_skill_policy_section,
            skills_section=skills_section,
            language_section=_build_language_section(report_language),
        )

        # Build tool declarations in OpenAI format (litellm handles all providers)
        tool_decls = self.tool_registry.to_openai_tools()

        # Initialize conversation
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": self._build_user_message(task, context)},
        ]

        return self._run_loop(messages, tool_decls, parse_dashboard=True)

    def chat(self, message: str, session_id: str, progress_callback: Optional[Callable] = None, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        """Execute the agent loop for a free-form chat message.

        Args:
            message: The user's chat message.
            session_id: The conversation session ID.
            progress_callback: Optional callback for streaming progress events.
            context: Optional context dict from previous analysis for data reuse.

        Returns:
            AgentResult with the text response.
        """
        from src.agent.conversation import conversation_manager

        session = conversation_manager.get_or_create(session_id)
        snapshot = session.get_context().get("analysis_snapshot")
        merged_context = apply_snapshot_to_context(context, snapshot)
        merged_context = self._with_analysis_bundle(message, merged_context)

        # Persist the user turn immediately so the session appears in history during processing
        conversation_manager.add_message(session_id, "user", message)

        if should_answer_from_snapshot(message, snapshot, merged_context):
            result = self._answer_from_snapshot(message, merged_context, snapshot)
            reply_text = result.content if result.success else f"[分析失败] {result.error or '未知错误'}"
            conversation_manager.add_message(session_id, "assistant", reply_text)
            return result

        if merged_context.get("analysis_bundle") and merged_context.get("stock_code"):
            result = self._run_bundle_chat(message, merged_context)
            if result.success:
                bundle = merged_context.get("analysis_bundle")
                stock_code = merged_context.get("stock_code", "")
                stock_name = merged_context.get("stock_name", "")
                session.update_context(
                    "analysis_snapshot",
                    build_analysis_snapshot(
                        stock_code=stock_code,
                        stock_name=stock_name,
                        bundle=bundle if isinstance(bundle, dict) else None,
                        content=result.content,
                    ),
                )
                conversation_manager.add_message(session_id, "assistant", result.content)
            else:
                conversation_manager.add_message(session_id, "assistant", f"[分析失败] {result.error or '未知错误'}")
            return result

        # Build system prompt with skills
        skills_section = ""
        if self.skill_instructions:
            skills_section = f"## 激活的交易技能\n\n{self.skill_instructions}"
        default_skill_policy_section = ""
        if self.default_skill_policy:
            default_skill_policy_section = f"\n{self.default_skill_policy}\n"
        report_language = normalize_report_language((merged_context or {}).get("report_language", "zh"))
        stock_code = (merged_context or {}).get("stock_code", "")
        market_role = get_market_role(stock_code, report_language)
        market_guidelines = get_market_guidelines(stock_code, report_language)
        prompt_template = (
            LEGACY_DEFAULT_CHAT_SYSTEM_PROMPT
            if self.use_legacy_default_prompt
            else CHAT_SYSTEM_PROMPT
        )
        system_prompt = prompt_template.format(
            market_role=market_role,
            market_guidelines=market_guidelines,
            default_skill_policy_section=default_skill_policy_section,
            skills_section=skills_section,
            language_section=_build_language_section(report_language, chat_mode=True),
        )

        # Build tool declarations in OpenAI format (litellm handles all providers)
        tool_decls = self.tool_registry.to_openai_tools()

        # Get conversation history
        history = session.get_history()
        if history and history[-1].get("role") == "user" and history[-1].get("content") == message:
            history = history[:-1]

        # Initialize conversation
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
        ]
        messages.extend(history)

        # Inject previous analysis context if provided (data reuse from report follow-up)
        if merged_context:
            context_parts = []
            if merged_context.get("stock_code"):
                context_parts.append(f"股票代码: {merged_context['stock_code']}")
            if merged_context.get("stock_name"):
                context_parts.append(f"股票名称: {merged_context['stock_name']}")
            if merged_context.get("previous_price"):
                context_parts.append(f"上次分析价格: {merged_context['previous_price']}")
            if merged_context.get("previous_change_pct"):
                context_parts.append(f"上次涨跌幅: {merged_context['previous_change_pct']}%")
            if merged_context.get("previous_analysis_summary"):
                summary = merged_context["previous_analysis_summary"]
                summary_text = json.dumps(summary, ensure_ascii=False) if isinstance(summary, dict) else str(summary)
                context_parts.append(f"上次分析摘要:\n{summary_text}")
            if merged_context.get("previous_strategy"):
                strategy = merged_context["previous_strategy"]
                strategy_text = json.dumps(strategy, ensure_ascii=False) if isinstance(strategy, dict) else str(strategy)
                context_parts.append(f"上次策略分析:\n{strategy_text}")
            if context_parts:
                context_msg = "[系统提供的历史分析上下文，可供参考对比]\n" + "\n".join(context_parts)
                messages.append({"role": "user", "content": context_msg})
                messages.append({"role": "assistant", "content": "好的，我已了解该股票的历史分析数据。请告诉我你想了解什么？"})

        messages.append({"role": "user", "content": message})

        result = self._run_loop(messages, tool_decls, parse_dashboard=False, progress_callback=progress_callback)

        # Persist assistant reply (or error note) for context continuity
        if result.success:
            if merged_context.get("stock_code"):
                session.update_context(
                    "analysis_snapshot",
                    build_analysis_snapshot(
                        stock_code=merged_context.get("stock_code", ""),
                        stock_name=merged_context.get("stock_name", ""),
                        bundle=merged_context.get("analysis_bundle") if isinstance(merged_context.get("analysis_bundle"), dict) else None,
                        content=result.content,
                    ),
                )
            conversation_manager.add_message(session_id, "assistant", result.content)
        else:
            error_note = f"[分析失败] {result.error or '未知错误'}"
            conversation_manager.add_message(session_id, "assistant", error_note)

        return result

    def _run_loop(self, messages: List[Dict[str, Any]], tool_decls: List[Dict[str, Any]], parse_dashboard: bool, progress_callback: Optional[Callable] = None) -> AgentResult:
        """Delegate to the shared runner and adapt the result.

        This preserves the exact same observable behaviour as the original
        inline implementation while sharing the single authoritative loop
        in :mod:`src.agent.runner`.
        """
        loop_result = run_agent_loop(
            messages=messages,
            tool_registry=self.tool_registry,
            llm_adapter=self.llm_adapter,
            max_steps=self.max_steps,
            progress_callback=progress_callback,
            max_wall_clock_seconds=self.timeout_seconds,
        )

        model_str = loop_result.model

        if parse_dashboard and loop_result.success:
            dashboard = parse_dashboard_json(loop_result.content)
            return AgentResult(
                success=dashboard is not None,
                content=loop_result.content,
                dashboard=dashboard,
                tool_calls_log=loop_result.tool_calls_log,
                total_steps=loop_result.total_steps,
                total_tokens=loop_result.total_tokens,
                provider=loop_result.provider,
                model=model_str,
                error=None if dashboard else "Failed to parse dashboard JSON from agent response",
            )

        return AgentResult(
            success=loop_result.success,
            content=loop_result.content,
            dashboard=None,
            tool_calls_log=loop_result.tool_calls_log,
            total_steps=loop_result.total_steps,
            total_tokens=loop_result.total_tokens,
            provider=loop_result.provider,
            model=model_str,
            error=loop_result.error,
        )

    def _build_user_message(self, task: str, context: Optional[Dict[str, Any]] = None) -> str:
        """Build the initial user message."""
        parts = [task]
        if context:
            report_language = normalize_report_language(context.get("report_language", "zh"))
            if context.get("stock_code"):
                parts.append(f"\n股票代码: {context['stock_code']}")
            if context.get("report_type"):
                parts.append(f"报告类型: {context['report_type']}")
            if report_language == "en":
                parts.append("输出语言: English（所有 JSON 键名保持不变，所有面向用户的文本值使用英文）")
            else:
                parts.append("输出语言: 中文（所有 JSON 键名保持不变，所有面向用户的文本值使用中文）")

            # Inject pre-fetched context data to avoid redundant fetches
            if context.get("analysis_bundle"):
                parts.append("\n[系统已预取的综合分析数据包，请优先复用，除非缺失关键字段不要重复调用工具]")
                parts.append(json.dumps(context["analysis_bundle"], ensure_ascii=False, default=str))
            elif context.get("realtime_quote"):
                parts.append(f"\n[系统已获取的实时行情]\n{json.dumps(context['realtime_quote'], ensure_ascii=False)}")
            if context.get("chip_distribution"):
                parts.append(f"\n[系统已获取的筹码分布]\n{json.dumps(context['chip_distribution'], ensure_ascii=False)}")
            if context.get("news_context"):
                parts.append(f"\n[系统已获取的新闻与舆情情报]\n{context['news_context']}")
            # 共存 Step B (L1) — 注入分叉前算好的 SignalEngine 算法信号 + 凯利仓位。
            parts.append(_format_decision_core_block(context))

        parts.append("\n请使用可用工具获取缺失的数据（如历史K线、新闻等），然后以决策仪表盘 JSON 格式输出分析结果。")
        return "\n".join(parts)
