# -*- coding: utf-8 -*-
"""市场情绪温度计服务。

在 LLM 分析个股前注入结构化的市场情绪背景（risk-on / risk-off / neutral），
让 LLM 在充分了解大盘环境的约束下做决策。

T-018 升级：三档离散 → 连续 z-score + 滚动分位数 + 可配置权重。

数据源失败时降级不阻断主分析流程。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)

_MARKET_SENTIMENT_CACHE_TTL_DEFAULT = 300
_HISTORY_CACHE_TTL = 3600  # 1 hour for historical data

# P1 — 富途期权标的默认代码（config 可覆盖）。
# US 用流动性好的可期权 ETF 代理；HK 用恒指期权标的。
_DEFAULT_US_OPTION_UNDERLYING = "US.SPY"
_DEFAULT_HK_OPTION_UNDERLYING = "HK.800000"


@dataclass
class MarketSentiment:
    """市场情绪温度计结果。

    T-018: 保留三档 temperature 作为便捷标签，新增连续评分、z-score、滚动分位数。
    """

    market: str  # "cn" / "hk" / "us"
    temperature: str  # "risk_on" / "neutral" / "risk_off" — 向后兼容便捷标签
    fear_greed_score: Optional[float] = None  # 0-100, 0=极度恐惧 100=极度贪婪
    temperature_score: Optional[float] = None  # T-018: 连续温度值 0-100
    fear_greed_z: Optional[float] = None  # T-018: 当日 z-score
    fear_greed_percentile_1y: Optional[float] = None  # T-018: 1年滚动分位数 (0-100)
    fear_greed_percentile_3y: Optional[float] = None  # T-018: 3年滚动分位数
    breadth_health: Optional[str] = None  # "expanding" / "contracting" / "neutral"
    regime: Optional[str] = None  # "trending_up" / "ranging" / "correction" / "crash"
    advance_decline_ratio: Optional[float] = None
    new_high_new_low_ratio: Optional[float] = None
    vix_or_equivalent: Optional[float] = None
    put_call_ratio: Optional[float] = None
    source_notes: list[str] = field(default_factory=list)

    @property
    def is_available(self) -> bool:
        return bool(self.source_notes)


class MarketSentimentService:
    """市场情绪温度计。

    在 LLM 分析前获取市场整体情绪背景。单数据源失败不拖垮整体，
    ``source_notes`` 记录哪些数据可用。

    T-018: 支持配置化权重、历史分位数计算。
    """

    def __init__(
        self,
        enabled: bool = True,
        cache_ttl: int = _MARKET_SENTIMENT_CACHE_TTL_DEFAULT,
        weights: Optional[dict] = None,
        sector_sentiment_enabled: bool = False,
        fetcher_manager: Optional[Any] = None,
        futu_iv_enabled: bool = False,
        futu_us_option_underlying: str = _DEFAULT_US_OPTION_UNDERLYING,
        futu_hk_option_underlying: str = _DEFAULT_HK_OPTION_UNDERLYING,
    ):
        self._enabled = enabled
        self._cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, MarketSentiment]] = {}
        self._history_cache: dict[str, tuple[float, list[float]]] = {}
        self._sector_sentiment_enabled = sector_sentiment_enabled

        # P1 — 富途期权 IV/PC（默认关闭：不配置也可运行，配置后增强能力）
        self._fetcher_manager = fetcher_manager
        self._futu_iv_enabled = futu_iv_enabled
        self._futu_us_option_underlying = futu_us_option_underlying
        self._futu_hk_option_underlying = futu_hk_option_underlying

        # T-018: 可配置权重
        w = weights or {}
        self._weight_ad = float(w.get("advance_decline", 0.30))
        self._weight_nhnl = float(w.get("new_high_new_low", 0.25))
        self._weight_vix = float(w.get("vix", 0.25))
        self._weight_put_call = float(w.get("put_call", 0.20))

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def sector_sentiment_enabled(self) -> bool:
        return self._sector_sentiment_enabled

    def get_sentiment(self, market: str) -> MarketSentiment:
        """获取指定市场的情绪温度。

        Args:
            market: "cn" / "hk" / "us"

        Returns:
            MarketSentiment，数据不可用时返回仅含 market 字段的结果。
        """
        if not self._enabled:
            return MarketSentiment(market=market, temperature="neutral")

        cached = self._cache.get(market)
        if cached and (time.monotonic() - cached[0]) < self._cache_ttl:
            return cached[1]

        result = self._fetch_sentiment(market)
        self._cache[market] = (time.monotonic(), result)
        return result

    def _fetch_sentiment(self, market: str) -> MarketSentiment:
        if market == "cn":
            return self._fetch_cn_sentiment()
        elif market == "us":
            return self._fetch_us_sentiment()
        elif market == "hk":
            return self._fetch_hk_sentiment()
        else:
            return MarketSentiment(market=market, temperature="neutral")

    # ── A 股 ──────────────────────────────────────────────

    def _fetch_cn_sentiment(self) -> MarketSentiment:
        result = MarketSentiment(market="cn", temperature="neutral")
        ad_ratio = self._fetch_cn_advance_decline()
        if ad_ratio is not None:
            result.advance_decline_ratio = ad_ratio
            result.source_notes.append("akshare:涨跌家数")
        nhnl_ratio = self._fetch_cn_new_high_new_low()
        if nhnl_ratio is not None:
            result.new_high_new_low_ratio = nhnl_ratio
            result.source_notes.append("akshare:新高新低")
        vix_eq = self._fetch_cn_volatility_index()
        if vix_eq is not None:
            result.vix_or_equivalent = vix_eq
            result.source_notes.append("iVIX/波指")
        result.fear_greed_score = self._compute_fear_greed(
            ad_ratio=ad_ratio, nhnl_ratio=nhnl_ratio, vix=vix_eq
        )
        result.temperature_score = result.fear_greed_score
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        result.regime = self._compute_regime_cn(vix_eq)

        # T-018: z-score / percentile from VIX history
        if vix_eq is not None:
            vix_history = self._fetch_cn_vix_history()
            if vix_history:
                vix_z = self._compute_z(vix_eq, vix_history)
                result.fear_greed_z = -vix_z if vix_z is not None else None
                result.fear_greed_percentile_1y = self._invert_percentile(
                    self._compute_percentile(vix_eq, vix_history[-252:])
                )
                result.fear_greed_percentile_3y = self._invert_percentile(
                    self._compute_percentile(vix_eq, vix_history)
                )
                result.source_notes.append("历史分位数")

        return result

    @staticmethod
    def _fetch_cn_advance_decline() -> Optional[float]:
        try:
            import akshare as ak
            df = ak.stock_market_fund_flow()
            if df is None or df.empty:
                return None
            if "上涨家数" in df.columns and "下跌家数" in df.columns:
                up = df["上涨家数"].iloc[-1]
                down = df["下跌家数"].iloc[-1]
                if down and down > 0:
                    return round(up / down, 3)
            return None
        except Exception as e:
            logger.debug(f"A股涨跌家数获取失败: {e}")
            return None

    @staticmethod
    def _fetch_cn_new_high_new_low() -> Optional[float]:
        try:
            import akshare as ak
            df = ak.stock_sse_summary()
            if df is None or df.empty:
                return None
            high_col = None
            low_col = None
            for c in df.columns:
                if "新高" in str(c):
                    high_col = c
                elif "新低" in str(c):
                    low_col = c
            if high_col is None or low_col is None:
                return None
            high = df[high_col].iloc[-1]
            low = df[low_col].iloc[-1]
            if low and low > 0:
                return round(high / low, 3)
            return None
        except Exception as e:
            logger.debug(f"A股新高新低获取失败: {e}")
            return None

    @staticmethod
    def _fetch_cn_volatility_index() -> Optional[float]:
        try:
            import akshare as ak
            df = ak.index_option_50etf_qvix()
            if df is not None and not df.empty:
                val = float(df.iloc[-1, 0])
                return round(val, 2)
            return None
        except Exception:
            pass
        try:
            import akshare as ak
            df = ak.index_volatility()
            if df is not None and not df.empty:
                val = float(df.iloc[-1, 0])
                return round(val, 2)
            return None
        except Exception as e:
            logger.debug(f"A股波指获取失败: {e}")
            return None

    def _fetch_cn_vix_history(self) -> list[float]:
        """T-018: 获取 A 股波指历史序列用于分位数计算."""
        cached = self._history_cache.get("cn_vix")
        if cached and (time.monotonic() - cached[0]) < _HISTORY_CACHE_TTL:
            return cached[1]

        history: list[float] = []
        try:
            import akshare as ak
            df = ak.index_volatility()
            if df is not None and not df.empty:
                col = df.columns[0]
                history = [float(v) for v in df[col].tail(756) if v is not None]
        except Exception:
            pass

        if history:
            self._history_cache["cn_vix"] = (time.monotonic(), history)
        return history

    @staticmethod
    def _compute_regime_cn(vix: Optional[float]) -> Optional[str]:
        if vix is None:
            return None
        if vix > 30:
            return "correction"
        if vix > 25:
            return "ranging"
        return "trending_up"

    # ── 富途期权 IV/PC（共用，fail-soft）─────────────────────

    def _fetch_futu_option_iv_pc(
        self, underlying_code: str
    ) -> Optional[dict]:
        """通过 fetcher_manager 取富途期权 ATM IV + Put/Call 比率。

        门控：``futu_iv_enabled=False`` 或无 fetcher_manager 时直接返回 None
        （不消费数据源、行为不变）。任何异常 fail-soft 返回 None，降级不阻断。

        Returns:
            ``{"atm_iv": float|None, "put_call_ratio": float|None}`` 或 None。
        """
        if not self._futu_iv_enabled or self._fetcher_manager is None:
            return None
        try:
            return self._fetcher_manager.get_option_iv_pc(underlying_code)
        except Exception as e:  # pragma: no cover - defensive, manager 已 fail-soft
            logger.debug(f"富途期权 IV/PC 获取失败 ({underlying_code}): {e}")
            return None

    # ── 美股 ──────────────────────────────────────────────

    def _fetch_us_sentiment(self) -> MarketSentiment:
        result = MarketSentiment(market="us", temperature="neutral")

        # P1 — 富途期权数据（可选增强；失败/关闭时为 None，降级不阻断）
        futu_opt = self._fetch_futu_option_iv_pc(self._futu_us_option_underlying)
        futu_iv = futu_opt.get("atm_iv") if futu_opt else None
        futu_pcr = futu_opt.get("put_call_ratio") if futu_opt else None

        vix = self._fetch_us_vix()
        if vix is not None:
            result.vix_or_equivalent = vix
            result.source_notes.append("yfinance:VIX")
        elif futu_iv is not None:
            # (b) VIX 不可用时，用富途 ATM IV 作为波动率回退输入
            vix = futu_iv
            result.vix_or_equivalent = futu_iv
            result.source_notes.append("futu:US_IV")
        ad_ratio = self._fetch_us_advance_decline()
        if ad_ratio is not None:
            result.advance_decline_ratio = ad_ratio
            result.source_notes.append("yfinance:NYSE涨跌")
        # (a) 富途 OI Put/Call 优先替代不可靠的 yfinance ^PCE；缺失才回退
        if futu_pcr is not None:
            pcr = futu_pcr
            result.put_call_ratio = pcr
            result.source_notes.append("futu:US_PutCall")
        else:
            pcr = self._fetch_us_put_call_ratio()
            if pcr is not None:
                result.put_call_ratio = pcr
                result.source_notes.append("yfinance:Put/Call")
        result.fear_greed_score = self._compute_fear_greed(
            ad_ratio=ad_ratio, vix=vix, put_call=pcr, is_us=True
        )
        result.temperature_score = result.fear_greed_score
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        result.regime = self._compute_regime_us(vix)

        # T-018: z-score / percentile from VIX history
        if vix is not None:
            vix_history = self._fetch_us_vix_history()
            if vix_history:
                vix_z = self._compute_z(vix, vix_history)
                result.fear_greed_z = -vix_z if vix_z is not None else None
                result.fear_greed_percentile_1y = self._invert_percentile(
                    self._compute_percentile(vix, vix_history[-252:])
                )
                result.fear_greed_percentile_3y = self._invert_percentile(
                    self._compute_percentile(vix, vix_history)
                )
                result.source_notes.append("历史分位数")

        return result

    @staticmethod
    def _fetch_us_vix() -> Optional[float]:
        try:
            import yfinance as yf
            ticker = yf.Ticker("^VIX")
            hist = ticker.history(period="5d")
            if hist is not None and not hist.empty:
                return round(float(hist["Close"].iloc[-1]), 2)
            return None
        except Exception as e:
            logger.debug(f"美股VIX获取失败: {e}")
            return None

    @staticmethod
    def _fetch_us_advance_decline() -> Optional[float]:
        try:
            import yfinance as yf
            ticker = yf.Ticker("^AD-NYSE")
            hist = ticker.history(period="5d")
            if hist is not None and not hist.empty:
                return round(float(hist["Close"].iloc[-1]), 3)
            return None
        except Exception:
            pass
        try:
            import yfinance as yf
            ticker = yf.Ticker("^NYA")
            hist = ticker.history(period="5d")
            if hist is not None and len(hist) >= 2:
                current = float(hist["Close"].iloc[-1])
                previous = float(hist["Close"].iloc[-2])
                if previous != 0:
                    return round(current / previous, 3)
            return None
        except Exception as e:
            logger.debug(f"美股涨跌数据获取失败: {e}")
            return None

    @staticmethod
    def _fetch_us_put_call_ratio() -> Optional[float]:
        try:
            import yfinance as yf
            ticker = yf.Ticker("^PCE")
            hist = ticker.history(period="5d")
            if hist is not None and not hist.empty:
                return round(float(hist["Close"].iloc[-1]), 3)
            return None
        except Exception as e:
            logger.debug(f"美股Put/Call ratio获取失败: {e}")
            return None

    def _fetch_us_vix_history(self) -> list[float]:
        """T-018: 获取 VIX 历史序列用于分位数计算."""
        cached = self._history_cache.get("us_vix")
        if cached and (time.monotonic() - cached[0]) < _HISTORY_CACHE_TTL:
            return cached[1]

        history: list[float] = []
        try:
            import yfinance as yf
            ticker = yf.Ticker("^VIX")
            hist = ticker.history(period="3y")
            if hist is not None and not hist.empty:
                history = [float(v) for v in hist["Close"].tolist() if v is not None]
        except Exception as e:
            logger.debug(f"美股VIX历史获取失败: {e}")

        if history:
            self._history_cache["us_vix"] = (time.monotonic(), history)
        return history

    @staticmethod
    def _compute_regime_us(vix: Optional[float]) -> Optional[str]:
        if vix is None:
            return None
        if vix > 30:
            return "crash"
        if vix > 25:
            return "correction"
        if vix > 18:
            return "ranging"
        return "trending_up"

    # ── 港股 ──────────────────────────────────────────────

    def _fetch_hk_sentiment(self) -> MarketSentiment:
        result = MarketSentiment(market="hk", temperature="neutral")

        # P1 — 富途期权数据（可选增强；失败/关闭时为 None，降级不阻断）
        futu_opt = self._fetch_futu_option_iv_pc(self._futu_hk_option_underlying)
        futu_iv = futu_opt.get("atm_iv") if futu_opt else None
        futu_pcr = futu_opt.get("put_call_ratio") if futu_opt else None

        vix = self._fetch_hk_volatility()
        if vix is not None:
            result.vix_or_equivalent = vix
            result.source_notes.append("akshare:恒生波指")
        elif futu_iv is not None:
            # (b) 恒指波指不可用时，用富途 ATM IV 作为波动率回退输入
            vix = futu_iv
            result.vix_or_equivalent = futu_iv
            result.source_notes.append("futu:HK_IV")
        ad_ratio = self._fetch_hk_advance_decline()
        if ad_ratio is not None:
            result.advance_decline_ratio = ad_ratio
            result.source_notes.append("akshare:港股涨跌")
        # (a) 富途 OI Put/Call 喂给恐惧贪婪计算（港股原先无 put_call 路径）
        put_call = None
        if futu_pcr is not None:
            put_call = futu_pcr
            result.put_call_ratio = put_call
            result.source_notes.append("futu:HK_PutCall")
        result.fear_greed_score = self._compute_fear_greed(
            ad_ratio=ad_ratio, vix=vix, put_call=put_call
        )
        result.temperature_score = result.fear_greed_score
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        if vix and vix > 30:
            result.regime = "correction"
        elif vix and vix > 22:
            result.regime = "ranging"
        elif vix is not None:
            result.regime = "trending_up"

        # T-018: z-score / percentile from HK VIX history
        if vix is not None:
            hk_vix_history = self._fetch_hk_vix_history()
            if hk_vix_history:
                vix_z = self._compute_z(vix, hk_vix_history)
                result.fear_greed_z = -vix_z if vix_z is not None else None
                result.fear_greed_percentile_1y = self._invert_percentile(
                    self._compute_percentile(vix, hk_vix_history[-252:])
                )
                result.fear_greed_percentile_3y = self._invert_percentile(
                    self._compute_percentile(vix, hk_vix_history)
                )
                result.source_notes.append("历史分位数")

        return result

    @staticmethod
    def _fetch_hk_volatility() -> Optional[float]:
        try:
            import akshare as ak
            df = ak.index_hk_volatility()
            if df is not None and not df.empty:
                val = float(df.iloc[-1, 0])
                return round(val, 2)
            return None
        except Exception as e:
            logger.debug(f"港股波指获取失败: {e}")
            return None

    @staticmethod
    def _fetch_hk_advance_decline() -> Optional[float]:
        try:
            import akshare as ak
            df = ak.stock_hk_spot_em()
            if df is not None and not df.empty and "涨跌幅" in df.columns:
                up = int((df["涨跌幅"] > 0).sum())
                down = int((df["涨跌幅"] < 0).sum())
                if down > 0:
                    return round(up / down, 3)
            return None
        except Exception as e:
            logger.debug(f"港股涨跌家数获取失败: {e}")
            return None

    def _fetch_hk_vix_history(self) -> list[float]:
        """T-018: 获取港股波指历史序列."""
        cached = self._history_cache.get("hk_vix")
        if cached and (time.monotonic() - cached[0]) < _HISTORY_CACHE_TTL:
            return cached[1]

        history: list[float] = []
        try:
            import akshare as ak
            df = ak.index_hk_volatility()
            if df is not None and not df.empty:
                col = df.columns[0]
                history = [float(v) for v in df[col].tail(756) if v is not None]
        except Exception:
            pass

        if history:
            self._history_cache["hk_vix"] = (time.monotonic(), history)
        return history

    # ── 共用计算 ─────────────────────────────────────────

    @staticmethod
    def _score_to_temperature(score: Optional[float]) -> str:
        if score is None:
            return "neutral"
        if score > 60:
            return "risk_on"
        if score < 40:
            return "risk_off"
        return "neutral"

    def _compute_fear_greed(
        self,
        *,
        ad_ratio: Optional[float] = None,
        nhnl_ratio: Optional[float] = None,
        vix: Optional[float] = None,
        put_call: Optional[float] = None,
        is_us: bool = False,
    ) -> Optional[float]:
        """T-018: 使用可配置权重计算恐惧贪婪指数."""
        components: list[float] = []
        weights: list[float] = []

        if ad_ratio is not None:
            score = min(100.0, max(0.0, 50 + (ad_ratio - 1.0) * 50))
            components.append(score)
            weights.append(self._weight_ad)

        if nhnl_ratio is not None:
            score = min(100.0, max(0.0, 50 + (nhnl_ratio - 1.0) * 40))
            components.append(score)
            weights.append(self._weight_nhnl)

        if vix is not None:
            if is_us:
                score = min(100.0, max(0.0, 100 - (vix - 10) * 5))
            else:
                score = min(100.0, max(0.0, 100 - (vix - 15) * 4))
            components.append(score)
            weights.append(self._weight_vix)

        if put_call is not None:
            score = min(100.0, max(0.0, 100 - put_call * 100))
            components.append(score)
            weights.append(self._weight_put_call)

        if not components:
            return None

        total_weight = sum(weights)
        if total_weight == 0:
            return None
        return round(sum(c * w for c, w in zip(components, weights)) / total_weight, 1)

    @staticmethod
    def _compute_breadth_health(ad_ratio: Optional[float]) -> Optional[str]:
        if ad_ratio is None:
            return None
        if ad_ratio > 1.3:
            return "expanding"
        if ad_ratio < 0.7:
            return "contracting"
        return "neutral"

    @staticmethod
    def _compute_z(value: float, history: list[float]) -> Optional[float]:
        """T-018: 计算 z-score = (value - mean) / std."""
        if len(history) < 20:
            return None
        mean = sum(history) / len(history)
        variance = sum((x - mean) ** 2 for x in history) / len(history)
        if variance == 0:
            return 0.0
        return round((value - mean) / (variance ** 0.5), 2)

    @staticmethod
    def _compute_percentile(value: float, history: list[float]) -> Optional[float]:
        """T-018: 计算 value 在 history 中的百分位 (0-100)."""
        if len(history) < 20:
            return None
        below = sum(1 for x in history if x <= value)
        return round(below / len(history) * 100, 1)

    @staticmethod
    def _invert_percentile(value: Optional[float]) -> Optional[float]:
        if value is None:
            return None
        return round(max(0.0, min(100.0, 100.0 - float(value))), 2)
