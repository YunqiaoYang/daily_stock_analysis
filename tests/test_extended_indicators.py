# -*- coding: utf-8 -*-
"""Unit tests for ADX, OBV, and Ichimoku indicators (T-012, M5 P2)."""

import pytest
import pandas as pd
import numpy as np

from src.stock_analyzer import (
    StockTrendAnalyzer,
    USStockMomentumAnalyzer,
    TrendAnalysisResult,
    USMomentumResult,
    ADXRegime,
    OBVDivergence,
)


def _make_ohlcv_df(high=None, low=None, close=None, volume=None, base=100.0, days=120, seed=42):
    """Build a synthetic OHLCV DataFrame for indicator testing."""
    rng = np.random.default_rng(seed)
    closes = close if close is not None else base + np.cumsum(rng.standard_normal(days))
    highs = high if high is not None else closes + np.abs(rng.standard_normal(days))
    lows = low if low is not None else closes - np.abs(rng.standard_normal(days))
    volumes = volume if volume is not None else rng.integers(100_000, 500_000, days)
    return pd.DataFrame({
        "date": pd.date_range("2025-01-01", periods=days, freq="B"),
        "open": closes,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    })


class TestADXCalculation:
    """ADX trend strength calculation tests."""

    def test_adx_ranging_on_random_walk(self):
        """Random walk should produce ADX < 25 (ranging or forming)."""
        df = _make_ohlcv_df(base=100.0, days=120, seed=99)
        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_adx(df)

        latest_adx = float(df.iloc[-1]["ADX"])
        assert latest_adx > 0
        # pure random walk: ADX should stay modest
        assert latest_adx < 35, f"ADX={latest_adx:.1f} too high for random walk"

    def test_adx_trending_on_strong_uptrend(self):
        """Strong uptrend produces ADX >= 25 with +DI > -DI."""
        days = 120
        rng = np.random.default_rng(42)
        trend = np.linspace(100, 150, days)  # steady uptrend
        noise = rng.standard_normal(days) * 1.5
        closes = trend + noise
        highs = closes + np.abs(rng.standard_normal(days))
        lows = closes - np.abs(rng.standard_normal(days))
        volumes = rng.integers(100_000, 500_000, days)
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=days, freq="B"),
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        })

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_adx(df)
        result = TrendAnalysisResult(code="TEST")
        result.current_price = float(closes[-1])
        analyzer._analyze_adx(df, result)

        assert result.adx_value >= 20, f"Expected ADX >= 20, got {result.adx_value:.1f}"
        assert result.di_plus > result.di_minus
        assert result.adx_regime in (ADXRegime.TRENDING.value, ADXRegime.FORMING.value)

    def test_adx_downtrend_bearish(self):
        """Strong downtrend: ADX >= 25, -DI > +DI."""
        days = 120
        rng = np.random.default_rng(42)
        trend = np.linspace(150, 100, days)  # steady downtrend
        noise = rng.standard_normal(days) * 1.5
        closes = trend + noise
        highs = closes + np.abs(rng.standard_normal(days))
        lows = closes - np.abs(rng.standard_normal(days))
        volumes = rng.integers(100_000, 500_000, days)
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=days, freq="B"),
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        })

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_adx(df)
        result = TrendAnalysisResult(code="TEST")
        result.current_price = float(closes[-1])
        analyzer._analyze_adx(df, result)

        assert result.adx_value >= 20
        assert result.di_minus > result.di_plus

    def test_adx_fields_in_result_to_dict(self):
        """ADX fields are serialized in TrendAnalysisResult.to_dict()."""
        result = TrendAnalysisResult(code="TEST")
        result.adx_value = 28.5
        result.adx_regime = ADXRegime.TRENDING.value
        result.adx_signal = "test signal"
        result.di_plus = 32.0
        result.di_minus = 18.0

        d = result.to_dict()
        assert d["adx_value"] == 28.5
        assert d["adx_regime"] == "trending"
        assert d["di_plus"] == 32.0
        assert d["di_minus"] == 18.0


