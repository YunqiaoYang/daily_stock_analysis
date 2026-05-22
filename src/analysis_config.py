# -*- coding: utf-8 -*-
"""
===================================
分析器配置化模块 - 支持评分权重、阈值、指标参数配置
===================================

功能：
1. 评分权重配置化 - 支持不同策略风格（激进/保守/默认）
2. 自适应阈值 - 基于 ATR 动态调整信号阈值
3. 指标参数配置 - MACD/RSI/KDJ/布林带参数可调
4. 差异化配置 - 针对不同股票类型（新股/蓝筹/成长股等）
"""

import os
import yaml
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)

# 前向引用避免循环导入
from src.stock_classifier import Market, MarketCap, StockFundamental, ListingAge, StockProfile


class ScoringProfile(Enum):
    """评分配置档位"""
    AGGRESSIVE = "aggressive"  # 激进型 - 趋势权重低，动量权重高
    CONSERVATIVE = "conservative"  # 保守型 - 趋势权重高，风控权重高
    DEFAULT = "default"  # 默认 - 均衡配置


@dataclass
class ScoringWeights:
    """评分权重配置"""
    # A股评分权重（总分100）
    trend: int = 30           # 趋势
    bias: int = 20           # 乖离率
    volume: int = 15         # 量能
    support: int = 10        # 支撑
    macd: int = 15           # MACD
    rsi: int = 10            # RSI

    # 美股评分权重
    ema_trend: int = 25      # EMA趋势
    momentum: int = 20        # 动量RSI
    us_volume: int = 15       # 量能
    vwap: int = 10           # VWAP
    breakout: int = 15        # 突破
    us_macd: int = 10        # MACD
    candle: int = 5          # K线形态

    # 新增指标权重
    kdj: int = 10            # KDJ指标
    bollinger: int = 10      # 布林带
    broker_queue: int = 10   # 经纪队列
    sector: int = 10         # 板块相关性


@dataclass
class ThresholdConfig:
    """信号阈值配置"""
    # 基础阈值（用于计算自适应阈值）
    base_strong_buy: int = 75
    base_buy: int = 60
    base_hold: int = 45
    base_wait: int = 30

    # ATR调整系数
    atr_adjustment_factor: float = 0.15  # 高波动时阈值调整系数
    atr_high_threshold: float = 2.0       # 高波动ATR比率阈值

    # 乖离率阈值
    bias_low: float = 3.0       # 最佳买入区间（<3%）
    bias_medium: float = 5.0     # 可接受区间（<5%）
    bias_high: float = 7.0      # 偏高警戒（>7%）

    # 量能阈值
    volume_shrink: float = 0.7   # 缩量阈值
    volume_heavy: float = 1.5    # 放量阈值


@dataclass
class IndicatorParams:
    """技术指标参数配置"""
    # MA参数
    ma_fast: int = 5
    ma_mid: int = 10
    ma_slow: int = 20
    ma_long: int = 60

    # MACD参数
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9

    # RSI参数
    rsi_short: int = 6
    rsi_mid: int = 12
    rsi_long: int = 24

    # KDJ参数（新增）
    kdj_n: int = 9       # RSV周期
    kdj_m1: int = 3       # K周期
    kdj_m2: int = 3       # D周期

    # 布林带参数（新增）
    bb_period: int = 20
    bb_std: float = 2.0

    # ATR参数
    atr_period: int = 14

    # ADX参数
    adx_period: int = 14

    # OBV背离检测回溯窗口
    obv_divergence_lookback: int = 20


