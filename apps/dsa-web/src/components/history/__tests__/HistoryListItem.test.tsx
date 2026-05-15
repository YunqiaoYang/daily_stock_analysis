import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { HistoryListItem } from '../HistoryListItem';
import type { HistoryItem } from '../../../types/analysis';

const baseItem: HistoryItem = {
  id: 1,
  queryId: 'q-1',
  stockCode: 'AAPL',
  stockName: 'Apple',
  sentimentScore: 75,
  operationAdvice: '买入',
  createdAt: '2026-05-15T08:00:00Z',
};

const baseProps = {
  isViewing: false,
  isChecked: false,
  isDeleting: false,
  onToggleChecked: vi.fn(),
  onClick: vi.fn(),
};

describe('HistoryListItem', () => {
  it('renders sentiment badge for normal advice', () => {
    render(<HistoryListItem item={baseItem} {...baseProps} />);
    expect(screen.queryByTestId('history-llm-failure-badge')).not.toBeInTheDocument();
    expect(screen.getByText('买入 75')).toBeInTheDocument();
  });

  it('renders red failure badge when operationAdvice is a placeholder', () => {
    render(
      <HistoryListItem
        item={{ ...baseItem, operationAdvice: '待补充' }}
        {...baseProps}
      />,
    );
    expect(screen.getByTestId('history-llm-failure-badge')).toHaveTextContent(
      '决策未生成 · 请重跑',
    );
  });

  it('renders red failure badge when operationAdvice is empty', () => {
    render(
      <HistoryListItem
        item={{ ...baseItem, operationAdvice: '' }}
        {...baseProps}
      />,
    );
    expect(screen.getByTestId('history-llm-failure-badge')).toBeInTheDocument();
  });
});
