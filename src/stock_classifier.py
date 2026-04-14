# -*- coding: utf-8 -*-
"""
===================================
股票分类体系 - 多维度股票画像
===================================

功能：
1. 多维度分类：市场、市值、基本面、上市时间
2. 股票画像构建：综合多维度信息
3. 差异化配置支持：为不同类型股票提供针对性分析参数
"""

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Dict, List, Optional, Any

from data_provider.us_index_mapping import is_us_stock_code

logger = logging.getLogger(__name__)


class Market(Enum):
    """市场枚举"""
    CN_A = "cn_a"      # A股
    HK = "hk"          # 港股
    US = "us"          # 美股


class MarketCap(Enum):
    """市值枚举"""
    LARGE = "large"    # 大盘
    MID = "mid"        # 中盘
    SMALL = "small"    # 小盘


class StockFundamental(Enum):
    """基本面枚举"""
    BLUE_CHIP = "blue_chip"       # 蓝筹（大盘+低PE+高股息）
    GROWTH = "growth"             # 成长（高PE+高增长）
    VALUE = "value"               # 价值（低PE+高股息）
    CYCLIC = "cyclic"             # 周期
    SPECULATIVE = "speculative"   # 投机（新股/ST/亏损）


class ListingAge(Enum):
    """上市时间枚举"""
    NEW = "new"           # 新股 (<1年)
    SUB_NEW = "sub_new"   # 次新股 (1-3年)
    MATURE = "mature"     # 成熟 (>3年)


# 市值划分阈值（单位：元）
MARKET_CAP_THRESHOLDS = {
    Market.CN_A: {
        MarketCap.LARGE: 500e8,    # >500亿大盘
        MarketCap.MID: 100e8,      # 100-500亿中盘
        MarketCap.SMALL: 0,        # <100亿小盘
    },
    Market.HK: {
        MarketCap.LARGE: 1000e8,   # >1000亿港币大盘
        MarketCap.MID: 200e8,       # 200-1000亿中盘
        MarketCap.SMALL: 0,         # <200亿小盘
    },
    Market.US: {
        MarketCap.LARGE: 100e9,    # >1000亿美元大盘
        MarketCap.MID: 10e9,       # 100-1000亿美元中盘
        MarketCap.SMALL: 0,         # <100亿美元小盘
    },
}

# 估值划分阈值
PE_THRESHOLDS = {
    "high": 40,      # 高PE >40 成长
    "medium": 20,    # 中PE 20-40 正常
    "low": 15,      # 低PE <15 价值
}

# 股息率阈值（%）
DIVIDEND_YIELD_THRESHOLD = 3.0


@dataclass
class StockProfile:
    """股票完整画像"""
    code: str                    # 股票代码
    market: Market              # 市场
    market_cap: MarketCap       # 市值规模
    fundamental: StockFundamental  # 基本面类型
    listing_age: ListingAge    # 上市时间

    # 辅助数据（用于日志和调试）
    total_mv: Optional[float] = None   # 总市值(元)
    circ_mv: Optional[float] = None    # 流通市值(元)
    pe_ratio: Optional[float] = None   # 市盈率
    pb_ratio: Optional[float] = None   # 市净率
    dividend_yield: Optional[float] = None  # 股息率(%)
    listing_date: Optional[date] = None  # 上市日期
    revenue_growth: Optional[float] = None  # 营收增长率(%)

    # 波动性特征（分析后填充）
    atr_ratio: Optional[float] = None  # ATR/价格比率
    daily_volatility: Optional[float] = None  # 日波动率

    @property
    def is_new_stock(self) -> bool:
        """是否为新股或次新股"""
        return self.listing_age in (ListingAge.NEW, ListingAge.SUB_NEW)

    @property
    def is_large_cap(self) -> bool:
        """是否大盘股"""
        return self.market_cap == MarketCap.LARGE

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "code": self.code,
            "market": self.market.value,
            "market_cap": self.market_cap.value,
            "fundamental": self.fundamental.value,
            "listing_age": self.listing_age.value,
            "total_mv": self.total_mv,
            "pe_ratio": self.pe_ratio,
            "atr_ratio": self.atr_ratio,
        }


def detect_market(code: str) -> Market:
    """
    根据代码判断市场

    Args:
        code: 股票代码

    Returns:
        Market 市场枚举
    """
    code_upper = code.upper().strip()

    # 美股
    if is_us_stock_code(code_upper):
        return Market.US

    # 港股（hk开头或纯数字5位数）
    if code_upper.startswith("HK") or (code_upper.isdigit() and len(code_upper) == 5):
        return Market.HK

    # A股（6位数字）
    if code_upper.isdigit() and len(code_upper) == 6:
        return Market.CN_A

    # 默认按代码前缀判断
    if code_upper.startswith(("SH", "SZ", "BJ")):
        return Market.CN_A

    logger.warning(f"无法确定市场类型，使用默认A股: {code}")
    return Market.CN_A


def classify_market_cap(market: Market, total_mv: Optional[float]) -> MarketCap:
    """
    根据市值判断规模

    Args:
        market: 市场
        total_mv: 总市值（元）

    Returns:
        MarketCap 市值规模枚举
    """
    if total_mv is None:
        return MarketCap.MID  # 未知时默认中盘

    thresholds = MARKET_CAP_THRESHOLDS.get(market, {})
    if total_mv >= thresholds.get(MarketCap.LARGE, float('inf')):
        return MarketCap.LARGE
    elif total_mv >= thresholds.get(MarketCap.MID, float('inf')):
        return MarketCap.MID
    else:
        return MarketCap.SMALL


