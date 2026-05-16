/**
 * P2-2 — pure tone derivation for trading-style metric tiles. Kept in
 * its own module so react-refresh can keep TradingStylePanel hot-
 * reloading while still letting tests import the helper.
 */
import type { StyleMetricValue } from '../../api/tradingStyle';

export type MetricDirection = 'higher_better' | 'lower_better' | 'neutral';
export type MetricTone = 'good' | 'caution' | 'bad' | 'neutral';

export interface ToneDescriptor {
  direction: MetricDirection;
  thresholds?: { good: number; caution: number };
}

/**
 * Derive a tone for a metric value from its descriptor + confidence.
 * Low-sample / no-data / neutral-direction metrics never bias to
 * good/bad so the user is not misled by tiny sample swings.
 */
export function deriveMetricTone(
  metric: StyleMetricValue,
  descriptor: ToneDescriptor,
): MetricTone {
  if (
    metric.value === null
    || metric.value === undefined
    || Number.isNaN(metric.value)
    || metric.confidence !== 'ok'
    || descriptor.direction === 'neutral'
    || !descriptor.thresholds
  ) {
    return 'neutral';
  }
  const { good, caution } = descriptor.thresholds;
  if (descriptor.direction === 'higher_better') {
    if (metric.value >= good) return 'good';
    if (metric.value >= caution) return 'caution';
    return 'bad';
  }
  // lower_better
  if (metric.value <= good) return 'good';
  if (metric.value <= caution) return 'caution';
  return 'bad';
}
