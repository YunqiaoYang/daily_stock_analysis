import apiClient from './index';
import { toCamelCase } from './utils';
import type { ScreenerRunRequest, ScreenerRunResponse } from '../types/screener';
import type { OperationTaskAccepted } from '../types/taskManager';

function toRequestPayload(data: ScreenerRunRequest) {
  return {
    strategy: data.strategy,
    market: data.market,
    universe_type: data.universeType,
    codes: data.codes ?? [],
    watchlist_group: data.watchlistGroup || undefined,
    candidate_limit: data.candidateLimit ?? 30,
    result_limit: data.resultLimit ?? 10,
    include_news: data.includeNews ?? true,
    news_top_k: data.newsTopK ?? 8,
    news_per_stock: data.newsPerStock ?? 3,
    async_mode: data.asyncMode ?? false,
  };
}

export const screenerApi = {
  async run(data: ScreenerRunRequest): Promise<ScreenerRunResponse | OperationTaskAccepted> {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/screener/run',
      toRequestPayload(data),
    );
    return toCamelCase<ScreenerRunResponse>(response.data);
  },
};
