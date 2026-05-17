import { describe, expect, it } from 'vitest';

import {
  computeDistanceToStop,
  computeDistanceToTarget,
  computeRiskReward,
  riskCellClass,
} from '../positionRisk';

describe('positionRisk', () => {
  it('computes distance-to-stop using lastPriceBase when available', () => {
    const out = computeDistanceToStop({
      lastPrice: 100,
      lastPriceBase: 110,
      stopLoss: 99,
      takeProfit: 150,
    });
    expect(out).toBeCloseTo(((110 - 99) / 110) * 100, 4);
  });

  it('falls back to lastPrice when lastPriceBase is missing', () => {
    const out = computeDistanceToStop({
      lastPrice: 100,
      lastPriceBase: 0,
      stopLoss: 95,
      takeProfit: 120,
    });
    expect(out).toBeCloseTo(5, 4);
  });

  it('returns null when both stopLoss and takeProfit are missing', () => {
    const row = { lastPrice: 100, lastPriceBase: 100, stopLoss: null, takeProfit: null };
    expect(computeDistanceToStop(row)).toBeNull();
    expect(computeDistanceToTarget(row)).toBeNull();
    expect(computeRiskReward(row)).toBeNull();
  });

  it('returns null when current price is zero', () => {
    const row = { lastPrice: 0, lastPriceBase: 0, stopLoss: 90, takeProfit: 120 };
    expect(computeDistanceToStop(row)).toBeNull();
    expect(computeDistanceToTarget(row)).toBeNull();
    expect(computeRiskReward(row)).toBeNull();
  });

  it('returns null R:R when the risk denominator is zero', () => {
    const out = computeRiskReward({
      lastPrice: 100,
      lastPriceBase: 100,
      stopLoss: 100,
      takeProfit: 150,
    });
    expect(out).toBeNull();
  });

  it('returns a positive R:R when target > price > stop', () => {
    const out = computeRiskReward({
      lastPrice: 100,
      lastPriceBase: 100,
      stopLoss: 90,
      takeProfit: 130,
    });
    // reward = 30, risk = 10 → R:R = 3
    expect(out).toBeCloseTo(3, 4);
  });

  it('riskCellClass maps stop-distance < 3% to red, 3-7% to orange, ≥7% to muted', () => {
    expect(riskCellClass(2, 'stop')).toMatch(/red/);
    expect(riskCellClass(5, 'stop')).toMatch(/orange/);
    expect(riskCellClass(10, 'stop')).toMatch(/slate/);
  });

  it('riskCellClass maps target-distance >30% to green, 10-30% to neutral, <10% to muted', () => {
    expect(riskCellClass(35, 'target')).toMatch(/emerald/);
    expect(riskCellClass(20, 'target')).toBe('');
    expect(riskCellClass(5, 'target')).toMatch(/slate/);
  });

  it('riskCellClass maps rr <1.5 to amber, 1.5-2.5 neutral, ≥2.5 green', () => {
    expect(riskCellClass(1.0, 'rr')).toMatch(/amber/);
    expect(riskCellClass(2.0, 'rr')).toBe('');
    expect(riskCellClass(3.0, 'rr')).toMatch(/emerald/);
  });

  it('riskCellClass returns empty string for null', () => {
    expect(riskCellClass(null, 'stop')).toBe('');
    expect(riskCellClass(null, 'target')).toBe('');
    expect(riskCellClass(null, 'rr')).toBe('');
  });
});