@dataclass
class StockTypeConfig:
    """
    针对不同股票类型的差异化配置

    根据股票类型（市值、上市时间、波动性等）自动调整：
    - MA周期：波动大的股票使用更短的周期
    - ATR止损倍数：高波动股票使用更大的止损空间
    - 乖离率阈值：高波动股票接受更大的乖离
    - 量能阈值：高波动股票需要更大量的确认
    """
    # MA周期配置
    ma_fast: int = 5           # 快速均线
    ma_mid: int = 10          # 中速均线
    ma_slow: int = 20         # 慢速均线
    ma_long: int = 60         # 长期均线

    # EMA周期（用于美股）
    ema_fast: int = 8
    ema_mid: int = 21
    ema_slow: int = 50
    ema_long: int = 200

    # ATR止损配置
    atr_stop_loss_mult: float = 2.0  # ATR止损倍数
    atr_period: int = 14           # ATR周期

    # 乖离率阈值（%）
    bias_low: float = 3.0     # 最佳买入区间
    bias_medium: float = 5.0  # 可接受区间
    bias_high: float = 7.0    # 偏高警戒

    # 量能阈值
    volume_shrink: float = 0.7   # 缩量阈值
    volume_heavy: float = 1.5     # 放量阈值

    # RSI参数
    rsi_short_period: int = 6
    rsi_long_period: int = 24
    rsi_overbought: float = 70
    rsi_oversold: float = 30

    # KDJ参数
    kdj_overbought: float = 80
    kdj_oversold: float = 20

    # 布林带参数
    bb_period: int = 20
    bb_std_mult: float = 2.0

    # 缠论参数
    min_pen_size: float = 0.03  # 最小笔幅度（3%）
    fractal_confirm_bars: int = 3  # 分型确认K线数


# 差异化配置预设
# key: (market, market_cap, fundamental, listing_age)
# 实际使用时按匹配度查找
STOCK_TYPE_CONFIGS: Dict[Tuple[str, str, str, str], StockTypeConfig] = {
    # === 港股新股：高波动，缩短MA周期 ===
    ("hk", "small", "speculative", "new"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.5,
        bias_low=5.0, bias_medium=8.0, bias_high=12.0,
        volume_shrink=0.5, volume_heavy=2.0,
        rsi_overbought=80, rsi_oversold=20,
        kdj_overbought=85, kdj_oversold=15,
        bb_period=10, bb_std_mult=2.5,
        min_pen_size=0.05,  # 新股波动大，需要更大的笔幅度
    ),
    ("hk", "mid", "speculative", "new"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.5,
        bias_low=5.0, bias_medium=8.0, bias_high=12.0,
        volume_shrink=0.5, volume_heavy=2.0,
        rsi_overbought=80, rsi_oversold=20,
        min_pen_size=0.05,
    ),
    ("hk", "small", "cyclic", "new"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.5,
        bias_low=5.0, bias_medium=8.0, bias_high=12.0,
        volume_shrink=0.5, volume_heavy=2.0,
    ),

    # === 港股成熟股票：标准配置 ===
    ("hk", "large", "blue_chip", "mature"): StockTypeConfig(
        ma_fast=5, ma_mid=10, ma_slow=20, ma_long=60,
        atr_stop_loss_mult=1.5,
        bias_low=3.0, bias_medium=5.0, bias_high=7.0,
    ),
    ("hk", "large", "value", "mature"): StockTypeConfig(
        ma_fast=5, ma_mid=10, ma_slow=20, ma_long=60,
        atr_stop_loss_mult=1.5,
        bias_low=3.0, bias_medium=5.0, bias_high=7.0,
    ),

    # === A股大盘蓝筹：稳定，标准参数 ===
    ("cn_a", "large", "blue_chip", "mature"): StockTypeConfig(
        ma_fast=5, ma_mid=10, ma_slow=20, ma_long=60,
        atr_stop_loss_mult=1.5,
        bias_low=3.0, bias_medium=5.0, bias_high=7.0,
    ),

    # === A股大盘价值：稳定，低PE ===
    ("cn_a", "large", "value", "mature"): StockTypeConfig(
        ma_fast=5, ma_mid=10, ma_slow=20, ma_long=60,
        atr_stop_loss_mult=1.5,
        bias_low=3.0, bias_medium=5.0, bias_high=7.0,
    ),

    # === A股小盘成长：高波动，缩短周期 ===
    ("cn_a", "small", "growth", "mature"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.5,
        bias_low=5.0, bias_medium=8.0, bias_high=10.0,
        volume_shrink=0.6, volume_heavy=2.0,
        rsi_overbought=80, rsi_oversold=20,
        kdj_overbought=85, kdj_oversold=15,
    ),

    # === A股新股/次新股 ===
    ("cn_a", "small", "speculative", "new"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.5,
        bias_low=5.0, bias_medium=8.0, bias_high=12.0,
        volume_shrink=0.5, volume_heavy=2.0,
        min_pen_size=0.05,
    ),
    ("cn_a", "mid", "speculative", "sub_new"): StockTypeConfig(
        ma_fast=3, ma_mid=5, ma_slow=10, ma_long=30,
        atr_stop_loss_mult=2.0,
        bias_low=4.0, bias_medium=6.0, bias_high=10.0,
        volume_shrink=0.6, volume_heavy=1.8,
    ),

    # === 美股：EMA系统 ===
    ("us", "large", "blue_chip", "mature"): StockTypeConfig(
        ema_fast=8, ema_mid=21, ema_slow=50, ema_long=200,
        atr_stop_loss_mult=2.0,
        bias_low=3.0, bias_medium=5.0, bias_high=7.0,
        rsi_overbought=70, rsi_oversold=30,
    ),
    ("us", "mid", "growth", "mature"): StockTypeConfig(
        ema_fast=8, ema_mid=21, ema_slow=50, ema_long=200,
        atr_stop_loss_mult=2.0,
        bias_low=4.0, bias_medium=6.0, bias_high=8.0,
        volume_shrink=0.7, volume_heavy=1.5,
    ),
    ("us", "small", "speculative", "new"): StockTypeConfig(
        ema_fast=5, ema_mid=13, ema_slow=34, ema_long=144,
        atr_stop_loss_mult=3.0,
        bias_low=5.0, bias_medium=8.0, bias_high=12.0,
        volume_shrink=0.5, volume_heavy=2.5,
        min_pen_size=0.05,
    ),
}


