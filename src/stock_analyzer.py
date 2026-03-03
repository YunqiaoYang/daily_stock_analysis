# -*- coding: utf-8 -*-
"""
===================================
趋势交易分析器 - 基于用户交易理念
===================================

交易理念核心原则：
1. 严进策略 - 不追高，追求每笔交易成功率
2. 趋势交易 - MA5>MA10>MA20 多头排列，顺势而为
3. 效率优先 - 关注筹码结构好的股票
4. 买点偏好 - 在 MA5/MA10 附近回踩买入

技术标准：
- 多头排列：MA5 > MA10 > MA20
- 乖离率：(Close - MA5) / MA5 < 5%（不追高）
- 量能形态：缩量回调优先
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Any, List
from enum import Enum

import pandas as pd
import numpy as np

from src.config import get_config

logger = logging.getLogger(__name__)


class TrendStatus(Enum):
    """趋势状态枚举"""
    STRONG_BULL = "强势多头"      # MA5 > MA10 > MA20，且间距扩大
    BULL = "多头排列"             # MA5 > MA10 > MA20
    WEAK_BULL = "弱势多头"        # MA5 > MA10，但 MA10 < MA20
    CONSOLIDATION = "盘整"        # 均线缠绕
    WEAK_BEAR = "弱势空头"        # MA5 < MA10，但 MA10 > MA20
    BEAR = "空头排列"             # MA5 < MA10 < MA20
    STRONG_BEAR = "强势空头"      # MA5 < MA10 < MA20，且间距扩大


class VolumeStatus(Enum):
    """量能状态枚举"""
    HEAVY_VOLUME_UP = "放量上涨"       # 量价齐升
    HEAVY_VOLUME_DOWN = "放量下跌"     # 放量杀跌
    SHRINK_VOLUME_UP = "缩量上涨"      # 无量上涨
    SHRINK_VOLUME_DOWN = "缩量回调"    # 缩量回调（好）
    NORMAL = "量能正常"


class BuySignal(Enum):
    """买入信号枚举"""
    STRONG_BUY = "强烈买入"       # 多条件满足
    BUY = "买入"                  # 基本条件满足
    HOLD = "持有"                 # 已持有可继续
    WAIT = "观望"                 # 等待更好时机
    SELL = "卖出"                 # 趋势转弱
    STRONG_SELL = "强烈卖出"      # 趋势破坏


class MACDStatus(Enum):
    """MACD状态枚举"""
    GOLDEN_CROSS_ZERO = "零轴上金叉"      # DIF上穿DEA，且在零轴上方
    GOLDEN_CROSS = "金叉"                # DIF上穿DEA
    BULLISH = "多头"                    # DIF>DEA>0
    CROSSING_UP = "上穿零轴"             # DIF上穿零轴
    CROSSING_DOWN = "下穿零轴"           # DIF下穿零轴
    BEARISH = "空头"                    # DIF<DEA<0
    DEATH_CROSS = "死叉"                # DIF下穿DEA


class RSIStatus(Enum):
    """RSI状态枚举"""
    OVERBOUGHT = "超买"        # RSI > 70
    STRONG_BUY = "强势买入"    # 50 < RSI < 70
    NEUTRAL = "中性"          # 40 <= RSI <= 60
    WEAK = "弱势"             # 30 < RSI < 40
    OVERSOLD = "超卖"         # RSI < 30


@dataclass
class TrendAnalysisResult:
    """趋势分析结果"""
    code: str
    
    # 趋势判断
    trend_status: TrendStatus = TrendStatus.CONSOLIDATION
    ma_alignment: str = ""           # 均线排列描述
    trend_strength: float = 0.0      # 趋势强度 0-100
    
    # 均线数据
    ma5: float = 0.0
    ma10: float = 0.0
    ma20: float = 0.0
    ma60: float = 0.0
    current_price: float = 0.0
    
    # 乖离率（与 MA5 的偏离度）
    bias_ma5: float = 0.0            # (Close - MA5) / MA5 * 100
    bias_ma10: float = 0.0
    bias_ma20: float = 0.0
    
    # 量能分析
    volume_status: VolumeStatus = VolumeStatus.NORMAL
    volume_ratio_5d: float = 0.0     # 当日成交量/5日均量
    volume_trend: str = ""           # 量能趋势描述
    
    # 支撑压力
    support_ma5: bool = False        # MA5 是否构成支撑
    support_ma10: bool = False       # MA10 是否构成支撑
    resistance_levels: List[float] = field(default_factory=list)
    support_levels: List[float] = field(default_factory=list)

    # MACD 指标
    macd_dif: float = 0.0          # DIF 快线
    macd_dea: float = 0.0          # DEA 慢线
    macd_bar: float = 0.0           # MACD 柱状图
    macd_status: MACDStatus = MACDStatus.BULLISH
    macd_signal: str = ""            # MACD 信号描述

    # RSI 指标
    rsi_6: float = 0.0              # RSI(6) 短期
    rsi_12: float = 0.0             # RSI(12) 中期
    rsi_24: float = 0.0             # RSI(24) 长期
    rsi_status: RSIStatus = RSIStatus.NEUTRAL
    rsi_signal: str = ""              # RSI 信号描述

    # 买入信号
    buy_signal: BuySignal = BuySignal.WAIT
    signal_score: int = 0            # 综合评分 0-100
    signal_reasons: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'trend_status': self.trend_status.value,
            'ma_alignment': self.ma_alignment,
            'trend_strength': self.trend_strength,
            'ma5': self.ma5,
            'ma10': self.ma10,
            'ma20': self.ma20,
            'ma60': self.ma60,
            'current_price': self.current_price,
            'bias_ma5': self.bias_ma5,
            'bias_ma10': self.bias_ma10,
            'bias_ma20': self.bias_ma20,
            'volume_status': self.volume_status.value,
            'volume_ratio_5d': self.volume_ratio_5d,
            'volume_trend': self.volume_trend,
            'support_ma5': self.support_ma5,
            'support_ma10': self.support_ma10,
            'buy_signal': self.buy_signal.value,
            'signal_score': self.signal_score,
            'signal_reasons': self.signal_reasons,
            'risk_factors': self.risk_factors,
            'macd_dif': self.macd_dif,
            'macd_dea': self.macd_dea,
            'macd_bar': self.macd_bar,
            'macd_status': self.macd_status.value,
            'macd_signal': self.macd_signal,
            'rsi_6': self.rsi_6,
            'rsi_12': self.rsi_12,
            'rsi_24': self.rsi_24,
            'rsi_status': self.rsi_status.value,
            'rsi_signal': self.rsi_signal,
        }


class StockTrendAnalyzer:
    """
    股票趋势分析器

    基于用户交易理念实现：
    1. 趋势判断 - MA5>MA10>MA20 多头排列
    2. 乖离率检测 - 不追高，偏离 MA5 超过 5% 不买
    3. 量能分析 - 偏好缩量回调
    4. 买点识别 - 回踩 MA5/MA10 支撑
    5. MACD 指标 - 趋势确认和金叉死叉信号
    6. RSI 指标 - 超买超卖判断
    """
    
    # 交易参数配置（BIAS_THRESHOLD 从 Config 读取，见 _generate_signal）
    VOLUME_SHRINK_RATIO = 0.7   # 缩量判断阈值（当日量/5日均量）
    VOLUME_HEAVY_RATIO = 1.5    # 放量判断阈值
    MA_SUPPORT_TOLERANCE = 0.02  # MA 支撑判断容忍度（2%）

    # MACD 参数（标准12/26/9）
    MACD_FAST = 12              # 快线周期
    MACD_SLOW = 26             # 慢线周期
    MACD_SIGNAL = 9             # 信号线周期

    # RSI 参数
    RSI_SHORT = 6               # 短期RSI周期
    RSI_MID = 12               # 中期RSI周期
    RSI_LONG = 24              # 长期RSI周期
    RSI_OVERBOUGHT = 70        # 超买阈值
    RSI_OVERSOLD = 30          # 超卖阈值
    
    def __init__(self):
        """初始化分析器"""
        pass
    
    def analyze(self, df: pd.DataFrame, code: str) -> TrendAnalysisResult:
        """
        分析股票趋势
        
        Args:
            df: 包含 OHLCV 数据的 DataFrame
            code: 股票代码
            
        Returns:
            TrendAnalysisResult 分析结果
        """
        result = TrendAnalysisResult(code=code)
        
        if df is None or df.empty or len(df) < 20:
            logger.warning(f"{code} 数据不足，无法进行趋势分析")
            result.risk_factors.append("数据不足，无法完成分析")
            return result
        
        # 确保数据按日期排序
        df = df.sort_values('date').reset_index(drop=True)
        
        # 计算均线
        df = self._calculate_mas(df)

        # 计算 MACD 和 RSI
        df = self._calculate_macd(df)
        df = self._calculate_rsi(df)

        # 获取最新数据
        latest = df.iloc[-1]
        result.current_price = float(latest['close'])
        result.ma5 = float(latest['MA5'])
        result.ma10 = float(latest['MA10'])
        result.ma20 = float(latest['MA20'])
        result.ma60 = float(latest.get('MA60', 0))

        # 1. 趋势判断
        self._analyze_trend(df, result)

        # 2. 乖离率计算
        self._calculate_bias(result)

        # 3. 量能分析
        self._analyze_volume(df, result)

        # 4. 支撑压力分析
        self._analyze_support_resistance(df, result)

        # 5. MACD 分析
        self._analyze_macd(df, result)

        # 6. RSI 分析
        self._analyze_rsi(df, result)

        # 7. 生成买入信号
        self._generate_signal(result)

        return result
    
    def _calculate_mas(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算均线"""
        df = df.copy()
        df['MA5'] = df['close'].rolling(window=5).mean()
        df['MA10'] = df['close'].rolling(window=10).mean()
        df['MA20'] = df['close'].rolling(window=20).mean()
        if len(df) >= 60:
            df['MA60'] = df['close'].rolling(window=60).mean()
        else:
            df['MA60'] = df['MA20']  # 数据不足时使用 MA20 替代
        return df

    def _calculate_macd(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 MACD 指标

        公式：
        - EMA(12)：12日指数移动平均
        - EMA(26)：26日指数移动平均
        - DIF = EMA(12) - EMA(26)
        - DEA = EMA(DIF, 9)
        - MACD = (DIF - DEA) * 2
        """
        df = df.copy()

        # 计算快慢线 EMA
        ema_fast = df['close'].ewm(span=self.MACD_FAST, adjust=False).mean()
        ema_slow = df['close'].ewm(span=self.MACD_SLOW, adjust=False).mean()

        # 计算快线 DIF
        df['MACD_DIF'] = ema_fast - ema_slow

        # 计算信号线 DEA
        df['MACD_DEA'] = df['MACD_DIF'].ewm(span=self.MACD_SIGNAL, adjust=False).mean()

        # 计算柱状图
        df['MACD_BAR'] = (df['MACD_DIF'] - df['MACD_DEA']) * 2

        return df

    def _calculate_rsi(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 RSI 指标

        公式：
        - RS = 平均上涨幅度 / 平均下跌幅度
        - RSI = 100 - (100 / (1 + RS))
        """
        df = df.copy()

        for period in [self.RSI_SHORT, self.RSI_MID, self.RSI_LONG]:
            # 计算价格变化
            delta = df['close'].diff()

            # 分离上涨和下跌
            gain = delta.where(delta > 0, 0)
            loss = -delta.where(delta < 0, 0)

            # 计算平均涨跌幅
            avg_gain = gain.rolling(window=period).mean()
            avg_loss = loss.rolling(window=period).mean()

            # 计算 RS 和 RSI
            rs = avg_gain / avg_loss
            rsi = 100 - (100 / (1 + rs))

            # 填充 NaN 值
            rsi = rsi.fillna(50)  # 默认中性值

            # 添加到 DataFrame
            col_name = f'RSI_{period}'
            df[col_name] = rsi

        return df
    
    def _analyze_trend(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析趋势状态
        
        核心逻辑：判断均线排列和趋势强度
        """
        ma5, ma10, ma20 = result.ma5, result.ma10, result.ma20
        
        # 判断均线排列
        if ma5 > ma10 > ma20:
            # 检查间距是否在扩大（强势）
            prev = df.iloc[-5] if len(df) >= 5 else df.iloc[-1]
            prev_spread = (prev['MA5'] - prev['MA20']) / prev['MA20'] * 100 if prev['MA20'] > 0 else 0
            curr_spread = (ma5 - ma20) / ma20 * 100 if ma20 > 0 else 0
            
            if curr_spread > prev_spread and curr_spread > 5:
                result.trend_status = TrendStatus.STRONG_BULL
                result.ma_alignment = "强势多头排列，均线发散上行"
                result.trend_strength = 90
            else:
                result.trend_status = TrendStatus.BULL
                result.ma_alignment = "多头排列 MA5>MA10>MA20"
                result.trend_strength = 75
                
        elif ma5 > ma10 and ma10 <= ma20:
            result.trend_status = TrendStatus.WEAK_BULL
            result.ma_alignment = "弱势多头，MA5>MA10 但 MA10≤MA20"
            result.trend_strength = 55
            
        elif ma5 < ma10 < ma20:
            prev = df.iloc[-5] if len(df) >= 5 else df.iloc[-1]
            prev_spread = (prev['MA20'] - prev['MA5']) / prev['MA5'] * 100 if prev['MA5'] > 0 else 0
            curr_spread = (ma20 - ma5) / ma5 * 100 if ma5 > 0 else 0
            
            if curr_spread > prev_spread and curr_spread > 5:
                result.trend_status = TrendStatus.STRONG_BEAR
                result.ma_alignment = "强势空头排列，均线发散下行"
                result.trend_strength = 10
            else:
                result.trend_status = TrendStatus.BEAR
                result.ma_alignment = "空头排列 MA5<MA10<MA20"
                result.trend_strength = 25
                
        elif ma5 < ma10 and ma10 >= ma20:
            result.trend_status = TrendStatus.WEAK_BEAR
            result.ma_alignment = "弱势空头，MA5<MA10 但 MA10≥MA20"
            result.trend_strength = 40
            
        else:
            result.trend_status = TrendStatus.CONSOLIDATION
            result.ma_alignment = "均线缠绕，趋势不明"
            result.trend_strength = 50
    
    def _calculate_bias(self, result: TrendAnalysisResult) -> None:
        """
        计算乖离率
        
        乖离率 = (现价 - 均线) / 均线 * 100%
        
        严进策略：乖离率超过 5% 不追高
        """
        price = result.current_price
        
        if result.ma5 > 0:
            result.bias_ma5 = (price - result.ma5) / result.ma5 * 100
        if result.ma10 > 0:
            result.bias_ma10 = (price - result.ma10) / result.ma10 * 100
        if result.ma20 > 0:
            result.bias_ma20 = (price - result.ma20) / result.ma20 * 100
    
    def _analyze_volume(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析量能
        
        偏好：缩量回调 > 放量上涨 > 缩量上涨 > 放量下跌
        """
        if len(df) < 5:
            return
        
        latest = df.iloc[-1]
        vol_5d_avg = df['volume'].iloc[-6:-1].mean()
        
        if vol_5d_avg > 0:
            result.volume_ratio_5d = float(latest['volume']) / vol_5d_avg
        
        # 判断价格变化
        prev_close = df.iloc[-2]['close']
        price_change = (latest['close'] - prev_close) / prev_close * 100
        
        # 量能状态判断
        if result.volume_ratio_5d >= self.VOLUME_HEAVY_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_UP
                result.volume_trend = "放量上涨，多头力量强劲"
            else:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_DOWN
                result.volume_trend = "放量下跌，注意风险"
        elif result.volume_ratio_5d <= self.VOLUME_SHRINK_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_UP
                result.volume_trend = "缩量上涨，上攻动能不足"
            else:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_DOWN
                result.volume_trend = "缩量回调，洗盘特征明显（好）"
        else:
            result.volume_status = VolumeStatus.NORMAL
            result.volume_trend = "量能正常"
    
    def _analyze_support_resistance(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析支撑压力位
        
        买点偏好：回踩 MA5/MA10 获得支撑
        """
        price = result.current_price
        
        # 检查是否在 MA5 附近获得支撑
        if result.ma5 > 0:
            ma5_distance = abs(price - result.ma5) / result.ma5
            if ma5_distance <= self.MA_SUPPORT_TOLERANCE and price >= result.ma5:
                result.support_ma5 = True
                result.support_levels.append(result.ma5)
        
        # 检查是否在 MA10 附近获得支撑
        if result.ma10 > 0:
            ma10_distance = abs(price - result.ma10) / result.ma10
            if ma10_distance <= self.MA_SUPPORT_TOLERANCE and price >= result.ma10:
                result.support_ma10 = True
                if result.ma10 not in result.support_levels:
                    result.support_levels.append(result.ma10)
        
        # MA20 作为重要支撑
        if result.ma20 > 0 and price >= result.ma20:
            result.support_levels.append(result.ma20)
        
        # 近期高点作为压力
        if len(df) >= 20:
            recent_high = df['high'].iloc[-20:].max()
            if recent_high > price:
                result.resistance_levels.append(recent_high)

    def _analyze_macd(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 MACD 指标

        核心信号：
        - 零轴上金叉：最强买入信号
        - 金叉：DIF 上穿 DEA
        - 死叉：DIF 下穿 DEA
        """
        if len(df) < self.MACD_SLOW:
            result.macd_signal = "数据不足"
            return

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        # 获取 MACD 数据
        result.macd_dif = float(latest['MACD_DIF'])
        result.macd_dea = float(latest['MACD_DEA'])
        result.macd_bar = float(latest['MACD_BAR'])

        # 判断金叉死叉
        prev_dif_dea = prev['MACD_DIF'] - prev['MACD_DEA']
        curr_dif_dea = result.macd_dif - result.macd_dea

        # 金叉：DIF 上穿 DEA
        is_golden_cross = prev_dif_dea <= 0 and curr_dif_dea > 0

        # 死叉：DIF 下穿 DEA
        is_death_cross = prev_dif_dea >= 0 and curr_dif_dea < 0

        # 零轴穿越
        prev_zero = prev['MACD_DIF']
        curr_zero = result.macd_dif
        is_crossing_up = prev_zero <= 0 and curr_zero > 0
        is_crossing_down = prev_zero >= 0 and curr_zero < 0

        # 判断 MACD 状态
        if is_golden_cross and curr_zero > 0:
            result.macd_status = MACDStatus.GOLDEN_CROSS_ZERO
            result.macd_signal = "⭐ 零轴上金叉，强烈买入信号！"
        elif is_crossing_up:
            result.macd_status = MACDStatus.CROSSING_UP
            result.macd_signal = "⚡ DIF上穿零轴，趋势转强"
        elif is_golden_cross:
            result.macd_status = MACDStatus.GOLDEN_CROSS
            result.macd_signal = "✅ 金叉，趋势向上"
        elif is_death_cross:
            result.macd_status = MACDStatus.DEATH_CROSS
            result.macd_signal = "❌ 死叉，趋势向下"
        elif is_crossing_down:
            result.macd_status = MACDStatus.CROSSING_DOWN
            result.macd_signal = "⚠️ DIF下穿零轴，趋势转弱"
        elif result.macd_dif > 0 and result.macd_dea > 0:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = "✓ 多头排列，持续上涨"
        elif result.macd_dif < 0 and result.macd_dea < 0:
            result.macd_status = MACDStatus.BEARISH
            result.macd_signal = "⚠ 空头排列，持续下跌"
        else:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = " MACD 中性区域"

    def _analyze_rsi(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 RSI 指标

        核心判断：
        - RSI > 70：超买，谨慎追高
        - RSI < 30：超卖，关注反弹
        - 40-60：中性区域
        """
        if len(df) < self.RSI_LONG:
            result.rsi_signal = "数据不足"
            return

        latest = df.iloc[-1]

        # 获取 RSI 数据
        result.rsi_6 = float(latest[f'RSI_{self.RSI_SHORT}'])
        result.rsi_12 = float(latest[f'RSI_{self.RSI_MID}'])
        result.rsi_24 = float(latest[f'RSI_{self.RSI_LONG}'])

        # 以中期 RSI(12) 为主进行判断
        rsi_mid = result.rsi_12

        # 判断 RSI 状态
        if rsi_mid > self.RSI_OVERBOUGHT:
            result.rsi_status = RSIStatus.OVERBOUGHT
            result.rsi_signal = f"⚠️ RSI超买({rsi_mid:.1f}>70)，短期回调风险高"
        elif rsi_mid > 60:
            result.rsi_status = RSIStatus.STRONG_BUY
            result.rsi_signal = f"✅ RSI强势({rsi_mid:.1f})，多头力量充足"
        elif rsi_mid >= 40:
            result.rsi_status = RSIStatus.NEUTRAL
            result.rsi_signal = f" RSI中性({rsi_mid:.1f})，震荡整理中"
        elif rsi_mid >= self.RSI_OVERSOLD:
            result.rsi_status = RSIStatus.WEAK
            result.rsi_signal = f"⚡ RSI弱势({rsi_mid:.1f})，关注反弹"
        else:
            result.rsi_status = RSIStatus.OVERSOLD
            result.rsi_signal = f"⭐ RSI超卖({rsi_mid:.1f}<30)，反弹机会大"

    def _generate_signal(self, result: TrendAnalysisResult) -> None:
        """
        生成买入信号

        综合评分系统：
        - 趋势（30分）：多头排列得分高
        - 乖离率（20分）：接近 MA5 得分高
        - 量能（15分）：缩量回调得分高
        - 支撑（10分）：获得均线支撑得分高
        - MACD（15分）：金叉和多头得分高
        - RSI（10分）：超卖和强势得分高
        """
        score = 0
        reasons = []
        risks = []

        # === 趋势评分（30分）===
        trend_scores = {
            TrendStatus.STRONG_BULL: 30,
            TrendStatus.BULL: 26,
            TrendStatus.WEAK_BULL: 18,
            TrendStatus.CONSOLIDATION: 12,
            TrendStatus.WEAK_BEAR: 8,
            TrendStatus.BEAR: 4,
            TrendStatus.STRONG_BEAR: 0,
        }
        trend_score = trend_scores.get(result.trend_status, 12)
        score += trend_score

        if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            reasons.append(f"✅ {result.trend_status.value}，顺势做多")
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            risks.append(f"⚠️ {result.trend_status.value}，不宜做多")

        # === 乖离率评分（20分，强势趋势补偿）===
        bias = result.bias_ma5
        if bias != bias or bias is None:  # NaN or None defense
            bias = 0.0
        base_threshold = get_config().bias_threshold

        # Strong trend compensation: relax threshold for STRONG_BULL with high strength
        trend_strength = result.trend_strength if result.trend_strength == result.trend_strength else 0.0
        if result.trend_status == TrendStatus.STRONG_BULL and (trend_strength or 0) >= 70:
            effective_threshold = base_threshold * 1.5
            is_strong_trend = True
        else:
            effective_threshold = base_threshold
            is_strong_trend = False

        if bias < 0:
            # Price below MA5 (pullback)
            if bias > -3:
                score += 20
                reasons.append(f"✅ 价格略低于MA5({bias:.1f}%)，回踩买点")
            elif bias > -5:
                score += 16
                reasons.append(f"✅ 价格回踩MA5({bias:.1f}%)，观察支撑")
            else:
                score += 8
                risks.append(f"⚠️ 乖离率过大({bias:.1f}%)，可能破位")
        elif bias < 2:
            score += 18
            reasons.append(f"✅ 价格贴近MA5({bias:.1f}%)，介入好时机")
        elif bias < base_threshold:
            score += 14
            reasons.append(f"⚡ 价格略高于MA5({bias:.1f}%)，可小仓介入")
        elif bias > effective_threshold:
            score += 4
            risks.append(
                f"❌ 乖离率过高({bias:.1f}%>{effective_threshold:.1f}%)，严禁追高！"
            )
        elif bias > base_threshold and is_strong_trend:
            score += 10
            reasons.append(
                f"⚡ 强势趋势中乖离率偏高({bias:.1f}%)，可轻仓追踪"
            )
        else:
            score += 4
            risks.append(
                f"❌ 乖离率过高({bias:.1f}%>{base_threshold:.1f}%)，严禁追高！"
            )

        # === 量能评分（15分）===
        volume_scores = {
            VolumeStatus.SHRINK_VOLUME_DOWN: 15,  # 缩量回调最佳
            VolumeStatus.HEAVY_VOLUME_UP: 12,     # 放量上涨次之
            VolumeStatus.NORMAL: 10,
            VolumeStatus.SHRINK_VOLUME_UP: 6,     # 无量上涨较差
            VolumeStatus.HEAVY_VOLUME_DOWN: 0,    # 放量下跌最差
        }
        vol_score = volume_scores.get(result.volume_status, 8)
        score += vol_score

        if result.volume_status == VolumeStatus.SHRINK_VOLUME_DOWN:
            reasons.append("✅ 缩量回调，主力洗盘")
        elif result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
            risks.append("⚠️ 放量下跌，注意风险")

        # === 支撑评分（10分）===
        if result.support_ma5:
            score += 5
            reasons.append("✅ MA5支撑有效")
        if result.support_ma10:
            score += 5
            reasons.append("✅ MA10支撑有效")

        # === MACD 评分（15分）===
        macd_scores = {
            MACDStatus.GOLDEN_CROSS_ZERO: 15,  # 零轴上金叉最强
            MACDStatus.GOLDEN_CROSS: 12,      # 金叉
            MACDStatus.CROSSING_UP: 10,       # 上穿零轴
            MACDStatus.BULLISH: 8,            # 多头
            MACDStatus.BEARISH: 2,            # 空头
            MACDStatus.CROSSING_DOWN: 0,       # 下穿零轴
            MACDStatus.DEATH_CROSS: 0,        # 死叉
        }
        macd_score = macd_scores.get(result.macd_status, 5)
        score += macd_score

        if result.macd_status in [MACDStatus.GOLDEN_CROSS_ZERO, MACDStatus.GOLDEN_CROSS]:
            reasons.append(f"✅ {result.macd_signal}")
        elif result.macd_status in [MACDStatus.DEATH_CROSS, MACDStatus.CROSSING_DOWN]:
            risks.append(f"⚠️ {result.macd_signal}")
        else:
            reasons.append(result.macd_signal)

        # === RSI 评分（10分）===
        rsi_scores = {
            RSIStatus.OVERSOLD: 10,       # 超卖最佳
            RSIStatus.STRONG_BUY: 8,     # 强势
            RSIStatus.NEUTRAL: 5,        # 中性
            RSIStatus.WEAK: 3,            # 弱势
            RSIStatus.OVERBOUGHT: 0,       # 超买最差
        }
        rsi_score = rsi_scores.get(result.rsi_status, 5)
        score += rsi_score

        if result.rsi_status in [RSIStatus.OVERSOLD, RSIStatus.STRONG_BUY]:
            reasons.append(f"✅ {result.rsi_signal}")
        elif result.rsi_status == RSIStatus.OVERBOUGHT:
            risks.append(f"⚠️ {result.rsi_signal}")
        else:
            reasons.append(result.rsi_signal)

        # === 综合判断 ===
        result.signal_score = score
        result.signal_reasons = reasons
        result.risk_factors = risks

        # 生成买入信号（调整阈值以适应新的100分制）
        if score >= 75 and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            result.buy_signal = BuySignal.STRONG_BUY
        elif score >= 60 and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL, TrendStatus.WEAK_BULL]:
            result.buy_signal = BuySignal.BUY
        elif score >= 45:
            result.buy_signal = BuySignal.HOLD
        elif score >= 30:
            result.buy_signal = BuySignal.WAIT
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            result.buy_signal = BuySignal.STRONG_SELL
        else:
            result.buy_signal = BuySignal.SELL
    
    def format_analysis(self, result: TrendAnalysisResult) -> str:
        """
        格式化分析结果为文本

        Args:
            result: 分析结果

        Returns:
            格式化的分析文本
        """
        lines = [
            f"=== {result.code} 趋势分析 ===",
            f"",
            f"📊 趋势判断: {result.trend_status.value}",
            f"   均线排列: {result.ma_alignment}",
            f"   趋势强度: {result.trend_strength}/100",
            f"",
            f"📈 均线数据:",
            f"   现价: {result.current_price:.2f}",
            f"   MA5:  {result.ma5:.2f} (乖离 {result.bias_ma5:+.2f}%)",
            f"   MA10: {result.ma10:.2f} (乖离 {result.bias_ma10:+.2f}%)",
            f"   MA20: {result.ma20:.2f} (乖离 {result.bias_ma20:+.2f}%)",
            f"",
            f"📊 量能分析: {result.volume_status.value}",
            f"   量比(vs5日): {result.volume_ratio_5d:.2f}",
            f"   量能趋势: {result.volume_trend}",
            f"",
            f"📈 MACD指标: {result.macd_status.value}",
            f"   DIF: {result.macd_dif:.4f}",
            f"   DEA: {result.macd_dea:.4f}",
            f"   MACD: {result.macd_bar:.4f}",
            f"   信号: {result.macd_signal}",
            f"",
            f"📊 RSI指标: {result.rsi_status.value}",
            f"   RSI(6): {result.rsi_6:.1f}",
            f"   RSI(12): {result.rsi_12:.1f}",
            f"   RSI(24): {result.rsi_24:.1f}",
            f"   信号: {result.rsi_signal}",
            f"",
            f"🎯 操作建议: {result.buy_signal.value}",
            f"   综合评分: {result.signal_score}/100",
        ]

        if result.signal_reasons:
            lines.append(f"")
            lines.append(f"✅ 买入理由:")
            for reason in result.signal_reasons:
                lines.append(f"   {reason}")

        if result.risk_factors:
            lines.append(f"")
            lines.append(f"⚠️ 风险因素:")
            for risk in result.risk_factors:
                lines.append(f"   {risk}")

        return "\n".join(lines)


# =====================================================
# 美股动态动量分析器 (US Dynamic Momentum Strategy)
# =====================================================


class MomentumBuyMode(Enum):
    """美股买入模式枚举"""
    BREAKOUT = "动量突破"          # 突破关键阻力放量买入
    PULLBACK = "浅回调"            # EMA8/VWAP 回踩买入
    NONE = "无信号"


@dataclass
class USMomentumResult:
    """
    美股动量分析结果

    与 A 股 TrendAnalysisResult 对应，但使用不同指标体系：
    - EMA8/EMA21/SMA50 替代 MA5/MA10/MA20
    - ATR 风控替代固定乖离率
    - RSI(14) 动量区间替代 RSI(6/12/24) 超买超卖
    - VWAP 替代筹码分布
    """
    code: str

    # ========== 趋势判断（EMA 体系）==========
    trend_status: TrendStatus = TrendStatus.CONSOLIDATION
    ma_alignment: str = ""
    trend_strength: float = 0.0

    # 均线数据（美股体系）
    ema8: float = 0.0             # 8日 EMA（超短线生命线）
    ema21: float = 0.0            # 21日 EMA（短中期趋势线）
    sma50: float = 0.0            # 50日 SMA（中期趋势线）
    current_price: float = 0.0

    # 乖离率（EMA8 偏离）- 美股不限制追高，仅作参考
    bias_ema8: float = 0.0
    bias_ema21: float = 0.0

    # ========== ATR 风控 ==========
    atr_14: float = 0.0           # 14日 ATR
    atr_stop_loss: float = 0.0    # ATR 止损位 = 现价 - 2*ATR
    atr_ratio: float = 0.0       # ATR / 现价 * 100（波动率百分比）

    # ========== VWAP ==========
    vwap: float = 0.0             # 成交量加权平均价
    price_vs_vwap: str = ""       # 价格相对 VWAP 位置

    # ========== 量能分析 ==========
    volume_status: VolumeStatus = VolumeStatus.NORMAL
    volume_ratio_10d: float = 0.0  # 当日成交量 / 10日均量（美股用10日）
    volume_trend: str = ""

    # ========== 突破检测 ==========
    is_breakout: bool = False      # 是否突破关键阻力
    breakout_level: float = 0.0    # 突破的价格水平
    is_new_high: bool = False      # 是否创历史新高（20日内）
    consolidation_days: int = 0    # 盘整天数

    # ========== 支撑压力 ==========
    support_ema8: bool = False
    support_ema21: bool = False
    resistance_levels: List[float] = field(default_factory=list)
    support_levels: List[float] = field(default_factory=list)

    # ========== MACD（标准12/26/9）==========
    macd_dif: float = 0.0
    macd_dea: float = 0.0
    macd_bar: float = 0.0
    macd_status: MACDStatus = MACDStatus.BULLISH
    macd_signal: str = ""

    # ========== RSI (14) ==========
    rsi_14: float = 0.0           # 主 RSI（美股标准14日）
    rsi_status: RSIStatus = RSIStatus.NEUTRAL
    rsi_signal: str = ""
    in_momentum_zone: bool = False  # RSI 60-80 动量区间

    # ========== 买入模式与信号 ==========
    buy_mode: MomentumBuyMode = MomentumBuyMode.NONE
    buy_signal: BuySignal = BuySignal.WAIT
    signal_score: int = 0
    signal_reasons: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)

    # ========== K线形态 ==========
    has_pinbar: bool = False       # 下影线（锤子线）
    has_engulfing: bool = False    # 阳包阴

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'market_mode': 'us_momentum',
            'trend_status': self.trend_status.value,
            'ma_alignment': self.ma_alignment,
            'trend_strength': self.trend_strength,
            'ema8': self.ema8,
            'ema21': self.ema21,
            'sma50': self.sma50,
            'current_price': self.current_price,
            'bias_ema8': self.bias_ema8,
            'bias_ema21': self.bias_ema21,
            'atr_14': self.atr_14,
            'atr_stop_loss': self.atr_stop_loss,
            'atr_ratio': self.atr_ratio,
            'vwap': self.vwap,
            'price_vs_vwap': self.price_vs_vwap,
            'volume_status': self.volume_status.value,
            'volume_ratio_10d': self.volume_ratio_10d,
            'volume_trend': self.volume_trend,
            'is_breakout': self.is_breakout,
            'breakout_level': self.breakout_level,
            'is_new_high': self.is_new_high,
            'consolidation_days': self.consolidation_days,
            'support_ema8': self.support_ema8,
            'support_ema21': self.support_ema21,
            'buy_mode': self.buy_mode.value,
            'buy_signal': self.buy_signal.value,
            'signal_score': self.signal_score,
            'signal_reasons': self.signal_reasons,
            'risk_factors': self.risk_factors,
            'macd_dif': self.macd_dif,
            'macd_dea': self.macd_dea,
            'macd_bar': self.macd_bar,
            'macd_status': self.macd_status.value,
            'macd_signal': self.macd_signal,
            'rsi_14': self.rsi_14,
            'rsi_status': self.rsi_status.value,
            'rsi_signal': self.rsi_signal,
            'in_momentum_zone': self.in_momentum_zone,
            'has_pinbar': self.has_pinbar,
            'has_engulfing': self.has_engulfing,
        }


class USStockMomentumAnalyzer:
    """
    美股动态动量分析器 (US Dynamic Momentum Strategy)

    核心理念：
    1. EMA 趋势 - Price > EMA8 > EMA21，反应更快
    2. 动量优先 - RSI 60-80 为动量区间，不恐高
    3. 双模式买入 - 突破放量买入 + 浅回调 EMA8/VWAP 买入
    4. ATR 风控 - 止损 = 现价 - 2*ATR，适应高波动
    5. 宽进严出 - 收盘在 EMA8 上方就持有
    """

    # ========== 参数配置 ==========
    EMA_FAST = 8               # 快线 EMA（超短线生命线）
    EMA_SLOW = 21              # 慢线 EMA
    SMA_TREND = 50             # 中期趋势线

    # ATR 参数
    ATR_PERIOD = 14            # ATR 周期
    ATR_STOP_MULTIPLIER = 2.0  # 止损倍数

    # 量能参数（美股用 10日均量）
    VOLUME_AVG_PERIOD = 10
    VOLUME_BREAKOUT_RATIO = 1.5  # 突破放量阈值
    VOLUME_SHRINK_RATIO = 0.7

    # RSI 参数（美股标准14日）
    RSI_PERIOD = 14
    RSI_MOMENTUM_LOW = 60      # 动量区间下限
    RSI_MOMENTUM_HIGH = 80     # 动量区间上限
    RSI_OVERBOUGHT = 80        # 超买阈值（美股放宽到80）
    RSI_OVERSOLD = 30

    # EMA 支撑判断容忍度（2%）
    EMA_SUPPORT_TOLERANCE = 0.02

    # MACD 参数
    MACD_FAST = 12
    MACD_SLOW = 26
    MACD_SIGNAL = 9

    # 盘整检测参数
    CONSOLIDATION_RANGE_PCT = 5.0   # 盘整区间阈值（%）
    CONSOLIDATION_MIN_DAYS = 5      # 最少盘整天数

    def __init__(self):
        """初始化美股动量分析器"""
        pass

    def analyze(self, df: pd.DataFrame, code: str) -> USMomentumResult:
        """
        分析美股动量趋势

        Args:
            df: 包含 OHLCV 数据的 DataFrame（需含 date/open/high/low/close/volume）
            code: 股票代码

        Returns:
            USMomentumResult 分析结果
        """
        result = USMomentumResult(code=code)

        if df is None or df.empty or len(df) < 21:
            logger.warning(f"{code} 数据不足（<21条），无法进行美股动量分析")
            result.risk_factors.append("数据不足，无法完成分析")
            return result

        # 确保数据按日期排序
        df = df.sort_values('date').reset_index(drop=True)

        # 计算指标
        df = self._calculate_emas(df)
        df = self._calculate_atr(df)
        df = self._calculate_vwap(df)
        df = self._calculate_rsi(df)
        df = self._calculate_macd(df)

        # 获取最新数据
        latest = df.iloc[-1]
        result.current_price = float(latest['close'])
        result.ema8 = float(latest['EMA8'])
        result.ema21 = float(latest['EMA21'])
        result.sma50 = float(latest['SMA50'])

        # 1. EMA 趋势判断
        self._analyze_ema_trend(df, result)

        # 2. 乖离率（参考用，不限制买入）
        self._calculate_bias(result)

        # 3. ATR 风控
        self._analyze_atr(df, result)

        # 4. VWAP 分析
        self._analyze_vwap(df, result)

        # 5. 量能分析
        self._analyze_volume(df, result)

        # 6. 突破检测
        self._detect_breakout(df, result)

        # 7. K线形态检测
        self._detect_patterns(df, result)

        # 8. 支撑压力分析
        self._analyze_support_resistance(df, result)

        # 9. MACD 分析
        self._analyze_macd(df, result)

        # 10. RSI 分析（动量区间）
        self._analyze_rsi(df, result)

        # 11. 生成买入信号（双模式）
        self._generate_signal(result)

        return result

    # ========== 指标计算 ==========

    def _calculate_emas(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算 EMA8/EMA21/SMA50"""
        df = df.copy()
        df['EMA8'] = df['close'].ewm(span=self.EMA_FAST, adjust=False).mean()
        df['EMA21'] = df['close'].ewm(span=self.EMA_SLOW, adjust=False).mean()
        if len(df) >= self.SMA_TREND:
            df['SMA50'] = df['close'].rolling(window=self.SMA_TREND).mean()
        else:
            df['SMA50'] = df['close'].rolling(window=min(len(df), 20)).mean()
        return df

    def _calculate_atr(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 ATR (Average True Range)

        TR = max(H-L, |H-Cp|, |L-Cp|)
        ATR = TR 的 N 日移动平均
        """
        df = df.copy()
        high = df['high']
        low = df['low']
        prev_close = df['close'].shift(1)

        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()

        df['TR'] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df['ATR'] = df['TR'].rolling(window=self.ATR_PERIOD).mean()
        df['ATR'] = df['ATR'].fillna(df['TR'])
        return df

    def _calculate_vwap(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 VWAP (Volume Weighted Average Price)

        VWAP = Σ(典型价格 * 成交量) / Σ(成交量)
        使用滚动 20 日 VWAP 作为参考
        """
        df = df.copy()
        typical_price = (df['high'] + df['low'] + df['close']) / 3
        cumulative_tp_vol = (typical_price * df['volume']).rolling(window=20).sum()
        cumulative_vol = df['volume'].rolling(window=20).sum()
        df['VWAP'] = cumulative_tp_vol / cumulative_vol
        df['VWAP'] = df['VWAP'].fillna(typical_price)
        return df

    def _calculate_rsi(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算 RSI(14)"""
        df = df.copy()
        delta = df['close'].diff()
        gain = delta.where(delta > 0, 0)
        loss = -delta.where(delta < 0, 0)
        avg_gain = gain.rolling(window=self.RSI_PERIOD).mean()
        avg_loss = loss.rolling(window=self.RSI_PERIOD).mean()
        rs = avg_gain / avg_loss
        df['RSI_14'] = 100 - (100 / (1 + rs))
        df['RSI_14'] = df['RSI_14'].fillna(50)
        return df

    def _calculate_macd(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算 MACD (12/26/9)"""
        df = df.copy()
        ema_fast = df['close'].ewm(span=self.MACD_FAST, adjust=False).mean()
        ema_slow = df['close'].ewm(span=self.MACD_SLOW, adjust=False).mean()
        df['MACD_DIF'] = ema_fast - ema_slow
        df['MACD_DEA'] = df['MACD_DIF'].ewm(span=self.MACD_SIGNAL, adjust=False).mean()
        df['MACD_BAR'] = (df['MACD_DIF'] - df['MACD_DEA']) * 2
        return df

    # ========== 分析模块 ==========

    def _analyze_ema_trend(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        EMA 趋势判断

        美股多头标准：Price > EMA8 > EMA21
        加强判断：Price > EMA8 > EMA21 > SMA50
        """
        price = result.current_price
        ema8 = result.ema8
        ema21 = result.ema21
        sma50 = result.sma50

        if price > ema8 > ema21 > sma50:
            prev = df.iloc[-5] if len(df) >= 5 else df.iloc[-1]
            prev_spread = (prev['EMA8'] - prev['EMA21']) / prev['EMA21'] * 100 if prev['EMA21'] > 0 else 0
            curr_spread = (ema8 - ema21) / ema21 * 100 if ema21 > 0 else 0
            if curr_spread > prev_spread and curr_spread > 3:
                result.trend_status = TrendStatus.STRONG_BULL
                result.ma_alignment = "强势多头 Price>EMA8>EMA21>SMA50，均线发散"
                result.trend_strength = 95
            else:
                result.trend_status = TrendStatus.BULL
                result.ma_alignment = "多头排列 Price>EMA8>EMA21>SMA50"
                result.trend_strength = 80

        elif price > ema8 > ema21:
            result.trend_status = TrendStatus.BULL
            result.ma_alignment = "多头排列 Price>EMA8>EMA21（SMA50待确认）"
            result.trend_strength = 70

        elif price > ema8 and ema8 <= ema21:
            result.trend_status = TrendStatus.WEAK_BULL
            result.ma_alignment = "弱势多头，Price>EMA8 但 EMA8≤EMA21"
            result.trend_strength = 50

        elif price < ema8 < ema21:
            prev = df.iloc[-5] if len(df) >= 5 else df.iloc[-1]
            prev_spread = (prev['EMA21'] - prev['EMA8']) / prev['EMA8'] * 100 if prev['EMA8'] > 0 else 0
            curr_spread = (ema21 - ema8) / ema8 * 100 if ema8 > 0 else 0
            if curr_spread > prev_spread and curr_spread > 3:
                result.trend_status = TrendStatus.STRONG_BEAR
                result.ma_alignment = "强势空头 Price<EMA8<EMA21，均线发散"
                result.trend_strength = 10
            else:
                result.trend_status = TrendStatus.BEAR
                result.ma_alignment = "空头排列 Price<EMA8<EMA21"
                result.trend_strength = 25

        elif price < ema8 and ema8 >= ema21:
            result.trend_status = TrendStatus.WEAK_BEAR
            result.ma_alignment = "弱势空头，Price<EMA8 但 EMA8≥EMA21"
            result.trend_strength = 40

        else:
            result.trend_status = TrendStatus.CONSOLIDATION
            result.ma_alignment = "EMA 缠绕，趋势不明"
            result.trend_strength = 50

    def _calculate_bias(self, result: USMomentumResult) -> None:
        """计算 EMA 乖离率（仅参考，美股不限制追高）"""
        price = result.current_price
        if result.ema8 > 0:
            result.bias_ema8 = (price - result.ema8) / result.ema8 * 100
        if result.ema21 > 0:
            result.bias_ema21 = (price - result.ema21) / result.ema21 * 100

    def _analyze_atr(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        ATR 风控分析

        止损 = 现价 - 2 * ATR
        波动率 = ATR / 现价 * 100%
        """
        if 'ATR' not in df.columns:
            return
        latest = df.iloc[-1]
        result.atr_14 = float(latest['ATR'])
        result.atr_stop_loss = result.current_price - self.ATR_STOP_MULTIPLIER * result.atr_14
        if result.current_price > 0:
            result.atr_ratio = result.atr_14 / result.current_price * 100

    def _analyze_vwap(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """VWAP 分析：价格在 VWAP 之上为强势"""
        if 'VWAP' not in df.columns:
            return
        result.vwap = float(df.iloc[-1]['VWAP'])
        if result.current_price > result.vwap:
            result.price_vs_vwap = "价格在 VWAP 上方（强势）"
        elif abs(result.current_price - result.vwap) / result.vwap < 0.005:
            result.price_vs_vwap = "价格在 VWAP 附近（关键位）"
        else:
            result.price_vs_vwap = "价格在 VWAP 下方（弱势）"

    def _analyze_volume(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        量能分析（美股10日均量）

        美股更关注突破时的放量和回调时的承接量
        """
        if len(df) < self.VOLUME_AVG_PERIOD + 1:
            return

        latest = df.iloc[-1]
        vol_avg = df['volume'].iloc[-(self.VOLUME_AVG_PERIOD + 1):-1].mean()

        if vol_avg > 0:
            result.volume_ratio_10d = float(latest['volume']) / vol_avg

        prev_close = df.iloc[-2]['close']
        price_change = (latest['close'] - prev_close) / prev_close * 100

        if result.volume_ratio_10d >= self.VOLUME_BREAKOUT_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_UP
                result.volume_trend = "放量上涨，动量爆发"
            else:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_DOWN
                result.volume_trend = "放量下跌，机构出货风险"
        elif result.volume_ratio_10d <= self.VOLUME_SHRINK_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_UP
                result.volume_trend = "缩量上涨，上攻乏力"
            else:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_DOWN
                result.volume_trend = "缩量回调，筹码稳定，等待承接"
        else:
            result.volume_status = VolumeStatus.NORMAL
            result.volume_trend = "量能正常"

    def _detect_breakout(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        突破检测

        - 突破20日高点 + 放量 = 动量突破信号
        - 检测盘整天数（用于判断突破的可靠性）
        """
        if len(df) < 20:
            return

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        # 20日最高价（不含当日）
        high_20d = df['high'].iloc[-21:-1].max()

        # 突破检测
        if latest['close'] > high_20d and prev['close'] <= high_20d:
            result.is_breakout = True
            result.breakout_level = high_20d
            # 新高检测
            all_time_high = df['high'].max()
            if latest['close'] >= all_time_high * 0.99:
                result.is_new_high = True

        # 盘整天数检测
        recent = df.iloc[-20:]
        price_range = (recent['high'].max() - recent['low'].min()) / recent['low'].min() * 100
        if price_range < self.CONSOLIDATION_RANGE_PCT:
            # 往回数有多少天在这个范围内
            range_high = recent['high'].max()
            range_low = recent['low'].min()
            consolidation_count = 0
            for i in range(len(recent) - 1, -1, -1):
                row = recent.iloc[i]
                if row['close'] >= range_low and row['close'] <= range_high:
                    consolidation_count += 1
                else:
                    break
            result.consolidation_days = consolidation_count

    def _detect_patterns(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        K线形态检测

        - Pinbar（锤子线）：长下影线，实体小
        - 阳包阴：当日阳线完全包含昨日阴线
        """
        if len(df) < 2:
            return

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        # Pinbar 检测（下影线 > 实体2倍）
        body = abs(latest['close'] - latest['open'])
        lower_shadow = min(latest['open'], latest['close']) - latest['low']
        upper_shadow = latest['high'] - max(latest['open'], latest['close'])

        if body > 0 and lower_shadow > body * 2 and upper_shadow < body:
            result.has_pinbar = True

        # 阳包阴检测
        if (prev['close'] < prev['open'] and  # 昨日阴线
            latest['close'] > latest['open'] and  # 今日阳线
            latest['open'] <= prev['close'] and  # 今日开盘 <= 昨日收盘
            latest['close'] >= prev['open']):  # 今日收盘 >= 昨日开盘
            result.has_engulfing = True

    def _analyze_support_resistance(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """分析 EMA 支撑压力"""
        price = result.current_price

        # EMA8 支撑检测
        if result.ema8 > 0:
            distance = abs(price - result.ema8) / result.ema8
            if distance <= self.EMA_SUPPORT_TOLERANCE and price >= result.ema8:
                result.support_ema8 = True
                result.support_levels.append(result.ema8)

        # EMA21 支撑检测
        if result.ema21 > 0:
            distance = abs(price - result.ema21) / result.ema21
            if distance <= self.EMA_SUPPORT_TOLERANCE and price >= result.ema21:
                result.support_ema21 = True
                if result.ema21 not in result.support_levels:
                    result.support_levels.append(result.ema21)

        # SMA50 作为重要支撑
        if result.sma50 > 0 and price >= result.sma50:
            result.support_levels.append(result.sma50)

        # ATR 止损位作为关键支撑
        if result.atr_stop_loss > 0:
            result.support_levels.append(result.atr_stop_loss)

        # 近期高点作为压力
        if len(df) >= 20:
            recent_high = df['high'].iloc[-20:].max()
            if recent_high > price:
                result.resistance_levels.append(recent_high)

    def _analyze_macd(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """MACD 分析（与 A 股逻辑一致）"""
        if len(df) < self.MACD_SLOW:
            result.macd_signal = "数据不足"
            return

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        result.macd_dif = float(latest['MACD_DIF'])
        result.macd_dea = float(latest['MACD_DEA'])
        result.macd_bar = float(latest['MACD_BAR'])

        prev_dif_dea = prev['MACD_DIF'] - prev['MACD_DEA']
        curr_dif_dea = result.macd_dif - result.macd_dea

        is_golden_cross = prev_dif_dea <= 0 and curr_dif_dea > 0
        is_death_cross = prev_dif_dea >= 0 and curr_dif_dea < 0
        is_crossing_up = prev['MACD_DIF'] <= 0 and result.macd_dif > 0
        is_crossing_down = prev['MACD_DIF'] >= 0 and result.macd_dif < 0

        if is_golden_cross and result.macd_dif > 0:
            result.macd_status = MACDStatus.GOLDEN_CROSS_ZERO
            result.macd_signal = "⭐ 零轴上金叉，强烈买入信号！"
        elif is_crossing_up:
            result.macd_status = MACDStatus.CROSSING_UP
            result.macd_signal = "⚡ DIF上穿零轴，趋势转强"
        elif is_golden_cross:
            result.macd_status = MACDStatus.GOLDEN_CROSS
            result.macd_signal = "✅ 金叉，趋势向上"
        elif is_death_cross:
            result.macd_status = MACDStatus.DEATH_CROSS
            result.macd_signal = "❌ 死叉，趋势向下"
        elif is_crossing_down:
            result.macd_status = MACDStatus.CROSSING_DOWN
            result.macd_signal = "⚠️ DIF下穿零轴，趋势转弱"
        elif result.macd_dif > 0 and result.macd_dea > 0:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = "✓ 多头排列，趋势延续"
        elif result.macd_dif < 0 and result.macd_dea < 0:
            result.macd_status = MACDStatus.BEARISH
            result.macd_signal = "⚠ 空头排列，趋势偏弱"
        else:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = "MACD 中性区域"

    def _analyze_rsi(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        RSI 分析（美股动量区间）

        核心差异：RSI 60-80 是 High Momentum Zone（主升浪区间）
        不像 A 股把 RSI>70 视为超买，美股 RSI 60-80 = 最佳动量
        """
        if len(df) < self.RSI_PERIOD:
            result.rsi_signal = "数据不足"
            return

        latest = df.iloc[-1]
        result.rsi_14 = float(latest['RSI_14'])

        rsi = result.rsi_14

        if rsi > self.RSI_OVERBOUGHT:
            result.rsi_status = RSIStatus.OVERBOUGHT
            result.rsi_signal = f"⚠️ RSI超买({rsi:.1f}>80)，短期回调风险"
            result.in_momentum_zone = False
        elif rsi >= self.RSI_MOMENTUM_LOW:
            result.rsi_status = RSIStatus.STRONG_BUY
            result.rsi_signal = f"🚀 RSI动量区间({rsi:.1f})，主升浪强势区域"
            result.in_momentum_zone = True
        elif rsi >= 45:
            result.rsi_status = RSIStatus.NEUTRAL
            result.rsi_signal = f"📊 RSI中性偏强({rsi:.1f})，等待方向确认"
            result.in_momentum_zone = False
        elif rsi >= self.RSI_OVERSOLD:
            result.rsi_status = RSIStatus.WEAK
            result.rsi_signal = f"⚡ RSI弱势({rsi:.1f})，潜在反弹区域"
            result.in_momentum_zone = False
        else:
            result.rsi_status = RSIStatus.OVERSOLD
            result.rsi_signal = f"⭐ RSI超卖({rsi:.1f}<30)，密切关注反弹"
            result.in_momentum_zone = False

    def _generate_signal(self, result: USMomentumResult) -> None:
        """
        生成买入信号（美股双模式 + 动量评分）

        评分体系（100分满分）：
        - EMA 趋势（25分）
        - 动量强度 RSI（20分）
        - 量能配合（15分）
        - VWAP 位置（10分）
        - 突破信号（15分）
        - MACD 确认（10分）
        - K线形态加分（5分）
        """
        score = 0
        reasons = []
        risks = []

        # === EMA 趋势评分（25分）===
        trend_scores = {
            TrendStatus.STRONG_BULL: 25,
            TrendStatus.BULL: 22,
            TrendStatus.WEAK_BULL: 15,
            TrendStatus.CONSOLIDATION: 10,
            TrendStatus.WEAK_BEAR: 6,
            TrendStatus.BEAR: 3,
            TrendStatus.STRONG_BEAR: 0,
        }
        score += trend_scores.get(result.trend_status, 10)

        if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            reasons.append(f"✅ {result.trend_status.value}，EMA多头排列")
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            risks.append(f"⚠️ {result.trend_status.value}，EMA空头排列")

        # === 动量评分 RSI（20分）===
        if result.in_momentum_zone:
            score += 20
            reasons.append(f"🚀 RSI={result.rsi_14:.0f}，处于动量区间(60-80)")
        elif result.rsi_status == RSIStatus.OVERBOUGHT:
            score += 8
            risks.append(f"⚠️ RSI={result.rsi_14:.0f}>80，短期回调风险")
        elif result.rsi_status == RSIStatus.NEUTRAL:
            score += 12
            reasons.append(f"📊 RSI={result.rsi_14:.0f}，中性等待")
        elif result.rsi_status == RSIStatus.OVERSOLD:
            score += 15
            reasons.append(f"⭐ RSI={result.rsi_14:.0f}超卖，反弹机会")
        else:
            score += 5
            risks.append(f"⚠️ RSI={result.rsi_14:.0f}弱势")

        # === 量能评分（15分）===
        volume_scores = {
            VolumeStatus.HEAVY_VOLUME_UP: 15,     # 放量上涨最佳（美股重视爆发）
            VolumeStatus.SHRINK_VOLUME_DOWN: 12,   # 缩量回调也好
            VolumeStatus.NORMAL: 8,
            VolumeStatus.SHRINK_VOLUME_UP: 5,
            VolumeStatus.HEAVY_VOLUME_DOWN: 0,
        }
        score += volume_scores.get(result.volume_status, 6)

        if result.volume_status == VolumeStatus.HEAVY_VOLUME_UP:
            reasons.append(f"✅ 放量上涨(量比{result.volume_ratio_10d:.1f})，动量爆发")
        elif result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
            risks.append("⚠️ 放量下跌，注意机构出货")

        # === VWAP 位置评分（10分）===
        if result.current_price > result.vwap > 0:
            score += 10
            reasons.append("✅ 价格在VWAP上方，机构加仓区")
        elif result.vwap > 0 and abs(result.current_price - result.vwap) / result.vwap < 0.005:
            score += 7
            reasons.append("📊 价格在VWAP附近，关键决策位")
        elif result.vwap > 0:
            score += 3
            risks.append("⚠️ 价格在VWAP下方，弱势区域")

        # === 突破信号评分（15分）===
        if result.is_breakout and result.volume_ratio_10d >= self.VOLUME_BREAKOUT_RATIO:
            score += 15
            result.buy_mode = MomentumBuyMode.BREAKOUT
            reasons.append(f"🔥 放量突破关键阻力{result.breakout_level:.2f}！")
            if result.is_new_high:
                reasons.append("⭐ 创近期新高，Buy High Sell Higher")
        elif result.is_breakout:
            score += 10
            reasons.append(f"⚡ 突破阻力{result.breakout_level:.2f}（量能待确认）")
        elif result.support_ema8 or (result.vwap > 0 and result.current_price >= result.vwap * 0.995):
            # EMA8/VWAP 回踩买入模式
            if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
                score += 12
                result.buy_mode = MomentumBuyMode.PULLBACK
                if result.support_ema8:
                    reasons.append("✅ 回踩EMA8获得支撑，浅回调买点")
                if result.has_pinbar:
                    reasons.append("✅ 出现锤子线(Pinbar)，底部信号")
                if result.has_engulfing:
                    reasons.append("✅ 阳包阴形态，反转信号")
        elif result.support_ema21:
            if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL, TrendStatus.WEAK_BULL]:
                score += 8
                result.buy_mode = MomentumBuyMode.PULLBACK
                reasons.append("📊 回踩EMA21支撑，中位买点")

        # === MACD 确认评分（10分）===
        macd_scores = {
            MACDStatus.GOLDEN_CROSS_ZERO: 10,
            MACDStatus.GOLDEN_CROSS: 8,
            MACDStatus.CROSSING_UP: 7,
            MACDStatus.BULLISH: 6,
            MACDStatus.BEARISH: 2,
            MACDStatus.CROSSING_DOWN: 0,
            MACDStatus.DEATH_CROSS: 0,
        }
        score += macd_scores.get(result.macd_status, 4)

        if result.macd_status in [MACDStatus.GOLDEN_CROSS_ZERO, MACDStatus.GOLDEN_CROSS]:
            reasons.append(f"✅ {result.macd_signal}")
        elif result.macd_status in [MACDStatus.DEATH_CROSS, MACDStatus.CROSSING_DOWN]:
            risks.append(f"⚠️ {result.macd_signal}")

        # === K线形态加分（5分）===
        if result.has_pinbar and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            score += 3
        if result.has_engulfing and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            score += 2

        # === ATR 风控信息 ===
        if result.atr_14 > 0:
            reasons.append(f"🛡️ ATR止损位: {result.atr_stop_loss:.2f} (2×ATR={result.atr_14*2:.2f})")
            if result.atr_ratio > 5:
                risks.append(f"⚠️ 波动率偏高(ATR/价格={result.atr_ratio:.1f}%)，注意仓位控制")

        # === 卖出信号检测 ===
        if result.current_price < result.ema8 and result.trend_status in [TrendStatus.WEAK_BEAR, TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            risks.append("❌ 收盘跌破EMA8，考虑减仓")
        if result.current_price < result.ema21:
            risks.append("❌ 收盘跌破EMA21，建议清仓")

        # === 综合判断 ===
        result.signal_score = min(score, 100)
        result.signal_reasons = reasons
        result.risk_factors = risks

        if score >= 75 and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            result.buy_signal = BuySignal.STRONG_BUY
        elif score >= 60 and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL, TrendStatus.WEAK_BULL]:
            result.buy_signal = BuySignal.BUY
        elif score >= 45:
            result.buy_signal = BuySignal.HOLD
        elif score >= 30:
            result.buy_signal = BuySignal.WAIT
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            result.buy_signal = BuySignal.STRONG_SELL
        else:
            result.buy_signal = BuySignal.SELL

    def format_analysis(self, result: USMomentumResult) -> str:
        """格式化美股动量分析结果"""
        lines = [
            f"=== {result.code} 美股动量分析 (US Momentum) ===",
            f"",
            f"📊 EMA趋势: {result.trend_status.value}",
            f"   均线排列: {result.ma_alignment}",
            f"   趋势强度: {result.trend_strength}/100",
            f"",
            f"📈 EMA均线:",
            f"   现价:   {result.current_price:.2f}",
            f"   EMA8:   {result.ema8:.2f} (乖离 {result.bias_ema8:+.2f}%)",
            f"   EMA21:  {result.ema21:.2f} (乖离 {result.bias_ema21:+.2f}%)",
            f"   SMA50:  {result.sma50:.2f}",
            f"",
            f"🛡️ ATR风控:",
            f"   ATR(14): {result.atr_14:.2f}",
            f"   止损位:  {result.atr_stop_loss:.2f} (现价-2×ATR)",
            f"   波动率:  {result.atr_ratio:.1f}%",
            f"",
            f"📍 VWAP: {result.vwap:.2f}",
            f"   {result.price_vs_vwap}",
            f"",
            f"📊 量能: {result.volume_status.value}",
            f"   量比(vs10日): {result.volume_ratio_10d:.2f}",
            f"   {result.volume_trend}",
            f"",
            f"📈 MACD: {result.macd_status.value}",
            f"   DIF: {result.macd_dif:.4f}  DEA: {result.macd_dea:.4f}",
            f"   {result.macd_signal}",
            f"",
            f"📊 RSI(14): {result.rsi_14:.1f} {'🚀 动量区间' if result.in_momentum_zone else ''}",
            f"   {result.rsi_signal}",
            f"",
        ]

        if result.is_breakout:
            lines.append(f"🔥 突破信号: 突破阻力 {result.breakout_level:.2f}" +
                        (" (创新高!)" if result.is_new_high else ""))
        if result.has_pinbar:
            lines.append(f"📍 K线形态: 锤子线(Pinbar)")
        if result.has_engulfing:
            lines.append(f"📍 K线形态: 阳包阴")
        if result.consolidation_days > 0:
            lines.append(f"📊 盘整天数: {result.consolidation_days}天")

        lines.extend([
            f"",
            f"🎯 买入模式: {result.buy_mode.value}",
            f"🎯 操作建议: {result.buy_signal.value}",
            f"   综合评分: {result.signal_score}/100",
        ])

        if result.signal_reasons:
            lines.append(f"")
            lines.append(f"✅ 买入理由:")
            for reason in result.signal_reasons:
                lines.append(f"   {reason}")

        if result.risk_factors:
            lines.append(f"")
            lines.append(f"⚠️ 风险因素:")
            for risk in result.risk_factors:
                lines.append(f"   {risk}")

        return "\n".join(lines)


def is_us_stock(code: str) -> bool:
    """
    判断是否为美股代码

    规则：
    - 全大写字母（1-5位），如 AAPL, TSLA, NVDA
    - 可带后缀如 BRK.B
    - 排除纯数字代码（A股/港股）

    Args:
        code: 股票代码

    Returns:
        是否为美股代码
    """
    import re
    if not code or code.isdigit():
        return False
    return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z]{1,2})?$', code))


def analyze_stock(df: pd.DataFrame, code: str) -> TrendAnalysisResult:
    """
    便捷函数：分析单只股票
    
    Args:
        df: 包含 OHLCV 数据的 DataFrame
        code: 股票代码
        
    Returns:
        TrendAnalysisResult 分析结果
    """
    analyzer = StockTrendAnalyzer()
    return analyzer.analyze(df, code)


def analyze_stock_auto(df: pd.DataFrame, code: str):
    """
    便捷函数：自动检测市场并选择对应分析器

    Args:
        df: 包含 OHLCV 数据的 DataFrame
        code: 股票代码

    Returns:
        TrendAnalysisResult（A股/港股）或 USMomentumResult（美股）
    """
    if is_us_stock(code):
        analyzer = USStockMomentumAnalyzer()
        return analyzer.analyze(df, code)
    else:
        analyzer = StockTrendAnalyzer()
        return analyzer.analyze(df, code)


if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.INFO)
    
    # 模拟数据测试
    import numpy as np
    
    dates = pd.date_range(start='2025-01-01', periods=60, freq='D')
    np.random.seed(42)
    
    # 模拟多头排列的数据
    base_price = 10.0
    prices = [base_price]
    for i in range(59):
        change = np.random.randn() * 0.02 + 0.003  # 轻微上涨趋势
        prices.append(prices[-1] * (1 + change))
    
    df = pd.DataFrame({
        'date': dates,
        'open': prices,
        'high': [p * (1 + np.random.uniform(0, 0.02)) for p in prices],
        'low': [p * (1 - np.random.uniform(0, 0.02)) for p in prices],
        'close': prices,
        'volume': [np.random.randint(1000000, 5000000) for _ in prices],
    })
    
    analyzer = StockTrendAnalyzer()
    result = analyzer.analyze(df, '000001')
    print(analyzer.format_analysis(result))