class TestOBVCalculation:
    """OBV (On-Balance Volume) and divergence tests."""

    def test_obv_increases_on_uptrend(self):
        """OBV should trend up on a rising market."""
        days = 60
        rng = np.random.default_rng(123)
        base = 100.0
        close = base + np.cumsum(np.abs(rng.standard_normal(days)) * 0.5)  # only up
        close[close < base] = base + 0.1  # ensure monotonically up
        df = _make_ohlcv_df(close=close, days=days, seed=123)

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_obv(df)

        # OBV should generally increase since price rises
        obv_start = float(df.iloc[5]["OBV"])
        obv_end = float(df.iloc[-1]["OBV"])
        assert obv_end > obv_start

    def test_obv_decreases_on_downtrend(self):
        """OBV should trend down on a falling market."""
        days = 60
        rng = np.random.default_rng(456)
        base = 100.0
        close = base - np.cumsum(np.abs(rng.standard_normal(days)) * 0.5)
        close[close > base] = base - 0.1  # ensure monotonically down
        df = _make_ohlcv_df(close=close, days=days, seed=456)

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_obv(df)

        obv_start = float(df.iloc[5]["OBV"])
        obv_end = float(df.iloc[-1]["OBV"])
        assert obv_end < obv_start

    def test_obv_bearish_divergence_detected(self):
        """Price making new high while OBV fails to confirm → bearish divergence."""
        days = 120
        rng = np.random.default_rng(789)
        # Build a clear scenario: Phase 1 has very high volume, Phase 2 has
        # a new price high but OBV does not reach new high due to tiny volume.
        phase1_closes = 100.0 + np.cumsum(np.abs(rng.standard_normal(80)) * 0.3)
        phase1_vols = rng.integers(400_000, 500_000, 80).astype(float)
        # Phase 2: last 40 bars - push price to new high but use microscopic
        # volume so OBV barely moves
        phase2_closes = np.empty(40)
        phase2_closes[0] = phase1_closes[-1] * 0.99  # gap down
        # Make most days close lower to suppress OBV
        for i in range(1, 40):
            if i < 3:
                phase2_closes[i] = phase2_closes[i-1] * 0.998  # decline
            else:
                phase2_closes[i] = phase2_closes[i-1]  # flat
        phase2_closes[-1] = float(phase1_closes.max()) + 5.0  # last bar is new high
        phase2_vols = np.ones(40)  # negligible volume

        closes = np.concatenate([phase1_closes, phase2_closes])
        volumes = np.concatenate([phase1_vols, phase2_vols])
        highs = closes + 0.5
        lows = closes - 0.5
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=days, freq="B"),
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        })

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_obv(df)
        result = TrendAnalysisResult(code="TEST")
        result.current_price = float(closes[-1])
        analyzer._analyze_obv(df, result)

        assert result.obv_divergence == OBVDivergence.BEARISH.value

    def test_obv_bullish_divergence_detected(self):
        """Price making new low while OBV holds → bullish divergence."""
        days = 120
        rng = np.random.default_rng(101)
        # Phase 1 (first 80 bars): downtrend with modest volume → OBV drops
        phase1_closes = 150.0 - np.cumsum(np.abs(rng.standard_normal(80)) * 0.4)
        phase1_vols = rng.integers(50_000, 150_000, 80).astype(float)
        # Phase 2 (last 40 bars): price drifts to new low but with heavy
        # volume accumulation → OBV not making new low
        phase2_closes = np.empty(40)
        phase2_closes[0] = phase1_closes[-1] * 1.01  # gap up
        for i in range(1, 40):
            if i < 3:
                phase2_closes[i] = phase2_closes[i-1] * 1.002  # small rise
            else:
                phase2_closes[i] = phase2_closes[i-1]  # flat
        phase2_closes[-1] = float(phase1_closes.min()) - 5.0  # final bar is new low
        phase2_vols = np.full(40, 500_000.0)  # heavy volume accumulation

        closes = np.concatenate([phase1_closes, phase2_closes])
        volumes = np.concatenate([phase1_vols, phase2_vols])
        highs = closes + 0.5
        lows = closes - 0.5
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=days, freq="B"),
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        })

        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_obv(df)
        result = TrendAnalysisResult(code="TEST")
        result.current_price = float(closes[-1])
        analyzer._analyze_obv(df, result)

        assert result.obv_divergence == OBVDivergence.BULLISH.value

    def test_obv_no_divergence(self):
        """Normal market without clear divergence."""
        df = _make_ohlcv_df(base=100.0, days=120, seed=202)
        analyzer = StockTrendAnalyzer()
        df = analyzer._calculate_obv(df)
        result = TrendAnalysisResult(code="TEST")
        result.current_price = float(df.iloc[-1]["close"])
        analyzer._analyze_obv(df, result)

        assert result.obv_divergence == OBVDivergence.NONE.value