@dataclass
class AnalysisConfig:
    """分析器完整配置"""
    scoring_profile: ScoringProfile = ScoringProfile.DEFAULT
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)
    indicators: IndicatorParams = field(default_factory=IndicatorParams)

    # 多 timeframe 配置
    enable_weekly_confirm: bool = True   # 启用周线确认
    weekly_trend_weight: int = 20         # 周线趋势权重

    # 经纪队列配置
    enable_broker_queue: bool = True       # 启用经纪队列分析
    broker_queue_weight: int = 10          # 经纪队列权重

    # 板块相关性配置
    enable_sector_correlation: bool = True  # 启用板块相关性
    sector_weight: int = 10                  # 板块权重


# 默认配置
DEFAULT_CONFIG = AnalysisConfig()


def _load_profile_weights(profile: ScoringProfile) -> ScoringWeights:
    """加载指定档位的评分权重"""
    weights = ScoringWeights()

    if profile == ScoringProfile.AGGRESSIVE:
        # 激进型：降低趋势权重，提高动量和突破权重
        weights.trend = 20
        weights.bias = 15
        weights.volume = 20
        weights.support = 5
        weights.macd = 15
        weights.rsi = 15
        weights.ema_trend = 15
        weights.momentum = 25
        weights.vwap = 10
        weights.breakout = 20

    elif profile == ScoringProfile.CONSERVATIVE:
        # 保守型：提高趋势和支撑权重
        weights.trend = 40
        weights.bias = 15
        weights.volume = 15
        weights.support = 15
        weights.macd = 10
        weights.rsi = 5
        weights.ema_trend = 30
        weights.momentum = 15
        weights.vwap = 15
        weights.breakout = 10

    return weights


