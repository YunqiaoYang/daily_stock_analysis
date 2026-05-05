# -*- coding: utf-8 -*-
"""市场情绪温度计服务。

在 LLM 分析个股前注入结构化的市场情绪背景（risk-on / risk-off / neutral），
让 LLM 在充分了解大盘环境的约束下做决策。

数据源失败时降级不阻断主分析流程。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

_MARKET_SENTIMENT_CACHE_TTL_DEFAULT = 300


@dataclass
class MarketSentiment:
    """市场情绪温度计结果。"""

    market: str  # "cn" / "hk" / "us"
    temperature: str  # "risk_on" / "neutral" / "risk_off"
    fear_greed_score: Optional[float] = None  # 0-100, 0=极度恐惧 100=极度贪婪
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
    """

    def __init__(self, enabled: bool = True, cache_ttl: int = _MARKET_SENTIMENT_CACHE_TTL_DEFAULT):
        self._enabled = enabled
        self._cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, MarketSentiment]] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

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
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        result.regime = self._compute_regime_cn(vix_eq)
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

    @staticmethod
    def _compute_regime_cn(vix: Optional[float]) -> Optional[str]:
        if vix is None:
            return None
        if vix > 30:
            return "correction"
        if vix > 25:
            return "ranging"
        return "trending_up"

    # ── 美股 ──────────────────────────────────────────────

    def _fetch_us_sentiment(self) -> MarketSentiment:
        result = MarketSentiment(market="us", temperature="neutral")
        vix = self._fetch_us_vix()
        if vix is not None:
            result.vix_or_equivalent = vix
            result.source_notes.append("yfinance:VIX")
        ad_ratio = self._fetch_us_advance_decline()
        if ad_ratio is not None:
            result.advance_decline_ratio = ad_ratio
            result.source_notes.append("yfinance:NYSE涨跌")
        pcr = self._fetch_us_put_call_ratio()
        if pcr is not None:
            result.put_call_ratio = pcr
            result.source_notes.append("yfinance:Put/Call")
        result.fear_greed_score = self._compute_fear_greed(
            ad_ratio=ad_ratio, vix=vix, put_call=pcr, is_us=True
        )
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        result.regime = self._compute_regime_us(vix)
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
        vix = self._fetch_hk_volatility()
        if vix is not None:
            result.vix_or_equivalent = vix
            result.source_notes.append("akshare:恒生波指")
        ad_ratio = self._fetch_hk_advance_decline()
        if ad_ratio is not None:
            result.advance_decline_ratio = ad_ratio
            result.source_notes.append("akshare:港股涨跌")
        result.fear_greed_score = self._compute_fear_greed(ad_ratio=ad_ratio, vix=vix)
        result.temperature = self._score_to_temperature(result.fear_greed_score)
        result.breadth_health = self._compute_breadth_health(ad_ratio)
        if vix and vix > 30:
            result.regime = "correction"
        elif vix and vix > 22:
            result.regime = "ranging"
        elif vix is not None:
            result.regime = "trending_up"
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

    @staticmethod
    def _compute_fear_greed(
        *,
        ad_ratio: Optional[float] = None,
        nhnl_ratio: Optional[float] = None,
        vix: Optional[float] = None,
        put_call: Optional[float] = None,
        is_us: bool = False,
    ) -> Optional[float]:
        components: list[float] = []
        weights: list[float] = []

        if ad_ratio is not None:
            score = min(100.0, max(0.0, 50 + (ad_ratio - 1.0) * 50))
            components.append(score)
            weights.append(0.35)

        if nhnl_ratio is not None:
            score = min(100.0, max(0.0, 50 + (nhnl_ratio - 1.0) * 40))
            components.append(score)
            weights.append(0.25)

        if vix is not None:
            if is_us:
                score = min(100.0, max(0.0, 100 - (vix - 10) * 5))
            else:
                score = min(100.0, max(0.0, 100 - (vix - 15) * 4))
            components.append(score)
            weights.append(0.25)

        if put_call is not None:
            score = min(100.0, max(0.0, 100 - put_call * 100))
            components.append(score)
            weights.append(0.15)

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