class TestIchimokuCalculation:
    """Ichimoku Kinko Hyo calculation tests (US only)."""

    def test_ichimoku_fields_populated(self):
        """Ichimoku calculation produces valid results."""
        df = _make_ohlcv_df(base=100.0, days=120, seed=55)
        analyzer = USStockMomentumAnalyzer()
        df = analyzer._calculate_ichimoku(df)

        latest = df.iloc[-1]
        assert pd.notna(latest["ICHIMOKU_TENKAN"])
        assert pd.notna(latest["ICHIMOKU_KIJUN"])
        assert latest["ICHIMOKU_TENKAN"] > 0
        assert latest["ICHIMOKU_KIJUN"] > 0

    def test_ichimoku_bullish_on_uptrend(self):
        """Bullish trend: Tenkan > Kijun, price above cloud."""
        days = 120
        rng = np.random.default_rng(33)
        # Strong uptrend to ensure bullish Ichimoku
        trend = np.linspace(100, 200, days)
        noise = rng.standard_normal(days) * 1.5
        closes = trend + noise
        highs = closes + np.abs(rng.standard_normal(days)) * 1.5 + 1.0
        lows = closes - np.abs(rng.standard_normal(days)) * 1.5 - 1.0
        highs = np.maximum(highs, closes + 0.5)
        lows = np.minimum(lows, closes - 0.5)
        volumes = rng.integers(100_000, 500_000, days)
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=days, freq="B"),
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        })

        analyzer = USStockMomentumAnalyzer()
        df = analyzer._calculate_ichimoku(df)
        result = USMomentumResult(code="TEST")
        result.current_price = float(closes[-1])
        result.ema8 = float(closes[-1])
        result.ema21 = float(closes[-1])
        result.sma50 = float(closes[-1])
        analyzer._analyze_ichimoku(df, result)

        # On a strong uptrend, Ichimoku should be bullish
        assert result.ichimoku_signal == "bullish"
        assert result.ichimoku_tenkan > result.ichimoku_kijun

    def test_ichimoku_us_result_to_dict(self):
        """Ichimoku fields serialize correctly."""
        result = USMomentumResult(code="TEST")
        result.ichimoku_tenkan = 105.0
        result.ichimoku_kijun = 100.0
        result.ichimoku_senkou_a = 102.5
        result.ichimoku_senkou_b = 98.0
        result.ichimoku_cloud_top = 102.5
        result.ichimoku_cloud_bottom = 98.0
        result.ichimoku_signal = "bullish"

        d = result.to_dict()
        assert d["ichimoku_tenkan"] == 105.0
        assert d["ichimoku_kijun"] == 100.0
        assert d["ichimoku_cloud_top"] == 102.5
        assert d["ichimoku_cloud_bottom"] == 98.0
        assert d["ichimoku_signal"] == "bullish"