def load_config_from_yaml(config_path: Optional[str] = None) -> AnalysisConfig:
    """
    从 YAML 文件加载分析配置

    Args:
        config_path: 配置文件路径，默认使用 strategies/analysis_config.yaml

    Returns:
        AnalysisConfig 实例
    """
    if config_path is None:
        # 默认路径
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    if not os.path.exists(config_path):
        logger.info(f"配置文件不存在，使用默认配置: {config_path}")
        return DEFAULT_CONFIG

    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            yaml_config = yaml.safe_load(f)

        if not yaml_config:
            return DEFAULT_CONFIG

        config = AnalysisConfig()

        # 解析评分档位
        profile_str = yaml_config.get('scoring_profile', 'default')
        try:
            config.scoring_profile = ScoringProfile(profile_str)
        except ValueError:
            logger.warning(f"未知的评分档位: {profile_str}，使用默认档位")
            config.scoring_profile = ScoringProfile.DEFAULT

        # 解析权重
        if 'weights' in yaml_config:
            w = yaml_config['weights']
            weights = _load_profile_weights(config.scoring_profile)
            for key in ['trend', 'bias', 'volume', 'support', 'macd', 'rsi',
                       'ema_trend', 'momentum', 'us_volume', 'vwap', 'breakout', 'us_macd', 'candle',
                       'kdj', 'bollinger', 'broker_queue', 'sector']:
                if key in w:
                    setattr(weights, key, int(w[key]))
            config.weights = weights

        # 解析阈值
        if 'thresholds' in yaml_config:
            t = yaml_config['thresholds']
            thresholds = ThresholdConfig()
            for key in ['base_strong_buy', 'base_buy', 'base_hold', 'base_wait',
                       'atr_adjustment_factor', 'atr_high_threshold',
                       'bias_low', 'bias_medium', 'bias_high',
                       'volume_shrink', 'volume_heavy']:
                if key in t:
                    setattr(thresholds, key, float(t[key]))
            config.thresholds = thresholds

        # 解析指标参数
        if 'indicators' in yaml_config:
            ind = yaml_config['indicators']
            indicators = IndicatorParams()
            for key in ['ma_fast', 'ma_mid', 'ma_slow', 'ma_long',
                       'macd_fast', 'macd_slow', 'macd_signal',
                       'rsi_short', 'rsi_mid', 'rsi_long',
                       'kdj_n', 'kdj_m1', 'kdj_m2',
                       'bb_period', 'bb_std', 'atr_period']:
                if key in ind:
                    setattr(indicators, key, int(ind[key]) if isinstance(ind[key], int) else float(ind[key]))
            config.indicators = indicators

        # 解析功能开关
        if 'features' in yaml_config:
            f = yaml_config['features']
            config.enable_weekly_confirm = f.get('enable_weekly_confirm', True)
            config.weekly_trend_weight = int(f.get('weekly_trend_weight', 20))
            config.enable_broker_queue = f.get('enable_broker_queue', True)
            config.broker_queue_weight = int(f.get('broker_queue_weight', 10))
            config.enable_sector_correlation = f.get('enable_sector_correlation', True)
            config.sector_weight = int(f.get('sector_weight', 10))

        logger.info(f"成功加载分析配置: profile={config.scoring_profile.value}")
        return config

    except Exception as e:
        logger.error(f"加载分析配置失败: {e}，使用默认配置")
        return DEFAULT_CONFIG


# 全局配置实例
_analysis_config: Optional[AnalysisConfig] = None


def get_analysis_config() -> AnalysisConfig:
    """获取分析配置单例"""
    global _analysis_config
    if _analysis_config is None:
        _analysis_config = load_config_from_yaml()
    return _analysis_config


def reload_analysis_config(config_path: Optional[str] = None) -> AnalysisConfig:
    """重新加载分析配置"""
    global _analysis_config
    _analysis_config = load_config_from_yaml(config_path)
    return _analysis_config


def get_stock_config(profile: StockProfile) -> StockTypeConfig:
    """
    根据股票画像获取对应的差异化配置

    匹配策略：
    1. 精确匹配：(market, market_cap, fundamental, listing_age)
    2. 降级匹配：按 (market, market_cap, fundamental, mature) -> (market, market_cap, fundamental, *)
    3. 市场默认：按 (market, *) 查找
    4. 全局默认：返回 StockTypeConfig()

    Args:
        profile: 股票画像

    Returns:
        StockTypeConfig 差异化配置
    """
    # 1. 精确匹配
    key = (
        profile.market.value,
        profile.market_cap.value,
        profile.fundamental.value,
        profile.listing_age.value,
    )
    if key in STOCK_TYPE_CONFIGS:
        logger.debug(f"精确匹配股票配置: {key}")
        return STOCK_TYPE_CONFIGS[key]

    # 2. 降级匹配：忽略上市时间
    fallback_keys = [
        (profile.market.value, profile.market_cap.value, profile.fundamental.value, "mature"),
        (profile.market.value, profile.market_cap.value, "*", profile.listing_age.value),
        (profile.market.value, profile.market_cap.value, profile.fundamental.value, "*"),
    ]
    for fallback_key in fallback_keys:
        if fallback_key in STOCK_TYPE_CONFIGS:
            logger.debug(f"降级匹配股票配置: {fallback_key}")
            return STOCK_TYPE_CONFIGS[fallback_key]

    # 3. 市场级别默认配置
    market_defaults = {
        Market.CN_A: STOCK_TYPE_CONFIGS.get(("cn_a", "mid", "cyclic", "mature")),
        Market.HK: STOCK_TYPE_CONFIGS.get(("hk", "mid", "cyclic", "mature")),
        Market.US: STOCK_TYPE_CONFIGS.get(("us", "mid", "growth", "mature")),
    }
    default_config = market_defaults.get(profile.market)
    if default_config:
        logger.debug(f"市场默认配置: {profile.market.value}")
        return default_config

    # 4. 全局默认
    logger.debug("使用全局默认配置")
    return StockTypeConfig()


