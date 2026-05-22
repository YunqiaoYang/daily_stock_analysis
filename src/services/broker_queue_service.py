# -*- coding: utf-8 -*-
"""经纪队列信号服务 — P0 broker queue Phase 1.

接通富途 (Futu) 经纪队列 (BROKER) 接口，把大行席位明细聚合成买卖盘失衡信号，
补充技术指标无法覆盖的微观结构资金面信息。

**口径说明（重要）**：富途 BROKER 接口只返回经纪商**席位明细**
（broker_id / broker_name / broker_pos 等），**不返回成交量**。因此本服务
聚合的 ``bid_qty_total`` / ``ask_qty_total`` 是**席位数 / 挂单笔数**，而非成交量。
失衡 ``imbalance`` 因此是**席位数失衡 proxy**（seat-count imbalance），**不是
成交量失衡**。下面的 ``_SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD`` 是保守经验阈值，
**并非按成交量校准**，与 ``stock_analyzer`` 的成交量失衡阈值**口径不同**；待实盘
席位数据回测后再校准。薄盘（买卖席位合计过少）时单席位变动即可越过阈值产生假信号，
故另设 ``_MIN_SEATS_FOR_SIGNAL`` 最小席位门槛，门槛以下强制 NEUTRAL、不出方向。

**分市场可用性**：富途 BROKER 只在 HK 有 LV2 实时；US 为延迟数据；CN 不支持。
本服务按市场门控，CN 直接跳过不调用 fetcher。

设计风格对齐 ``src/services/capital_flow_service.py``：frozen dataclass +
Optional 字段 + source_notes 追踪 + 配置门控 + 数据源失败 fail-soft 返回空对象，
绝不把异常抛给调用方。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.market_context import detect_market

logger = logging.getLogger(__name__)

# 席位数失衡阈值（seat-count imbalance proxy）。
# 注意：富途 BROKER 仅返席位明细不返成交量，本失衡按席位/挂单笔数计；以下阈值是
# 保守经验值，**非成交量校准**，与 stock_analyzer 的成交量失衡阈值口径不同，待实盘
# 席位数据回测后再校准（详见模块 docstring「口径说明」）。
_SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD = 0.3
_SEAT_IMBALANCE_THRESHOLD = 0.1

# 最小席位门槛：买卖席位合计低于此值视为薄盘，失衡不可靠（单席位变动即可越过 0.3），
# 强制 NEUTRAL、不产出方向，避免如 4 vs 2(=6 席位, 失衡 0.33) 这类薄盘误触机构买入。
# 取 8：在 0.3 机构阈值下，8 席位最小越阈组合需 6 vs 2(=0.5) 这类明显倾斜，而非
# 单席位边际。值为保守经验门槛，待实盘席位数据回测后再校准。
_MIN_SEATS_FOR_SIGNAL = 8


@dataclass(frozen=True)
class BrokerQueueSignal:
    """经纪队列聚合信号。不可变；字段 Optional，缺数据时降级为空对象。

    聚合量为**席位数 / 挂单笔数**（富途 BROKER 不返成交量）。
    """

    code: str
    market: str
    bid_qty_total: Optional[float] = None
    ask_qty_total: Optional[float] = None
    imbalance: Optional[float] = None
    broker_status: Optional[str] = None
    source_notes: tuple[str, ...] = ()

    @property
    def is_available(self) -> bool:
        """是否拿到了有效聚合量（有 source_notes 且买卖盘合计 > 0）。"""
        if not self.source_notes:
            return False
        bid = self.bid_qty_total or 0
        ask = self.ask_qty_total or 0
        return (bid + ask) > 0

    def as_dict(self) -> Dict[str, Any]:
        """供 SignalEngine 规则 / SignalContext.broker_queue 槽位读取的 dict 形状。"""
        return {
            "bid_qty_total": self.bid_qty_total,
            "ask_qty_total": self.ask_qty_total,
            "imbalance": self.imbalance,
            "broker_status": self.broker_status,
        }


class BrokerQueueService:
    """经纪队列服务 — 配置门控、分市场门控、异常降级、不阻断主流程。"""

    def __init__(self, fetcher_manager: Optional[Any] = None, enabled: bool = True) -> None:
        """初始化。

        Args:
            fetcher_manager: 提供 ``get_broker_queue(code) -> Optional[dict]`` 的管理器。
                可注入以便测试 mock；Phase 2 会实现真实 manager 方法。
            enabled: 功能开关。配置接线留给 Phase 5，这里先用构造参数接收。
        """
        self.fetcher_manager = fetcher_manager
        self._enabled = enabled

    @property
    def enabled(self) -> bool:
        return self._enabled

    # ── public API ───────────────────────────────────────────────────────

    def get_broker_queue_signal(
        self, code: str, market: Optional[str] = None
    ) -> BrokerQueueSignal:
        """获取经纪队列信号。任何失败都降级返回空对象，绝不抛异常到调用方。

        Args:
            code: 股票代码。
            market: 市场口径 ``cn`` / ``hk`` / ``us``；为 None 时用 detect_market 推断。

        Returns:
            BrokerQueueSignal（可能为空对象，通过 source_notes / is_available 判断）。
        """
        resolved_market = market or detect_market(code)

        if not self._enabled:
            return self._empty(code, resolved_market, ("disabled",))

        # 分市场门控：CN 不支持 BROKER，直接跳过，不调 fetcher、不抛
        if resolved_market == "cn":
            return self._empty(code, resolved_market, ("cn_unsupported",))

        market_note = "us_delayed" if resolved_market == "us" else "hk_lv2"

        if self.fetcher_manager is None:
            logger.debug("[BrokerQueue] %s 无 fetcher_manager，降级为空信号", code)
            return self._empty(code, resolved_market, ("opend_unavailable", market_note))

        try:
            raw = self.fetcher_manager.get_broker_queue(code)
        except Exception:  # noqa: BLE001 — fail-soft，记录后降级
            logger.warning("[BrokerQueue] %s 获取经纪队列异常", code, exc_info=True)
            return self._empty(code, resolved_market, ("error", market_note))

        if not raw:
            logger.debug("[BrokerQueue] %s fetcher 返回空，OpenD 不可用或未授权", code)
            return self._empty(code, resolved_market, ("opend_unavailable", market_note))

        return self._build_signal(code, resolved_market, raw, market_note)

    # ── private ──────────────────────────────────────────────────────────

    def _build_signal(
        self, code: str, market: str, raw: Dict[str, Any], market_note: str
    ) -> BrokerQueueSignal:
        """把 raw 经纪队列 dict 聚合成信号对象。

        薄盘保护：当买卖席位合计 < ``_MIN_SEATS_FOR_SIGNAL`` 时，失衡（席位数 proxy）
        不可靠（单席位变动即可越过阈值），强制 ``broker_status="NEUTRAL"`` 且
        ``imbalance=None``，不向决策核输出方向；席位总量仍保留供监测。
        """
        bid_total = self._count_seats(raw.get("bid_brokers"))
        ask_total = self._count_seats(raw.get("ask_brokers"))

        denom = bid_total + ask_total
        if denom < _MIN_SEATS_FOR_SIGNAL:
            # 薄盘：保留席位总量（is_available 仍可为 True），但不出方向。
            if 0 < denom < _MIN_SEATS_FOR_SIGNAL:
                logger.debug(
                    "[BrokerQueue] %s 薄盘 seats=%d < %d，失衡不可靠，强制 NEUTRAL",
                    code, denom, _MIN_SEATS_FOR_SIGNAL,
                )
            imbalance: Optional[float] = None
            broker_status = "NEUTRAL"
        else:
            imbalance = (bid_total - ask_total) / denom
            broker_status = self._classify(imbalance)

        return BrokerQueueSignal(
            code=code,
            market=market,
            bid_qty_total=float(bid_total),
            ask_qty_total=float(ask_total),
            imbalance=imbalance,
            broker_status=broker_status,
            source_notes=(market_note,),
        )

    @staticmethod
    def _count_seats(brokers: Optional[List[Any]]) -> int:
        """聚合席位数 / 挂单笔数。

        富途 BROKER 不返成交量，故每条 record 计为 1 个席位；
        缺字段同样按计数 1 处理；空列表 → 0。
        """
        if not brokers:
            return 0
        try:
            return sum(1 for _ in brokers)
        except TypeError:
            return 0

    @staticmethod
    def _classify(imbalance: float) -> str:
        """按席位数失衡 proxy 阈值分类经纪队列状态。

        阈值为保守经验值（非成交量校准），与 stock_analyzer 成交量口径不同。
        """
        if imbalance > _SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD:
            return "INSTITUTIONAL_BUY"
        if imbalance < -_SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD:
            return "INSTITUTIONAL_SELL"
        if imbalance > _SEAT_IMBALANCE_THRESHOLD:
            return "IMBALANCE_BUY"
        if imbalance < -_SEAT_IMBALANCE_THRESHOLD:
            return "IMBALANCE_SELL"
        return "NEUTRAL"

    @staticmethod
    def _empty(code: str, market: str, source_notes: tuple[str, ...]) -> BrokerQueueSignal:
        """构造空降级信号。"""
        return BrokerQueueSignal(code=code, market=market, source_notes=source_notes)
