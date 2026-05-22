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

增强功能（P0/P1 升级）：
- 配置化评分权重（支持 aggressive/conservative/default 风格）
- 自适应阈值（基于 ATR 波动率调整）
- 多 timeframe 分析（周线确认）
- KDJ 随机指标
- 布林带（Bollinger Bands）
- 经纪队列整合（机构动向）
- 板块相关性（相对强弱）
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional
from enum import Enum

import pandas as pd
import numpy as np

from src.config import get_config
from src.analysis_config import get_analysis_config, AnalysisConfig, ThresholdConfig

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


class KDJStatus(Enum):
    """KDJ 随机指标状态枚举"""
    OVERBOUGHT = "超买"           # KDJ > 80
    OVERSOLD = "超卖"            # KDJ < 20
    GOLDEN_CROSS = "金叉"        # K 上穿 D
    DEAD_CROSS = "死叉"          # K 下穿 D
    NEUTRAL = "中性"


class BollingerStatus(Enum):
    """布林带状态枚举"""
    UPPER_BREAK = "突破上轨"     # 价格突破布林上轨
    LOWER_BREAK = "跌破下轨"     # 价格跌破布林下轨
    SQUEEZE = "收窄"            # 布林带收窄，突破在即
    EXPANSION = "扩张"          # 布林带扩张，波动加大
    NORMAL = "正常"


class BrokerQueueStatus(Enum):
    """经纪队列状态枚举"""
    INSTITUTIONAL_BUY = "机构买入"    # 大行净买入
    INSTITUTIONAL_SELL = "机构卖出"  # 大行净卖出
    IMBALANCE_BUY = "买盘强势"       # 买盘多于卖盘
    IMBALANCE_SELL = "卖盘强势"      # 卖盘多于买盘
    NEUTRAL = "中性"


class ADXRegime(str, Enum):
    """ADX 趋势强度状态"""
    TRENDING = "trending"         # ADX >= 25, 趋势明确
    FORMING = "forming"           # ADX 20-25, 趋势正在形成
    RANGING = "ranging"           # ADX < 20, 震荡市


