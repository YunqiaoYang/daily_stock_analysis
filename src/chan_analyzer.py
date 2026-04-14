# -*- coding: utf-8 -*-
"""
===================================
缠论分析器 - 基于笔、线段、中枢的结构分析
===================================

功能：
1. 分型识别：顶分型/底分型
2. 笔识别：连接相邻同类型分型
3. 线段识别：由至少3笔构成
4. 中枢识别：连续3段走势的重叠区间
5. 背驰判断：价格创新高/低但MACD面积缩小
6. 买卖点判定：一买/二买/三买/一卖/二卖/三卖

缠论核心框架：分型 → 笔 → 线段 → 中枢 → 趋势
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional, Tuple, Dict, Any

import numpy as np
import pandas as pd

from src.analysis_config import StockTypeConfig

logger = logging.getLogger(__name__)


class FractalType:
    """分型类型"""
    TOP = "top"       # 顶分型
    BOTTOM = "bottom" # 底分型


class Direction:
    """方向"""
    UP = "up"
    DOWN = "down"


@dataclass
class Fractal:
    """分型结构"""
    index: int           # 在DataFrame中的索引位置
    type: str            # 分型类型: "top" / "bottom"
    high: float          # 最高价
    low: float           # 最低价
    date: str            # 日期

    def __repr__(self):
        return f"Fractal({self.type}, idx={self.index}, high={self.high:.2f}, low={self.low:.2f})"


@dataclass
class Pen:
    """笔结构"""
    start: Fractal       # 起始分型
    end: Fractal         # 结束分型
    direction: str       # 笔方向: "up" / "down"
    high_exclude: float  # 笔内最高价（不含端点）
    low_exclude: float   # 笔内最低价（不含端点）

    @property
    def amplitude(self) -> float:
        """笔的幅度"""
        if self.direction == Direction.UP:
            return (self.end.high - self.start.low) / self.start.low * 100
        else:
            return (self.start.high - self.end.low) / self.start.high * 100

    def __repr__(self):
        return f"Pen({self.direction}, {self.start.index}->{self.end.index}, amp={self.amplitude:.2f}%)"


@dataclass
class LineSegment:
    """线段结构"""
    start_pen: Pen       # 起始笔
    end_pen: Pen         # 结束笔
    pens: List[Pen]      # 组成线段的笔列表
    direction: str       # 线段方向: "up" / "down"

    @property
    def start_index(self) -> int:
        return self.start_pen.start.index

    @property
    def end_index(self) -> int:
        return self.end_pen.end.index

    def __repr__(self):
        return f"LineSegment({self.direction}, {len(self.pens)} pens, {self.start_index}->{self.end_index})"


@dataclass
class Hub:
    """中枢结构"""
    range_low: float     # 中枢区间最低价
    range_high: float    # 中枢区间最高价
    start_index: int    # 中枢起始索引
    end_index: int      # 中枢结束索引
    segments: List[LineSegment] = field(default_factory=list)  # 中枢的进入段和离开段

    @property
    def width(self) -> float:
        """中枢宽度"""
        return (self.range_high - self.range_low) / self.range_low * 100

    def contains_price(self, price: float) -> bool:
        """判断价格是否在中枢内"""
        return self.range_low <= price <= self.range_high

    def __repr__(self):
        return f"Hub([{self.range_low:.2f}, {self.range_high:.2f}], {self.start_index}->{self.end_index})"


@dataclass
class Divergence:
    """背驰结构"""
    type: str            # "top" 顶背驰 / "bottom" 底背驰
    segment_index: int   # 发生背驰的段索引
    price_high: float   # 当前段高点
    price_low: float    # 前一个同向段高点/低点
    price_prev: float   # 前一个同向段的高点/低点
    macd_current: float # 当前段MACD面积
    macd_prev: float    # 前一段MACD面积
    strength: float     # 背驰强度 (0-100%)

    # 背驰发生的位置
    hub_index: Optional[int] = None  # 关联的中枢索引

    def __repr__(self):
        return f"Divergence({self.type}, strength={self.strength:.1f}%, price={self.price_high:.2f})"


@dataclass
class BuySellSignal:
    """买卖点信号"""
    signal_type: str     # "first_buy" 一买 / "second_buy" 二买 / "third_buy" 三买
                          #       "first_sell" 一卖 / "second_sell" 二卖 / "third_sell" 三卖
    level: str           # "strong" / "medium" / "weak"
    segment_index: int   # 信号发生的段索引
    price: float         # 预期买入/卖出价格
    reason: str          # 信号原因
    divergence: Optional[Divergence] = None  # 关联的背驰信号


@dataclass
class ChanTheoryResult:
    """缠论分析结果"""
    code: str            # 股票代码
    trade_date: Optional[str] = None  # 分析日期

    # 原始识别结果
    fractals: List[Fractal] = field(default_factory=list)
    pens: List[Pen] = field(default_factory=list)
    line_segments: List[LineSegment] = field(default_factory=list)
    hubs: List[Hub] = field(default_factory=list)
    divergences: List[Divergence] = field(default_factory=list)

    # 信号
    buy_signals: List[BuySellSignal] = field(default_factory=list)
    sell_signals: List[BuySellSignal] = field(default_factory=list)

    # 趋势状态
    trend_status: str = ""   # "up_trend" / "down_trend" / "sideways"
    current_position: str = ""  # "above_hub" / "in_hub" / "below_hub"

    # 中枢分析
    last_hub: Optional[Hub] = None  # 最近的中枢
    hub_count: int = 0        # 中枢数量

    # 背驰分析
    divergence_count: int = 0  # 背驰数量

    @property
    def has_divergence(self) -> bool:
        """是否有背驰信号"""
        return len(self.divergences) > 0

    @property
    def has_buy_signal(self) -> bool:
        """是否有买入信号"""
        return len(self.buy_signals) > 0

    @property
    def has_sell_signal(self) -> bool:
        """是否有卖出信号"""
        return len(self.sell_signals) > 0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "code": self.code,
            "trend_status": self.trend_status,
            "current_position": self.current_position,
            "hub_count": self.hub_count,
            "divergence_count": self.divergence_count,
            "buy_signals": [
                {"type": s.signal_type, "level": s.level, "price": s.price, "reason": s.reason}
                for s in self.buy_signals
            ],
            "sell_signals": [
                {"type": s.signal_type, "level": s.level, "price": s.price, "reason": s.reason}
                for s in self.sell_signals
            ],
        }


class ChanTheoryAnalyzer:
    """
    缠论分析器

    实现缠论的核心结构识别：
    - 分型：顶分型和底分型
    - 笔：连接相邻的同类型分型
    - 线段：至少3笔构成
    - 中枢：连续3段走势的重叠区间
    - 背驰：价格创新高/低但MACD面积缩小
    """

    def __init__(
        self,
        min_pen_size: float = 0.03,
        fractal_confirm_bars: int = 3,
        macd_fast: int = 12,
        macd_slow: int = 26,
        macd_signal: int = 9,
    ):
        """
        初始化缠论分析器

        Args:
            min_pen_size: 最小笔幅度（默认3%）
            fractal_confirm_bars: 分型确认需要的K线数（默认3根）
            macd_fast: MACD快线周期
            macd_slow: MACD慢线周期
            macd_signal: MACD信号线周期
        """
        self.min_pen_size = min_pen_size
        self.fractal_confirm_bars = fractal_confirm_bars
        self.macd_fast = macd_fast
        self.macd_slow = macd_slow
        self.macd_signal = macd_signal

    def analyze(
        self,
        df: pd.DataFrame,
        code: str = "",
        config: Optional[StockTypeConfig] = None,
    ) -> ChanTheoryResult:
        """
        执行完整的缠论分析

        Args:
            df: 日线OHLCV数据，需包含 date, open, high, low, close, volume 列
            code: 股票代码
            config: 股票类型配置（可选）

        Returns:
            ChanTheoryResult 缠论分析结果
        """
        # 使用差异化配置
        if config:
            self.min_pen_size = config.min_pen_size
            self.fractal_confirm_bars = config.fractal_confirm_bars

        result = ChanTheoryResult(code=code)

        if len(df) < 20:
            logger.warning(f"{code} 数据量不足（{len(df)}行），无法进行缠论分析")
            return result

        # 填充 MACD 数据
        df = self._prepare_macd(df)

        # 1. 识别分型
        result.fractals = self._identify_fractals(df)
        logger.debug(f"{code} 识别到 {len(result.fractals)} 个分型")

        # 2. 识别笔
        result.pens = self._identify_pens(result.fractals, df)
        logger.debug(f"{code} 识别到 {len(result.pens)} 个笔")

        # 3. 识别线段
        result.line_segments = self._identify_line_segments(result.pens, df)
        logger.debug(f"{code} 识别到 {len(result.line_segments)} 个线段")

        # 4. 识别中枢
        result.hubs = self._identify_hubs(result.line_segments)
        result.hub_count = len(result.hubs)
        if result.hubs:
            result.last_hub = result.hubs[-1]
        logger.debug(f"{code} 识别到 {len(result.hubs)} 个中枢")

        # 5. 识别背驰
        result.divergences = self._identify_divergences(df, result.line_segments, result.hubs)
        result.divergence_count = len(result.divergences)
        logger.debug(f"{code} 识别到 {len(result.divergences)} 个背驰")

        # 6. 识别买卖点
        result.buy_signals, result.sell_signals = self._identify_signals(
            result.line_segments, result.hubs, result.divergences, df
        )

        # 7. 确定趋势状态
        result.trend_status = self._determine_trend_status(result)

        # 8. 确定当前位置
        result.current_position = self._determine_position(df, result)

        return result

    def _prepare_macd(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算MACD数据"""
        df = df.copy()

        # 计算EMA
        df["ema_fast"] = df["close"].ewm(span=self.macd_fast, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.macd_slow, adjust=False).mean()

        # 计算DIF和DEA
        df["macd_dif"] = df["ema_fast"] - df["ema_slow"]
        df["macd_dea"] = df["macd_dif"].ewm(span=self.macd_signal, adjust=False).mean()

        # 计算MACD柱（红柱为正，绿柱为负）
        df["macd_bar"] = (df["macd_dif"] - df["macd_dea"]) * 2

        return df

    def _identify_fractals(self, df: pd.DataFrame) -> List[Fractal]:
        """
        识别分型（顶分型/底分型）

        缠论定义：
        - 顶分型：连续3根K线，中间一根的最高价最高
        - 底分型：连续3根K线，中间一根的最低价最低
        """
        fractals = []
        n = len(df)

        for i in range(1, n - 1):
            # 避免使用未来数据，只检查历史分型
            current = df.iloc[i]
            prev = df.iloc[i - 1]
            next_bar = df.iloc[i + 1]

            # 顶分型：中间K线高点最高
            if (current["high"] > prev["high"] and
                current["high"] > next_bar["high"]):
                fractals.append(Fractal(
                    index=i,
                    type=FractalType.TOP,
                    high=current["high"],
                    low=current["low"],
                    date=str(df.iloc[i].get("date", "")),
                ))

            # 底分型：中间K线低点最低
            elif (current["low"] < prev["low"] and
                  current["low"] < next_bar["low"]):
                fractals.append(Fractal(
                    index=i,
                    type=FractalType.BOTTOM,
                    high=current["high"],
                    low=current["low"],
                    date=str(df.iloc[i].get("date", "")),
                ))

        return fractals

    def _identify_pens(self, fractals: List[Fractal], df: pd.DataFrame) -> List[Pen]:
        """
        识别笔（连接相邻的同类型分型）

        笔的定义：
        - 笔的起点和终点分别是顶分型高点/底分型低点
        - 笔内必须存在至少一根K线的高点/低点不创新高/低
        - 笔的幅度必须大于最小阈值（避免无意义的波动）
        """
        pens = []

        if len(fractals) < 2:
            return pens

        i = 0
        while i < len(fractals) - 1:
            current = fractals[i]
            next_f = fractals[i + 1]

            # 确定笔的方向
            if current.type == FractalType.TOP and next_f.type == FractalType.BOTTOM:
                # 向下笔：顶分型 -> 底分型
                direction = Direction.DOWN
                pen_high = current.high
                pen_low = next_f.low
            elif current.type == FractalType.BOTTOM and next_f.type == FractalType.TOP:
                # 向上笔：底分型 -> 顶分型
                direction = Direction.UP
                pen_high = next_f.high
                pen_low = current.low
            else:
                # 同类型分型相邻，跳过
                i += 1
                continue

            # 检查笔的幅度（避免太小的笔）
            if pen_high > 0:
                amplitude = abs(pen_high - pen_low) / pen_high * 100
                if amplitude < self.min_pen_size * 100:
                    i += 1
                    continue

            # 计算笔内的高低价（不含端点）
            high_exclude, low_exclude = self._get_pen_internal_levels(
                current.index, next_f.index, direction, df
            )

            pens.append(Pen(
                start=current,
                end=next_f,
                direction=direction,
                high_exclude=high_exclude,
                low_exclude=low_exclude,
            ))

            i += 1

        return pens

    def _get_pen_internal_levels(
        self,
        start_idx: int,
        end_idx: int,
        direction: str,
        df: pd.DataFrame,
    ) -> Tuple[float, float]:
        """
        计算笔内部的高低价（不含端点）

        Args:
            start_idx: 起始分型索引
            end_idx: 结束分型索引
            direction: 笔方向

        Returns:
            (high_exclude, low_exclude) 笔内最高价和最低价（不含端点）
        """
        if end_idx <= start_idx + 1:
            # 笔太短，内部没有K线
            return (df.iloc[start_idx]["high"], df.iloc[start_idx]["low"]) if direction == Direction.DOWN else (df.iloc[start_idx]["high"], df.iloc[start_idx]["low"])

        # 取中间的K线
        internal_df = df.iloc[start_idx + 1:end_idx]

        if direction == Direction.DOWN:
            # 向下笔：找内部最高价
            high_exclude = internal_df["high"].max() if len(internal_df) > 0 else df.iloc[start_idx]["high"]
            low_exclude = df.iloc[end_idx]["low"]
        else:
            # 向上笔：找内部最低价
            high_exclude = df.iloc[start_idx]["high"]
            low_exclude = internal_df["low"].min() if len(internal_df) > 0 else df.iloc[start_idx]["low"]

        return (high_exclude, low_exclude)

    def _identify_line_segments(self, pens: List[Pen], df: pd.DataFrame) -> List[LineSegment]:
        """
        识别线段（由至少3笔构成）

        线段定义：
        - 线段由奇数笔构成（至少3笔）
        - 线段被另一个线段破坏则结束
        """
        segments = []

        if len(pens) < 3:
            return segments

        i = 0
        while i <= len(pens) - 3:
            # 取连续3笔作为初始线段
            segment_pens = pens[i:i + 3]

            # 检查3笔是否同向
            directions = [p.direction for p in segment_pens]
            if len(set(directions)) != 1:
                i += 1
                continue

            direction = directions[0]

            # 创建线段
            segment = LineSegment(
                start_pen=segment_pens[0],
                end_pen=segment_pens[-1],
                pens=segment_pens,
                direction=direction,
            )

            segments.append(segment)

            # 移动窗口（简化处理：每次移动2个笔）
            i += 2

        return segments

    def _identify_hubs(self, segments: List[LineSegment]) -> List[Hub]:
        """
        识别中枢（连续3段走势的重叠区间）

        中枢定义：
        - 连续3个同级别线段的重叠区间构成中枢
        - 重叠区间：上涨段的高点和下跌段的低点重叠
        """
        hubs = []

        if len(segments) < 3:
            return hubs

        i = 0
        while i <= len(segments) - 3:
            seg1 = segments[i]
            seg2 = segments[i + 1]
            seg3 = segments[i + 2]

            # 检查方向是否符合中枢模式（上-下-上 或 下-上-下）
            directions = [s.direction for s in [seg1, seg2, seg3]]

            hub = None

            if directions == [Direction.UP, Direction.DOWN, Direction.UP]:
                # 上涨中枢：计算第1段终点到第2段终点的重叠
                # 第1段高点 = seg1.end_pen.high（第1笔终点的高点）
                # 第2段低点 = seg2.end_pen.low
                overlap_high = min(seg1.end_pen.high, seg3.start_pen.low)
                overlap_low = max(seg1.end_pen.low_exclude, seg2.end_pen.low)

                # 检查是否有有效重叠
                if overlap_low < overlap_high:
                    hub = Hub(
                        range_low=overlap_low,
                        range_high=overlap_high,
                        start_index=seg1.start_index,
                        end_index=seg3.end_index,
                        segments=[seg1, seg2, seg3],
                    )

            elif directions == [Direction.DOWN, Direction.UP, Direction.DOWN]:
                # 下跌中枢
                overlap_low = max(seg1.end_pen.low, seg3.start_pen.high)
                overlap_high = min(seg1.end_pen.high_exclude, seg2.end_pen.high)

                if overlap_low < overlap_high:
                    hub = Hub(
                        range_low=overlap_low,
                        range_high=overlap_high,
                        start_index=seg1.start_index,
                        end_index=seg3.end_index,
                        segments=[seg1, seg2, seg3],
                    )

            if hub:
                hubs.append(hub)
                i += 3  # 中枢由3段构成，移动3个段
            else:
                i += 1

        return hubs

    def _identify_divergences(
        self,
        df: pd.DataFrame,
        segments: List[LineSegment],
        hubs: List[Hub],
    ) -> List[Divergence]:
        """
        识别背驰（价格创新高/低但MACD面积缩小）

        背驰类型：
        - 顶背驰：上涨创新高但MACD红柱面积缩小
        - 底背驰：下跌创新低但MACD绿柱面积缩小
        """
        divergences = []

        if len(segments) < 2 or "macd_bar" not in df.columns:
            return divergences

        # 计算每段的MACD面积
        segment_macd = []
        for seg in segments:
            start_idx = seg.start_pen.start.index
            end_idx = seg.end_pen.end.index
            macd_sum = df.iloc[start_idx:end_idx + 1]["macd_bar"].sum()
            segment_macd.append(macd_sum)

        # 比较相邻同向段
        for i in range(1, len(segments)):
            current_seg = segments[i]
            prev_seg = segments[i - 1]

            if current_seg.direction == Direction.UP:
                # 检查顶背驰
                current_price = current_seg.end_pen.high
                prev_price = prev_seg.end_pen.high

                if current_price > prev_price:  # 创新高
                    current_macd = segment_macd[i]
                    prev_macd = segment_macd[i - 1]

                    # 红柱面积缩小（需要前一柱是红柱）
                    if prev_macd > 0 and current_macd < prev_macd:
                        strength = (prev_macd - current_macd) / prev_macd * 100

                        divergence = Divergence(
                            type="top",
                            segment_index=i,
                            price_high=current_price,
                            price_low=prev_price,
                            price_prev=prev_price,
                            macd_current=current_macd,
                            macd_prev=prev_macd,
                            strength=strength,
                        )

                        # 关联到最近的中枢
                        for j, hub in enumerate(hubs):
                            if hub.start_index <= current_seg.end_index <= hub.end_index:
                                divergence.hub_index = j
                                break

                        divergences.append(divergence)

            else:  # DOWN
                # 检查底背驰
                current_price = current_seg.end_pen.low
                prev_price = prev_seg.end_pen.low

                if current_price < prev_price:  # 创新低
                    current_macd = segment_macd[i]
                    prev_macd = segment_macd[i - 1]

                    # 绿柱面积缩小（需要前一柱是绿柱，即负值）
                    if prev_macd < 0 and current_macd > prev_macd:
                        strength = (abs(prev_macd) - abs(current_macd)) / abs(prev_macd) * 100

                        divergence = Divergence(
                            type="bottom",
                            segment_index=i,
                            price_high=current_price,
                            price_low=prev_price,
                            price_prev=prev_price,
                            macd_current=current_macd,
                            macd_prev=prev_macd,
                            strength=strength,
                        )

                        # 关联到最近的中枢
                        for j, hub in enumerate(hubs):
                            if hub.start_index <= current_seg.end_index <= hub.end_index:
                                divergence.hub_index = j
                                break

                        divergences.append(divergence)

        return divergences

    def _identify_signals(
        self,
        segments: List[LineSegment],
        hubs: List[Hub],
        divergences: List[Divergence],
        df: pd.DataFrame,
    ) -> Tuple[List[BuySellSignal], List[BuySellSignal]]:
        """
        识别买卖点

        买卖点定义：
        - 一买：下跌趋势中，最后一个中枢出现底背驰
        - 二买：离开下跌中枢后的第一次回调不破中枢低点
        - 三买：向上突破中枢后的回踩不回到中枢内
        - 一卖/二卖/三卖：对称结构
        """
        buy_signals = []
        sell_signals = []

        if not segments:
            return buy_signals, sell_signals

        current_price = df.iloc[-1]["close"]

        # 分类背驰信号
        bottom_divergences = [d for d in divergences if d.type == "bottom"]
        top_divergences = [d for d in divergences if d.type == "top"]

        # 识别一买（下跌趋势末端的底背驰）
        if bottom_divergences:
            latest_segment = segments[-1]
            if latest_segment.direction == Direction.DOWN:
                # 下跌趋势中的底背驰是一买
                strongest_div = max(bottom_divergences, key=lambda d: d.strength)
                buy_signals.append(BuySellSignal(
                    signal_type="first_buy",
                    level="strong" if strongest_div.strength > 30 else "medium",
                    segment_index=strongest_div.segment_index,
                    price=current_price,
                    reason=f"底背驰（强度{strongest_div.strength:.1f}%）",
                    divergence=strongest_div,
                ))

        # 识别二买（离开中枢后的回调不破中枢低点）
        if hubs and len(segments) >= 3:
            last_hub = hubs[-1]
            recent_segment = segments[-1]

            if recent_segment.direction == Direction.UP:
                # 向上段，检查是否离开中枢
                if recent_segment.start_pen.start.index < last_hub.start_index:
                    # 段从中枢前开始，可能是二买
                    buy_signals.append(BuySellSignal(
                        signal_type="second_buy",
                        level="medium",
                        segment_index=len(segments) - 1,
                        price=last_hub.range_low,
                        reason=f"回调至中枢下沿（{last_hub.range_low:.2f}）",
                    ))

        # 三买：向上突破中枢后的回踩不回到中枢内
        if hubs and len(segments) >= 4:
            for i, hub in enumerate(hubs):
                if i + 2 < len(segments):
                    seg_after_hub = segments[i + 2]
                    if (seg_after_hub.direction == Direction.UP and
                        seg_after_hub.end_pen.high > hub.range_high):
                        # 突破中枢后回调
                        if current_price > hub.range_high:
                            buy_signals.append(BuySellSignal(
                                signal_type="third_buy",
                                level="medium",
                                segment_index=i + 2,
                                price=current_price,
                                reason=f"突破中枢上沿后回踩确认",
                            ))

        # 卖出信号（对称）
        if top_divergences:
            latest_segment = segments[-1]
            if latest_segment.direction == Direction.UP:
                strongest_div = max(top_divergences, key=lambda d: d.strength)
                sell_signals.append(BuySellSignal(
                    signal_type="first_sell",
                    level="strong" if strongest_div.strength > 30 else "medium",
                    segment_index=strongest_div.segment_index,
                    price=current_price,
                    reason=f"顶背驰（强度{strongest_div.strength:.1f}%）",
                    divergence=strongest_div,
                ))

        return buy_signals, sell_signals

    def _determine_trend_status(self, result: ChanTheoryResult) -> str:
        """判断当前趋势状态"""
        if not result.hubs:
            if len(result.line_segments) >= 2:
                last_seg = result.line_segments[-1]
                return f"{last_seg.direction}_trend"
            return "unknown"

        # 有中枢，根据最近一段的方向判断
        if len(result.line_segments) > 0:
            last_seg = result.line_segments[-1]
            return f"{last_seg.direction}_trend_with_hub"

        return "sideways"

    def _determine_position(self, df: pd.DataFrame, result: ChanTheoryResult) -> str:
        """判断价格相对于中枢的位置"""
        if not result.hubs:
            return "no_hub"

        current_price = df.iloc[-1]["close"]
        last_hub = result.hubs[-1]

        if current_price > last_hub.range_high:
            return "above_hub"
        elif current_price < last_hub.range_low:
            return "below_hub"
        else:
            return "in_hub"


def analyze_with_config(
    df: pd.DataFrame,
    code: str,
    config: StockTypeConfig,
) -> ChanTheoryResult:
    """
    使用指定配置进行缠论分析的便捷函数

    Args:
        df: K线数据
        code: 股票代码
        config: 股票类型配置

    Returns:
        ChanTheoryResult 缠论分析结果
    """
    analyzer = ChanTheoryAnalyzer(
        min_pen_size=config.min_pen_size,
        fractal_confirm_bars=config.fractal_confirm_bars,
    )
    return analyzer.analyze(df, code, config)
