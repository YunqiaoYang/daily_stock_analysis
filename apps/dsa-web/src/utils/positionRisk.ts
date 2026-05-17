/**
 * P0-2 (M6) — pure helpers that derive position-level risk metrics
 * from the latest analysis report attached to a `PortfolioPositionItem`.
 *
 * Three numeric outputs:
 *   - distanceToStopPct  : (currentPrice - stopLoss) / currentPrice * 100
 *   - distanceToTargetPct: (takeProfit - currentPrice) / currentPrice * 100
 *   - riskRewardRatio    : (takeProfit - currentPrice) / (currentPrice - stopLoss)
 *
 * All helpers return `null` when the inputs are missing or the math
 * would divide by zero — the position table renders "—" for `null` so
 * a row without a recent analysis stays informative.
 */

import type { PortfolioPositionItem } from '../types/portfolio';

type PriceFields = Pick<
  PortfolioPositionItem,
  'lastPrice' | 'lastPriceBase' | 'stopLoss' | 'takeProfit'
>;

const EPS = 1e-9;

/** Pick the most reliable price for risk math. Prefer the FX-converted
 * base-currency price (the analysis levels are stored in the same
 * currency) but fall back to the raw last_price when it is missing.
 */
function _currentPrice(row: PriceFields): number | null {
  const base = row.lastPriceBase;
  if (typeof base === 'number' && Number.isFinite(base) && base > 0) return base;
  const raw = row.lastPrice;
  if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) return raw;
  return null;
}

export function computeDistanceToStop(row: PriceFields): number | null {
  const price = _currentPrice(row);
  const stop = row.stopLoss;
  if (price === null) return null;
  if (typeof stop !== 'number' || !Number.isFinite(stop)) return null;
  return ((price - stop) / price) * 100;
}

export function computeDistanceToTarget(row: PriceFields): number | null {
  const price = _currentPrice(row);
  const target = row.takeProfit;
  if (price === null) return null;
  if (typeof target !== 'number' || !Number.isFinite(target)) return null;
  return ((target - price) / price) * 100;
}

export function computeRiskReward(row: PriceFields): number | null {
  const price = _currentPrice(row);
  const stop = row.stopLoss;
  const target = row.takeProfit;
  if (price === null) return null;
  if (typeof stop !== 'number' || !Number.isFinite(stop)) return null;
  if (typeof target !== 'number' || !Number.isFinite(target)) return null;
  const risk = price - stop;
  if (Math.abs(risk) < EPS) return null;
  const reward = target - price;
  return reward / risk;
}

export type RiskCellMode = 'stop' | 'target' | 'rr';

/** Map a numeric metric to a Tailwind-friendly tone class so the cell
 * background / text colour matches the M6 spec colour table. Returns
 * an empty string for null so callers can apply a neutral palette.
 */
export function riskCellClass(value: number | null, mode: RiskCellMode): string {
  if (value === null || !Number.isFinite(value)) return '';

  if (mode === 'stop') {
    if (value < 3) return 'text-red-500';
    if (value < 7) return 'text-orange-400';
    return 'text-slate-400';
  }
  if (mode === 'target') {
    if (value > 30) return 'text-emerald-400';
    if (value > 10) return '';
    return 'text-slate-400';
  }
  // mode === 'rr'
  if (value < 1.5) return 'text-amber-400';
  if (value < 2.5) return '';
  return 'text-emerald-400';
}