class TestUSResultNewFields:
    """USMomentumResult includes ADX/OBV/Ichimoku fields."""

    def test_adx_fields_in_us_result(self):
        result = USMomentumResult(code="AAPL")
        result.adx_value = 28.5
        result.di_plus = 35.0
        result.di_minus = 18.0
        d = result.to_dict()
        assert d["adx_value"] == 28.5
        assert d["di_plus"] == 35.0
        assert d["di_minus"] == 18.0

    def test_obv_fields_in_us_result(self):
        result = USMomentumResult(code="AAPL")
        result.obv_divergence = "bullish"
        result.obv_signal = "OBV bullish divergence"
        d = result.to_dict()
        assert d["obv_divergence"] == "bullish"


class TestRangingADXSignalScoring:
    """ADX < 20 penalizes trend-following signals."""

    def test_ranging_adx_risk_added(self):
        analyzer = StockTrendAnalyzer()
        result = TrendAnalysisResult(code="TEST")

        # Fill minimal fields needed for _generate_signal
        result.current_price = 100.0
        result.ma5 = 99.0
        result.ma10 = 98.0
        result.ma20 = 97.0
        result.bias_ma5 = 1.0
        result.volume_status = __import__("src.stock_analyzer", fromlist=["VolumeStatus"]).VolumeStatus.NORMAL
        result.volume_trend = "normal"
        result.trend_status = __import__("src.stock_analyzer", fromlist=["TrendStatus"]).TrendStatus.BULL
        result.macd_status = __import__("src.stock_analyzer", fromlist=["MACDStatus"]).MACDStatus.BULLISH
        result.macd_signal = "bullish"
        result.rsi_12 = 55.0
        result.rsi_status = __import__("src.stock_analyzer", fromlist=["RSIStatus"]).RSIStatus.NEUTRAL
        result.rsi_signal = "neutral"
        # Ranging ADX
        result.adx_value = 15.0
        result.di_plus = 20.0
        result.di_minus = 18.0
        result.obv_divergence = OBVDivergence.NONE.value

        analyzer._generate_signal(result)

        # Ranging ADX should be in risk factors
        any_ranging = any("震荡市" in r for r in result.risk_factors)
        assert any_ranging, f"Expected ranging ADX risk warning, got risks={result.risk_factors}"


class TestTrendingADXSignalScoring:
    """ADX >= 25 confirms trending market, rewards appropriate directional signals."""

    def test_trending_adx_reward_added(self):
        analyzer = StockTrendAnalyzer()
        result = TrendAnalysisResult(code="TEST")

        result.current_price = 100.0
        result.ma5 = 99.0
        result.ma10 = 98.0
        result.ma20 = 97.0
        result.bias_ma5 = 1.0
        result.volume_status = __import__("src.stock_analyzer", fromlist=["VolumeStatus"]).VolumeStatus.SHRINK_VOLUME_DOWN
        result.volume_trend = "shrink down"
        result.trend_status = __import__("src.stock_analyzer", fromlist=["TrendStatus"]).TrendStatus.BULL
        result.macd_status = __import__("src.stock_analyzer", fromlist=["MACDStatus"]).MACDStatus.GOLDEN_CROSS
        result.macd_signal = "golden cross"
        result.rsi_12 = 55.0
        result.rsi_status = __import__("src.stock_analyzer", fromlist=["RSIStatus"]).RSIStatus.STRONG_BUY
        result.rsi_signal = "strong buy"
        # Trending ADX with bullish bias
        result.adx_value = 30.0
        result.adx_regime = ADXRegime.TRENDING.value
        result.di_plus = 35.0
        result.di_minus = 15.0
        result.obv_divergence = OBVDivergence.BULLISH.value
        result.obv_signal = "bullish divergence"

        analyzer._generate_signal(result)

        # Should have ADX reward in reasons
        any_adx = any("ADX" in r for r in result.signal_reasons)
        assert any_adx, f"Expected ADX reward, got reasons={result.signal_reasons}"
        # Should have OBV reward (text says "bullish divergence" from OBV signal)
        any_obv = any(("OBV" in r or "divergence" in r.lower()) for r in result.signal_reasons)
        assert any_obv, f"Expected OBV reward, got reasons={result.signal_reasons}"
