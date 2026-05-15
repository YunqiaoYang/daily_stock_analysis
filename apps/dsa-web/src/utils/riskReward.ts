/**
 * P0-3 R:R 守门 + 仓位股数前端工具.
 *
 * 与后端 src/services/signal_engine.py 中的 compute_rr_ratio /
 * compute_position_size_shares / classify_rr_gate 行为一致。
 */

export type RrGate = 'ok' | 'warn' | 'block' | 'unknown';

export const RR_BLOCK_THRESHOLD = 1.0;
export const RR_WARN_THRESHOLD = 2.0;
export const ACCOUNT_RISK_PCT_DEFAULT = 0.5;

const toFiniteNumber = (value: unknown): number | undefined => {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : undefined;
  }
  if (typeof value === 'string') {
    const trimmed = value.trim().replace(/[,%¥$]/g, '');
    if (!trimmed) return undefined;
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : undefined;
  }
  return undefined;
};

/**
 * Compute Risk:Reward ratio = (target - entry) / (entry - stop).
 *
 * Returns undefined when:
 * - any input is missing / non-numeric;
 * - entry <= stop (risk undefined).
 * When reward <= 0 (target at/below entry) the returned ratio may be ≤ 0
 * — useful for the classifier to flag as 'block'.
 */
export const computeRR = (
  entry?: number | string | null,
  stopLoss?: number | string | null,
  takeProfit?: number | string | null,
): number | undefined => {
  const e = toFiniteNumber(entry);
  const s = toFiniteNumber(stopLoss);
  const t = toFiniteNumber(takeProfit);
  if (e === undefined || s === undefined || t === undefined) return undefined;
  const risk = e - s;
  if (risk <= 0) return undefined;
  const reward = t - e;
  return Number((reward / risk).toFixed(4));
};

/**
 * Compute suggested share count given an account size + risk budget.
 * shares = floor((account * pct/100) / (entry - stop))
 */
export const computePositionShares = (
  accountValue?: number | null,
  accountRiskPct: number = ACCOUNT_RISK_PCT_DEFAULT,
  entry?: number | string | null,
  stopLoss?: number | string | null,
): number | undefined => {
  if (!accountValue || accountValue <= 0) return undefined;
  if (!accountRiskPct || accountRiskPct <= 0) return undefined;
  const e = toFiniteNumber(entry);
  const s = toFiniteNumber(stopLoss);
  if (e === undefined || s === undefined) return undefined;
  const riskPerShare = e - s;
  if (riskPerShare <= 0) return undefined;
  const budget = accountValue * (accountRiskPct / 100);
  const shares = Math.floor(budget / riskPerShare);
  return shares > 0 ? shares : 0;
};

export const classifyRrGate = (rr: number | undefined | null): RrGate => {
  if (rr === undefined || rr === null || !Number.isFinite(rr)) return 'unknown';
  if (rr < RR_BLOCK_THRESHOLD) return 'block';
  if (rr < RR_WARN_THRESHOLD) return 'warn';
  return 'ok';
};
