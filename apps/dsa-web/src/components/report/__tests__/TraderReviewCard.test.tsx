import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { TraderReviewCard } from '../TraderReviewCard';
import type { TraderReviewSection } from '../../../types/analysis';

const fullSection = (): TraderReviewSection => ({
  review: {
    verdictOneLine: '整体偏多头但需消化',
    currentPortfolioReview: '持仓集中在科技股。',
    perStockReviews: [
      { code: 'MU', review: 'MU 短期承压', agreementLevel: 'neutral' },
      { code: 'NVDA', review: 'NVDA 高位风险', agreementLevel: 'dissent' },
    ],
    recentTradesReview: [
      { tradeId: 9, comment: 'AMD 买点贴近', label: 'good' },
      { tradeId: 12, comment: 'HK01810 缺分析', label: 'bad' },
    ],
    styleSummaryThisPeriod: 'FOMO 偏高',
    advice: '定预算上限',
    dissent: '我不同意港股不分析就买',
    coolDownMode: false,
  },
  validation: { isValid: false, violations: ['某条 trade_id 不存在'] },
  coolDownRequired: false,
});

describe('TraderReviewCard', () => {
  it('renders nothing when section is undefined', () => {
    const { container } = render(<TraderReviewCard section={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing when review payload is empty', () => {
    const { container } = render(
      <TraderReviewCard section={{ review: {} }} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('renders all sections for a complete review', () => {
    render(<TraderReviewCard section={fullSection()} />);
    expect(screen.getByTestId('trader-review-card')).toBeInTheDocument();
    expect(screen.getByText('资深交易员锐评')).toBeInTheDocument();
    expect(screen.getByText('整体偏多头但需消化')).toBeInTheDocument();
    expect(screen.getByText('持仓集中在科技股。')).toBeInTheDocument();
    expect(screen.getByText('FOMO 偏高')).toBeInTheDocument();
    expect(screen.getByText('定预算上限')).toBeInTheDocument();
    expect(screen.getByText('我不同意港股不分析就买')).toBeInTheDocument();
    expect(screen.getByTestId('trader-stock-MU')).toBeInTheDocument();
    expect(screen.getByTestId('trader-stock-NVDA')).toBeInTheDocument();
    expect(screen.getByTestId('trader-trade-9')).toBeInTheDocument();
    expect(screen.getByTestId('trader-trade-12')).toBeInTheDocument();
  });

  it('shows cool-down banner when required', () => {
    const section = fullSection();
    section.coolDownRequired = true;
    render(<TraderReviewCard section={section} />);
    expect(screen.getByTestId('trader-cool-down-badge')).toBeInTheDocument();
    expect(
      screen.getByText(/最近一次亏损落地未满 24 小时/),
    ).toBeInTheDocument();
  });

  it('hides placeholder fields', () => {
    const section = fullSection();
    section.review.advice = '待补充';
    section.review.dissent = '';
    section.review.currentPortfolioReview = '未知';
    render(<TraderReviewCard section={section} />);
    expect(screen.queryByText('建议')).not.toBeInTheDocument();
    expect(screen.queryByText(/我不同意/)).not.toBeInTheDocument();
    expect(screen.queryByText('当前持仓')).not.toBeInTheDocument();
    // verdict + style + per-stock still rendered
    expect(screen.getByText('整体偏多头但需消化')).toBeInTheDocument();
  });

  it('emits a violations details panel when validation flagged issues', () => {
    render(<TraderReviewCard section={fullSection()} />);
    expect(screen.getByText('校验日志')).toBeInTheDocument();
    expect(screen.getByText('某条 trade_id 不存在')).toBeInTheDocument();
  });

  it('hides agreement reviews flagged as placeholder', () => {
    const section = fullSection();
    section.review.perStockReviews = [
      { code: 'X', review: '待补充', agreementLevel: 'neutral' },
    ];
    section.review.recentTradesReview = [];
    render(<TraderReviewCard section={section} />);
    expect(screen.queryByTestId('trader-stock-X')).not.toBeInTheDocument();
  });

  // P2-1 — colour-coded tone rails per agreement / label.
  it('stamps a data-tone attribute per agreement level and trade label', () => {
    render(<TraderReviewCard section={fullSection()} />);

    const muRow = screen.getByTestId('trader-stock-MU');
    expect(muRow.getAttribute('data-tone')).toBe('neutral');
    const nvdaRow = screen.getByTestId('trader-stock-NVDA');
    expect(nvdaRow.getAttribute('data-tone')).toBe('dissent');

    const goodTrade = screen.getByTestId('trader-trade-9');
    expect(goodTrade.getAttribute('data-tone')).toBe('good');
    const badTrade = screen.getByTestId('trader-trade-12');
    expect(badTrade.getAttribute('data-tone')).toBe('bad');
  });

  it('surfaces a Chinese agreement/label hint next to each row', () => {
    render(<TraderReviewCard section={fullSection()} />);
    // Multiple rows may share "中立"; we only assert at least one exists
    // alongside the deterministic "异议" / "可取" / "失误" labels.
    expect(screen.getAllByText('中立').length).toBeGreaterThan(0);
    expect(screen.getByText('异议')).toBeInTheDocument();
    expect(screen.getByText('可取')).toBeInTheDocument();
    expect(screen.getByText('失误')).toBeInTheDocument();
  });
});
