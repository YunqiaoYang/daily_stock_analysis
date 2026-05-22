# -*- coding: utf-8 -*-
"""资金流与微观结构数据服务 — T-020.

提供北向资金、主力资金流、板块轮动等数据，补充技术指标无法覆盖的资金面信息。
数据源失败时降级不阻断主分析流程。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_CACHE_TTL_DEFAULT = 120


@dataclass(frozen=True)
class CapitalFlow:
    """个股资金流数据结构。所有字段 Optional，部分数据源失败不影响其他字段。"""

    code: str
    market: str
    # 北向资金（A股/港股通标的）
    north_bound_flow_5d: Optional[float] = None
    north_bound_holding_pct: Optional[float] = None
    north_bound_holding_change_5d: Optional[float] = None
    # 主力资金（A股）
    main_force_net_flow_5d: Optional[float] = None
    main_force_direction: Optional[str] = None
    # 大单成交
    large_order_ratio_5d: Optional[float] = None
    # 板块轮动
    sector_rotation_signal: Optional[str] = None
    sector_fund_flow_rank: Optional[int] = None
    sector_fund_flow_total: Optional[int] = None
    # 数据来源追踪
    source_notes: list[str] = field(default_factory=list)

    @property
    def is_available(self) -> bool:
        return bool(self.source_notes)

    def as_dict(self) -> Dict[str, Any]:
        """供 SignalEngine 规则 / SignalContext.capital_flow 槽位读取的 dict 形状.

        仅暴露规则要读的资金面字段（append-only：不删改 dataclass 字段）。
        """
        return {
            "main_force_direction": self.main_force_direction,
            "main_force_net_flow_5d": self.main_force_net_flow_5d,
            "north_bound_flow_5d": self.north_bound_flow_5d,
            "large_order_ratio_5d": self.large_order_ratio_5d,
            "sector_rotation_signal": self.sector_rotation_signal,
        }


class CapitalFlowService:
    """资金流数据服务 — 配置门控，异常降级，不阻断主流程."""

    def __init__(self, config=None):
        self.config = config
        self._enabled = getattr(config, "enabled", True) if config else True
        self._cache_ttl = getattr(config, "cache_ttl", _CACHE_TTL_DEFAULT) if config else _CACHE_TTL_DEFAULT
        self._north_bound_lookback = getattr(config, "north_bound_lookback", 5) if config else 5
        self._main_force_lookback = getattr(config, "main_force_lookback", 5) if config else 5
        self._sector_rotation = getattr(config, "sector_rotation", True) if config else True
        self._cache: Dict[str, tuple[float, CapitalFlow]] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    # ── public API ───────────────────────────────────────────────────────

    def get_capital_flow(self, code: str, market: str, days: int = 5) -> CapitalFlow:
        """获取个股资金流数据，数据源失败时降级返回部分字段."""
        import time

        if not self._enabled:
            return CapitalFlow(code=code, market=market)

        cache_key = f"{code}:{market}:{days}"
        cached = self._cache.get(cache_key)
        if cached:
            ts, cf = cached
            if time.time() - ts < self._cache_ttl:
                return cf

        flow = CapitalFlow(code=code, market=market)

        if market == "cn":
            flow = self._fetch_cn_flow(flow, code, days)
        elif market == "hk":
            flow = self._fetch_hk_flow(flow, code, days)
        elif market == "us":
            flow = self._fetch_us_flow(flow, code, days)

        self._cache[cache_key] = (time.time(), flow)
        return flow

    def get_sector_rotation(self, market: str, lookback_days: int = 20) -> Dict[str, str]:
        """获取板块轮动信号字典，如 {"technology": "accelerating_in", "finance": "accelerating_out"}."""
        if not self._sector_rotation:
            return {}
        try:
            return self._compute_sector_rotation(market, lookback_days)
        except Exception:
            logger.warning("板块轮动计算失败", exc_info=True)
            return {}

    # ── private: A股 ─────────────────────────────────────────────────────

    def _fetch_cn_flow(self, flow: CapitalFlow, code: str, days: int) -> CapitalFlow:
        source_notes: list[str] = []
        kwargs: Dict[str, Any] = {"code": code, "market": "cn"}

        # 北向资金
        nb_result = self._fetch_north_bound(code, days)
        if nb_result:
            source_notes.append("north_bound")
            kwargs.update(nb_result)

        # 主力资金
        mf_result = self._fetch_main_force(code, days)
        if mf_result:
            source_notes.append("main_force")
            kwargs.update(mf_result)

        return CapitalFlow(**{**flow.__dict__, "source_notes": source_notes, **kwargs})

    def _fetch_north_bound(self, code: str, days: int) -> Optional[Dict[str, Any]]:
        """获取北向资金个股数据 via akshare."""
        try:
            import akshare as ak

            df = ak.stock_hsgt_individual_detail_em(symbol=code)
            if df is None or df.empty:
                logger.debug("北向资金数据为空: %s", code)
                return None

            recent = df.tail(days)
            if recent.empty:
                return None

            net_flow = recent["ggt_ss"].sum() + recent["ggt_sz"].sum()
            net_flow_yi = round(float(net_flow) / 1e8, 2) if net_flow else None

            holding_pct = None
            holding_change = None
            if "hold_ratio" in recent.columns:
                ratios = recent["hold_ratio"].dropna()
                if len(ratios) >= 2:
                    holding_pct = round(float(ratios.iloc[-1]), 2)
                    holding_change = round(float(ratios.iloc[-1] - ratios.iloc[0]), 2)
                elif len(ratios) == 1:
                    holding_pct = round(float(ratios.iloc[-1]), 2)

            return {
                "north_bound_flow_5d": net_flow_yi,
                "north_bound_holding_pct": holding_pct,
                "north_bound_holding_change_5d": holding_change,
            }
        except ImportError:
            logger.debug("akshare 未安装，跳过北向资金")
            return None
        except Exception:
            logger.warning("北向资金获取失败: %s", code, exc_info=True)
            return None

    def _fetch_main_force(self, code: str, days: int) -> Optional[Dict[str, Any]]:
        """获取主力资金流向 via akshare."""
        try:
            import akshare as ak

            df = ak.stock_individual_fund_flow(stock=code, market="sh")
        except Exception:
            try:
                import akshare as ak
                df = ak.stock_individual_fund_flow(stock=code, market="sz")
            except Exception:
                logger.debug("主力资金获取失败: %s", code)
                return None

        try:
            if df is None or df.empty:
                return None

            recent = df.tail(days)
            if recent.empty:
                return None

            net_flow_sum = recent["主力净流入-净额"].sum() if "主力净流入-净额" in recent.columns else 0
            net_flow = round(float(net_flow_sum) / 10000, 2) if net_flow_sum else None

            direction = "balanced"
            if net_flow and net_flow > 0:
                direction = "inflow"
            elif net_flow and net_flow < 0:
                direction = "outflow"

            large_ratio = None
            if "超大单净流入-净额" in recent.columns and "大单净流入-净额" in recent.columns:
                total_large = recent["超大单净流入-净额"].sum() + recent["大单净流入-净额"].sum()
                total_all = abs(recent["主力净流入-净额"].sum()) if "主力净流入-净额" in recent.columns else 0
                if total_all > 0:
                    large_ratio = round(float(abs(total_large) / total_all * 100), 1)

            return {
                "main_force_net_flow_5d": net_flow,
                "main_force_direction": direction,
                "large_order_ratio_5d": large_ratio,
            }
        except Exception:
            logger.warning("主力资金解析失败: %s", code, exc_info=True)
            return None

    # ── private: 港股 ─────────────────────────────────────────────────────

    def _fetch_hk_flow(self, flow: CapitalFlow, code: str, days: int) -> CapitalFlow:
        """港股资金流 — 通过港股通资金数据."""
        source_notes: list[str] = []
        kwargs: Dict[str, Any] = {"code": code, "market": "hk"}

        try:
            import akshare as ak

            df = ak.stock_hsgt_individual_em(symbol=code)
            if df is not None and not df.empty:
                recent = df.tail(days)
                net_flow = recent["净流入"].sum() if "净流入" in recent.columns else 0
                if net_flow:
                    kwargs["north_bound_flow_5d"] = round(float(net_flow) / 1e8, 2)
                    kwargs["north_bound_holding_pct"] = (
                        round(float(recent["持股比例"].iloc[-1]), 2)
                        if "持股比例" in recent.columns
                        else None
                    )
                source_notes.append("hk_connect")
        except ImportError:
            logger.debug("akshare 未安装，跳过港股通资金")
        except Exception:
            logger.warning("港股通资金获取失败: %s", code, exc_info=True)

        return CapitalFlow(**{**flow.__dict__, "source_notes": source_notes, **kwargs})

    # ── private: 美股 ─────────────────────────────────────────────────────

    def _fetch_us_flow(self, flow: CapitalFlow, code: str, days: int) -> CapitalFlow:
        """美股资金流 — 通过 sector ETF volume anomaly 近似."""
        source_notes: list[str] = []
        kwargs: Dict[str, Any] = {"code": code, "market": "us"}

        try:
            import yfinance as yf
            from datetime import datetime, timedelta

            end = datetime.now()
            start = end - timedelta(days=days + 5)

            ticker = yf.Ticker(code)
            hist = ticker.history(start=start, end=end)
            if hist is not None and not hist.empty and len(hist) >= 2:
                avg_vol = hist["Volume"].iloc[:-1].mean()
                latest_vol = hist["Volume"].iloc[-1]
                if avg_vol > 0:
                    vol_ratio = latest_vol / avg_vol
                    if vol_ratio > 1.5:
                        source_notes.append("volume_anomaly_bullish")
                    elif vol_ratio < 0.5:
                        source_notes.append("volume_anomaly_bearish")

                price_change = (
                    (hist["Close"].iloc[-1] / hist["Close"].iloc[0] - 1) * 100
                )
                if vol_ratio > 1.2 and price_change > 0:
                    kwargs["main_force_direction"] = "inflow"
                elif vol_ratio > 1.2 and price_change < 0:
                    kwargs["main_force_direction"] = "outflow"
                else:
                    kwargs["main_force_direction"] = "balanced"
                source_notes.append("us_volume_proxy")
        except ImportError:
            logger.debug("yfinance 未安装，跳过美股资金流")
        except Exception:
            logger.warning("美股资金流获取失败: %s", code, exc_info=True)

        return CapitalFlow(**{**flow.__dict__, "source_notes": source_notes, **kwargs})

    # ── private: 板块轮动 ────────────────────────────────────────────────

    def _compute_sector_rotation(self, market: str, lookback_days: int = 20) -> Dict[str, str]:
        """计算板块资金轮动方向."""
        try:
            import akshare as ak

            df_5d = ak.stock_sector_fund_flow_rank(indicator="5日", sector_type="行业资金流")
            if df_5d is None or df_5d.empty:
                return {}

            rank_5d: Dict[str, int] = {}
            for _, row in df_5d.iterrows():
                name = str(row.get("名称", ""))
                if name:
                    rank_5d[name] = int(row.get("序号", 999))

            df_20d = ak.stock_sector_fund_flow_rank(indicator="20日", sector_type="行业资金流")
            rank_20d: Dict[str, int] = {}
            if df_20d is not None and not df_20d.empty:
                for _, row in df_20d.iterrows():
                    name = str(row.get("名称", ""))
                    if name:
                        rank_20d[name] = int(row.get("序号", 999))

            rotation: Dict[str, str] = {}
            for sector, r5 in rank_5d.items():
                r20 = rank_20d.get(sector)
                if r20 is None:
                    rotation[sector] = "neutral"
                elif r5 < r20 - 5:
                    rotation[sector] = "accelerating_in"
                elif r5 > r20 + 5:
                    rotation[sector] = "accelerating_out"
                else:
                    rotation[sector] = "neutral"

            return rotation
        except ImportError:
            logger.debug("akshare 未安装，跳过板块轮动")
            return {}
        except Exception:
            logger.warning("板块轮动计算失败", exc_info=True)
            return {}
