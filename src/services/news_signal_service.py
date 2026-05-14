# -*- coding: utf-8 -*-
"""消息面信号服务 — P2 (DSA 信号质量重构).

提供 event_polarity / event_recency / catalyst_type 三个结构化消息面信号字段。
LLM 解析新闻原文得到结构化标签，这里只接受已结构化的输入，**不**走 prompt 注入。

设计原则:
- 字段追加不删改 (CLAUDE.md M5/M6 硬约束)
- fail-open: 数据缺失返回 all-None NewsSignal
- 结构化输出，**不要原文**（原文进 prompt 是历史方案，已被 GOAL 北极星 #5 禁止）
- 不直接做交易决策，只提供量化指标
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# Catalyst type enumeration — kept loose (str) for forward compatibility
CATALYST_TYPES = frozenset({
    "earnings",            # 业绩公告
    "guidance",            # 业绩指引调整
    "m_and_a",             # 并购重组
    "regulation",          # 监管 / 政策
    "macro",               # 宏观 / 利率 / 汇率
    "sector_rotation",     # 板块轮动
    "analyst_revision",    # 分析师评级调整
    "insider_action",      # 内部人交易
    "litigation",          # 诉讼 / 调查
    "product_launch",      # 产品发布
    "tech_breakthrough",   # 技术突破
    "unknown",
})


@dataclass(frozen=True)
class NewsSignal:
    """消息面结构化信号 — 不可变，所有字段 Optional 以便 fail-open."""

    code: str
    market: str

    # 事件极性 [-1.0, +1.0]：-1=极度利空，0=中性，+1=极度利好
    event_polarity: Optional[float] = None

    # 事件时近度 (天)：0=今天发生，30=一个月前；越近权重越高
    event_recency: Optional[float] = None

    # 催化剂类型 (见 CATALYST_TYPES)
    catalyst_type: Optional[str] = None

    # 数据可用性追踪
    source_notes: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return any(
            v is not None for v in (
                self.event_polarity,
                self.event_recency,
                self.catalyst_type,
            )
        )


class NewsSignalService:
    """消息面信号服务 — 配置门控，异常降级，不阻断主流程."""

    def __init__(self, config: Any = None, provider: Any = None):
        """
        Args:
            config: optional config object, expected to expose `enabled` (default True).
            provider: optional structured-news provider with
                `.fetch(code, market, as_of=None) -> List[dict]` returning a list of
                already-classified events. The service collapses the most relevant
                event into a single NewsSignal. None → all-None signal (fail-open).
        """
        self.config = config
        self.provider = provider
        self._enabled = getattr(config, "enabled", True) if config else True

    def get_news_signal(
        self,
        code: str,
        market: str = "cn",
        as_of: Optional[datetime] = None,
    ) -> NewsSignal:
        """Main entry — never raises, always returns a NewsSignal."""
        if not self._enabled:
            return NewsSignal(code=code, market=market, source_notes="disabled")

        if self.provider is None:
            return NewsSignal(code=code, market=market, source_notes="no_provider")

        try:
            events = self.provider.fetch(code, market, as_of=as_of)
        except Exception:
            logger.warning(
                "NewsSignalService fetch failed for %s/%s — fail-open",
                code, market, exc_info=True,
            )
            return NewsSignal(
                code=code, market=market, source_notes="provider_error"
            )

        if not events or not isinstance(events, list):
            return NewsSignal(
                code=code, market=market, source_notes="no_events"
            )

        return self._collapse_events(code, market, events, as_of or datetime.now())

    @staticmethod
    def _collapse_events(
        code: str,
        market: str,
        events: List[Dict[str, Any]],
        as_of: datetime,
    ) -> NewsSignal:
        """Pick the most material event and turn it into one NewsSignal.

        Material = max(|polarity| * recency_decay). Recency_decay halves every 14 days.
        """
        best: Optional[Dict[str, Any]] = None
        best_score = -1.0

        for ev in events:
            if not isinstance(ev, dict):
                continue
            pol = ev.get("polarity")
            ts = ev.get("timestamp")
            if pol is None:
                continue
            try:
                pol_f = float(pol)
            except (TypeError, ValueError):
                continue

            try:
                if isinstance(ts, datetime):
                    age = (as_of - ts).total_seconds() / 86400.0
                elif isinstance(ts, str):
                    age = (as_of - datetime.fromisoformat(ts)).total_seconds() / 86400.0
                else:
                    age = 30.0  # unknown → treat as one month old
            except (ValueError, TypeError):
                age = 30.0

            decay = 0.5 ** (max(age, 0) / 14.0)
            score = abs(pol_f) * decay
            if score > best_score:
                best_score = score
                best = {"polarity": pol_f, "age": age, "catalyst": ev.get("catalyst")}

        if best is None:
            return NewsSignal(code=code, market=market, source_notes="no_valid_events")

        catalyst = best.get("catalyst")
        if catalyst not in CATALYST_TYPES:
            catalyst = "unknown"

        return NewsSignal(
            code=code,
            market=market,
            event_polarity=round(best["polarity"], 3),
            event_recency=round(best["age"], 2),
            catalyst_type=catalyst,
            source_notes=f"selected_from_{len(events)}_events",
        )
