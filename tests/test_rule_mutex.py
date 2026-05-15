# -*- coding: utf-8 -*-
"""Q0.2 / Q0.3: Mutex rule exclusions.

BOLLINGER_OVERSOLD vs BOLLINGER_OVERBOUGHT (Q0.2)
KDJ_OVERSOLD     vs KDJ_OVERBOUGHT      (Q0.3)
MA_BULLISH       vs MA_BEARISH          (Q0.3)

In the production diagnostic (`scripts/signal_rule_diagnostics.py`) 891 records
had both BB rules firing — a band-squeeze scenario where price is within 5%
of both upper and lower bands. The fix must:

1. At most one rule per mutex group survives into `triggered_rules`.
2. Ties broken by distance / momentum extremity.
3. Other categories untouched.
"""

from __future__ import annotations

import unittest

from src.services.signal_engine import SignalContext, SignalEngine


def _ctx_bb_squeeze(price: float, lower: float, upper: float) -> SignalContext:
    """SignalContext where price is near both BB bands."""
    return SignalContext(
        code="X",
        market="cn",
        trend_analysis={
            "current_price": price,
            "bollinger_lower": lower,
            "bollinger_upper": upper,
        },
    )


def _ctx_kdj(k: float, j: float) -> SignalContext:
    return SignalContext(
        code="X",
        market="cn",
        trend_analysis={"kdj_k": k, "kdj_j": j},
    )


def _ctx_ma(values: dict) -> SignalContext:
    return SignalContext(code="X", market="cn", trend_analysis=values)


def _names(signal) -> set:
    return {r["name"] for r in (signal.triggered_rules or [])}


class BollingerMutexTest(unittest.TestCase):
    def test_squeeze_does_not_double_fire(self):
        """Price near both bands → at most one of BB_OVERSOLD/OVERBOUGHT fires."""
        # price 10, lower 9.6, upper 10.4 → both pass the 5% gate
        ctx = _ctx_bb_squeeze(price=10.0, lower=9.6, upper=10.4)
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        bb_fired = names & {"BOLLINGER_OVERSOLD", "BOLLINGER_OVERBOUGHT"}
        self.assertLessEqual(
            len(bb_fired), 1,
            f"Mutex violation — both BB rules fired: {bb_fired}",
        )

    def test_squeeze_picks_closer_band(self):
        """price 9.8: closer to lower(9.6) than upper(10.4) → OVERSOLD wins."""
        ctx = _ctx_bb_squeeze(price=9.8, lower=9.6, upper=10.4)
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("BOLLINGER_OVERSOLD", names)
        self.assertNotIn("BOLLINGER_OVERBOUGHT", names)

    def test_squeeze_picks_overbought_when_closer_to_upper(self):
        ctx = _ctx_bb_squeeze(price=10.2, lower=9.6, upper=10.4)
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("BOLLINGER_OVERBOUGHT", names)
        self.assertNotIn("BOLLINGER_OVERSOLD", names)

    def test_only_oversold_unaffected(self):
        """price far below upper → only OVERSOLD fires; mutex resolution noop."""
        ctx = _ctx_bb_squeeze(price=9.5, lower=9.6, upper=12.0)
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("BOLLINGER_OVERSOLD", names)
        self.assertNotIn("BOLLINGER_OVERBOUGHT", names)


class KdjMutexTest(unittest.TestCase):
    def test_only_one_kdj_rule_fires(self):
        # Both conditions cannot logically both be true in real KDJ, but
        # this lock prevents regression if upstream wiring sends bad data.
        ctx = _ctx_kdj(k=10, j=-5)  # OVERSOLD
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("KDJ_OVERSOLD", names)
        self.assertNotIn("KDJ_OVERBOUGHT", names)


class MaMutexTest(unittest.TestCase):
    def test_only_one_ma_alignment_fires(self):
        ctx = _ctx_ma({"ma5": 12, "ma10": 11, "ma20": 10})
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("MA_BULLISH_ALIGNMENT", names)
        self.assertNotIn("MA_BEARISH_ALIGNMENT", names)

    def test_bearish_alignment_fires_alone(self):
        ctx = _ctx_ma({"ma5": 10, "ma10": 11, "ma20": 12})
        engine = SignalEngine()
        sig = engine.generate_signal("X", ctx)
        names = _names(sig)
        self.assertIn("MA_BEARISH_ALIGNMENT", names)
        self.assertNotIn("MA_BULLISH_ALIGNMENT", names)


if __name__ == "__main__":
    unittest.main()
