/**
 * P1-C — Senior Trader Persona M2: trading-style metrics API client.
 *
 * Backend computes seven deterministic style indicators (apps' "trading
 * fingerprint") from portfolio_trades and exposes them at
 * /api/v1/portfolio/style/latest and /style/snapshots. The frontend uses
 * them for the new TradingStylePanel on PortfolioPage.
 *
 * Shape mirrors TradingStyleProfile.to_dict() in
 * src/services/trading_style_service.py — anything new added there must
 * be reflected here.
 */
import apiClient from './index';
import { toCamelCase } from './utils';

/** Confidence label emitted by the backend per metric. */
export type StyleMetricConfidence = 'ok' | 'low_sample' | 'no_data';

export interface StyleMetricValue {
  value: number | null;
  sampleSize: number;
  confidence: StyleMetricConfidence;
  notes?: string | null;
}

export interface TradingStyleProfile {
  accountId: number;
  snapshotDate: string;
  sampleWindowDays: number | null;
  totalTradesConsidered: number;
  dispositionRatio: StyleMetricValue;
  holdAsymmetry: StyleMetricValue;
  fomoScore: StyleMetricValue;
  planAdherence: StyleMetricValue;
  revengeGapHours: StyleMetricValue;
  concentrationHerfindahl: StyleMetricValue;
  sizingDispersion: StyleMetricValue;
  summary: string;
  computedAt: string;
}

export interface TradingStyleSnapshot {
  id: number;
  snapshotDate: string;
  sampleWindowDays: number | null;
  totalTradesConsidered: number;
  summary: string;
  profile: TradingStyleProfile | null;
}

export interface ListSnapshotsResponse {
  items: TradingStyleSnapshot[];
}

interface GetLatestQuery {
  accountId: number;
  sinceDays?: number;
  persist?: boolean;
}

interface ListSnapshotsQuery {
  accountId: number;
  limit?: number;
}

export const tradingStyleApi = {
  async getLatest(query: GetLatestQuery): Promise<TradingStyleProfile> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/portfolio/style/latest',
      {
        params: {
          account_id: query.accountId,
          since_days: query.sinceDays,
          persist: query.persist ?? false,
        },
      },
    );
    return toCamelCase<TradingStyleProfile>(response.data);
  },

  async listSnapshots(query: ListSnapshotsQuery): Promise<TradingStyleSnapshot[]> {
    const response = await apiClient.get<unknown>(
      '/api/v1/portfolio/style/snapshots',
      {
        params: {
          account_id: query.accountId,
          limit: query.limit ?? 20,
        },
      },
    );
    // Backend returns a bare list; camelcase-keys (deep:true) walks
    // arrays too. Defensive wrap so a future {items: [...]} shape does
    // not break the caller.
    const raw = response.data;
    if (Array.isArray(raw)) {
      return toCamelCase<TradingStyleSnapshot[]>(raw);
    }
    if (raw && typeof raw === 'object' && Array.isArray((raw as { items?: unknown }).items)) {
      return toCamelCase<TradingStyleSnapshot[]>((raw as { items: unknown[] }).items);
    }
    return [];
  },
};