def merge_stock_config(base: StockTypeConfig, overrides: Dict[str, Any]) -> StockTypeConfig:
    """
    合并配置覆盖项

    Args:
        base: 基础配置
        overrides: 覆盖项字典

    Returns:
        StockTypeConfig 合并后的配置
    """
    config = StockTypeConfig()
    # 复制基础配置
    for key in ["ma_fast", "ma_mid", "ma_slow", "ma_long",
                "ema_fast", "ema_mid", "ema_slow", "ema_long",
                "atr_stop_loss_mult", "atr_period",
                "bias_low", "bias_medium", "bias_high",
                "volume_shrink", "volume_heavy",
                "rsi_short_period", "rsi_long_period", "rsi_overbought", "rsi_oversold",
                "kdj_overbought", "kdj_oversold",
                "bb_period", "bb_std_mult",
                "min_pen_size", "fractal_confirm_bars"]:
        if hasattr(base, key):
            setattr(config, key, getattr(base, key))

    # 应用覆盖项
    for key, value in overrides.items():
        if hasattr(config, key):
            setattr(config, key, value)

    return config


# ============================================================
# 算法信号引擎（SignalEngine）配置
# ============================================================

@dataclass
class SignalEngineRuleConfig:
    """SignalEngine 单条规则配置."""
    weight: float = 0.0
    enabled: bool = True


@dataclass
class MarketProfileConfig:
    """P3 / Q0.5 — 市场分层规则覆盖 + 每市场 long_threshold.

    rule_overrides: {RULE_NAME: SignalEngineRuleConfig} — weight/enabled per market.
    long_threshold: per-market 总分门槛；None 时回落到顶层 signal_engine.long_threshold.
    """
    rule_overrides: Dict[str, SignalEngineRuleConfig] = field(default_factory=dict)
    long_threshold: Optional[float] = None


@dataclass
class SignalEngineConfig:
    """SignalEngine 完整配置."""
    enabled: bool = True
    min_confidence_for_long: float = 0.55
    long_threshold: float = 1.5
    cash_threshold: float = -1.5
    confidence_midpoint: float = 1.5
    confidence_steepness: float = 3.0
    rules: Dict[str, SignalEngineRuleConfig] = field(default_factory=dict)
    # P3 — 市场分层
    market_profiles: Dict[str, MarketProfileConfig] = field(default_factory=dict)


