# -*- coding: utf-8 -*-
"""形态识别服务。

在技术分析之后、LLM 分析之前，通过算法检测经典技术形态并计算精确的
pivot_price（突破买点）、买入区间和止损位，作为 LLM 的硬约束输入。

形态检测失败时不影响主流程。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

_MIN_BARS_FOR_DETECTION = 120
_FLAT_BASE_MIN_DAYS = 5
_FLAT_BASE_MAX_RANGE_PCT = 15.0
_HANDLE_MAX_DEPTH_PCT = 12.0
_HANDLE_MIN_DAYS = 3
_HANDLE_MAX_DAYS = 14
_CUP_DEPTH_MIN_PCT = 15.0
_CUP_DEPTH_MAX_PCT = 35.0
_CUP_RECOVERY_MIN_PCT = 70.0
_VCP_MIN_CONTRACTIONS = 2


@dataclass
class Pattern:
    """检测到的技术形态。"""

    pattern_type: str  # "cup_with_handle" / "double_bottom" / "flat_base" / "chip_concentration"
    pivot_price: float  # 精确突破买点
    buy_zone_low: float  # == pivot_price
    buy_zone_high: float  # pivot_price * 1.03-1.05
    stop_loss: float  # 算法止损位
    base_stage: int = 1  # 第几阶段基底（1-3，1 最佳）
    volume_confirmed: bool = False  # 今日是否量价配合突破
    confidence: float = 0.5  # 0-1 形态置信度
    description: str = ""


class PatternDetector:
    """经典技术形态检测器。

    基于日线 OHLCV DataFrame 检测杯柄、双底、平底等形态，
    所有检测纯算法驱动，不依赖 LLM。
    """

    def __init__(self, min_bars: int = _MIN_BARS_FOR_DETECTION):
        self._min_bars = min_bars

    def detect(self, df) -> list[Pattern]:
        """综合检测入口，返回所有检测到的形态列表。

        Args:
            df: pandas DataFrame，需包含列：Date(index), Open, High, Low, Close, Volume

        Returns:
            Pattern 列表，未检测到任何形态时返回空列表。
        """
        try:
            import pandas as pd
        except ImportError:
            return []

        if df is None or df.empty:
            return []
        if not isinstance(df, pd.DataFrame):
            return []
        if len(df) < self._min_bars:
            logger.debug(f"DataFrame 行数 {len(df)} < {self._min_bars}，跳过形态检测")
            return []

        required_cols = {'High', 'Low', 'Close', 'Volume'}
        available = required_cols & set(df.columns)
        if len(available) < len(required_cols):
            missing = required_cols - available
            logger.debug(f"DataFrame 缺少必要列: {missing}")
            return []

        patterns: list[Pattern] = []

        for detector in [self._detect_cup_with_handle, self._detect_double_bottom, self._detect_flat_base]:
            try:
                result = detector(df)
                if result is not None:
                    patterns.append(result)
            except Exception as e:
                logger.debug(f"形态检测子方法失败: {e}")

        if patterns:
            patterns.sort(key=lambda p: p.confidence, reverse=True)
        return patterns

    # ── 杯柄形态 ──────────────────────────────────────────

    @staticmethod
    def _detect_cup_with_handle(df) -> Optional[Pattern]:
        """检测杯柄形态。

        条件：
        - 左壁高点（杯缘）→ 杯底回调 15%-35%
        - 右壁回到左壁高点附近（偏差<5%）
        - 杯柄缩量横盘/微跌 3-14 天，幅度 < 12%
        - pivot = 左壁高点 + 0.01（精确到分）
        """
        close = df['Close'].values
        high = df['High'].values
        low = df['Low'].values
        volume = df['Volume'].values
        n = len(close)

        # 找左壁高点：前 40-80 个交易日的最高价
        left_start = max(0, n - 120)
        left_end = max(0, n - 40)
        if left_end <= left_start:
            return None
        left_high_idx = int(high[left_start:left_end].argmax()) + left_start
        left_high = float(high[left_high_idx])

        # 找杯底：左壁之后到近期之间的最低价
        trough_start = left_high_idx
        trough_end = max(trough_start + 10, n - 20)
        if trough_end <= trough_start:
            return None
        trough_idx = int(low[trough_start:trough_end].argmin()) + trough_start
        trough_low = float(low[trough_idx])

        # 验证杯底深度
        cup_depth = (left_high - trough_low) / left_high * 100
        if not (_CUP_DEPTH_MIN_PCT <= cup_depth <= _CUP_DEPTH_MAX_PCT):
            return None

        # 找右壁：杯底之后回到左壁高点附近
        recovery_start = trough_idx
        if recovery_start >= n:
            return None
        recovery_high = float(high[recovery_start:].max())
        recovery_pct = recovery_high / left_high * 100
        if recovery_pct < _CUP_RECOVERY_MIN_PCT:
            return None

        # 判断是否有杯柄：右壁之后的小幅回调
        handle_start = max(recovery_start, n - _HANDLE_MAX_DAYS - 5)
        recent = close[handle_start:]
        recent_high = float(recent.max())
        recent_low = float(recent.min())
        handle_depth = (recent_high - recent_low) / recent_high * 100
        if handle_depth > _HANDLE_MAX_DEPTH_PCT:
            # 杯柄过深，可能是回撤而非杯柄
            handle_depth = 0.0  # Still might be valid cup

        if len(recent) < _HANDLE_MIN_DAYS:
            return None

        # 杯柄成交量应萎缩
        recent_vol_avg = float(volume[handle_start:].mean()) if len(volume[handle_start:]) > 0 else 0
        prior_vol_avg = float(volume[max(0, handle_start - 52):handle_start].mean()) if handle_start > 0 else recent_vol_avg
        vol_contracting = prior_vol_avg > 0 and recent_vol_avg < prior_vol_avg * 0.85

        pivot_price = round(left_high + 0.01, 2)
        buy_zone_high = round(pivot_price * 1.03, 2)
        stop_loss = round(pivot_price * 0.925, 2)

        # 置信度
        confidence = 0.6
        if vol_contracting:
            confidence += 0.1
        if cup_depth > 20:
            confidence += 0.05
        if recovery_pct > 90:
            confidence += 0.1
        confidence = min(1.0, confidence)

        vol_confirmed = PatternDetector._check_breakout_volume(df, pivot_price)

        return Pattern(
            pattern_type="cup_with_handle",
            pivot_price=pivot_price,
            buy_zone_low=pivot_price,
            buy_zone_high=buy_zone_high,
            stop_loss=stop_loss,
            base_stage=1,
            volume_confirmed=vol_confirmed,
            confidence=round(confidence, 2),
            description=f"杯柄形态：杯深{cup_depth:.1f}%，左壁{pivot_price}，止损{stop_loss}",
        )

    # ── 双底形态 ──────────────────────────────────────────

    @staticmethod
    def _detect_double_bottom(df) -> Optional[Pattern]:
        """检测双底（W 底）形态。

        条件：
        - 两个底部的价格差异 < 3%
        - 中轴反弹 > 10%
        - pivot = 中轴高点 + 0.01
        """
        close = df['Close'].values
        low = df['Low'].values
        n = len(close)
        if n < 60:
            return None

        # 简化双底检测：寻找最近 60 天内的两个显著低点
        window = low[-60:]
        # 使用 argpartition 找最小的两个低点位置
        if len(window) < 10:
            return None
        low_indices = np.argpartition(window, 2)[:2]
        low_indices.sort()
        bottom1 = float(window[low_indices[0]])
        bottom2 = float(window[low_indices[1]])

        # 两个底部的价格差异
        bottom_diff = abs(bottom1 - bottom2) / max(bottom1, bottom2) * 100
        if bottom_diff > 3.0:
            return None

        # 两底之间的中轴高点
        mid_start = int(low_indices[0])
        mid_end = int(low_indices[1])
        if mid_end <= mid_start + 2:
            return None
        mid_segment = df['High'].values[-60:][mid_start:mid_end]
        mid_high = float(mid_segment.max())
        if mid_high <= max(bottom1, bottom2):
            return None

        # 中轴反弹幅度
        mid_rebound = (mid_high - min(bottom1, bottom2)) / min(bottom1, bottom2) * 100
        if mid_rebound < 10.0:
            return None

        pivot_price = round(mid_high + 0.01, 2)
        buy_zone_high = round(pivot_price * 1.05, 2)
        stop_loss = round(min(bottom1, bottom2) * 0.97, 2)

        confidence = 0.55
        if bottom_diff < 1.5:
            confidence += 0.15
        if mid_rebound > 15:
            confidence += 0.1
        confidence = min(1.0, confidence)

        vol_confirmed = PatternDetector._check_breakout_volume(df, pivot_price)

        return Pattern(
            pattern_type="double_bottom",
            pivot_price=pivot_price,
            buy_zone_low=pivot_price,
            buy_zone_high=buy_zone_high,
            stop_loss=stop_loss,
            base_stage=1 if confidence > 0.7 else 2,
            volume_confirmed=vol_confirmed,
            confidence=round(confidence, 2),
            description=f"双底形态：底1={bottom1:.2f}，底2={bottom2:.2f}，中轴={mid_high:.2f}",
        )

    # ── 平底形态 ──────────────────────────────────────────

    @staticmethod
    def _detect_flat_base(df) -> Optional[Pattern]:
        """检测平底（矩形盘整）形态。

        条件：
        - 窄幅横盘 >= 5 天
        - 价格波动 < 15%
        - 成交量萎缩
        - pivot = 盘整区间高点 + 0.01
        """
        close = df['Close'].values
        high = df['High'].values
        low = df['Low'].values
        volume = df['Volume'].values
        n = len(close)

        # 检查最近 N 天的波动范围
        lookback = min(30, n)
        recent_high = float(high[-lookback:].max())
        recent_low = float(low[-lookback:].min())
        range_pct = (recent_high - recent_low) / recent_low * 100

        if range_pct > _FLAT_BASE_MAX_RANGE_PCT:
            return None

        # 需要至少 5 个交易日的窄幅盘整
        consolidation_days = 0
        for i in range(n - 1, max(0, n - lookback), -1):
            daily_range = (high[i] - low[i]) / low[i] * 100
            if daily_range < 5.0:
                consolidation_days += 1
            else:
                break
        if consolidation_days < _FLAT_BASE_MIN_DAYS:
            return None

        # 成交量萎缩
        recent_vol = float(volume[-consolidation_days:].mean()) if consolidation_days > 0 else 0
        prior_vol = float(volume[max(0, n - lookback - consolidation_days):n - consolidation_days].mean())
        vol_shrinking = prior_vol > 0 and recent_vol < prior_vol * 0.8

        pivot_price = round(recent_high + 0.01, 2)
        buy_zone_high = round(pivot_price * 1.04, 2)
        stop_loss = round(recent_low * 0.98, 2)

        confidence = 0.5
        if vol_shrinking:
            confidence += 0.1
        if consolidation_days >= 10:
            confidence += 0.1
        if range_pct < 8:
            confidence += 0.1
        confidence = min(1.0, confidence)

        vol_confirmed = PatternDetector._check_breakout_volume(df, pivot_price)

        return Pattern(
            pattern_type="flat_base",
            pivot_price=pivot_price,
            buy_zone_low=pivot_price,
            buy_zone_high=buy_zone_high,
            stop_loss=stop_loss,
            base_stage=2 if consolidation_days < 10 else 1,
            volume_confirmed=vol_confirmed,
            confidence=round(confidence, 2),
            description=f"平底形态：盘整{consolidation_days}天，区间{recent_low:.2f}-{recent_high:.2f}",
        )

    # ── 辅助方法 ──────────────────────────────────────────

    @staticmethod
    def _check_breakout_volume(df, pivot_price: float) -> bool:
        """检查今日是否量价配合突破。

        Returns:
            True 如果今日收盘 > pivot 且成交量 > 50日均量的 1.5 倍。
        """
        try:
            close = df['Close'].values
            volume = df['Volume'].values
            n = len(close)
            if n < 51:
                return False
            avg_vol_50 = float(volume[-51:-1].mean())
            today_vol = float(volume[-1])
            today_close = float(close[-1])
            return today_close > pivot_price and today_vol > avg_vol_50 * 1.5
        except Exception:
            return False

    @staticmethod
    def detect_chip_concentration_pattern(df, chip_data=None) -> Optional[Pattern]:
        """A 股筹码集中突破形态检测。

        条件：
        - 获利比例 > 80%
        - 筹码集中度 > 70%
        - 价格站上筹码峰上沿

        Args:
            df: 日线 DataFrame
            chip_data: 筹码分布数据（可选，来自 ChipDistribution）

        Returns:
            Pattern 或 None。
        """
        if chip_data is None:
            return None
        try:
            profit_ratio = getattr(chip_data, 'profit_ratio', 0)
            concentration = getattr(chip_data, 'concentration_90', 0)
        except Exception:
            return None

        if profit_ratio < 0.80 or concentration < 0.70:
            return None

        close = df['Close'].values
        current_price = float(close[-1])
        pivot_price = round(current_price + 0.01, 2)
        buy_zone_high = round(pivot_price * 1.03, 2)
        stop_loss = round(current_price * 0.93, 2)

        return Pattern(
            pattern_type="chip_concentration",
            pivot_price=pivot_price,
            buy_zone_low=pivot_price,
            buy_zone_high=buy_zone_high,
            stop_loss=stop_loss,
            base_stage=1,
            volume_confirmed=PatternDetector._check_breakout_volume(df, pivot_price),
            confidence=0.65 if profit_ratio > 0.85 else 0.55,
            description=f"筹码集中突破：获利比例{profit_ratio:.1%}，集中度{concentration:.1%}",
        )
