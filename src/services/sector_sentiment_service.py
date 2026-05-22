# -*- coding: utf-8 -*-
"""板块情绪服务。

T-018: 在 MarketSentimentService 的大盘情绪之上，补充板块级情绪分析。
同一大盘温度下不同板块表现完全不同，给所有板块喂同一个 market_background
会系统性误导特定板块的分析。

数据源失败时降级不阻断。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

_SECTOR_CACHE_TTL = 300


@dataclass
class SectorSentiment:
    """板块情绪结果."""

    sector: str  # "technology" / "finance" / "energy" / "consumer"
    strength_z: Optional[float] = None  # 板块强度 z-score（相对大盘的超额收益标准化）
    breadth_ratio: Optional[float] = None  # 板块内涨跌家数比
    volume_ratio_vs_20d: Optional[float] = None  # 板块成交量 vs 20日均量
    leading_stocks: list[str] = field(default_factory=list)  # 板块内领涨股代码
    heat: str = "neutral"  # "leading" / "lagging" / "neutral" / "rotating_out"
    source_notes: list[str] = field(default_factory=list)


class SectorSentimentService:
    """板块情绪服务。

    对 A 股/港股/美股分别获取主要板块（科技/金融/能源/消费）的情绪数据。
    单板块数据源失败不影响其他板块。
    """

    def __init__(self, enabled: bool = True):
        self._enabled = enabled
        self._cache: dict[str, tuple[float, dict[str, SectorSentiment]]] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    def get_sector_sentiment(self, market: str) -> dict[str, SectorSentiment]:
        """获取指定市场的主要板块情绪。

        Returns:
            {"technology": SectorSentiment, "finance": ..., "energy": ..., "consumer": ...}
            数据不可用时返回空值占位的 SectorSentiment。
        """
        if not self._enabled:
            return self._empty_result()

        cached = self._cache.get(market)
        if cached and (time.monotonic() - cached[0]) < _SECTOR_CACHE_TTL:
            return cached[1]

        result = self._fetch(market)
        self._cache[market] = (time.monotonic(), result)
        return result

    def _fetch(self, market: str) -> dict[str, SectorSentiment]:
        if market == "cn":
            return self._fetch_cn()
        elif market == "us":
            return self._fetch_us()
        elif market == "hk":
            return self._fetch_hk()
        else:
            return self._empty_result()

    @staticmethod
    def _empty_result() -> dict[str, SectorSentiment]:
        return {
            "technology": SectorSentiment(sector="technology"),
            "finance": SectorSentiment(sector="finance"),
            "energy": SectorSentiment(sector="energy"),
            "consumer": SectorSentiment(sector="consumer"),
        }

    @staticmethod
    def as_market_signal_dict(
        sectors: Optional[dict[str, "SectorSentiment"]],
    ) -> dict:
        """P1③ — 把四大板块情绪压成市场级聚合 dict 供 SignalEngine 规则消费.

        **市场级语义**（非个股级）：个股→板块映射不可靠（港/美股 belong_boards
        缺失、A 股概念股多板块归属），故聚合为「该市场是否存在领涨/轮出板块」，
        让 SECTOR_LEADING / SECTOR_ROTATING_OUT 规则消费扁平 dict（与
        BrokerQueueSignal.as_dict 同款解耦，规则不直接耦合 SectorSentiment 数据类）。

        Returns:
            {leading_count, rotating_out_count, max_strength_z, available}。
            ``available`` = 任一板块带 source_notes（数据真实到位）；
            fail-soft：sectors 为 None / 空时返回零值占位，规则因此安全不触发。
        """
        if not sectors:
            return {
                "leading_count": 0,
                "rotating_out_count": 0,
                "max_strength_z": None,
                "available": False,
            }
        leading = sum(1 for s in sectors.values() if s.heat == "leading")
        rotating_out = sum(1 for s in sectors.values() if s.heat == "rotating_out")
        strengths = [s.strength_z for s in sectors.values() if s.strength_z is not None]
        available = any(s.source_notes for s in sectors.values())
        return {
            "leading_count": leading,
            "rotating_out_count": rotating_out,
            "max_strength_z": max(strengths) if strengths else None,
            "available": available,
        }

    # ── A 股板块情绪 ──────────────────────────────────────

    def _fetch_cn(self) -> dict[str, SectorSentiment]:
        sectors = {
            "technology": SectorSentiment(sector="technology"),
            "finance": SectorSentiment(sector="finance"),
            "energy": SectorSentiment(sector="energy"),
            "consumer": SectorSentiment(sector="consumer"),
        }

        fund_flow = self._fetch_cn_sector_fund_flow()
        if fund_flow:
            self._apply_fund_flow_to_sectors(sectors, fund_flow)

        return sectors

    @staticmethod
    def _fetch_cn_sector_fund_flow() -> Optional[dict[str, dict]]:
        """获取 A 股板块资金流向排名."""
        try:
            import akshare as ak
            df = ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流向")
            if df is None or df.empty:
                return None
            result: dict[str, dict] = {}
            for _, row in df.head(30).iterrows():
                name = str(row.get("名称", ""))
                flow = _safe_float(row.get("主力净流入-净额"))
                pct_change = _safe_float(row.get("涨跌幅"))
                result[name] = {"net_flow": flow, "pct_change": pct_change}
            return result if result else None
        except Exception as e:
            logger.debug(f"A股板块资金流向获取失败: {e}")
            return None

    @staticmethod
    def _apply_fund_flow_to_sectors(
        sectors: dict[str, SectorSentiment],
        fund_flow: dict[str, dict],
    ) -> None:
        """将资金流向数据映射到四大板块分类."""
        tech_keywords = ["半导体", "芯片", "软件", "计算机", "电子", "通信", "互联网", "科技", "人工智能", "5G"]
        finance_keywords = ["银行", "证券", "保险", "金融", "券商", "信托"]
        energy_keywords = ["石油", "煤炭", "电力", "能源", "新能源", "天然气", "光伏", "锂电"]
        consumer_keywords = ["食品", "饮料", "白酒", "家电", "汽车", "医药", "医疗", "消费", "零售", "旅游"]

        for name, data in fund_flow.items():
            sector = None
            if any(kw in name for kw in tech_keywords):
                sector = "technology"
            elif any(kw in name for kw in finance_keywords):
                sector = "finance"
            elif any(kw in name for kw in energy_keywords):
                sector = "energy"
            elif any(kw in name for kw in consumer_keywords):
                sector = "consumer"
            else:
                continue

            s = sectors[sector]
            flow = data.get("net_flow")
            pct = data.get("pct_change")
            if flow and flow > 0 and pct and pct > 0:
                s.strength_z = (s.strength_z or 0) + 0.5
            elif flow and flow < 0:
                s.strength_z = (s.strength_z or 0) - 0.3
            if pct is not None:
                s.breadth_ratio = (s.breadth_ratio or 1.0) * (1.0 + pct / 200.0)
            if not s.source_notes:
                s.source_notes.append("akshare:板块资金流向")

        # Finalize heat classification
        for s in sectors.values():
            if s.source_notes:
                z = s.strength_z or 0.0
                if z > 1.0:
                    s.heat = "leading"
                elif z < -1.0:
                    s.heat = "lagging"

    # ── 美股板块情绪 ──────────────────────────────────────

    def _fetch_us(self) -> dict[str, SectorSentiment]:
        etf_map = {
            "technology": "XLK",
            "finance": "XLF",
            "energy": "XLE",
            "consumer": "XLP",
        }
        sectors = {
            k: SectorSentiment(sector=k) for k in etf_map
        }

        spy_data = self._fetch_us_etf_stats("SPY")
        spy_ret = spy_data.get("ret_5d") if spy_data else None

        for sector_key, etf_symbol in etf_map.items():
            stats = self._fetch_us_etf_stats(etf_symbol)
            if stats is None:
                continue

            s = sectors[sector_key]
            ret_5d = stats.get("ret_5d")
            if ret_5d is not None:
                if spy_ret is not None:
                    s.strength_z = round((ret_5d - spy_ret) * 100, 2)
                else:
                    s.strength_z = round(ret_5d * 100, 2)

            vol_ratio = stats.get("vol_ratio_vs_20d")
            if vol_ratio is not None:
                s.volume_ratio_vs_20d = round(vol_ratio, 2)

            s.source_notes.append(f"yfinance:{etf_symbol}")

            # Heat classification
            z = s.strength_z or 0.0
            if z > 1.0:
                s.heat = "leading"
            elif z < -1.0:
                s.heat = "lagging"
            vol = s.volume_ratio_vs_20d or 1.0
            if z < -0.5 and vol > 1.5:
                s.heat = "rotating_out"

        return sectors

    @staticmethod
    def _fetch_us_etf_stats(symbol: str) -> Optional[dict]:
        """获取美股 ETF 的 5 日收益率和成交量比."""
        try:
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            hist = ticker.history(period="1mo")
            if hist is None or len(hist) < 6:
                return None

            closes = [float(c) for c in hist["Close"].tolist()]
            volumes = [float(v) for v in hist["Volume"].tolist()]

            current = closes[-1]
            close_5d_ago = closes[-6] if len(closes) >= 6 else closes[0]
            ret_5d = (current - close_5d_ago) / close_5d_ago if close_5d_ago else 0.0

            vol_20d_avg = sum(volumes[-21:-1]) / min(20, len(volumes) - 1) if len(volumes) > 1 else volumes[-1]
            vol_ratio = volumes[-1] / vol_20d_avg if vol_20d_avg > 0 else 1.0

            return {"ret_5d": round(ret_5d, 4), "vol_ratio_vs_20d": round(vol_ratio, 2)}
        except Exception as e:
            logger.debug(f"美股ETF {symbol} 数据获取失败: {e}")
            return None

    # ── 港股板块情绪 ──────────────────────────────────────

    def _fetch_hk(self) -> dict[str, SectorSentiment]:
        sectors = {
            "technology": SectorSentiment(sector="technology"),
            "finance": SectorSentiment(sector="finance"),
            "energy": SectorSentiment(sector="energy"),
            "consumer": SectorSentiment(sector="consumer"),
        }

        board_data = self._fetch_hk_board_data()
        if board_data:
            for sector_key, name_keywords in {
                "technology": ["科技", "资讯", "电讯", "半导体"],
                "finance": ["金融", "银行", "保险", "地产"],
                "energy": ["能源", "公用", "原材料"],
                "consumer": ["消费", "医药", "汽车", "零售"],
            }.items():
                s = sectors[sector_key]
                matched = []
                for name, pct in board_data.items():
                    if any(kw in name for kw in name_keywords):
                        matched.append(pct)
                if matched:
                    avg_pct = sum(matched) / len(matched)
                    s.strength_z = round(avg_pct, 2)
                    s.source_notes.append("akshare:恒生行业指数")

                    if avg_pct > 1.0:
                        s.heat = "leading"
                    elif avg_pct < -1.0:
                        s.heat = "lagging"

        return sectors

    @staticmethod
    def _fetch_hk_board_data() -> Optional[dict[str, float]]:
        """获取港股行业板块涨跌数据."""
        try:
            import akshare as ak
            df = ak.stock_hk_board_industry_cons_em()
            if df is None or df.empty:
                return None
            result: dict[str, float] = {}
            for _, row in df.head(30).iterrows():
                name = str(row.get("板块名称", row.get("name", "")))
                pct = _safe_float(row.get("涨跌幅"))
                if name and pct is not None:
                    result[name] = pct
            return result if result else None
        except Exception as e:
            logger.debug(f"港股行业板块数据获取失败: {e}")
            return None


# ── helper ──────────────────────────────────────────────────────────────────

def _safe_float(val) -> Optional[float]:
    """安全转换为 float."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None
