import { describe, expect, it } from 'vitest';
import {
  ACCOUNT_RISK_PCT_DEFAULT,
  RR_BLOCK_THRESHOLD,
  RR_WARN_THRESHOLD,
  classifyRrGate,
  computePositionShares,
  computeRR,
} from '../riskReward';

describe('computeRR', () => {
  it('computes R:R from numeric inputs', () => {
    expect(computeRR(100, 95, 115)).toBe(3);
    expect(computeRR(178.2, 171.8, 188.6)).toBeCloseTo(1.625, 3);
  });

  it('accepts numeric-string inputs and strips currency/percent symbols', () => {
    expect(computeRR('100.00', '95', '115')).toBe(3);
    expect(computeRR('$100', '$95', '$115')).toBe(3);
  });

  it('returns undefined when any input is missing or invalid', () => {
    expect(computeRR(undefined, 95, 115)).toBeUndefined();
    expect(computeRR(100, undefined, 115)).toBeUndefined();
    expect(computeRR(100, 95, undefined)).toBeUndefined();
    expect(computeRR(100, 'NaN', 115)).toBeUndefined();
  });

  it('returns undefined when entry <= stop (risk undefined)', () => {
    expect(computeRR(100, 100, 110)).toBeUndefined();
    expect(computeRR(100, 105, 110)).toBeUndefined();
  });

  it('returns negative ratio when target sits below entry', () => {
    expect(computeRR(100, 95, 98)).toBe(-0.4);
  });
});

describe('classifyRrGate', () => {
  it('classifies ratios against the documented thresholds', () => {
    expect(classifyRrGate(undefined)).toBe('unknown');
    expect(classifyRrGate(null)).toBe('unknown');
    expect(classifyRrGate(0.5)).toBe('block');
    expect(classifyRrGate(RR_BLOCK_THRESHOLD - 0.01)).toBe('block');
    expect(classifyRrGate(RR_BLOCK_THRESHOLD)).toBe('warn');
    expect(classifyRrGate(1.5)).toBe('warn');
    expect(classifyRrGate(RR_WARN_THRESHOLD)).toBe('ok');
    expect(classifyRrGate(3.5)).toBe('ok');
  });
});

describe('computePositionShares', () => {
  it('computes floor((account * pct/100) / (entry - stop))', () => {
    expect(
      computePositionShares(100_000, ACCOUNT_RISK_PCT_DEFAULT, 100, 95),
    ).toBe(100);
    expect(computePositionShares(10_000, 0.5, 100, 96.8)).toBe(15);
  });

  it('returns undefined on bad inputs', () => {
    expect(computePositionShares(undefined, 0.5, 100, 95)).toBeUndefined();
    expect(computePositionShares(0, 0.5, 100, 95)).toBeUndefined();
    expect(computePositionShares(10_000, 0, 100, 95)).toBeUndefined();
    expect(computePositionShares(10_000, 0.5, 100, 100)).toBeUndefined();
    expect(computePositionShares(10_000, 0.5, 'abc', 95)).toBeUndefined();
  });
});
