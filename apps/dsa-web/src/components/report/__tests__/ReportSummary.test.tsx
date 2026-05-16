import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ReportSummary } from '../ReportSummary';
import type { AnalysisReport, TraderReviewSection } from '../../../types/analysis';

// Stub the news/details fetchers that the child sections invoke on mount —
// the integration check is purely about traderReview wiring, not network.
vi.mock('../../../api/history', () => ({
  historyApi: {
    getNews: vi.fn().mockResolvedValue({ total: 0, items: [] }),
  },
}));

vi.mock('../ReportDetails', () => ({
  ReportDetails: () => <div data-testid="report-details-stub" />,
}));

function buildReport(traderReview?: TraderReviewSection): AnalysisReport {
  return {
    meta: {
      queryId: 'q1',
      stockCode: '600519',
      stockName: '贵州茅台',
      reportType: 'detailed',
      reportLanguage: 'zh',
      createdAt: '2026-05-16T22:00:00',
    },
    summary: {
      analysisSummary: '基本面稳健',
      operationAdvice: '持有',
      trendPrediction: '看多',
      sentimentScore: 70,
    },
    strategy: {
      idealBuy: '1800.00',
      stopLoss: '1700.00',
    },
    traderReview,
  };
}

describe('ReportSummary — Senior Trader Persona wiring (P1-A)', () => {
  it('renders the TraderReviewCard when API returns trader_review section', () => {
    const section: TraderReviewSection = {
      review: {
        verdictOneLine: '整体偏多但仓位偏激进',
        dissent: '我不同意你继续追高 MU',
      },
      validation: { isValid: true, violations: [] },
      coolDownRequired: false,
    };

    render(<ReportSummary data={buildReport(section)} />);

    expect(screen.getByTestId('trader-review-card')).toBeInTheDocument();
    expect(screen.getByText('整体偏多但仓位偏激进')).toBeInTheDocument();
    expect(screen.getByText('我不同意你继续追高 MU')).toBeInTheDocument();
  });

  it('omits the TraderReviewCard when API returns no trader_review (legacy report)', () => {
    render(<ReportSummary data={buildReport(undefined)} />);
    expect(screen.queryByTestId('trader-review-card')).not.toBeInTheDocument();
  });

  it('surfaces the cool-down banner when API flags coolDownRequired', () => {
    const section: TraderReviewSection = {
      review: { verdictOneLine: '暂停开新仓' },
      coolDownRequired: true,
    };

    render(<ReportSummary data={buildReport(section)} />);
    expect(screen.getByTestId('trader-cool-down-badge')).toBeInTheDocument();
  });
});
