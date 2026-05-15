import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ReportStrategy } from '../ReportStrategy';

describe('ReportStrategy', () => {
  it('shows the R:R block badge when ratio < 1', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '100',
          stopLoss: '95',
          takeProfit: '103',
        }}
        language="zh"
      />,
    );
    const panel = screen.getByTestId('rr-panel');
    expect(panel.dataset.rrGate).toBe('block');
    expect(screen.getByTestId('rr-block-badge')).toBeInTheDocument();
    expect(screen.getByTestId('rr-ratio-value').textContent).toContain('0.60');
  });

  it('shows the R:R warn badge when ratio in [1.0, 2.0)', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '100',
          stopLoss: '95',
          takeProfit: '107',
        }}
        language="zh"
      />,
    );
    expect(screen.getByTestId('rr-panel').dataset.rrGate).toBe('warn');
    expect(screen.getByTestId('rr-warn-badge')).toBeInTheDocument();
    expect(screen.getByTestId('rr-ratio-value').textContent).toContain('1.40');
  });

  it('shows ok state and no warning when ratio >= 2', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '100',
          stopLoss: '95',
          takeProfit: '115',
        }}
        language="zh"
      />,
    );
    expect(screen.getByTestId('rr-panel').dataset.rrGate).toBe('ok');
    expect(screen.queryByTestId('rr-block-badge')).not.toBeInTheDocument();
    expect(screen.queryByTestId('rr-warn-badge')).not.toBeInTheDocument();
  });

  it('computes suggested shares from account input using account_risk_pct', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '100',
          stopLoss: '95',
          takeProfit: '115',
        }}
        language="zh"
      />,
    );
    const input = screen.getByTestId('rr-account-input') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '100000' } });
    // 100000 * 0.5% = 500; risk per share = 5 → 100 shares
    expect(screen.getByTestId('rr-shares-value').textContent).toBe('100');
  });

  it('shows red failure badge when any price field is a placeholder', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '178.20',
          secondaryBuy: '待补充',
          stopLoss: '171.80',
          takeProfit: '188.60',
        }}
        language="zh"
      />,
    );

    expect(screen.getByTestId('strategy-llm-failure-badge')).toHaveTextContent('决策未生成 · 请重跑');
  });

  it('does not show failure badge when all strategy fields look valid', () => {
    render(
      <ReportStrategy
        strategy={{
          idealBuy: '178.20',
          secondaryBuy: '175.00',
          stopLoss: '171.80',
          takeProfit: '188.60',
        }}
        language="zh"
      />,
    );

    expect(screen.queryByTestId('strategy-llm-failure-badge')).not.toBeInTheDocument();
  });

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
          decisionProcess: [
            '技术面：EMA8 上方承接，止损参考 EMA21。',
            '消息面：新品催化偏正面，但财报前控制仓位。',
          ],
          positionStrategy: {
            suggestedPosition: '建议仓位：3成',
            entryPlan: '回踩 EMA8 分批买入。',
            riskControl: '跌破 EMA21 严格止损。',
          },
          actionChecklist: [
            '✅ 均线多头排列',
            '⚠️ 量能需要继续放大',
          ],
        }}
        language="zh"
      />,
    );

    expect(screen.getByText('EMA8 附近承接')).toBeInTheDocument();
    expect(screen.getByText('EMA21 回踩确认')).toBeInTheDocument();
    expect(screen.getByText('跌破 EMA21 结构失效')).toBeInTheDocument();
    expect(screen.getByText('前高压力位附近分批止盈')).toBeInTheDocument();
    expect(screen.getByText('量价配合改善，优先等回踩而不是追高。')).toBeInTheDocument();
    expect(screen.getByText('技术面：EMA8 上方承接，止损参考 EMA21。')).toBeInTheDocument();
    expect(screen.getByText('消息面：新品催化偏正面，但财报前控制仓位。')).toBeInTheDocument();
    expect(screen.getByText('建议仓位：3成')).toBeInTheDocument();
    expect(screen.getByText('回踩 EMA8 分批买入。')).toBeInTheDocument();
    expect(screen.getByText('跌破 EMA21 严格止损。')).toBeInTheDocument();
    expect(screen.getByText('✅ 均线多头排列')).toBeInTheDocument();
    expect(screen.getByText('⚠️ 量能需要继续放大')).toBeInTheDocument();
  });
});
