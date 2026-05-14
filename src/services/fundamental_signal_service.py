# -*- coding: utf-8 -*-
"""基本面信号服务 — P2 (DSA 信号质量重构).

提供 valuation_zscore / earnings_surprise / revision_momentum / quality_score
四个结构化基本面信号字段，进入 SignalContext 喂给 SignalEngine。

设计原则:
- 字段追加不删改 (CLAUDE.md M5/M6 硬约束)
- fail-open: 数据缺失返回 all-None 的 FundamentalSignal，不抛异常、不阻断主分析
- 不直接做交易决策，只提供量化指标；决策权在 SignalEngine
- 数据源可外部注入；当前默认实现是占位/启发式，P3/P4 后再接真实财报数据源
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FundamentalSignal:
    """基本面结构化信号 — 不可变，所有字段 Optional 以便 fail-open."""

    code: str
    market: str

    # 估值分位数 (z-score: 负值=低估，正值=高估)
    valuation_zscore: Optional[float] = None

    # 最近一季 EPS surprise (%)，正值=超预期
    earnings_surprise: Optional[float] = None

    # 分析师盈利预测调整动量 (3 个月，正值=上调)
    revision_momentum: Optional[float] = None

    # 质量得分 (0-100；ROE、利润率、负债率综合)
    quality_score: Optional[float] = None

    # 数据可用性追踪
    source_notes: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return any(
            v is not None for v in (
                self.valuation_zscore,
                self.earnings_surprise,
                self.revision_momentum,
                self.quality_score,
            )
        )


class FundamentalSignalService:
    """基本面信号服务 — 配置门控，异常降级，不阻断主流程."""

    def __init__(self, config: Any = None, provider: Any = None):
        """
        Args:
            config: optional config object, expected to expose `enabled` (default True).
            provider: optional data provider with `.fetch(code, market) -> dict` returning
                the four raw fields. None → returns all-None signal (fail-open).
        """
        self.config = config
        self.provider = provider
        self._enabled = getattr(config, "enabled", True) if config else True

    def get_fundamental_signal(
        self, code: str, market: str = "cn"
    ) -> FundamentalSignal:
        """Main entry — never raises, always returns a FundamentalSignal."""
        if not self._enabled:
            return FundamentalSignal(code=code, market=market, source_notes="disabled")

        if self.provider is None:
            return FundamentalSignal(
                code=code, market=market, source_notes="no_provider"
            )

        try:
            raw = self.provider.fetch(code, market)
        except Exception:
            logger.warning(
                "FundamentalSignalService fetch failed for %s/%s — fail-open",
                code, market, exc_info=True,
            )
            return FundamentalSignal(
                code=code, market=market, source_notes="provider_error"
            )

        if not isinstance(raw, dict):
            return FundamentalSignal(
                code=code, market=market, source_notes="invalid_provider_output"
            )

        return self._coerce(code, market, raw)

    @staticmethod
    def _coerce(code: str, market: str, raw: Dict[str, Any]) -> FundamentalSignal:
        """Normalize provider dict into a FundamentalSignal (fail-open per field)."""
        def _opt_float(key: str) -> Optional[float]:
            v = raw.get(key)
            if v is None:
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        return FundamentalSignal(
            code=code,
            market=market,
            valuation_zscore=_opt_float("valuation_zscore"),
            earnings_surprise=_opt_float("earnings_surprise"),
            revision_momentum=_opt_float("revision_momentum"),
            quality_score=_opt_float("quality_score"),
            source_notes=str(raw.get("source_notes", "provider")),
        )