def load_signal_engine_config(config_path: Optional[str] = None) -> SignalEngineConfig:
    """从 YAML 加载 SignalEngine 配置."""
    if config_path is None:
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    config = SignalEngineConfig()

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        logger.warning("无法加载 SignalEngine 配置: %s", config_path, exc_info=True)
        return config

    se = data.get("signal_engine")
    if not se:
        return config

    config.enabled = bool(se.get("enabled", True))
    config.min_confidence_for_long = float(se.get("min_confidence_for_long", 0.55))

    thresholds = se.get("thresholds", {})
    config.long_threshold = float(thresholds.get("long_threshold", 1.5))
    config.cash_threshold = float(thresholds.get("cash_threshold", -1.5))

    confidence = se.get("confidence", {})
    config.confidence_midpoint = float(confidence.get("midpoint", 1.5))
    config.confidence_steepness = float(confidence.get("steepness", 3.0))

    rules_raw = se.get("rules", {})
    config.rules = {
        name: SignalEngineRuleConfig(
            weight=float(rule.get("weight", 0.0)),
            enabled=bool(rule.get("enabled", True)),
        )
        for name, rule in rules_raw.items()
    }

    # P3 — market_profile: per-market rule overrides
    profiles_raw = se.get("market_profile", {}) or {}
    market_profiles: Dict[str, MarketProfileConfig] = {}
    for market_key, profile_data in profiles_raw.items():
        if not isinstance(profile_data, dict):
            continue
        overrides_raw = profile_data.get("rule_overrides", {}) or {}
        overrides = {
            name: SignalEngineRuleConfig(
                weight=float(rule.get("weight", 0.0)),
                enabled=bool(rule.get("enabled", True)),
            )
            for name, rule in overrides_raw.items()
            if isinstance(rule, dict)
        }
        lt_raw = profile_data.get("long_threshold")
        long_threshold = float(lt_raw) if lt_raw is not None else None
        market_profiles[market_key.lower()] = MarketProfileConfig(
            rule_overrides=overrides,
            long_threshold=long_threshold,
        )
    config.market_profiles = market_profiles

    return config


# ============================================================
# 市场情绪温度计（Market Sentiment）配置 — T-018
# ============================================================

@dataclass
class MarketSentimentConfig:
    """市场情绪温度计配置."""
    enabled: bool = True
    cache_ttl: int = 300
    sector_sentiment_enabled: bool = False
    percentile_window_1y: int = 252
    percentile_window_3y: int = 756
    # P1 — 富途期权 IV/PC 增强（默认关闭：需 OpenD + 期权权限）。
    # 启用后：US/HK 用富途 OI Put/Call 替代不可靠的 yfinance ^PCE，
    # 并在 VIX 不可用时以 ATM IV 作为波动率回退输入。
    futu_iv_enabled: bool = False
    futu_us_option_underlying: str = "US.SPY"
    futu_hk_option_underlying: str = "HK.800000"
    fear_greed_weights: Dict[str, float] = field(default_factory=lambda: {
        "advance_decline": 0.30,
        "new_high_new_low": 0.25,
        "vix": 0.25,
        "put_call": 0.20,
    })
    temperature_thresholds: Dict[str, float] = field(default_factory=lambda: {
        "risk_on": 60,
        "risk_off": 40,
    })


def load_market_sentiment_config(config_path: Optional[str] = None) -> MarketSentimentConfig:
    """从 YAML 加载 MarketSentiment 配置."""
    if config_path is None:
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    config = MarketSentimentConfig()

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        return config

    ms = data.get("market_sentiment")
    if not ms:
        return config

    config.enabled = bool(ms.get("enabled", True))
    config.cache_ttl = int(ms.get("cache_ttl", 300))
    config.sector_sentiment_enabled = bool(ms.get("sector_sentiment_enabled", False))
    config.percentile_window_1y = int(ms.get("percentile_window_1y", 252))
    config.percentile_window_3y = int(ms.get("percentile_window_3y", 756))
    config.futu_iv_enabled = bool(ms.get("futu_iv_enabled", False))
    config.futu_us_option_underlying = str(
        ms.get("futu_us_option_underlying", "US.SPY")
    )
    config.futu_hk_option_underlying = str(
        ms.get("futu_hk_option_underlying", "HK.800000")
    )

    weights = ms.get("fear_greed_weights", {})
    if weights:
        config.fear_greed_weights = {
            "advance_decline": float(weights.get("advance_decline", 0.30)),
            "new_high_new_low": float(weights.get("new_high_new_low", 0.25)),
            "vix": float(weights.get("vix", 0.25)),
            "put_call": float(weights.get("put_call", 0.20)),
        }

    thresholds = ms.get("temperature_thresholds", {})
    if thresholds:
        config.temperature_thresholds = {
            "risk_on": float(thresholds.get("risk_on", 60)),
            "risk_off": float(thresholds.get("risk_off", 40)),
        }

    return config


# ============================================================
# 仓位管理系统（Position Sizer）配置 — T-019
# ============================================================

