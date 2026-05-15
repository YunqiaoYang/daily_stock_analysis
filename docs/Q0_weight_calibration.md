# Q0.4 — SignalEngine Rule Weight Calibration

> Source: `scripts/signal_rule_diagnostics.py` run on **post-mutex-fix** replay
> data (4023 records: cn=21, hk=902, us=3100). Eval window = 10 trading days.
> See `/tmp/q0_diag_postmutex.json` for full numbers.
>
> Method: simulate a synthetic long signal at next-day open, ATR/5% stop,
> 10% take-profit. Attribute the realized P&L to every rule that fired on
> that record. Expectancy E_pct = win_rate × avg_win − (1−win_rate) × avg_loss.
> Suggested weight = clip(E_pct × 0.2, [−1.0, +1.0]).

## Before/After (top-level `signal_engine.rules`)

| Rule                       | n     | win%  | E_pct | PF   | old w | new w | Δ      | Rationale |
|----------------------------|-------|-------|-------|------|-------|-------|--------|-----------|
| OBV_BEARISH_DIVERGENCE     |  205  | 53.7% | +1.69 | 1.74 | **−0.5** | **+0.5** | sign-flip + magnitude | Was the worst-signed rule. Data shows it precedes 10-day positive returns 54% of the time; the "bearish divergence" name was a misreading — in this dataset it tracks late-stage exhaustion that mean-reverts UP. |
| BOLLINGER_OVERBOUGHT       | 1417  | 40.8% | +0.82 | 1.29 | **−0.3** | **+0.2** | sign-flip | Same pattern: short-horizon momentum continuation overrides mean-reversion. Magnitude small because n large + win<50%. |
| RSI_STRONG_MOMENTUM        | 2379  | 40.1% | +0.75 | 1.26 | +0.3  | +0.15 | down |  Highest fire count; modest edge.  Keep positive but down-weight to avoid dominating. |
| BOLLINGER_OVERSOLD         | 1755  | 43.9% | +0.70 | 1.26 | +0.3  | +0.15 | down | Mean-reversion edge real but modest. |
| MA_BULLISH_ALIGNMENT       |  390  | 39.7% | +0.66 | 1.21 | +0.5  | +0.15 | down | Heavily over-weighted vs realized expectancy. |
| KDJ_OVERBOUGHT             |  102  | 36.3% | +0.12 | 1.04 | **−0.3** | **0.0** | sign-flip → neutral | Essentially flat — no edge either direction; disable contribution. |
| OBV_BULLISH_DIVERGENCE     |  431  | 34.6% | −0.24 | 0.92 | **+0.6** | **−0.1** | sign-flip | The most expensively wrong sign in the system: 0.6 long weight for a rule that loses money. |
| KDJ_OVERSOLD               |   56  | 35.7% | −0.29 | 0.91 | +0.3  | **−0.1** | sign-flip | Small n; treat as mildly negative. |
| MA_BEARISH_ALIGNMENT       |  219  | 35.2% | −0.56 | 0.82 | −0.3  | −0.15 | half | Direction right, magnitude reduced for symmetry with bullish. |
| ADX_TREND_STRONG           | 1006  | 32.1% | −0.61 | 0.81 | **+0.4** | **−0.15** | sign-flip | Trend strength alone in this dataset predicts late-stage trend (negative forward edge). Possibly because ADX is high during exhaustion. |
| PATTERN_BREAKOUT           |  —    |  —    |  n/a  | n/a  | +0.8  | +0.8  | hold | Cannot calibrate from replay (replay path has no pattern detection). |
| MARKET_RISK_ON             |  —    |  —    |  n/a  | n/a  | +0.3  | +0.3  | hold | Same — replay has no sentiment context. |
| MARKET_RISK_OFF            |  —    |  —    |  n/a  | n/a  | −0.4  | −0.4  | hold | Same. |
| CHIP_PROFIT_HIGH           |  —    |  —    |  n/a  | n/a  | +0.4  | +0.4  | hold | Replay has no chip data. |
| ICHIMOKU_ABOVE_CLOUD       |  —    |  —    |  n/a  | n/a  | +0.3  | +0.3  | hold | US-only; tiny replay sample. |
| Fund/News rules (P2)       |  —    |  —    |  n/a  | n/a  | various | unchanged | hold | No provider in replay; calibrate post-Q2. |

## Caveats

1. **Sample bias**: replay infers SignalContext from OHLCV only, so the universe of analyzed records is the same set the production pipeline picked, which is biased toward "interesting" stocks.
2. **Short horizon**: 10-day windows reward continuation over reversion. Longer windows could flip some signs back.
3. **CN underrepresented**: only 21 samples — CN-specific calibration deferred to Q3-Q4 once provider data is wired.
4. **Mean-reversion vs momentum dominates**: the diagnostic strongly suggests this dataset is in a momentum regime where overbought ≠ reversal soon. We accept this for Q0 and revisit when more data accumulates.

## Decision

- Apply the **new w** column to `strategies/analysis_config.yaml`.
- Re-run replay (force-overwrite) + `backtest_compare_v2.py` to confirm the
  recalibration produces non-zero long signals AND the long-trigger track
  still beats cash.

