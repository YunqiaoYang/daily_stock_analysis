export type ScreenerStrategy =
  | 'ultra_short'
  | 'short_term'
  | 'long_term'
  | 'hot_theme'
  | 'popular'
  | 'undervalued';

export type ScreenerMarket = 'cn' | 'hk' | 'us' | 'all';

export type ScreenerUniverseType = 'custom' | 'watchlist' | 'stock_list' | 'local_history';

export type ScreenerSignal = 'STRONG_BUY' | 'BUY' | 'WATCH' | 'AVOID' | 'HIGH_RISK' | string;

export interface ScreenerRunRequest {
  strategy: ScreenerStrategy;
  market: ScreenerMarket;
  universeType: ScreenerUniverseType;
  codes?: string[];
  watchlistGroup?: string;
  candidateLimit?: number;
  resultLimit?: number;
  includeNews?: boolean;
  newsTopK?: number;
  newsPerStock?: number;
  asyncMode?: boolean;
}

export interface ScreenerUniverseSummary {
  requestedType: string;
  resolvedType: string;
  poolSize: number;
  message: string;
  watchlistGroup?: string | null;
}

export interface ScreenerSummary {
  evaluatedCount: number;
  returnedCount: number;
  includeNews: boolean;
  newsEnrichedCount: number;
  marketBreakdown: Record<string, number>;
}

export interface ScreenerNewsItem {
  title?: string | null;
  source?: string | null;
  url?: string | null;
  publishedDate?: string | null;
  snippet?: string | null;
}

export interface ScreenerMetrics {
  currentPrice?: number | null;
  changePct?: number | null;
  volumeRatio?: number | null;
  turnoverRate?: number | null;
  amplitude?: number | null;
  return5dPct?: number | null;
  return20dPct?: number | null;
  return60dPct?: number | null;
  distanceTo20dHighPct?: number | null;
  distanceTo52wHighPct?: number | null;
  distanceTo52wLowPct?: number | null;
  maGap5Pct?: number | null;
  maGap10Pct?: number | null;
  maGap20Pct?: number | null;
  atrRatio?: number | null;
  technicalSignalScore?: number | null;
  peRatio?: number | null;
  pbRatio?: number | null;
  dividendYieldPct?: number | null;
  revenueYoy?: number | null;
  netProfitYoy?: number | null;
  roe?: number | null;
  mainNetInflow?: number | null;
  dragonTiger?: number | null;
}

export interface ScreenerItem {
  rank: number;
  stockCode: string;
  stockName: string;
  market: string;
  strategy: string;
  signal: ScreenerSignal;
  dataScore: number;
  newsScore: number;
  totalScore: number;
  tags: string[];
  rationale: string[];
  risks: string[];
  coverage: Record<string, string>;
  metrics: ScreenerMetrics;
  newsSupport: ScreenerNewsItem[];
}

export interface ScreenerRunResponse {
  strategy: string;
  strategyDescription: string;
  market: string;
  generatedAt: string;
  universe: ScreenerUniverseSummary;
  summary: ScreenerSummary;
  items: ScreenerItem[];
}