@dataclass
class PositionSizerConfig:
    """仓位管理系统配置."""
    enabled: bool = True
    kelly_fraction: float = 0.5
    max_position_pct: float = 25.0
    max_risk_per_trade_pct: float = 2.0
    atr_stop_multiplier: float = 2.0
    atr_take_profit_multiplier: float = 3.0
    atr_period: int = 14
    max_same_sector: int = 3
    default_win_rate: float = 0.50
    default_avg_win_pct: float = 3.0
    default_avg_loss_pct: float = 2.0
    min_samples: int = 20


def load_position_sizer_config(config_path: Optional[str] = None) -> PositionSizerConfig:
    """从 YAML 加载 PositionSizer 配置."""
    if config_path is None:
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    config = PositionSizerConfig()

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        logger.warning("无法加载 PositionSizer 配置", exc_info=True)
        return config

    ps = data.get("position_sizing")
    if not ps:
        return config

    config.enabled = bool(ps.get("enabled", True))
    config.kelly_fraction = float(ps.get("kelly_fraction", 0.5))
    config.max_position_pct = float(ps.get("max_position_pct", 25.0))
    config.max_risk_per_trade_pct = float(ps.get("max_risk_per_trade_pct", 2.0))
    config.atr_stop_multiplier = float(ps.get("atr_stop_multiplier", 2.0))
    config.atr_take_profit_multiplier = float(ps.get("atr_take_profit_multiplier", 3.0))
    config.atr_period = int(ps.get("atr_period", 14))
    config.max_same_sector = int(ps.get("max_same_sector", 3))

    cold = ps.get("cold_start", {})
    if cold:
        config.default_win_rate = float(cold.get("default_win_rate", 0.50))
        config.default_avg_win_pct = float(cold.get("default_avg_win_pct", 3.0))
        config.default_avg_loss_pct = float(cold.get("default_avg_loss_pct", 2.0))
        config.min_samples = int(cold.get("min_samples", 20))

    return config


# ============================================================
# 资金流与微观结构数据配置 — T-020
# ============================================================

@dataclass
class CapitalFlowConfig:
    """资金流数据服务配置."""
    enabled: bool = True
    cache_ttl: int = 120
    north_bound_lookback: int = 5
    main_force_lookback: int = 5
    sector_rotation: bool = True


def load_capital_flow_config(config_path: Optional[str] = None) -> CapitalFlowConfig:
    """从 YAML 加载 CapitalFlow 配置."""
    if config_path is None:
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    config = CapitalFlowConfig()

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        return config

    cf = data.get("capital_flow")
    if not cf:
        return config

    config.enabled = bool(cf.get("enabled", True))
    config.cache_ttl = int(cf.get("cache_ttl", 120))
    config.north_bound_lookback = int(cf.get("north_bound_lookback", 5))
    config.main_force_lookback = int(cf.get("main_force_lookback", 5))
    config.sector_rotation = bool(cf.get("sector_rotation", True))

    return config


# ============================================================
# 经纪队列（Broker Queue）配置 — P0 broker queue Phase 5
# ============================================================

@dataclass(frozen=True)
class BrokerQueueConfig:
    """经纪队列服务配置.

    仅 HK LV2 为实时权威源；US 延迟（决策核降权）；CN 富途 BROKER 不支持。
    ``enabled=False`` 时服务层整体门控关闭，跳过 fetcher 调用。
    """
    enabled: bool = True


def load_broker_queue_config(config_path: Optional[str] = None) -> BrokerQueueConfig:
    """从 YAML 加载 BrokerQueue 配置.

    缺 ``broker_queue`` 段或读取失败时回落到默认（``enabled=True``），
    保持「不配置也可运行」语义。
    """
    if config_path is None:
        base_path = Path(__file__).parent.parent
        config_path = base_path / "strategies" / "analysis_config.yaml"

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        logger.warning("无法加载 BrokerQueue 配置: %s", config_path, exc_info=True)
        return BrokerQueueConfig()

    bq = data.get("broker_queue")
    if not bq:
        return BrokerQueueConfig()

    return BrokerQueueConfig(enabled=bool(bq.get("enabled", True)))