def classify_fundamental(
    market_cap: MarketCap,
    pe_ratio: Optional[float],
    dividend_yield: Optional[float],
    revenue_growth: Optional[float] = None,
    is_loss: bool = False,
) -> StockFundamental:
    """
    根据基本面判断类型

    Args:
        market_cap: 市值规模
        pe_ratio: 市盈率（负数表示亏损）
        dividend_yield: 股息率(%)
        revenue_growth: 营收增长率(%)

    Returns:
        StockFundamental 基本面类型
    """
    # 亏损股为投机
    if is_loss or pe_ratio is None or pe_ratio < 0:
        return StockFundamental.SPECULATIVE

    # 大盘蓝筹：大规模 + 高股息
    if market_cap == MarketCap.LARGE and (dividend_yield or 0) >= DIVIDEND_YIELD_THRESHOLD:
        return StockFundamental.BLUE_CHIP

    # 低PE -> 价值
    if pe_ratio < PE_THRESHOLDS["low"]:
        return StockFundamental.VALUE

    # 高PE + 高增长 -> 成长
    if pe_ratio > PE_THRESHOLDS["high"] and (revenue_growth or 0) > 20:
        return StockFundamental.GROWTH

    # 周期股（默认）
    return StockFundamental.CYCLIC


def classify_listing_age(listing_date: Optional[date]) -> ListingAge:
    """
    根据上市时间判断

    Args:
        listing_date: 上市日期

    Returns:
        ListingAge 上市时间类型
    """
    if listing_date is None:
        return ListingAge.MATURE  # 未知时默认成熟

    days_since_listing = (date.today() - listing_date).days

    if days_since_listing < 365:
        return ListingAge.NEW
    elif days_since_listing < 365 * 3:
        return ListingAge.SUB_NEW
    else:
        return ListingAge.MATURE


def build_stock_profile(
    code: str,
    fundamental_context: Optional[Dict[str, Any]] = None,
) -> StockProfile:
    """
    构建股票画像

    Args:
        code: 股票代码
        fundamental_context: 基本面上下文（从 pipeline 获取）

    Returns:
        StockProfile 股票画像
    """
    fundamental_context = fundamental_context or {}

    # 1. 判断市场
    market = detect_market(code)

    # 2. 获取市值数据
    total_mv = fundamental_context.get("total_market_value")
    circ_mv = fundamental_context.get("circulating_market_value")

    # 3. 判断市值规模
    market_cap = classify_market_cap(market, total_mv)

    # 4. 获取估值数据
    pe_ratio = fundamental_context.get("pe_ratio")
    pb_ratio = fundamental_context.get("pb_ratio")
    dividend_yield = fundamental_context.get("dividend_yield")
    revenue_growth = fundamental_context.get("revenue_growth")
    is_loss = fundamental_context.get("is_loss", False)

    # 5. 判断基本面类型
    fundamental = classify_fundamental(
        market_cap, pe_ratio, dividend_yield, revenue_growth, is_loss
    )

    # 6. 获取上市日期
    listing_date_str = fundamental_context.get("listing_date")
    listing_date = None
    if listing_date_str:
        try:
            if isinstance(listing_date_str, str):
                listing_date = date.fromisoformat(listing_date_str)
            else:
                listing_date = listing_date_str
        except (ValueError, TypeError):
            logger.warning(f"无法解析上市日期: {listing_date_str}")

    # 7. 判断上市时间
    listing_age = classify_listing_age(listing_date)

    profile = StockProfile(
        code=code,
        market=market,
        market_cap=market_cap,
        fundamental=fundamental,
        listing_age=listing_age,
        total_mv=total_mv,
        circ_mv=circ_mv,
        pe_ratio=pe_ratio,
        pb_ratio=pb_ratio,
        dividend_yield=dividend_yield,
        listing_date=listing_date,
        revenue_growth=revenue_growth,
    )

    logger.info(
        f"股票画像[{code}]: market={market.value}, "
        f"cap={market_cap.value}, fundamental={fundamental.value}, "
        f"age={listing_age.value}"
    )

    return profile


def get_profile_description(profile: StockProfile) -> str:
    """
    获取股票画像的文字描述

    Args:
        profile: 股票画像

    Returns:
        str 描述文字
    """
    parts = []

    # 市场
    market_names = {
        Market.CN_A: "A股",
        Market.HK: "港股",
        Market.US: "美股",
    }
    parts.append(market_names.get(profile.market, "未知市场"))

    # 市值
    cap_names = {
        MarketCap.LARGE: "大盘",
        MarketCap.MID: "中盘",
        MarketCap.SMALL: "小盘",
    }
    parts.append(cap_names.get(profile.market_cap, ""))

    # 基本面
    fundamental_names = {
        StockFundamental.BLUE_CHIP: "蓝筹",
        StockFundamental.GROWTH: "成长",
        StockFundamental.VALUE: "价值",
        StockFundamental.CYCLIC: "周期",
        StockFundamental.SPECULATIVE: "投机",
    }
    parts.append(fundamental_names.get(profile.fundamental, ""))

    # 上市时间
    if profile.listing_age == ListingAge.NEW:
        parts.append("新股")
    elif profile.listing_age == ListingAge.SUB_NEW:
        parts.append("次新股")

    return "".join(parts)
