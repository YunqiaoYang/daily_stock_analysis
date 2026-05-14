import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketSentimentIndicator } from '../MarketSentimentIndicator';
import { sentimentApi } from '../../../api/sentiment';

vi.mock('../../../api/sentiment', () => ({
  sentimentApi: {
    getMarketSentiment: vi.fn(),
  },
}));

describe('MarketSentimentIndicator', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('maps backend sentiment enums to user-facing labels', async () => {
    vi.mocked(sentimentApi.getMarketSentiment).mockResolvedValue({
      market: 'us',
      available: true,
      temperature: 'risk_on',
      fearGreedScore: 72,
      breadthHealth: 'expanding',
      regime: 'trending_up',
      vixOrEquivalent: 14.5,
    });

    render(<MarketSentimentIndicator market="us" />);

    await waitFor(() => {
      expect(screen.getByText('风险偏好')).toBeInTheDocument();
    });
    expect(screen.getByText('↑')).toBeInTheDocument();
    expect(screen.getByText('趋势上行')).toBeInTheDocument();
    expect(screen.queryByText('risk_on')).not.toBeInTheDocument();
    expect(screen.queryByText('trending_up')).not.toBeInTheDocument();
  });
});
