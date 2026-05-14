import apiClient from './index';
import { toCamelCase } from './utils';
import type { MarketSentimentData } from '../types/analysis';

export const sentimentApi = {
  async getMarketSentiment(market: string = 'cn'): Promise<MarketSentimentData> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/sentiment', {
      params: { market },
    });
    return toCamelCase<MarketSentimentData>(response.data);
  },
};