class OBVDivergence(str, Enum):
    """OBV 背离状态"""
    BULLISH = "bullish"           # 底背离，看涨
    BEARISH = "bearish"           # 顶背离，看跌
    NONE = "none"                 # 无背离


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

    # === P1 新增指标 ===

    # KDJ 随机指标
    kdj_k: float = 0.0            # K 值
    kdj_d: float = 0.0            # D 值
    kdj_j: float = 0.0            # J 值
    kdj_status: KDJStatus = KDJStatus.NEUTRAL
    kdj_signal: str = ""           # KDJ 信号描述

    # 布林带
    bb_upper: float = 0.0          # 上轨
    bb_middle: float = 0.0         # 中轨 (MA20)
    bb_lower: float = 0.0          # 下轨
    bb_width: float = 0.0          # 布林带宽度
    bb_position: float = 0.0       # 价格在布林带中的位置 (0-100%)
    bollinger_status: BollingerStatus = BollingerStatus.NORMAL
    bollinger_signal: str = ""      # 布林带信号描述

    # ATR 波动率（用于自适应阈值）
    atr_14: float = 0.0           # 14 日 ATR
    atr_ratio: float = 0.0        # ATR / 价格 * 100（波动率百分比）
    adaptive_thresholds: Dict[str, int] = field(default_factory=dict)  # 自适应阈值

    # 经纪队列（机构动向）
    broker_queue_status: BrokerQueueStatus = BrokerQueueStatus.NEUTRAL
    broker_queue_imbalance: float = 0.0  # 买/卖盘力量对比
    broker_queue_signal: str = ""  # 经纪队列信号描述

    # 周线确认
    weekly_trend_confirmed: bool = False  # 周线趋势是否确认
    weekly_trend_status: TrendStatus = TrendStatus.CONSOLIDATION  # 周线趋势
    weekly_trend_strength: float = 0.0   # 周线趋势强度
    weekly_trend_signal: str = ""        # 周线确认信号描述（P0-c: 补 dataclass field 声明）

    # 板块相关性
    sector_correlation: float = 0.0   # 相对板块强弱 (-100 ~ +100)
    sector_name: str = ""            # 所属板块
    relative_strength: str = ""       # 相对强弱描述

    # ADX 趋势强度
    adx_value: float = 0.0
    adx_regime: str = ""             # "trending" / "forming" / "ranging"
    adx_signal: str = ""
    di_plus: float = 0.0
    di_minus: float = 0.0

    # OBV 量价背离
    obv_divergence: str = ""         # "bullish" / "bearish" / "none"
    obv_signal: str = ""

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
            # KDJ 指标
            'kdj_k': self.kdj_k,
            'kdj_d': self.kdj_d,
            'kdj_j': self.kdj_j,
            'kdj_status': self.kdj_status.value,
            'kdj_signal': self.kdj_signal,
            # 布林带
            'bb_upper': self.bb_upper,
            'bb_middle': self.bb_middle,
            'bb_lower': self.bb_lower,
            'bb_width': self.bb_width,
            'bb_position': self.bb_position,
            'bollinger_status': self.bollinger_status.value,
            'bollinger_signal': self.bollinger_signal,
            # ATR
            'atr_14': self.atr_14,
            'atr_ratio': self.atr_ratio,
            'adaptive_thresholds': self.adaptive_thresholds,
            # 经纪队列
            'broker_queue_status': self.broker_queue_status.value,
            'broker_queue_imbalance': self.broker_queue_imbalance,
            'broker_queue_signal': self.broker_queue_signal,
            # 周线确认
            'weekly_trend_confirmed': self.weekly_trend_confirmed,
            'weekly_trend_status': self.weekly_trend_status.value,
            'weekly_trend_strength': self.weekly_trend_strength,
            'weekly_trend_signal': self.weekly_trend_signal,
            # 板块相关性
            'sector_correlation': self.sector_correlation,
            'sector_name': self.sector_name,
            'relative_strength': self.relative_strength,
            # ADX
            'adx_value': self.adx_value,
            'adx_regime': self.adx_regime,
            'adx_signal': self.adx_signal,
            'di_plus': self.di_plus,
            'di_minus': self.di_minus,
            # OBV
            'obv_divergence': self.obv_divergence,
            'obv_signal': self.obv_signal,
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

    P0/P1 增强功能：
    - KDJ 随机指标 - 更灵敏的短线指标
    - 布林带 - 波动率分析
    - ATR 自适应阈值 - 波动率调整
    - 周线确认 - 多 timeframe 分析
    - 经纪队列整合 - 机构动向
    - 板块相关性 - 相对强弱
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

    # KDJ 参数
    KDJ_N = 9       # RSV 周期
    KDJ_M1 = 3      # K 周期
    KDJ_M2 = 3      # D 周期

    # 布林带参数
    BB_PERIOD = 20    # 周期
    BB_STD = 2.0     # 标准差倍数

    # ADX 参数
    ADX_PERIOD = 14

    # ATR 参数
    ATR_PERIOD = 14

    def __init__(self, config: Optional[AnalysisConfig] = None):
        """初始化分析器"""
        self.config = config or get_analysis_config()
        self.thresholds = self.config.thresholds
        self.weights = self.config.weights

        # 如果配置了自定义指标参数，使用配置值
        ind = self.config.indicators
        self.MA_FAST = ind.ma_fast
        self.MA_MID = ind.ma_mid
        self.MA_SLOW = ind.ma_slow
        self.MA_LONG = ind.ma_long
        self.KDJ_N = ind.kdj_n
        self.KDJ_M1 = ind.kdj_m1
        self.KDJ_M2 = ind.kdj_m2
        self.BB_PERIOD = ind.bb_period
        self.BB_STD = ind.bb_std
        self.ATR_PERIOD = ind.atr_period
        self.ADX_PERIOD = getattr(ind, 'adx_period', 14)
    
    def analyze(
        self,
        df: pd.DataFrame,
        code: str,
        weekly_df: Optional[pd.DataFrame] = None,
        broker_queue_data: Optional[Dict[str, Any]] = None,
        sector_data: Optional[Dict[str, Any]] = None,
    ) -> TrendAnalysisResult:
        """
        分析股票趋势

        Args:
            df: 包含 OHLCV 数据的 DataFrame
            code: 股票代码
            weekly_df: 周线数据（用于多 timeframe 确认，可选）
            broker_queue_data: 经纪队列数据（可选，需要富途 OpenD）
            sector_data: 板块数据（可选，包含 sector_name, sector_return, stock_return）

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

        # === P1 新增指标计算 ===
        df = self._calculate_kdj(df)
        df = self._calculate_bollinger_bands(df)
        df = self._calculate_atr(df)
        df = self._calculate_adx(df)
        df = self._calculate_obv(df)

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

        # === P1 新增指标分析 ===
        # 7. KDJ 分析
        self._analyze_kdj(df, result)

        # 8. 布林带分析
        self._analyze_bollinger_bands(df, result)

        # 9. ATR 波动率分析（计算自适应阈值）
        self._analyze_atr(df, result)

        # 9b. ADX 趋势强度分析
        self._analyze_adx(df, result)

        # 9c. OBV 量价背离分析
        self._analyze_obv(df, result)

        # 10. 经纪队列分析（机构动向）
        self._analyze_broker_queue(broker_queue_data, result)

        # 11. 周线确认（多 timeframe）
        self._analyze_weekly_confirm(weekly_df, result)

        # 12. 板块相关性分析
        self._analyze_sector_correlation(sector_data, result)

        # 13. 生成买入信号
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

    # ==================== P1 新增指标方法 ====================

    def _calculate_kdj(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 KDJ 随机指标

        KDJ = 3 * RSV/3 + 2 * K(-1)/3
        D = 3 * K(-1)/3 + 2 * D(-1)/3
        J = 3*K - 2*D
        """
        low_n = df['low'].rolling(window=self.KDJ_N).min()
        high_n = df['high'].rolling(window=self.KDJ_N).max()

        # RSV = (Close - Low_N) / (High_N - Low_N) * 100
        rsv = (df['close'] - low_n) / (high_n - low_n) * 100
        rsv = rsv.fillna(50)  # NaN 时用 50

        # K = 2/3 * K(-1) + 1/3 * RSV
        k = rsv.ewm(alpha=1/self.KDJ_M1, adjust=False, min_periods=0).mean()

        # D = 2/3 * D(-1) + 1/3 * K
        d = k.ewm(alpha=1/self.KDJ_M2, adjust=False, min_periods=0).mean()

        # J = 3*K - 2*D
        j = 3 * k - 2 * d

        df['KDJ_K'] = k
        df['KDJ_D'] = d
        df['KDJ_J'] = j

        return df

    def _calculate_bollinger_bands(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算布林带

        中轨 = MA(N)
        上轨 = 中轨 + 2 * STD(N)
        下轨 = 中轨 - 2 * STD(N)
        """
        df['BB_MIDDLE'] = df['close'].rolling(window=self.BB_PERIOD).mean()
        df['BB_STD'] = df['close'].rolling(window=self.BB_PERIOD).std()
        df['BB_UPPER'] = df['BB_MIDDLE'] + self.BB_STD * self.BB_STD
        df['BB_LOWER'] = df['BB_MIDDLE'] - self.BB_STD * self.BB_STD

        # 布林带宽度（用于识别波动率变化）
        df['BB_WIDTH'] = (df['BB_UPPER'] - df['BB_LOWER']) / df['BB_MIDDLE'] * 100

        # 价格在布林带中的位置 (0-100%)
        latest_upper = df['BB_UPPER'].iloc[-1]
        latest_lower = df['BB_LOWER'].iloc[-1]
        latest_close = df['close'].iloc[-1]
        if latest_upper != latest_lower:
            df['BB_POSITION'] = (latest_close - latest_lower) / (latest_upper - latest_lower) * 100
        else:
            df['BB_POSITION'] = 50

        return df

    def _calculate_atr(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 ATR（Average True Range）

        ATR = MA(TR, N)
        TR = max(H-L, |H-PC|, |L-PC|)
        """
        high = df['high']
        low = df['low']
        prev_close = df['close'].shift(1)

        # True Range
        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

        df['ATR'] = tr.rolling(window=self.ATR_PERIOD).mean()

        # ATR 比率（ATR / Close * 100）
        df['ATR_RATIO'] = df['ATR'] / df['close'] * 100

        return df

    def _calculate_adx(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 ADX (Average Directional Index)

        +DM = max(High - PrevHigh, 0) if High-PrevHigh > PrevLow-Low else 0
        -DM = max(PrevLow - Low, 0) if PrevLow-Low > High-PrevHigh else 0
        TR = max(H-L, |H-PrevC|, |L-PrevC|)
        +DI = smoothed(+DM) / smoothed(TR) * 100
        -DI = smoothed(-DM) / smoothed(TR) * 100
        DX = |+DI - -DI| / (+DI + -DI) * 100
        ADX = smoothed(DX)
        """
        period = getattr(self, 'ADX_PERIOD', 14)
        df = df.copy()
        high, low, close = df['high'], df['low'], df['close']
        prev_high = high.shift(1)
        prev_low = low.shift(1)
        prev_close = close.shift(1)

        plus_dm = np.where((high - prev_high) > (prev_low - low),
                           np.maximum(high - prev_high, 0), 0)
        minus_dm = np.where((prev_low - low) > (high - prev_high),
                            np.maximum(prev_low - low, 0), 0)
        tr = np.maximum.reduce([
            high - low,
            np.abs(high - prev_close),
            np.abs(low - prev_close),
        ])

        # Wilder smoothing: first value is SMA, subsequent use EMA(alpha=1/period)
        tr_smooth = pd.Series(tr, index=df.index).ewm(alpha=1/period, adjust=False).mean()
        plus_dm_smooth = pd.Series(plus_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean()
        minus_dm_smooth = pd.Series(minus_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean()

        df['DI_PLUS'] = np.where(tr_smooth > 0, (plus_dm_smooth / tr_smooth) * 100, 0)
        df['DI_MINUS'] = np.where(tr_smooth > 0, (minus_dm_smooth / tr_smooth) * 100, 0)

        dx = np.where((df['DI_PLUS'] + df['DI_MINUS']) > 0,
                      np.abs(df['DI_PLUS'] - df['DI_MINUS']) / (df['DI_PLUS'] + df['DI_MINUS']) * 100, 0)
        df['ADX'] = pd.Series(dx, index=df.index).ewm(alpha=1/period, adjust=False).mean()

        return df

    def _calculate_obv(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 OBV (On-Balance Volume)

        OBV = prev_OBV + volume (if close > prev_close)
            = prev_OBV - volume (if close < prev_close)
            = prev_OBV           (if close == prev_close)
        """
        df = df.copy()
        close_diff = df['close'].diff()
        obv = np.zeros(len(df))
        for i in range(1, len(df)):
            if close_diff.iloc[i] > 0:
                obv[i] = obv[i-1] + df['volume'].iloc[i]
            elif close_diff.iloc[i] < 0:
                obv[i] = obv[i-1] - df['volume'].iloc[i]
            else:
                obv[i] = obv[i-1]
        df['OBV'] = obv
        return df

    def _analyze_kdj(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 KDJ 指标

        核心判断：
        - KDJ > 80：超买区域
        - KDJ < 20：超卖区域
        - K 上穿 D：金叉买入信号
        - K 下穿 D：死叉卖出信号
        """
        if len(df) < self.KDJ_N + self.KDJ_M1 + self.KDJ_M2:
            result.kdj_signal = "数据不足"
            return

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        result.kdj_k = float(latest['KDJ_K'])
        result.kdj_d = float(latest['KDJ_D'])
        result.kdj_j = float(latest['KDJ_J'])

        # 判断 KDJ 状态
        if result.kdj_j > 80:
            result.kdj_status = KDJStatus.OVERBOUGHT
            result.kdj_signal = f"⚠️ KDJ超买区域({result.kdj_j:.1f})"
        elif result.kdj_j < 20:
            result.kdj_status = KDJStatus.OVERSOLD
            result.kdj_signal = f"⭐ KDJ超卖区域({result.kdj_j:.1f})，反弹机会"
        else:
            # 金叉/死叉判断
            k_curr = result.kdj_k
            d_curr = result.kdj_d
            k_prev = float(prev['KDJ_K'])
            d_prev = float(prev['KDJ_D'])

            if k_curr > d_curr and k_prev <= d_prev:
                result.kdj_status = KDJStatus.GOLDEN_CROSS
                result.kdj_signal = f"✅ KDJ金叉({k_curr:.1f}>{d_curr:.1f})"
            elif k_curr < d_curr and k_prev >= d_prev:
                result.kdj_status = KDJStatus.DEAD_CROSS
                result.kdj_signal = f"🔴 KDJ死叉({k_curr:.1f}<{d_curr:.1f})"
            else:
                result.kdj_status = KDJStatus.NEUTRAL
                result.kdj_signal = f" KDJ中性({result.kdj_j:.1f})"

    def _analyze_bollinger_bands(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析布林带指标

        核心判断：
        - 价格突破上轨：超买信号
        - 价格跌破下轨：超卖信号
        - 布林带收窄：突破在即
        - 布林带扩张：波动加大
        """
        if len(df) < self.BB_PERIOD:
            result.bollinger_signal = "数据不足"
            return

        latest = df.iloc[-1]
        prev_bb_width = df['BB_WIDTH'].iloc[-2] if len(df) >= 2 else latest['BB_WIDTH']

        result.bb_upper = float(latest['BB_UPPER'])
        result.bb_middle = float(latest['BB_MIDDLE'])
        result.bb_lower = float(latest['BB_LOWER'])
        result.bb_width = float(latest['BB_WIDTH'])
        result.bb_position = float(latest['BB_POSITION'])

        current_price = result.current_price

        # 判断布林带状态
        if current_price > result.bb_upper:
            result.bollinger_status = BollingerStatus.UPPER_BREAK
            result.bollinger_signal = f"⚠️ 价格突破布林上轨({result.bb_upper:.2f})"
        elif current_price < result.bb_lower:
            result.bollinger_status = BollingerStatus.LOWER_BREAK
            result.bollinger_signal = f"⭐ 价格跌破布林下轨({result.bb_lower:.2f})，反弹机会"
        elif latest['BB_WIDTH'] < prev_bb_width * 0.9:
            result.bollinger_status = BollingerStatus.SQUEEZE
            result.bollinger_signal = f"⚡ 布林带收窄，突破在即"
        elif latest['BB_WIDTH'] > prev_bb_width * 1.2:
            result.bollinger_status = BollingerStatus.EXPANSION
            result.bollinger_signal = f"📊 布林带扩张，波动加大"
        else:
            result.bollinger_status = BollingerStatus.NORMAL
            result.bollinger_signal = f" 布林带正常({result.bb_position:.0f}%位置)"

    def _analyze_atr(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 ATR 波动率并计算自适应阈值

        高波动市场：扩大信号阈值范围
        低波动市场：收窄信号阈值范围
        """
        if len(df) < self.ATR_PERIOD:
            result.atr_ratio = 1.0
            return

        latest = df.iloc[-1]
        result.atr_14 = float(latest['ATR'])
        result.atr_ratio = float(latest['ATR_RATIO'])

        # 计算自适应阈值
        thresholds = self._calculate_adaptive_thresholds(result.atr_ratio)
        result.adaptive_thresholds = thresholds

    def _analyze_adx(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 ADX 趋势强度

        ADX < 20 → 震荡市，趋势策略谨慎
        ADX 20-25 → 趋势可能形成
        ADX > 25 → 趋势明确，+DI > -DI 多头，反之空头
        """
        if 'ADX' not in df.columns or len(df) < 14:
            result.adx_signal = "数据不足"
            return

        period = getattr(self, 'ADX_PERIOD', 14)
        latest = df.iloc[-1]
        result.adx_value = float(latest['ADX'])
        result.di_plus = float(latest['DI_PLUS'])
        result.di_minus = float(latest['DI_MINUS'])

        adx = result.adx_value
        di_plus = result.di_plus
        di_minus = result.di_minus

        if adx >= 25:
            result.adx_regime = ADXRegime.TRENDING.value
            if di_plus > di_minus:
                result.adx_signal = f"✅ ADX趋势明确({adx:.0f})，+DI({di_plus:.0f}) > -DI({di_minus:.0f})，多头主导"
            else:
                result.adx_signal = f"🔴 ADX趋势明确({adx:.0f})，-DI({di_minus:.0f}) > +DI({di_plus:.0f})，空头主导"
        elif adx >= 20:
            result.adx_regime = ADXRegime.FORMING.value
            if di_plus > di_minus:
                result.adx_signal = f"⚡ ADX趋势形成中({adx:.0f})，+DI略强，关注突破确认"
            else:
                result.adx_signal = f"⚡ ADX趋势形成中({adx:.0f})，-DI略强，方向待确认"
        else:
            result.adx_regime = ADXRegime.RANGING.value
            result.adx_signal = f"📊 ADX震荡市({adx:.0f})，趋势策略需谨慎，更适合区间交易"

    def _analyze_obv(self, df: pd.DataFrame, result: TrendAnalysisResult) -> None:
        """
        分析 OBV 量价背离

        价格新高 OBV 未新高 → 顶背离（bearish）
        价格新低 OBV 未新低 → 底背离（bullish）
        """
        if 'OBV' not in df.columns or len(df) < 20:
            result.obv_signal = "数据不足"
            return

        lookback = min(20, len(df) - 1)
        recent = df.iloc[-lookback:]
        prev = df.iloc[-(lookback * 2):-lookback] if len(df) >= lookback * 2 else df.iloc[:-lookback]

        if len(prev) < 5:
            result.obv_divergence = OBVDivergence.NONE.value
            result.obv_signal = "数据不足以判断OBV背离"
            return

        recent_price_high = float(recent['close'].max())
        prev_price_high = float(prev['close'].max())
        recent_obv_high = float(recent['OBV'].max())
        prev_obv_high = float(prev['OBV'].max())

        recent_price_low = float(recent['close'].min())
        prev_price_low = float(prev['close'].min())
        recent_obv_low = float(recent['OBV'].min())
        prev_obv_low = float(prev['OBV'].min())

        # 顶背离：价格创近期新高但OBV未创近期新高
        if recent_price_high > prev_price_high and recent_obv_high <= prev_obv_high:
            result.obv_divergence = OBVDivergence.BEARISH.value
            result.obv_signal = "⚠️ OBV顶背离——价格创新高但量能未确认，警惕回调"
        # 底背离：价格创近期新低但OBV未创近期新低
        elif recent_price_low < prev_price_low and recent_obv_low >= prev_obv_low:
            result.obv_divergence = OBVDivergence.BULLISH.value
            result.obv_signal = "⭐ OBV底背离——价格创新低但量能未跟随，关注反弹"
        else:
            result.obv_divergence = OBVDivergence.NONE.value
            result.obv_signal = "OBV无显著背离"

    def _calculate_adaptive_thresholds(self, atr_ratio: float) -> Dict[str, int]:
        """
        基于 ATR 波动率计算自适应阈值

        Args:
            atr_ratio: ATR / Close * 100（波动率百分比）

        Returns:
            自适应阈值字典
        """
        base = self.thresholds

        # 高波动时，扩大阈值范围（HOLD 区间变宽）
        # atr_ratio 典型值：A股约 2-5%，波动大时 > 5%
        if atr_ratio > base.atr_high_threshold:
            adjustment = 1 + (atr_ratio - base.atr_high_threshold) * base.atr_adjustment_factor
        elif atr_ratio < 1.0:
            # 低波动市场，收窄阈值
            adjustment = 1 - (1.0 - atr_ratio) * 0.1
        else:
            adjustment = 1.0

        return {
            'strong_buy': int(base.base_strong_buy * adjustment),
            'buy': int(base.base_buy * adjustment),
            'hold': int(base.base_hold * adjustment),
            'wait': int(base.base_wait * adjustment),
            'atr_ratio': atr_ratio,
            'adjustment': adjustment,
        }

    def _analyze_broker_queue(
        self,
        broker_queue_data: Optional[Dict[str, Any]],
        result: TrendAnalysisResult
    ) -> None:
        """
        分析经纪队列数据（机构动向）

        经纪队列数据格式：
        {
            'bid_brokers': [{'broker': '高盛', 'qty': 1000}, ...],
            'ask_brokers': [{'broker': '摩根', 'qty': 800}, ...],
            'bid_qty_total': 50000,
            'ask_qty_total': 30000,
        }
        """
        if not broker_queue_data:
            result.broker_queue_status = BrokerQueueStatus.NEUTRAL
            result.broker_queue_signal = "经纪队列数据不可用"
            return

        bid_total = broker_queue_data.get('bid_qty_total', 0)
        ask_total = broker_queue_data.get('ask_qty_total', 0)

        if bid_total + ask_total == 0:
            result.broker_queue_status = BrokerQueueStatus.NEUTRAL
            result.broker_queue_signal = "经纪队列数据为空"
            return

        # 计算买卖盘力量对比
        imbalance = (bid_total - ask_total) / (bid_total + ask_total)
        result.broker_queue_imbalance = imbalance

        # 判断经纪队列状态
        if imbalance > 0.3:
            result.broker_queue_status = BrokerQueueStatus.INSTITUTIONAL_BUY
            result.broker_queue_signal = f"✅ 机构买入信号（买/卖={imbalance:.2f}）"
        elif imbalance < -0.3:
            result.broker_queue_status = BrokerQueueStatus.INSTITUTIONAL_SELL
            result.broker_queue_signal = f"🔴 机构卖出信号（买/卖={imbalance:.2f}）"
        elif imbalance > 0.1:
            result.broker_queue_status = BrokerQueueStatus.IMBALANCE_BUY
            result.broker_queue_signal = f"📈 买盘偏强（买/卖={imbalance:.2f}）"
        elif imbalance < -0.1:
            result.broker_queue_status = BrokerQueueStatus.IMBALANCE_SELL
            result.broker_queue_signal = f"📉 卖盘偏强（买/卖={imbalance:.2f}）"
        else:
            result.broker_queue_status = BrokerQueueStatus.NEUTRAL
            result.broker_queue_signal = f" 经纪队列中性（买/卖={imbalance:.2f}）"

    def _analyze_weekly_confirm(
        self,
        weekly_df: Optional[pd.DataFrame],
        result: TrendAnalysisResult
    ) -> None:
        """
        分析周线趋势确认

        只有在周线趋势向好的情况下，日线买入信号才更可靠

        P0-c 技术债修复：
        - (c) ``enable_weekly_confirm`` 空开关补齐：禁用时直接跳过评分。
        - (b) 不可变：入口 ``copy()`` 防 mutate 调用方传入的 weekly_df。
        """
        # 技术债 (c): enable_weekly_confirm 此前是空开关（load 但不检查）。
        if not self.config.enable_weekly_confirm:
            result.weekly_trend_confirmed = False
            result.weekly_trend_signal = "周线确认已禁用"
            return

        if weekly_df is None or len(weekly_df) < 20:
            result.weekly_trend_confirmed = False
            result.weekly_trend_signal = "周线数据不可用"
            return

        # 技术债 (b): 防 mutate 入参 — 在副本上计算周线均线（不可变原则）。
        weekly_df = weekly_df.copy()
        # 计算周线均线
        weekly_df['MA5'] = weekly_df['close'].rolling(window=5).mean()
        weekly_df['MA10'] = weekly_df['close'].rolling(window=10).mean()
        weekly_df['MA20'] = weekly_df['close'].rolling(window=20).mean()

        latest = weekly_df.iloc[-1]
        ma5 = float(latest['MA5'])
        ma10 = float(latest['MA10'])
        ma20 = float(latest['MA20'])
        current_price = float(latest['close'])

        # 判断周线趋势
        if ma5 > ma10 > ma20 and current_price > ma5:
            result.weekly_trend_status = TrendStatus.STRONG_BULL
            result.weekly_trend_confirmed = True
            result.weekly_trend_signal = "✅ 周线多头确认"
        elif ma5 > ma10:
            result.weekly_trend_status = TrendStatus.BULL
            result.weekly_trend_confirmed = True
            result.weekly_trend_signal = "✅ 周线上升趋势"
        elif ma5 < ma10 < ma20:
            result.weekly_trend_status = TrendStatus.BEAR
            result.weekly_trend_confirmed = False
            result.weekly_trend_signal = "🔴 周线下降趋势，不宜做多"
        else:
            result.weekly_trend_status = TrendStatus.CONSOLIDATION
            result.weekly_trend_confirmed = False
            result.weekly_trend_signal = " 周线震荡"

        # 计算周线趋势强度
        if ma5 > 0 and ma10 > 0:
            result.weekly_trend_strength = min(100, ((current_price - ma20) / ma20) * 100 + 50)

    def _analyze_sector_correlation(
        self,
        sector_data: Optional[Dict[str, Any]],
        result: TrendAnalysisResult
    ) -> None:
        """
        分析板块相关性（相对强弱）

        sector_data 格式：
        {
            'sector_name': '白酒',
            'sector_return': 2.5,      # 板块涨幅%
            'stock_return': 3.8,       # 个股涨幅%
            'relative_strength': 1.3,   # 相对强弱 = stock_return - sector_return
        }
        """
        if not sector_data:
            result.sector_correlation = 0.0
            result.sector_name = "未知"
            result.relative_strength = "板块数据不可用"
            return

        result.sector_name = sector_data.get('sector_name', '未知')
        relative = sector_data.get('relative_strength', 0.0)
        result.sector_correlation = relative

        if relative > 2.0:
            result.relative_strength = f"✅ 强于板块({relative:+.1f}%)"
        elif relative > 0:
            result.relative_strength = f"📈 略强于板块({relative:+.1f}%)"
        elif relative < -2.0:
            result.relative_strength = f"🔴 弱于板块({relative:+.1f}%)"
        else:
            result.relative_strength = f" 与板块同步({relative:+.1f}%)"

    def _generate_signal(self, result: TrendAnalysisResult) -> None:
        """
        生成买入信号

        综合评分系统（使用配置化权重）：
        - 趋势：多头排列得分高
        - 乖离率：接近 MA5 得分高
        - 量能：缩量回调得分高
        - 支撑：获得均线支撑得分高
        - MACD：金叉和多头得分高
        - RSI：超卖和强势得分高

        P1 新增评分维度：
        - KDJ：金叉/超卖加分
        - 布林带：下轨反弹加分
        - 经纪队列：机构买入加分
        - 周线确认：周线多头确认加分
        - 板块相关性：强于板块加分
        """
        w = self.weights  # 使用配置化权重
        score = 0
        reasons = []
        risks = []

        # === 趋势评分 ===
        trend_scores = {
            TrendStatus.STRONG_BULL: w.trend,
            TrendStatus.BULL: int(w.trend * 0.87),
            TrendStatus.WEAK_BULL: int(w.trend * 0.6),
            TrendStatus.CONSOLIDATION: int(w.trend * 0.4),
            TrendStatus.WEAK_BEAR: int(w.trend * 0.27),
            TrendStatus.BEAR: int(w.trend * 0.13),
            TrendStatus.STRONG_BEAR: 0,
        }
        trend_score = trend_scores.get(result.trend_status, int(w.trend * 0.4))
        score += trend_score

        if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            reasons.append(f"✅ {result.trend_status.value}，顺势做多")
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            risks.append(f"⚠️ {result.trend_status.value}，不宜做多")

        # === 乖离率评分 ===
        bias = result.bias_ma5
        if bias != bias or bias is None:  # NaN or None defense
            bias = 0.0
        base_threshold = self.thresholds.bias_medium  # 使用配置的乖离率阈值

        if bias < 0:
            if bias > -self.thresholds.bias_low:
                score += w.bias
                reasons.append(f"✅ 价格略低于MA5({bias:.1f}%)，回踩买点")
            elif bias > -self.thresholds.bias_medium:
                score += int(w.bias * 0.8)
                reasons.append(f"✅ 价格回踩MA5({bias:.1f}%)，观察支撑")
            else:
                score += int(w.bias * 0.4)
                risks.append(f"⚠️ 乖离率过大({bias:.1f}%)，可能破位")
        elif bias < 2:
            score += int(w.bias * 0.9)
            reasons.append(f"✅ 价格贴近MA5({bias:.1f}%)，介入好时机")
        elif bias < base_threshold:
            score += int(w.bias * 0.7)
            reasons.append(f"⚡ 价格略高于MA5({bias:.1f}%)，可小仓介入")
        elif bias > self.thresholds.bias_high:
            score += int(w.bias * 0.2)
            risks.append(f"❌ 乖离率过高({bias:.1f}%)，严禁追高！")
        else:
            score += int(w.bias * 0.5)
            risks.append(f"⚠️ 乖离率偏高({bias:.1f}%)")

        # === 量能评分 ===
        volume_scores = {
            VolumeStatus.SHRINK_VOLUME_DOWN: w.volume,  # 缩量回调最佳
            VolumeStatus.HEAVY_VOLUME_UP: int(w.volume * 0.8),  # 放量上涨次之
            VolumeStatus.NORMAL: int(w.volume * 0.67),
            VolumeStatus.SHRINK_VOLUME_UP: int(w.volume * 0.4),  # 无量上涨较差
            VolumeStatus.HEAVY_VOLUME_DOWN: 0,  # 放量下跌最差
        }
        vol_score = volume_scores.get(result.volume_status, int(w.volume * 0.67))
        score += vol_score

        if result.volume_status == VolumeStatus.SHRINK_VOLUME_DOWN:
            reasons.append("✅ 缩量回调，主力洗盘")
        elif result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
            risks.append("⚠️ 放量下跌，注意风险")

        # === 支撑评分 ===
        if result.support_ma5:
            score += int(w.support * 0.5)
            reasons.append("✅ MA5支撑有效")
        if result.support_ma10:
            score += int(w.support * 0.5)
            reasons.append("✅ MA10支撑有效")

        # === MACD 评分 ===
        macd_scores = {
            MACDStatus.GOLDEN_CROSS_ZERO: w.macd,  # 零轴上金叉最强
            MACDStatus.GOLDEN_CROSS: int(w.macd * 0.8),
            MACDStatus.CROSSING_UP: int(w.macd * 0.67),
            MACDStatus.BULLISH: int(w.macd * 0.53),
            MACDStatus.BEARISH: int(w.macd * 0.13),
            MACDStatus.CROSSING_DOWN: 0,
            MACDStatus.DEATH_CROSS: 0,
        }
        macd_score = macd_scores.get(result.macd_status, int(w.macd * 0.53))
        score += macd_score

        if result.macd_status in [MACDStatus.GOLDEN_CROSS_ZERO, MACDStatus.GOLDEN_CROSS]:
            reasons.append(f"✅ {result.macd_signal}")
        elif result.macd_status in [MACDStatus.DEATH_CROSS, MACDStatus.CROSSING_DOWN]:
            risks.append(f"⚠️ {result.macd_signal}")
        else:
            reasons.append(result.macd_signal)

        # === RSI 评分 ===
        rsi_scores = {
            RSIStatus.OVERSOLD: w.rsi,  # 超卖最佳
            RSIStatus.STRONG_BUY: int(w.rsi * 0.8),
            RSIStatus.NEUTRAL: int(w.rsi * 0.5),
            RSIStatus.WEAK: int(w.rsi * 0.3),
            RSIStatus.OVERBOUGHT: 0,
        }
        rsi_score = rsi_scores.get(result.rsi_status, int(w.rsi * 0.5))
        score += rsi_score

        if result.rsi_status in [RSIStatus.OVERSOLD, RSIStatus.STRONG_BUY]:
            reasons.append(f"✅ {result.rsi_signal}")
        elif result.rsi_status == RSIStatus.OVERBOUGHT:
            risks.append(f"⚠️ {result.rsi_signal}")
        else:
            reasons.append(result.rsi_signal)

        # === P1 新增指标评分 ===

        # === KDJ 评分 ===
        if result.kdj_status == KDJStatus.GOLDEN_CROSS:
            score += w.kdj
            reasons.append(f"✅ {result.kdj_signal}")
        elif result.kdj_status == KDJStatus.OVERSOLD:
            score += int(w.kdj * 0.8)
            reasons.append(f"⭐ {result.kdj_signal}")
        elif result.kdj_status == KDJStatus.DEAD_CROSS:
            score += 0
            risks.append(f"🔴 {result.kdj_signal}")
        elif result.kdj_status == KDJStatus.OVERBOUGHT:
            score += 0
            risks.append(f"⚠️ {result.kdj_signal}")

        # === 布林带评分 ===
        if result.bollinger_status == BollingerStatus.LOWER_BREAK:
            score += w.bollinger
            reasons.append(f"⭐ {result.bollinger_signal}")
        elif result.bollinger_status == BollingerStatus.SQUEEZE:
            score += int(w.bollinger * 0.7)
            reasons.append(f"⚡ {result.bollinger_signal}")
        elif result.bollinger_status == BollingerStatus.UPPER_BREAK:
            score += 0
            risks.append(f"⚠️ {result.bollinger_signal}")

        # === ADX 趋势强度评分 ===
        if result.adx_value >= 25:
            if result.di_plus > result.di_minus:
                score += 8  # trend confirmed + bullish bias
                reasons.append(f"✅ ADX={result.adx_value:.0f} 趋势明确，+DI主导")
            else:
                score -= 5
                risks.append(f"🔴 ADX={result.adx_value:.0f} 趋势明确但-DI主导，不宜做多")
        elif result.adx_value >= 20:
            score += 3  # trend forming
            reasons.append(f"⚡ ADX={result.adx_value:.0f} 趋势正在形成")
        else:
            # ADX < 20: ranging market, penalize trending-style signals
            score -= 3
            risks.append(f"📊 ADX={result.adx_value:.0f} 处于震荡市（<20），趋势跟随策略慎用")

        # === OBV 背离评分 ===
        if result.obv_divergence == OBVDivergence.BULLISH.value:
            score += 6
            reasons.append(f"⭐ {result.obv_signal}")
        elif result.obv_divergence == OBVDivergence.BEARISH.value:
            score -= 5
            risks.append(f"⚠️ {result.obv_signal}")

        # === 经纪队列评分 ===
        if result.broker_queue_status == BrokerQueueStatus.INSTITUTIONAL_BUY:
            score += w.broker_queue
            reasons.append(f"✅ {result.broker_queue_signal}")
        elif result.broker_queue_status == BrokerQueueStatus.IMBALANCE_BUY:
            score += int(w.broker_queue * 0.5)
            reasons.append(f"📈 {result.broker_queue_signal}")
        elif result.broker_queue_status == BrokerQueueStatus.INSTITUTIONAL_SELL:
            score -= int(w.broker_queue * 0.5)
            risks.append(f"🔴 {result.broker_queue_signal}")

        # === 周线确认评分 ===
        if result.weekly_trend_confirmed:
            score += self.config.weekly_trend_weight
            reasons.append(f"✅ {result.weekly_trend_signal}")
        elif result.weekly_trend_status == TrendStatus.BEAR:
            score -= int(self.config.weekly_trend_weight * 0.3)
            risks.append(f"🔴 {result.weekly_trend_signal}")

        # === 板块相关性评分 ===
        if result.sector_correlation > 2.0:
            score += w.sector
            reasons.append(f"✅ {result.relative_strength}")
        elif result.sector_correlation > 0:
            score += int(w.sector * 0.5)
            reasons.append(f"📈 {result.relative_strength}")
        elif result.sector_correlation < -2.0:
            score -= int(w.sector * 0.5)
            risks.append(f"🔴 {result.relative_strength}")

        # === 综合判断 ===
        result.signal_score = score
        result.signal_reasons = reasons
        result.risk_factors = risks

        # === 生成买入信号（使用自适应阈值）===
        # 获取自适应阈值
        adaptive = result.adaptive_thresholds
        if not adaptive:
            # 没有 ATR 数据时使用基础阈值
            adaptive = {
                'strong_buy': self.thresholds.base_strong_buy,
                'buy': self.thresholds.base_buy,
                'hold': self.thresholds.base_hold,
                'wait': self.thresholds.base_wait,
            }

        strong_buy_th = adaptive.get('strong_buy', 75)
        buy_th = adaptive.get('buy', 60)
        hold_th = adaptive.get('hold', 45)
        wait_th = adaptive.get('wait', 30)

        if score >= strong_buy_th and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            result.buy_signal = BuySignal.STRONG_BUY
        elif score >= buy_th and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL, TrendStatus.WEAK_BULL]:
            result.buy_signal = BuySignal.BUY
        elif score >= hold_th:
            result.buy_signal = BuySignal.HOLD
        elif score >= wait_th:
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

    # ========== ADX 趋势强度 ==========
    adx_value: float = 0.0
    adx_regime: str = ""            # "trending" / "forming" / "ranging"
    adx_signal: str = ""
    di_plus: float = 0.0
    di_minus: float = 0.0

    # ========== OBV 量价背离 ==========
    obv_divergence: str = ""        # "bullish" / "bearish" / "none"
    obv_signal: str = ""

    # ========== 一目均衡 (Ichimoku) ==========
    ichimoku_tenkan: float = 0.0    # 转换线 (9-period)
    ichimoku_kijun: float = 0.0     # 基准线 (26-period)
    ichimoku_senkou_a: float = 0.0  # 先行带A (Tenkan+Kijun)/2
    ichimoku_senkou_b: float = 0.0  # 先行带B (52-period high+low)/2
    ichimoku_cloud_top: float = 0.0 # 云层上沿
    ichimoku_cloud_bottom: float = 0.0  # 云层下沿
    ichimoku_signal: str = ""       # "bullish" / "bearish" / "neutral"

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
            # ADX
            'adx_value': self.adx_value,
            'adx_regime': self.adx_regime,
            'adx_signal': self.adx_signal,
            'di_plus': self.di_plus,
            'di_minus': self.di_minus,
            # OBV
            'obv_divergence': self.obv_divergence,
            'obv_signal': self.obv_signal,
            # Ichimoku
            'ichimoku_tenkan': self.ichimoku_tenkan,
            'ichimoku_kijun': self.ichimoku_kijun,
            'ichimoku_senkou_a': self.ichimoku_senkou_a,
            'ichimoku_senkou_b': self.ichimoku_senkou_b,
            'ichimoku_cloud_top': self.ichimoku_cloud_top,
            'ichimoku_cloud_bottom': self.ichimoku_cloud_bottom,
            'ichimoku_signal': self.ichimoku_signal,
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
    BREAKOUT_BUFFER_PCT = 0.3       # 突破确认缓冲（避免刚好碰线的假突破）
    BREAKOUT_CLOSE_STRENGTH = 0.6   # 收盘需位于当日振幅上半区，过滤长上影假突破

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
        df = self._calculate_adx(df)
        df = self._calculate_obv(df)
        df = self._calculate_ichimoku(df)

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

        # 10b. ADX 趋势强度
        self._analyze_adx(df, result)

        # 10c. OBV 量价背离
        self._analyze_obv(df, result)

        # 10d. Ichimoku 一目均衡
        self._analyze_ichimoku(df, result)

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
        # 使用 Wilder smoothing，更接近交易软件默认 ATR。
        df['ATR'] = df['TR'].ewm(alpha=1 / self.ATR_PERIOD, adjust=False).mean()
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
        # 使用 Wilder smoothing，减少简单移动平均带来的跳变与噪声。
        avg_gain = gain.ewm(alpha=1 / self.RSI_PERIOD, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / self.RSI_PERIOD, adjust=False).mean()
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

        # 突破检测：要求有效越过 20 日高点，且收盘不应是长上影假突破。
        intraday_range = float(latest['high'] - latest['low'])
        close_strength = 1.0 if intraday_range <= 0 else float((latest['close'] - latest['low']) / intraday_range)
        breakout_threshold = high_20d * (1 + self.BREAKOUT_BUFFER_PCT / 100)
        if (
            latest['close'] >= breakout_threshold
            and prev['close'] <= high_20d
            and close_strength >= self.BREAKOUT_CLOSE_STRENGTH
        ):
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

    def _calculate_adx(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 ADX (Average Directional Index) — Wilder smoothing

        +DI / -DI / ADX for trend strength and directional bias.
        """
        period = getattr(self, 'ADX_PERIOD', 14)
        df = df.copy()
        high, low, close = df['high'].values, df['low'].values, df['close'].values
        prev_high = np.roll(high, 1)
        prev_low = np.roll(low, 1)
        prev_close = np.roll(close, 1)
        prev_high[0], prev_low[0], prev_close[0] = high[0], low[0], close[0]

        plus_dm = np.where((high - prev_high) > (prev_low - low),
                           np.maximum(high - prev_high, 0), 0)
        minus_dm = np.where((prev_low - low) > (high - prev_high),
                            np.maximum(prev_low - low, 0), 0)
        tr = np.maximum.reduce([
            high - low,
            np.abs(high - prev_close),
            np.abs(low - prev_close),
        ])

        tr_smooth = pd.Series(tr).ewm(alpha=1/period, adjust=False).mean()
        plus_dm_smooth = pd.Series(plus_dm).ewm(alpha=1/period, adjust=False).mean()
        minus_dm_smooth = pd.Series(minus_dm).ewm(alpha=1/period, adjust=False).mean()

        df['DI_PLUS'] = np.where(tr_smooth > 0, (plus_dm_smooth / tr_smooth) * 100, 0)
        df['DI_MINUS'] = np.where(tr_smooth > 0, (minus_dm_smooth / tr_smooth) * 100, 0)

        dx = np.where((df['DI_PLUS'] + df['DI_MINUS']) > 0,
                      np.abs(df['DI_PLUS'] - df['DI_MINUS']) / (df['DI_PLUS'] + df['DI_MINUS']) * 100, 0)
        df['ADX'] = pd.Series(dx).ewm(alpha=1/period, adjust=False).mean()

        return df

    def _calculate_obv(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算 OBV (On-Balance Volume)"""
        df = df.copy()
        close_diff = df['close'].diff()
        obv = np.zeros(len(df))
        for i in range(1, len(df)):
            if close_diff.iloc[i] > 0:
                obv[i] = obv[i-1] + df['volume'].iloc[i]
            elif close_diff.iloc[i] < 0:
                obv[i] = obv[i-1] - df['volume'].iloc[i]
            else:
                obv[i] = obv[i-1]
        df['OBV'] = obv
        return df

    def _calculate_ichimoku(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 Ichimoku Kinko Hyo (一目均衡表)

        転換線 (Tenkan) = (9-period high + 9-period low) / 2
        基準線 (Kijun) = (26-period high + 26-period low) / 2
        先行スパンA (Senkou A) = (Tenkan + Kijun) / 2, shifted 26 forward
        先行スパンB (Senkou B) = (52-period high + 52-period low) / 2, shifted 26 forward
        遅行スパン (Chikou) = close shifted 26 back
        """
        df = df.copy()
        high, low, close = df['high'], df['low'], df['close']

        df['ICHIMOKU_TENKAN'] = (high.rolling(9).max() + low.rolling(9).min()) / 2
        df['ICHIMOKU_KIJUN'] = (high.rolling(26).max() + low.rolling(26).min()) / 2
        df['ICHIMOKU_SENKOU_A'] = ((df['ICHIMOKU_TENKAN'] + df['ICHIMOKU_KIJUN']) / 2).shift(26)
        df['ICHIMOKU_SENKOU_B'] = ((high.rolling(52).max() + low.rolling(52).min()) / 2).shift(26)
        df['ICHIMOKU_CHIKOU'] = close.shift(-26)

        return df

    def _analyze_adx(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """分析 ADX 趋势强度"""
        if 'ADX' not in df.columns or len(df) < 14:
            result.adx_signal = "数据不足"
            return

        latest = df.iloc[-1]
        result.adx_value = float(latest['ADX'])
        result.di_plus = float(latest['DI_PLUS'])
        result.di_minus = float(latest['DI_MINUS'])

        adx = result.adx_value
        di_plus = result.di_plus
        di_minus = result.di_minus

        if adx >= 25:
            result.adx_regime = ADXRegime.TRENDING.value
            if di_plus > di_minus:
                result.adx_signal = f"✅ ADX trend confirmed ({adx:.0f}), +DI > -DI, bullish momentum"
            else:
                result.adx_signal = f"🔴 ADX trend confirmed ({adx:.0f}), -DI > +DI, bearish"
        elif adx >= 20:
            result.adx_regime = ADXRegime.FORMING.value
            result.adx_signal = f"⚡ ADX trend forming ({adx:.0f}), monitor breakout"
        else:
            result.adx_regime = ADXRegime.RANGING.value
            result.adx_signal = f"ADX ranging ({adx:.0f}), trend-following strategies cautious"

    def _analyze_obv(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """分析 OBV 量价背离"""
        if 'OBV' not in df.columns or len(df) < 20:
            result.obv_signal = "数据不足"
            return

        lookback = min(20, len(df) - 1)
        recent = df.iloc[-lookback:]
        prev = df.iloc[-(lookback * 2):-lookback] if len(df) >= lookback * 2 else df.iloc[:-lookback]

        if len(prev) < 5:
            result.obv_divergence = OBVDivergence.NONE.value
            result.obv_signal = "Insufficient data for OBV divergence"
            return

        recent_price_high = float(recent['close'].max())
        prev_price_high = float(prev['close'].max())
        recent_obv_high = float(recent['OBV'].max())
        prev_obv_high = float(prev['OBV'].max())

        recent_price_low = float(recent['close'].min())
        prev_price_low = float(prev['close'].min())
        recent_obv_low = float(recent['OBV'].min())
        prev_obv_low = float(prev['OBV'].min())

        if recent_price_high > prev_price_high and recent_obv_high <= prev_obv_high:
            result.obv_divergence = OBVDivergence.BEARISH.value
            result.obv_signal = "⚠️ OBV bearish divergence — price higher high but OBV flat, distribution risk"
        elif recent_price_low < prev_price_low and recent_obv_low >= prev_obv_low:
            result.obv_divergence = OBVDivergence.BULLISH.value
            result.obv_signal = "⭐ OBV bullish divergence — price lower low but OBV holding, accumulation signal"
        else:
            result.obv_divergence = OBVDivergence.NONE.value
            result.obv_signal = "OBV showing no significant divergence"

    def _analyze_ichimoku(self, df: pd.DataFrame, result: USMomentumResult) -> None:
        """
        分析 Ichimoku 一目均衡

        - Tenkan > Kijun: short-term bullish
        - Price above cloud (Senkou A/B): medium/long-term bullish
        - Chikou above price: momentum confirmed
        """
        if 'ICHIMOKU_TENKAN' not in df.columns or len(df) < 52:
            result.ichimoku_signal = "数据不足"
            return

        latest = df.iloc[-1]
        price = result.current_price

        result.ichimoku_tenkan = float(latest['ICHIMOKU_TENKAN']) if pd.notna(latest['ICHIMOKU_TENKAN']) else 0.0
        result.ichimoku_kijun = float(latest['ICHIMOKU_KIJUN']) if pd.notna(latest['ICHIMOKU_KIJUN']) else 0.0
        result.ichimoku_senkou_a = float(latest['ICHIMOKU_SENKOU_A']) if pd.notna(latest['ICHIMOKU_SENKOU_A']) else 0.0
        result.ichimoku_senkou_b = float(latest['ICHIMOKU_SENKOU_B']) if pd.notna(latest['ICHIMOKU_SENKOU_B']) else 0.0

        # Cloud
        cloud_a = result.ichimoku_senkou_a
        cloud_b = result.ichimoku_senkou_b
        result.ichimoku_cloud_top = max(cloud_a, cloud_b) if cloud_a and cloud_b else 0.0
        result.ichimoku_cloud_bottom = min(cloud_a, cloud_b) if cloud_a and cloud_b else 0.0

        # Signal synthesis
        bullish_signals = 0
        bearish_signals = 0
        notes = []

        tenkan = result.ichimoku_tenkan
        kijun = result.ichimoku_kijun

        if tenkan > kijun and tenkan > 0:
            bullish_signals += 1
            notes.append("Tenkan > Kijun (short-term bullish)")
        elif kijun > tenkan and kijun > 0:
            bearish_signals += 1
            notes.append("Tenkan < Kijun (short-term bearish)")

        if result.ichimoku_cloud_top > 0 and result.ichimoku_cloud_bottom > 0:
            if price > result.ichimoku_cloud_top:
                bullish_signals += 2
                notes.append("Price above cloud (strong bullish)")
            elif price < result.ichimoku_cloud_bottom:
                bearish_signals += 2
                notes.append("Price below cloud (strong bearish)")
            elif price > result.ichimoku_cloud_bottom:
                bull_bear = "inside cloud" if price < result.ichimoku_cloud_top else "at cloud edge"
                notes.append(f"Price {bull_bear} (neutral)")

            if cloud_a > cloud_b:
                bullish_signals += 1
                notes.append("Cloud bullish (Senkou A > B)")
            else:
                bearish_signals += 1
                notes.append("Cloud bearish (Senkou B > A)")

        if bullish_signals >= 3:
            result.ichimoku_signal = "bullish"
        elif bearish_signals >= 3:
            result.ichimoku_signal = "bearish"
        else:
            result.ichimoku_signal = "neutral"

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
            if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL, TrendStatus.WEAK_BULL]:
                score += 10
                reasons.append(f"⭐ RSI={result.rsi_14:.0f}超卖，强趋势中的回踩修复机会")
            else:
                score += 4
                risks.append(f"⚠️ RSI={result.rsi_14:.0f}超卖，但当前更像下跌趋势中的技术反弹")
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
            if result.current_price > result.vwap > 0:
                score += 15
                result.buy_mode = MomentumBuyMode.BREAKOUT
                reasons.append(f"🔥 放量突破关键阻力{result.breakout_level:.2f}！")
                if result.is_new_high:
                    reasons.append("⭐ 创近期新高，Buy High Sell Higher")
            else:
                score += 6
                risks.append("⚠️ 虽有突破，但价格未站稳 VWAP，上攻质量一般")
        elif result.is_breakout:
            score += 10
            reasons.append(f"⚡ 突破阻力{result.breakout_level:.2f}（量能待确认）")
        elif result.support_ema8 or (result.vwap > 0 and result.current_price >= result.vwap * 0.995):
            # EMA8/VWAP 回踩买入模式
            if (
                result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]
                and result.current_price >= result.ema21
            ):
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

        # === ADX 趋势强度评分（10分）===
        if result.adx_value >= 25:
            if result.di_plus > result.di_minus:
                score += 10
                reasons.append(f"✅ ADX={result.adx_value:.0f} strong trend, +DI leads")
            else:
                score -= 6
                risks.append(f"🔴 ADX={result.adx_value:.0f} trending but -DI leads, avoid longs")
        elif result.adx_value >= 20:
            score += 5
            reasons.append(f"⚡ ADX={result.adx_value:.0f} trend forming")
        else:
            score -= 3
            risks.append(f"📊 ADX={result.adx_value:.0f} ranging (<20), trend strategies risky")

        # === OBV 背离评分（5分）===
        if result.obv_divergence == OBVDivergence.BULLISH.value:
            score += 5
            reasons.append(f"⭐ {result.obv_signal}")
        elif result.obv_divergence == OBVDivergence.BEARISH.value:
            score -= 5
            risks.append(f"⚠️ {result.obv_signal}")

        # === Ichimoku 评分（10分）===
        if result.ichimoku_signal == "bullish":
            score += 10
            reasons.append("✅ Ichimoku bullish — price above cloud, Tenkan > Kijun")
        elif result.ichimoku_signal == "bearish":
            score -= 5
            risks.append("🔴 Ichimoku bearish — weak cloud positioning")
        # neutral = no score change

        # === ATR 风控信息 ===
        if result.atr_14 > 0:
            reasons.append(f"🛡️ ATR止损位: {result.atr_stop_loss:.2f} (2×ATR={result.atr_14*2:.2f})")
            if result.atr_ratio > 5:
                risks.append(f"⚠️ 波动率偏高(ATR/价格={result.atr_ratio:.1f}%)，注意仓位控制")

        # === 趋势过滤：弱势反弹不该被打成偏乐观的动量持有 ===
        if (
            result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]
            and result.current_price < result.sma50
            and result.vwap > 0
            and result.current_price < result.vwap
        ):
            score = max(score - 12, 0)
            risks.append("⚠️ 价格同时位于 SMA50 与 VWAP 下方，当前更接近弱势反抽而非有效动量")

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

        lines.append("")
        if result.adx_value > 0:
            lines.append(f"📈 ADX: {result.adx_value:.0f} ({result.adx_regime}) +DI={result.di_plus:.0f} -DI={result.di_minus:.0f}")
            lines.append(f"   {result.adx_signal}")
        if result.obv_divergence and result.obv_divergence != "none":
            lines.append(f"📊 OBV: {result.obv_signal}")
        if result.ichimoku_signal:
            lines.append(f"☁️ Ichimoku: {result.ichimoku_signal} (Tenkan={result.ichimoku_tenkan:.2f} Kijun={result.ichimoku_kijun:.2f})")
            lines.append(f"   Cloud: {result.ichimoku_cloud_top:.2f} / {result.ichimoku_cloud_bottom:.2f}")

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


# ============================================================
# US 超短线策略分析器 (Ultra-Short-Term Strategy)
# ============================================================

class ShortTermSignal(str, Enum):
    """超短线信号枚举"""
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"


class IntradaySignal(str, Enum):
    """日内信号枚举"""
    BULLISH_CROSS = "BULLISH_CROSS"
    BEARISH_CROSS = "BEARISH_CROSS"
    ABOVE_SLOW_EMA = "ABOVE_SLOW_EMA"
    BELOW_SLOW_EMA = "BELOW_SLOW_EMA"
    UNKNOWN = "UNKNOWN"


class GapType(str, Enum):
    """缺口类型枚举"""
    GAP_UP = "GAP_UP"
    GAP_DOWN = "GAP_DOWN"
    NO_GAP = "NO_GAP"


class BreakoutType(str, Enum):
    """突破类型枚举"""
    BULLISH_BREAKOUT = "BULLISH_BREAKOUT"
    BEARISH_BREAKOUT = "BEARISH_BREAKOUT"
    NO_BREAKOUT = "NO_BREAKOUT"


class VIXSentiment(str, Enum):
    """VIX情绪枚举"""
    LOW_FEAR = "LOW_FEAR"           # VIX < 15，低恐慌
    MODERATE_FEAR = "MODERATE_FEAR"  # VIX 15-25
    HIGH_FEAR = "HIGH_FEAR"          # VIX 25-30
    EXTREME_FEAR = "EXTREME_FEAR"    # VIX > 30


@dataclass
class USShortTermResult:
    """美股超短线分析结果"""
    code: str = ""

    # ========== 日内技术信号 ==========
    intraday_price: float = 0.0
    intraday_ema_fast: float = 0.0
    intraday_ema_slow: float = 0.0
    intraday_signal: str = "UNKNOWN"
    intraday_signal_strength: str = "moderate"
    intraday_volume_ratio: float = 1.0
    price_vs_intraday_ema_fast: float = 0.0
    price_vs_intraday_ema_slow: float = 0.0
    intraday_range_position: float = 50.0  # 0-100, 50 = 中间

    # ========== 缺口检测 ==========
    gap_type: str = "NO_GAP"
    gap_size_pct: float = 0.0
    gap_fill_probability: float = 0.0
    gap_support: float = 0.0
    gap_resistance: float = 0.0

    # ========== 盘中突破检测 ==========
    breakout_type: str = "NO_BREAKOUT"
    breakout_level: float = 0.0
    breakout_confirmed: bool = False
    consolidation_range_pct: float = 0.0

    # ========== 市场情绪 ==========
    vix_current: Optional[float] = None
    vix_sentiment: str = "UNKNOWN"
    vix_sentiment_score: int = 50
    put_call_ratio: Optional[float] = None
    put_call_signal: str = "NEUTRAL"

    # ========== 新闻事件 ==========
    news_signal: str = "NO_SIGNIFICANT_NEWS"
    news_impact_score: int = 0
    latest_news_title: str = ""
    earnings_status: str = "unknown"

    # ========== 综合信号 ==========
    short_term_score: int = 50
    short_term_signal: str = "HOLD"
    short_term_signals: List[str] = field(default_factory=list)


class USShortTermStrategyAnalyzer:
    """
    美股超短线3合1策略分析器 (US Ultra-Short-Term Strategy)

    结合三大维度：
    1. 纯技术面日内信号 - 5分钟K线、EMA交叉、缺口检测、盘中突破
    2. 市场情绪 + 技术面 - VIX恐慌指数、put/call比率
    3. 新闻事件驱动 - 地缘政治、财报、央行政策等突发事件

    适用于日内交易和超短线博弈。
    """

    # 日内指标参数
    INTRADAY_FAST_EMA = 5       # 5分钟快线
    INTRADAY_SLOW_EMA = 13      # 5分钟慢线
    INTRADAY_VOLUME_PERIOD = 20  # 成交量均线周期

    # 缺口检测阈值
    GAP_THRESHOLD_PCT = 1.0     # 缺口检测阈值(%)

    # VIX情绪阈值
    VIX_LOW = 15                # 低恐慌，适合动量交易
    VIX_HIGH = 25               # 高恐慌，降低仓位
    VIX_EXTREME = 30            # 极端恐慌，避免做多

    # 突破确认参数
    BREAKOUT_VOLUME_RATIO = 1.5  # 突破需放量确认

    def __init__(self):
        """初始化超短线分析器"""
        pass

    def analyze(
        self,
        stock_code: str,
        intraday_df: Optional[pd.DataFrame] = None,
        vix_data: Optional[Dict[str, Any]] = None,
        put_call_ratio: Optional[float] = None,
        news_impact: Optional[Dict[str, Any]] = None,
    ) -> USShortTermResult:
        """
        运行完整的3合1超短线分析。

        Args:
            stock_code: 美股代码，如 'AAPL', 'TSLA'
            intraday_df: 5分钟K线数据（可选）
            vix_data: VIX数据字典（可选）
            put_call_ratio: Put/Call比率（可选）
            news_impact: 新闻影响字典（可选）

        Returns:
            USShortTermResult 超短线分析结果
        """
        result = USShortTermResult(code=stock_code)

        # 获取数据（如果未提供）
        if intraday_df is None:
            intraday_df = self._fetch_intraday_data(stock_code)

        if vix_data is None:
            vix_data = self._fetch_vix_data()

        # Component 1: 纯技术面日内信号
        if intraday_df is not None and len(intraday_df) >= 20:
            self._analyze_intraday_technicals(intraday_df, result)
            self._detect_gaps(intraday_df, result)
            self._detect_intraday_breakouts(intraday_df, result)
        else:
            result.intraday_signal = "INSUFFICIENT_DATA"
            result.short_term_signals.append("数据不足，无法进行日内分析")

        # Component 2: 市场情绪 + 技术面
        self._analyze_market_sentiment(vix_data, put_call_ratio, result)

        # Component 3: 新闻事件驱动
        self._analyze_news_events(news_impact, result)

        # 生成超短线信号
        self._generate_short_term_signal(result)

        return result

    def _fetch_intraday_data(self, stock_code: str) -> Optional[pd.DataFrame]:
        """获取5分钟K线数据"""
        try:
            import yfinance as yf
            ticker = yf.Ticker(stock_code)
            df = ticker.history(period="1d", interval="5m")
            if df is not None and not df.empty:
                return df.reset_index()
        except Exception as e:
            logger.warning(f"获取{stock_code}日内数据失败: {e}")
        return None

    def _fetch_vix_data(self) -> Dict[str, Any]:
        """获取当前VIX数据"""
        try:
            import yfinance as yf
            vix = yf.Ticker("^VIX")
            hist = vix.history(period="5d", interval="1d")
            if hist is not None and not hist.empty:
                current = float(hist['Close'].iloc[-1])
                prev = float(hist['Close'].iloc[-2]) if len(hist) >= 2 else current
                return {
                    "current": current,
                    "previous": prev,
                    "change_pct": (current - prev) / prev * 100 if prev > 0 else 0,
                    "trend": "rising" if current > prev else "falling",
                }
        except Exception as e:
            logger.warning(f"获取VIX数据失败: {e}")
        return {"current": None, "trend": "unknown"}

    def _analyze_intraday_technicals(self, df: pd.DataFrame, result: USShortTermResult) -> None:
        """分析5分钟EMAs、VWAP、动量"""
        # 计算5分钟EMAs
        df = df.copy()
        df['ema_fast'] = df['close'].ewm(span=self.INTRADAY_FAST_EMA, adjust=False).mean()
        df['ema_slow'] = df['close'].ewm(span=self.INTRADAY_SLOW_EMA, adjust=False).mean()

        # 计算5分钟成交量均线
        df['volume_ma'] = df['volume'].rolling(window=self.INTRADAY_VOLUME_PERIOD).mean()

        # 最新值
        latest = df.iloc[-1]

        result.intraday_price = float(latest['close'])
        result.intraday_ema_fast = float(latest['ema_fast'])
        result.intraday_ema_slow = float(latest['ema_slow'])
        result.intraday_volume_ratio = (
            float(latest['volume']) / float(latest['volume_ma'])
            if latest['volume_ma'] > 0 else 1.0
        )

        # EMA交叉信号
        prev_fast = float(df['ema_fast'].iloc[-2])
        prev_slow = float(df['ema_slow'].iloc[-2])
        curr_fast = result.intraday_ema_fast
        curr_slow = result.intraday_ema_slow

        if prev_fast <= prev_slow and curr_fast > curr_slow:
            result.intraday_signal = "BULLISH_CROSS"
            result.intraday_signal_strength = "strong"
        elif prev_fast >= prev_slow and curr_fast < curr_slow:
            result.intraday_signal = "BEARISH_CROSS"
            result.intraday_signal_strength = "strong"
        elif curr_fast > curr_slow:
            result.intraday_signal = "ABOVE_SLOW_EMA"
            result.intraday_signal_strength = "moderate"
        else:
            result.intraday_signal = "BELOW_SLOW_EMA"
            result.intraday_signal_strength = "moderate"

        # 价格相对EMAs
        result.price_vs_intraday_ema_fast = (result.intraday_price - curr_fast) / curr_fast * 100
        result.price_vs_intraday_ema_slow = (result.intraday_price - curr_slow) / curr_slow * 100

        # 日内区间位置
        today_high = df['high'].max()
        today_low = df['low'].min()
        range_size = today_high - today_low
        if range_size > 0:
            result.intraday_range_position = (result.intraday_price - today_low) / range_size * 100
        else:
            result.intraday_range_position = 50.0

    def _detect_gaps(self, df: pd.DataFrame, result: USShortTermResult) -> None:
        """检测隔夜缺口和日内缺口"""
        if len(df) < 2:
            return

        # 昨日收盘价
        prev_close = float(df['close'].iloc[0])
        # 当前开盘价
        current_open = float(df['open'].iloc[-1])

        # 检测跳空
        gap_pct = (current_open - prev_close) / prev_close * 100 if prev_close > 0 else 0

        if abs(gap_pct) >= self.GAP_THRESHOLD_PCT:
            if gap_pct > 0:
                result.gap_type = "GAP_UP"
                result.gap_size_pct = gap_pct
                result.gap_fill_probability = 0.3  # 跳空上涨回补概率较低
                result.gap_resistance = current_open
                result.gap_support = prev_close
            else:
                result.gap_type = "GAP_DOWN"
                result.gap_size_pct = abs(gap_pct)
                result.gap_fill_probability = 0.7  # 跳空下跌回补概率较高
                result.gap_resistance = prev_close
                result.gap_support = current_open

    def _detect_intraday_breakouts(self, df: pd.DataFrame, result: USShortTermResult) -> None:
        """检测日内突破"""
        if len(df) < 20:
            return

        # 近20根K线盘整区间
        recent = df.tail(20)
        range_high = recent['high'].max()
        range_low = recent['low'].min()
        range_pct = (range_high - range_low) / range_low * 100 if range_low > 0 else 0

        result.consolidation_range_pct = range_pct

        # 当前价格
        current_price = float(df['close'].iloc[-1])

        # 成交量确认
        avg_vol = recent['volume'].mean()
        current_vol = float(df['volume'].iloc[-1])
        volume_confirmation = current_vol > avg_vol * self.BREAKOUT_VOLUME_RATIO

        if current_price > range_high * 1.001:  # 小缓冲避免刚好碰到
            result.breakout_type = "BULLISH_BREAKOUT"
            result.breakout_level = range_high
            result.breakout_confirmed = volume_confirmation
        elif current_price < range_low * 0.999:
            result.breakout_type = "BEARISH_BREAKOUT"
            result.breakout_level = range_low
            result.breakout_confirmed = volume_confirmation
        else:
            result.breakout_type = "NO_BREAKOUT"
            result.breakout_confirmed = False

    def _analyze_market_sentiment(
        self,
        vix_data: Dict[str, Any],
        put_call_ratio: Optional[float],
        result: USShortTermResult
    ) -> None:
        """分析市场情绪（VIX和put/call比率）"""
        vix_current = vix_data.get("current")
        vix_trend = vix_data.get("trend", "unknown")

        result.vix_current = vix_current

        if vix_current is not None:
            # VIX情绪评分（0-100，越高越恐慌）
            if vix_current <= self.VIX_LOW:
                result.vix_sentiment = "LOW_FEAR"
                result.vix_sentiment_score = 80  # 低恐慌，适合动量交易
            elif vix_current <= self.VIX_HIGH:
                result.vix_sentiment = "MODERATE_FEAR"
                result.vix_sentiment_score = 50
            elif vix_current <= self.VIX_EXTREME:
                result.vix_sentiment = "HIGH_FEAR"
                result.vix_sentiment_score = 25
            else:
                result.vix_sentiment = "EXTREME_FEAR"
                result.vix_sentiment_score = 10

            # VIX上升趋势调整
            if vix_trend == "rising" and vix_current > 20:
                result.vix_sentiment_score = max(10, result.vix_sentiment_score - 15)

        # Put/Call比率分析
        if put_call_ratio is not None:
            result.put_call_ratio = put_call_ratio
            if put_call_ratio > 1.2:
                result.put_call_signal = "BEARISH_SENTIMENT"  # 看跌情绪
            elif put_call_ratio < 0.8:
                result.put_call_signal = "BULLISH_SENTIMENT"  # 看涨情绪
            else:
                result.put_call_signal = "NEUTRAL"

    def _analyze_news_events(
        self,
        news_impact: Optional[Dict[str, Any]],
        result: USShortTermResult
    ) -> None:
        """分析新闻事件"""
        if news_impact is None:
            result.news_signal = "NO_SIGNIFICANT_NEWS"
            result.news_impact_score = 0
            return

        event_type = news_impact.get("event_type", "")
        direction = news_impact.get("direction", "neutral")  # positive/negative/neutral
        magnitude = news_impact.get("magnitude", "low")  # high/medium/low

        result.latest_news_title = news_impact.get("title", "")

        # 评分
        magnitude_score = {"high": 30, "medium": 20, "low": 10}.get(magnitude, 0)
        direction_multiplier = {"positive": 1, "negative": -1, "neutral": 0}.get(direction, 0)

        result.news_impact_score = magnitude_score * abs(direction_multiplier)
        result.news_signal = f"{direction.upper()}_{magnitude.upper()}_EVENT"

        # 财报处理
        if event_type == "earnings":
            result.news_signal = "EARNINGS_ACTIVE"
            result.earnings_status = news_impact.get("status", "unknown")

    def _generate_short_term_signal(self, result: USShortTermResult) -> None:
        """生成超短线综合信号（0-100）"""
        score = 50  # 中性基准
        signals = []

        # ========== Component 1: 技术信号（40%权重）==========
        tech_score = 0

        if result.intraday_signal == "BULLISH_CROSS":
            tech_score = 40
            signals.append("5分钟EMA金叉")
        elif result.intraday_signal == "ABOVE_SLOW_EMA":
            tech_score = 25
            signals.append("价格位于5分钟EMA上方")
        elif result.intraday_signal == "BEARISH_CROSS":
            tech_score = 5
            signals.append("5分钟EMA死叉")

        # 缺口调整
        if result.gap_type == "GAP_UP":
            tech_score = min(40, tech_score + 10)
            signals.append(f"跳空上涨{result.gap_size_pct:.1f}%")
        elif result.gap_type == "GAP_DOWN":
            tech_score = max(5, tech_score - 15)
            signals.append(f"跳空下跌{result.gap_size_pct:.1f}%")

        # 突破确认
        if result.breakout_type == "BULLISH_BREAKOUT" and result.breakout_confirmed:
            tech_score = min(40, tech_score + 15)
            signals.append("放量突破确认")
        elif result.breakout_type == "BEARISH_BREAKOUT" and result.breakout_confirmed:
            tech_score = max(5, tech_score - 15)
            signals.append("放量跌破确认")

        # ========== Component 2: VIX情绪（30%权重）==========
        vix_score = (result.vix_sentiment_score or 50) * 0.3

        # ========== Component 3: 新闻事件（30%权重）==========
        news_score = 50 + (result.news_impact_score or 0) * 0.3

        # ========== 综合评分 ==========
        total_score = tech_score + vix_score + news_score

        # VIX市场条件过滤
        if result.vix_current is not None:
            if result.vix_current > self.VIX_EXTREME:
                # 极端恐慌，降低多头仓位
                if total_score > 60:
                    total_score = 60
                signals.append("VIX极端恐慌，降低多头仓位")
            elif result.vix_current > self.VIX_HIGH:
                signals.append("VIX偏高，谨慎做多")

        result.short_term_score = min(100, max(0, int(total_score)))
        result.short_term_signals = signals

        if total_score >= 75:
            result.short_term_signal = "STRONG_BUY"
        elif total_score >= 60:
            result.short_term_signal = "BUY"
        elif total_score >= 40:
            result.short_term_signal = "HOLD"
        elif total_score >= 25:
            result.short_term_signal = "SELL"
        else:
            result.short_term_signal = "STRONG_SELL"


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
