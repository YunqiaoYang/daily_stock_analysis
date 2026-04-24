import type {
  ScreenerItem,
  ScreenerMetrics,
  ScreenerNewsItem,
  ScreenerRunResponse,
  ScreenerSummary,
  ScreenerUniverseSummary,
} from '../types/screener';

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function toStringValue(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function toNumberValue(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function toStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter(Boolean);
}

function toStringRecord(value: unknown): Record<string, string> {
  if (!isRecord(value)) {
    return {};
  }
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, String(item ?? '')]),
  );
}

function normalizeMetrics(value: unknown): ScreenerMetrics {
  if (!isRecord(value)) {
    return {};
  }
  return value as ScreenerMetrics;
}

function normalizeNewsItem(value: unknown): ScreenerNewsItem | null {
  if (!isRecord(value)) {
    return null;
  }
  return {
    title: toStringValue(value.title),
    source: toStringValue(value.source),
    url: toStringValue(value.url),
    publishedDate: toStringValue(value.publishedDate),
    snippet: toStringValue(value.snippet),
  };
}

function normalizeItem(value: unknown, fallbackRank: number): ScreenerItem | null {
  if (!isRecord(value)) {
    return null;
  }

  const stockCode = toStringValue(value.stockCode);
  if (!stockCode) {
    return null;
  }

  return {
    rank: toNumberValue(value.rank, fallbackRank),
    stockCode,
    stockName: toStringValue(value.stockName, stockCode),
    market: toStringValue(value.market, '--'),
    strategy: toStringValue(value.strategy),
    signal: toStringValue(value.signal, 'WATCH'),
    dataScore: toNumberValue(value.dataScore),
    newsScore: toNumberValue(value.newsScore),
    totalScore: toNumberValue(value.totalScore),
    tags: toStringArray(value.tags),
    rationale: toStringArray(value.rationale),
    risks: toStringArray(value.risks),
    coverage: toStringRecord(value.coverage),
    metrics: normalizeMetrics(value.metrics),
    newsSupport: Array.isArray(value.newsSupport)
      ? value.newsSupport
        .map((item) => normalizeNewsItem(item))
        .filter((item): item is ScreenerNewsItem => Boolean(item))
      : [],
  };
}

function normalizeUniverse(value: unknown): ScreenerUniverseSummary | null {
  if (!isRecord(value)) {
    return null;
  }
  return {
    requestedType: toStringValue(value.requestedType, 'unknown'),
    resolvedType: toStringValue(value.resolvedType, 'unknown'),
    poolSize: toNumberValue(value.poolSize),
    message: toStringValue(value.message),
    watchlistGroup: typeof value.watchlistGroup === 'string' ? value.watchlistGroup : null,
  };
}

function normalizeSummary(value: unknown): ScreenerSummary | null {
  if (!isRecord(value)) {
    return null;
  }
  return {
    evaluatedCount: toNumberValue(value.evaluatedCount),
    returnedCount: toNumberValue(value.returnedCount),
    includeNews: typeof value.includeNews === 'boolean' ? value.includeNews : false,
    newsEnrichedCount: toNumberValue(value.newsEnrichedCount),
    marketBreakdown: isRecord(value.marketBreakdown)
      ? Object.fromEntries(
        Object.entries(value.marketBreakdown).map(([key, item]) => [key, toNumberValue(item)]),
      )
      : {},
  };
}

export function normalizeScreenerRunResponse(value: unknown): ScreenerRunResponse | null {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    return null;
  }

  const universe = normalizeUniverse(value.universe);
  const summary = normalizeSummary(value.summary);
  if (!universe || !summary) {
    return null;
  }

  return {
    strategy: toStringValue(value.strategy),
    strategyDescription: toStringValue(value.strategyDescription),
    market: toStringValue(value.market),
    generatedAt: toStringValue(value.generatedAt),
    universe,
    summary,
    items: value.items
      .map((item, index) => normalizeItem(item, index + 1))
      .filter((item): item is ScreenerItem => Boolean(item)),
  };
}
