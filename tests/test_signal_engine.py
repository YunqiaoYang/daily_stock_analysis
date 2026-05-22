"""T-017 SignalEngine 单元测试 — 6 个核心场景."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest import TestCase

from src.core.pnl_simulator import TradeSignal
from src.services.signal_engine import (
    ACCOUNT_RISK_PCT_DEFAULT,
    ATR_BREAKOUT_BUFFER,
    ATR_STOP_MULTIPLIER,
    ATR_TARGET_EXTENSION,
    RR_BLOCK_THRESHOLD,
    RR_WARN_THRESHOLD,
    STOP_LOSS_CONFLICT_THRESHOLD_PCT,
    SignalContext,
    SignalEngine,
    classify_rr_gate,
    compute_atr_stop_loss,
    compute_breakout_price,
    compute_position_size_shares,
    compute_rr_ratio,
    compute_take_profit,
    reconcile_stop_loss,
    validate_levels,
)


# ── helpers ──────────────────────────────────────────────────────────────────

def _make_ta(**overrides):
    """Create a trend_analysis dict with sensible neutral defaults."""
    d = {
        "ma5": 50, "ma10": 48, "ma20": 45, "ma_long": 42,
        "adx": 22, "plus_di": 20, "minus_di": 18,
        "rsi": 50, "kdj_k": 50, "kdj_d": 48, "kdj_j": 54,
        "obv_bullish_divergence": False,
        "obv_bearish_divergence": False,
        "current_price": 52.0,
        "bollinger_upper": 58.0, "bollinger_lower": 46.0,
        "atr": 2.0,
    }
    d.update(overrides)
    return d


def _make_pattern(volume_confirmed=False, confidence=0.5, pivot_price=None, stop_loss=None):
    """Create a mock pattern object."""
    return SimpleNamespace(
        volume_confirmed=volume_confirmed,
        confidence=confidence,
        pivot_price=pivot_price,
        stop_loss=stop_loss,
    )


def _make_sentiment(temperature="neutral"):
    """Create a mock MarketSentiment object."""
    return SimpleNamespace(temperature=temperature)


def _ctx(market="cn", ta=None, patterns=None, sentiment=None, chip=None,
         broker_queue=None, sector_sentiment=None):
    return SignalContext(
        code="600519",
        market=market,
        trend_analysis=ta,
        patterns=patterns or [],
        market_sentiment=sentiment,
        chip_data=chip,
        broker_queue=broker_queue,
        sector_sentiment=sector_sentiment,
    )


# ── tests ────────────────────────────────────────────────────────────────────


class SignalEngineTestCase(TestCase):
    """SignalEngine 核心场景测试."""

    def setUp(self):
        self.engine = SignalEngine()

    # ── bullish ──────────────────────────────────────────────────────────

    def test_bullish_signal_long_high_confidence(self):
        """多头信号：MA 多头 + ADX 强 + OBV 底背离 + 形态突破 + risk_on."""
        ta = _make_ta(
            ma5=50, ma10=48, ma20=45,
            adx=28, plus_di=25, minus_di=15,
            obv_bullish_divergence=True,
            rsi=55,
        )
        patterns = [_make_pattern(volume_confirmed=True, confidence=0.8, pivot_price=52.0, stop_loss=48.0)]
        sentiment = _make_sentiment(temperature="risk_on")
        ctx = _ctx(ta=ta, patterns=patterns, sentiment=sentiment)

        signal = self.engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "long")
        self.assertEqual(signal.signal_source, "algorithm")
        self.assertGreater(signal.confidence, 0.7, f"Expected high confidence, got {signal.confidence}")
        self.assertAlmostEqual(signal.entry_price, 52.0)
        self.assertAlmostEqual(signal.stop_loss, 48.0)

    def test_bullish_signal_us_market(self):
        """美股多头信号：EMA 多头 + ADX 强 + Ichimoku above cloud + risk_on."""
        ta = _make_ta(
            ema8=152, ema21=148, sma50=140,
            adx=30, plus_di=27, minus_di=13,
            rsi=58,
            current_price=155.0,
            ichimoku_cloud_top=148.0,
            atr=3.5,
        )
        patterns = [_make_pattern(volume_confirmed=True, confidence=0.75,
                                  pivot_price=155.0, stop_loss=148.0)]
        sentiment = _make_sentiment(temperature="risk_on")
        ctx = _ctx(market="us", ta=ta, patterns=patterns, sentiment=sentiment)

        signal = self.engine.generate_signal("AAPL", ctx)

        self.assertEqual(signal.direction, "long")
        self.assertGreater(signal.confidence, 0.6)

    # ── cash / wait ──────────────────────────────────────────────────────

    def test_cash_signal_neutral_market(self):
        """观望信号：ADX 震荡 + KDJ 中性 + 无形态."""
        ta = _make_ta(adx=15, rsi=48)
        ctx = _ctx(ta=ta)

        signal = self.engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "cash")
        self.assertEqual(signal.confidence, 0.0)

    def test_cash_signal_risk_off_avoidance(self):
        """risk_off 市场 + 中性指标 → 观望."""
        ta = _make_ta(adx=30, plus_di=26, minus_di=14, rsi=52)
        sentiment = _make_sentiment(temperature="risk_off")
        ctx = _ctx(ta=ta, sentiment=sentiment)

        signal = self.engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "cash")

    # ── rule conflict ────────────────────────────────────────────────────

    def test_rule_conflict_resolution(self):
        """规则冲突: ADX 强趋势 (+0.4) vs OBV 顶背离 (-0.5) + KDJ 超买 (-0.3) + 布林超买 (-0.3).

        预期: 总分为正偏负 => cash.
        """
        ta = _make_ta(
            adx=28, plus_di=25, minus_di=15,
            obv_bearish_divergence=True,
            kdj_k=85, kdj_j=105,
            current_price=58.0,
            bollinger_upper=59.0, bollinger_lower=46.0,
        )
        ctx = _ctx(ta=ta)

        signal = self.engine.generate_signal("600519", ctx)

        # ADX_STRONG (+0.4) + OBV_BEARISH (-0.5) + KDJ_OVERBOUGHT (-0.3) + BB_OVERBOUGHT (-0.3) = -0.7
        # < 1.5 → cash
        self.assertEqual(signal.direction, "cash")

    # ── config-driven ────────────────────────────────────────────────────

    def test_config_disabled_returns_cash(self):
        """配置关闭时返回 cash + confidence=0."""
        from src.analysis_config import SignalEngineConfig
        config = SignalEngineConfig(enabled=False)
        engine = SignalEngine(config)

        ta = _make_ta(ma5=50, ma10=48, ma20=45, adx=28, plus_di=25, minus_di=15,
                      obv_bullish_divergence=True)
        patterns = [_make_pattern(volume_confirmed=True, confidence=0.8)]
        sentiment = _make_sentiment(temperature="risk_on")
        ctx = _ctx(ta=ta, patterns=patterns, sentiment=sentiment)

        signal = engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "cash")
        self.assertEqual(signal.confidence, 0.0)

    def test_config_weight_zero_excludes_rule(self):
        """配置某规则 weight=0 时不参与评分."""
        from src.analysis_config import SignalEngineConfig, SignalEngineRuleConfig
        config = SignalEngineConfig(
            enabled=True,
            rules={"ADX_TREND_STRONG": SignalEngineRuleConfig(weight=0.0, enabled=False)},
        )
        engine = SignalEngine(config)

        ta = _make_ta(adx=28, plus_di=25, minus_di=15, rsi=55)
        ctx = _ctx(ta=ta)

        signal = engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "cash")
        self.assertEqual(signal.confidence, 0.0)

    def test_configured_rule_weight_is_used_when_rule_enabled(self):
        """规则启用时应使用配置权重，而不是硬编码默认权重."""
        from src.analysis_config import SignalEngineConfig, SignalEngineRuleConfig
        config = SignalEngineConfig(
            enabled=True,
            long_threshold=1.0,
            rules={"ADX_TREND_STRONG": SignalEngineRuleConfig(weight=1.2, enabled=True)},
        )
        engine = SignalEngine(config)

        ta = _make_ta(
            ma5=50,
            ma10=48,
            ma20=45,
            adx=28,
            plus_di=25,
            minus_di=15,
            rsi=55,
        )
        ctx = _ctx(ta=ta)

        signal = engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "long")

    def test_trend_result_keys_are_normalized_before_scoring(self):
        """生产链路的 TrendAnalysisResult.to_dict 字段应能触发规则."""
        ta = {
            "ma5": 45,
            "ma10": 48,
            "ma20": 50,
            "adx_value": 28,
            "di_plus": 25,
            "di_minus": 15,
            "rsi_14": 55,
            "bb_lower": 51.0,
            "bb_upper": 80.0,
            "atr_14": 2.5,
            "current_price": 52.0,
        }
        patterns = [_make_pattern(volume_confirmed=True, confidence=0.8)]
        sentiment = _make_sentiment(temperature="risk_on")
        ctx = _ctx(ta=ta, patterns=patterns, sentiment=sentiment)

        signal = self.engine.generate_signal("600519", ctx)

        self.assertEqual(signal.direction, "long")
        self.assertAlmostEqual(signal.stop_loss, 47.0)

    # ── edge cases ───────────────────────────────────────────────────────

    def test_empty_context_returns_cash(self):
        """空上下文不应崩溃."""
        ctx = SignalContext(code="000001", market="cn")
        signal = self.engine.generate_signal("000001", ctx)
        self.assertEqual(signal.direction, "cash")

    def test_exception_returns_cash(self):
        """异常时静默回退."""
        # 传入不可迭代的 patterns 不应崩溃
        ctx = _ctx(ta=_make_ta(adx=28), patterns="not_a_list")  # type: ignore
        signal = self.engine.generate_signal("600519", ctx)
        self.assertEqual(signal.direction, "cash")

    def test_adx_choppy_halves_trend_rules(self):
        """ADX < 20 震荡时趋势类别规则权重折半."""
        # MA_BULLISH (+0.5 half → +0.25) + ADX_TREND strong skipped (ADX < 25) + PATTERN_BREAKOUT (+0.8)
        # = 1.05 < 1.5 → cash
        ta = _make_ta(ma5=50, ma10=48, ma20=45, adx=15, rsi=55)
        patterns = [_make_pattern(volume_confirmed=True, confidence=0.8, pivot_price=52.0, stop_loss=48.0)]
        ctx = _ctx(ta=ta, patterns=patterns)

        signal = self.engine.generate_signal("600519", ctx)

        # Score: MA_BULLISH (0.25) + PATTERN_BREAKOUT (0.8) = 1.05 < 1.5
        self.assertEqual(signal.direction, "cash")

    def test_confidence_sigmoid_range(self):
        """验证 confidence 在 [0, 1] 范围内且单调递增."""
        engine = SignalEngine()
        # abs_score low
        self.assertAlmostEqual(engine._compute_confidence(0.0), 0.011, places=2)
        # abs_score at midpoint
        self.assertAlmostEqual(engine._compute_confidence(1.5), 0.5, places=1)
        # abs_score high
        self.assertGreater(engine._compute_confidence(3.0), 0.98)

    def test_signal_source_is_always_algorithm(self):
        """SignalEngine 产出的 signal_source 始终为 'algorithm'."""
        ctx = _ctx(ta=_make_ta(ma5=50, ma10=48, ma20=45, adx=28,
                               plus_di=25, minus_di=15, obv_bullish_divergence=True),
                   patterns=[_make_pattern(volume_confirmed=True, confidence=0.8)],
                   sentiment=_make_sentiment(temperature="risk_on"))
        signal = self.engine.generate_signal("600519", ctx)
        self.assertEqual(signal.signal_source, "algorithm")


class ChipProfitHighRuleTestCase(TestCase):
    """P1② — CHIP_PROFIT_HIGH 口径(0-1) + 集中度语义(越小越集中)修复.

    数据契约：``profit_ratio`` / ``concentration_90`` 均为 0-1 小数
    (``realtime_types.py:195,201``)；``concentration_90`` **越小越集中**
    (``:247-255`` get_chip_status：<0.15 即较集中)。旧实现 ``profit > 80 and
    conc > 70`` 在所有 0-1 数据上永不触发，且方向反了——这些测试编码正确语义。
    """

    def setUp(self):
        self.engine = SignalEngine()

    def _fires(self, chip: dict, market: str = "cn") -> bool:
        """True iff CHIP_PROFIT_HIGH appears in triggered_rules for the given chip."""
        signal = self.engine.generate_signal(
            "600519", _ctx(market=market, chip=chip))
        names = {r["name"] for r in (signal.triggered_rules or [])}
        return "CHIP_PROFIT_HIGH" in names

    def test_high_profit_and_concentrated_fires(self):
        """获利盘高(0.85>0.80) 且筹码集中(concentration_90=0.10<0.15) → 触发."""
        self.assertTrue(self._fires({"profit_ratio": 0.85, "concentration_90": 0.10}))

    def test_high_profit_but_dispersed_does_not_fire(self):
        """获利盘高但筹码分散(concentration_90=0.30) → 不触发(语义：>0.15 不集中)."""
        self.assertFalse(self._fires({"profit_ratio": 0.85, "concentration_90": 0.30}))

    def test_concentrated_but_low_profit_does_not_fire(self):
        """筹码集中但获利盘不足(0.50<0.80) → 不触发."""
        self.assertFalse(self._fires({"profit_ratio": 0.50, "concentration_90": 0.10}))

    def test_missing_concentration_zero_does_not_misfire(self):
        """concentration_90 缺失(0/None) 不得被当成「极致集中」误触发.

        旧 _to_float(None)→0，若阈值写成 conc < 0.15 而不防 0，会把缺失数据
        误判为高度集中。本测试守护这个降级偏置(降级不阻断且不假阳性)。
        """
        self.assertFalse(self._fires({"profit_ratio": 0.85, "concentration_90": 0.0}))
        self.assertFalse(self._fires({"profit_ratio": 0.85}))

    def test_concentration_70_fallback_when_90_missing(self):
        """concentration_90 缺失但 concentration_70 集中 → 用 70 兜底触发."""
        self.assertTrue(self._fires(
            {"profit_ratio": 0.85, "concentration_70": 0.12}))

    def test_empty_chip_does_not_fire(self):
        """无筹码数据 → 安全不触发(降级不阻断)."""
        self.assertFalse(self._fires({}))


class SectorRuleTestCase(TestCase):
    """P1③ — SECTOR_LEADING / SECTOR_ROTATING_OUT 市场级语义.

    市场级语义：个股→板块映射不可靠(港/美股无 belong_boards)，故规则消费
    市场级聚合 dict —— SECTOR_LEADING = 市场存在领涨板块(leading_count>0)；
    SECTOR_ROTATING_OUT = 市场存在轮出板块(rotating_out_count>0)。降级不阻断：
    聚合 dict 缺失/空 → 规则安全不触发。
    """

    def setUp(self):
        self.engine = SignalEngine()

    def _names(self, sector_sentiment, market="hk"):
        signal = self.engine.generate_signal(
            "hk00700", _ctx(market=market, sector_sentiment=sector_sentiment))
        return {r["name"] for r in (signal.triggered_rules or [])}

    def test_leading_fires_when_market_has_leading_sector(self):
        names = self._names({"leading_count": 2, "rotating_out_count": 0,
                             "max_strength_z": 1.5, "available": True})
        self.assertIn("SECTOR_LEADING", names)

    def test_leading_not_fired_when_no_leading_sector(self):
        names = self._names({"leading_count": 0, "rotating_out_count": 0,
                             "max_strength_z": 0.2, "available": True})
        self.assertNotIn("SECTOR_LEADING", names)

    def test_rotating_out_fires_when_market_has_rotating_sector(self):
        names = self._names({"leading_count": 0, "rotating_out_count": 1,
                             "max_strength_z": -0.8, "available": True})
        self.assertIn("SECTOR_ROTATING_OUT", names)

    def test_rotating_out_not_fired_without_rotating_sector(self):
        names = self._names({"leading_count": 1, "rotating_out_count": 0,
                             "max_strength_z": 1.5, "available": True})
        self.assertNotIn("SECTOR_ROTATING_OUT", names)

    def test_missing_sector_data_does_not_fire(self):
        """sector_sentiment 缺失/空 → 两条规则都安全不触发(降级不阻断)."""
        names = self._names({})
        self.assertNotIn("SECTOR_LEADING", names)
        self.assertNotIn("SECTOR_ROTATING_OUT", names)
        names_none = self._names(None)
        self.assertNotIn("SECTOR_LEADING", names_none)


class ReconcileStopLossTestCase(TestCase):
    """P0-2 — single-source 止损合并 + 冲突 fail loud."""

    def test_returns_none_when_both_inputs_missing(self):
        out = reconcile_stop_loss(None, None, entry_price=100.0)
        self.assertIsNone(out["final_stop"])
        self.assertFalse(out["is_conflict"])

    def test_takes_algorithm_only_when_llm_missing(self):
        out = reconcile_stop_loss(95.0, None, entry_price=100.0)
        self.assertAlmostEqual(out["final_stop"], 95.0)
        self.assertFalse(out["is_conflict"])
        self.assertEqual(out["conflict_pct"], 0.0)

    def test_takes_llm_only_when_algorithm_missing(self):
        out = reconcile_stop_loss(None, 96.0, entry_price=100.0)
        self.assertAlmostEqual(out["final_stop"], 96.0)
        self.assertFalse(out["is_conflict"])

    def test_within_threshold_picks_more_conservative_min(self):
        # 算法止损 95.0、LLM 止损 95.5 — 差距 0.5% ≤ 1%，不冲突，取 min。
        out = reconcile_stop_loss(95.0, 95.5, entry_price=100.0)
        self.assertAlmostEqual(out["final_stop"], 95.0)
        self.assertFalse(out["is_conflict"])
        self.assertLess(out["conflict_pct"], STOP_LOSS_CONFLICT_THRESHOLD_PCT)

    def test_above_threshold_fails_loud(self):
        # MU 类型场景：算法止损 94.0、LLM 止损 96.5，入场 100；差距 2.5% > 1%。
        out = reconcile_stop_loss(94.0, 96.5, entry_price=100.0)
        self.assertTrue(out["is_conflict"])
        self.assertAlmostEqual(out["conflict_pct"], 2.5, places=4)
        self.assertIn("止损口径冲突", out["reason"])
        # 即使冲突，final_stop 仍取保守者，便于回退展示。
        self.assertAlmostEqual(out["final_stop"], 94.0)

    def test_exactly_at_threshold_is_not_conflict(self):
        # 差距正好 1.0% — 阈值是严格 >，所以不冲突。
        out = reconcile_stop_loss(95.0, 96.0, entry_price=100.0)
        self.assertFalse(out["is_conflict"])
        self.assertAlmostEqual(out["conflict_pct"], 1.0)

    def test_negative_and_zero_inputs_treated_as_missing(self):
        out = reconcile_stop_loss(-5.0, 0.0, entry_price=100.0)
        self.assertIsNone(out["final_stop"])
        self.assertFalse(out["is_conflict"])

    def test_no_entry_price_falls_back_to_min_without_conflict(self):
        out = reconcile_stop_loss(94.0, 96.5, entry_price=None)
        self.assertAlmostEqual(out["final_stop"], 94.0)
        self.assertFalse(out["is_conflict"])


class RrGateAndPositionTestCase(TestCase):
    """P0-3 — R:R gating + 仓位股数."""

    def test_compute_rr_ratio_ok(self):
        # entry=100, stop=95 (risk=5), target=115 (reward=15) → R:R=3.0
        rr = compute_rr_ratio(100.0, 95.0, 115.0)
        self.assertAlmostEqual(rr, 3.0)

    def test_compute_rr_ratio_block_when_target_below_entry(self):
        rr = compute_rr_ratio(100.0, 95.0, 99.0)
        # reward = -1, risk = 5 → R:R = -0.2 < 1.0 → block
        self.assertAlmostEqual(rr, -0.2)
        self.assertEqual(classify_rr_gate(rr), "block")

    def test_compute_rr_ratio_returns_none_when_inputs_invalid(self):
        self.assertIsNone(compute_rr_ratio(None, 95.0, 105.0))
        self.assertIsNone(compute_rr_ratio(100.0, None, 105.0))
        self.assertIsNone(compute_rr_ratio(100.0, 95.0, None))
        # entry <= stop
        self.assertIsNone(compute_rr_ratio(100.0, 100.0, 110.0))
        self.assertIsNone(compute_rr_ratio(100.0, 105.0, 110.0))

    def test_classify_rr_gate_thresholds(self):
        self.assertEqual(classify_rr_gate(None), "unknown")
        self.assertEqual(classify_rr_gate(0.5), "block")
        self.assertEqual(classify_rr_gate(RR_BLOCK_THRESHOLD - 0.01), "block")
        # exactly 1.0 — should be 'warn' (1.0 <= rr < 2.0)
        self.assertEqual(classify_rr_gate(RR_BLOCK_THRESHOLD), "warn")
        self.assertEqual(classify_rr_gate(1.5), "warn")
        # boundary 2.0 — 'ok'
        self.assertEqual(classify_rr_gate(RR_WARN_THRESHOLD), "ok")
        self.assertEqual(classify_rr_gate(3.0), "ok")

    def test_compute_position_size_shares_basic(self):
        # account=100,000；risk=0.5% → budget=500. risk_per_share = 100-95 = 5 → 100 股
        shares = compute_position_size_shares(
            account_value=100_000.0,
            account_risk_pct=ACCOUNT_RISK_PCT_DEFAULT,
            entry_price=100.0,
            stop_loss=95.0,
        )
        self.assertEqual(shares, 100)

    def test_compute_position_size_shares_floors_to_int(self):
        # account=10,000；risk=0.5% → budget=50. risk_per_share = 3.2 → 50/3.2 ≈ 15.625 → 15 股
        shares = compute_position_size_shares(
            account_value=10_000.0,
            account_risk_pct=0.5,
            entry_price=100.0,
            stop_loss=96.8,
        )
        self.assertEqual(shares, 15)

    def test_compute_position_size_shares_returns_none_on_bad_inputs(self):
        self.assertIsNone(compute_position_size_shares(None, 0.5, 100, 95))
        self.assertIsNone(compute_position_size_shares(10_000, 0, 100, 95))
        self.assertIsNone(compute_position_size_shares(10_000, 0.5, None, 95))
        self.assertIsNone(compute_position_size_shares(10_000, 0.5, 100, None))
        # entry <= stop
        self.assertIsNone(compute_position_size_shares(10_000, 0.5, 100, 100))


class DecoupledLevelOperatorsTestCase(TestCase):
    """P0-4 — decouple stop / breakout / target operators."""

    # ── compute_atr_stop_loss ────────────────────────────────────────────

    def test_atr_stop_picks_max_of_candidates(self):
        # entry=100, atr=2 → 100-4=96; structural=97; ema21=95 → max=97
        out = compute_atr_stop_loss(entry_price=100.0, atr=2.0,
                                    structural_low=97.0, ema21=95.0)
        self.assertEqual(out, 97.0)

    def test_atr_stop_uses_atr_when_only_atr_available(self):
        out = compute_atr_stop_loss(entry_price=100.0, atr=2.5)
        self.assertEqual(out, 100.0 - ATR_STOP_MULTIPLIER * 2.5)

    def test_atr_stop_returns_none_when_no_inputs(self):
        self.assertIsNone(compute_atr_stop_loss(None, None))
        self.assertIsNone(compute_atr_stop_loss(100.0, None))

    def test_atr_stop_skips_invalid_candidates(self):
        out = compute_atr_stop_loss(entry_price=100.0, atr=2.0,
                                    structural_low=0, ema21=-5)
        self.assertEqual(out, 96.0)  # only the ATR candidate is valid

    # ── compute_breakout_price ────────────────────────────────────────────

    def test_breakout_price_uses_swing_high_plus_atr_buffer(self):
        out = compute_breakout_price(swing_high=110.0, atr=2.0)
        self.assertAlmostEqual(out, 110.0 + ATR_BREAKOUT_BUFFER * 2.0)

    def test_breakout_price_returns_none_when_inputs_missing(self):
        self.assertIsNone(compute_breakout_price(None, 2.0))
        self.assertIsNone(compute_breakout_price(110.0, None))
        self.assertIsNone(compute_breakout_price(0, 2.0))

    # ── compute_take_profit ──────────────────────────────────────────────

    def test_take_profit_picks_min_of_candidates(self):
        # entry=100, stop=95 (risk=5) → R:R≥2 ⇒ 110; atr=4 → entry+1.5×ATR=106;
        # resistance=112 ⇒ min(110, 106, 112)=106
        out = compute_take_profit(entry_price=100.0, stop_loss=95.0,
                                  atr=4.0, resistance=112.0)
        self.assertEqual(out, 100.0 + ATR_TARGET_EXTENSION * 4.0)

    def test_take_profit_filters_candidates_below_entry(self):
        # resistance below entry should be ignored
        out = compute_take_profit(entry_price=100.0, stop_loss=95.0,
                                  atr=4.0, resistance=99.0)
        self.assertEqual(out, 106.0)

    def test_take_profit_returns_none_when_no_valid_candidate(self):
        # entry missing or all candidates invalid
        self.assertIsNone(compute_take_profit(None, 95.0, 4.0, 110.0))
        self.assertIsNone(compute_take_profit(100.0, 100.0, None, None))

    # ── validate_levels ─────────────────────────────────────────────────

    def test_validate_levels_passes_for_coherent_set(self):
        out = validate_levels(entry_price=100, stop_loss=95,
                              breakout_price=105, take_profit=115)
        self.assertTrue(out["is_valid"])
        self.assertEqual(out["violations"], [])

    def test_validate_levels_flags_equal_breakout_and_stop(self):
        out = validate_levels(entry_price=100, stop_loss=95,
                              breakout_price=95, take_profit=115)
        self.assertFalse(out["is_valid"])
        self.assertTrue(any("breakout_price" in v for v in out["violations"]))

    def test_validate_levels_flags_stop_above_entry(self):
        out = validate_levels(entry_price=100, stop_loss=101,
                              breakout_price=105, take_profit=115)
        self.assertFalse(out["is_valid"])
        self.assertTrue(any("stop_loss" in v for v in out["violations"]))

    def test_validate_levels_flags_target_below_entry(self):
        out = validate_levels(entry_price=100, stop_loss=95,
                              breakout_price=105, take_profit=99)
        self.assertFalse(out["is_valid"])
        self.assertTrue(any("take_profit" in v for v in out["violations"]))

    def test_validate_levels_tolerates_missing_fields(self):
        out = validate_levels(entry_price=None, stop_loss=None,
                              breakout_price=None, take_profit=None)
        self.assertTrue(out["is_valid"])
