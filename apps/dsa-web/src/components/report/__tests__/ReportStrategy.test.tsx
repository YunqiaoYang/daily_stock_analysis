import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ReportStrategy } from '../ReportStrategy';

describe('ReportStrategy', () => {
  it('renders action-point reasons and decision rationale', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '178.20',
          idealBuyReason: 'EMA8 附近承接',
          secondaryBuy: '175.00',
          secondaryBuyReason: 'EMA21 回踩确认',
          stopLoss: '171.80',
          stopLossReason: '跌破 EMA21 结构失效',
          takeProfit: '188.60',
          takeProfitReason: '前高压力位附近分批止盈',
          decisionReason: '量价配合改善，优先等回踩而不是追高。',
        }}
        language="zh"
      />,
    );

    expect(screen.getByText('EMA8 附近承接')).toBeInTheDocument();
    expect(screen.getByText('EMA21 回踩确认')).toBeInTheDocument();
    expect(screen.getByText('跌破 EMA21 结构失效')).toBeInTheDocument();
    expect(screen.getByText('前高压力位附近分批止盈')).toBeInTheDocument();
    expect(screen.getByText('量价配合改善，优先等回踩而不是追高。')).toBeInTheDocument();
  });
});
