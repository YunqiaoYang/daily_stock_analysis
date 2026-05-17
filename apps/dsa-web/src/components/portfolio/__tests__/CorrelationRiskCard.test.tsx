import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { CorrelationRiskCard } from '../CorrelationRiskCard';
import type { PortfolioCorrelationRiskResponse } from '../../../types/portfolio';

function basePayload(
  overrides: Partial<PortfolioCorrelationRiskResponse> = {},
): PortfolioCorrelationRiskResponse {
  return {
    asOf: '2026-05-15',
    accountId: 1,
    sampleDays: 60,
    var95Pct: 2.5,
    maxDrawdownPct: 6.8,
    topCorrelations: [],
    alerts: [],
    fxStale: false,
    ...overrides,
  };
}

describe('CorrelationRiskCard', () => {
  it('renders VaR + max drawdown when the snapshot has enough samples', async () => {
    const loader = vi.fn().mockResolvedValue(basePayload({ var95Pct: 4.2, maxDrawdownPct: 7.5 }));
    render(<CorrelationRiskCard accountId={1} loader={loader} />);

    await waitFor(() => expect(screen.getByTestId('correlation-risk-var')).toBeInTheDocument());
    expect(screen.getByTestId('correlation-risk-var')).toHaveTextContent('4.20%');
    expect(screen.getByTestId('correlation-risk-max-drawdown')).toHaveTextContent('7.50%');
  });

  it('flags VaR ≥ 5% in red', async () => {
    const loader = vi.fn().mockResolvedValue(basePayload({ var95Pct: 6.4 }));
    render(<CorrelationRiskCard accountId={1} loader={loader} />);

    await waitFor(() => expect(screen.getByTestId('correlation-risk-var')).toBeInTheDocument());
    const value = screen.getByTestId('correlation-risk-var');
    expect(value.className).toMatch(/red/);
    expect(value.textContent).toContain('高');
  });

  it('renders an em-dash when VaR is null and surfaces the alert message', async () => {
    const loader = vi.fn().mockResolvedValue(
      basePayload({
        sampleDays: 12,
        var95Pct: null,
        maxDrawdownPct: null,
        alerts: ['样本不足:12_lt_30'],
      }),
    );
    render(<CorrelationRiskCard accountId={1} loader={loader} />);

    await waitFor(() => expect(screen.getByTestId('correlation-risk-var')).toBeInTheDocument());
    expect(screen.getByTestId('correlation-risk-var').textContent).toContain('—');
    expect(screen.getByTestId('correlation-risk-max-drawdown').textContent).toBe('—');
    expect(screen.getByText(/样本不足/)).toBeInTheDocument();
  });

  it('does not crash when the loader rejects — shows a warning variant instead', async () => {
    const loader = vi.fn().mockRejectedValue(new Error('boom'));
    render(<CorrelationRiskCard accountId={1} loader={loader} />);

    await waitFor(() =>
      expect(screen.getByText('💥 组合风险预警 · 暂不可用')).toBeInTheDocument(),
    );
    expect(screen.getByText('boom')).toBeInTheDocument();
  });
});
