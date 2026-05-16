/**
 * P1-B — verify HomePage honors the ?historyId=<id> URL param so that
 * jumping from PortfolioPage opens the linked analysis report. The param
 * must be consumed exactly once and stripped from the URL afterwards.
 */
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { historyApi } from '../../api/history';
import { useStockPoolStore } from '../../stores';
import HomePage from '../HomePage';

const navigateMock = vi.fn();
const setSearchParamsMock = vi.fn();
const selectHistoryItemSpy = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => navigateMock,
    useSearchParams: () => [mockSearchParams, setSearchParamsMock] as const,
  };
});

vi.mock('../../api/history', () => ({
  historyApi: {
    getList: vi.fn().mockResolvedValue({
      total: 0, page: 1, limit: 20, items: [],
    }),
    getDetail: vi.fn().mockResolvedValue(null),
    deleteRecords: vi.fn(),
    getNews: vi.fn().mockResolvedValue({ total: 0, items: [] }),
    getMarkdown: vi.fn().mockResolvedValue('# report'),
  },
}));

vi.mock('../../hooks/useTaskStream', () => ({
  useTaskStream: vi.fn(),
}));

describe('HomePage — historyId URL param (P1-B)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigateMock.mockReset();
    setSearchParamsMock.mockReset();
    selectHistoryItemSpy.mockReset();
    useStockPoolStore.getState().resetDashboardState();
    // Replace the store's selectHistoryItem with a spy so we observe the
    // call without going through the real fetch path.
    useStockPoolStore.setState({ selectHistoryItem: selectHistoryItemSpy });
  });

  it('opens the linked analysis when historyId param is present', async () => {
    mockSearchParams = new URLSearchParams('historyId=42');

    render(
      <MemoryRouter initialEntries={['/?historyId=42']}>
        <HomePage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(selectHistoryItemSpy).toHaveBeenCalledWith(42);
    });
    // The param is consumed and the URL is cleaned up so a reload does
    // not reopen the report.
    expect(setSearchParamsMock).toHaveBeenCalled();
    const updatedParams = setSearchParamsMock.mock.calls[0][0] as URLSearchParams;
    expect(updatedParams.has('historyId')).toBe(false);
  });

  it('ignores a non-numeric historyId without throwing', async () => {
    mockSearchParams = new URLSearchParams('historyId=not-a-number');

    render(
      <MemoryRouter initialEntries={['/?historyId=not-a-number']}>
        <HomePage />
      </MemoryRouter>,
    );

    // Give the effect a tick to run.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(selectHistoryItemSpy).not.toHaveBeenCalled();
    expect(setSearchParamsMock).not.toHaveBeenCalled();
  });

  it('does nothing when historyId param is absent', async () => {
    mockSearchParams = new URLSearchParams();

    render(
      <MemoryRouter initialEntries={['/']}>
        <HomePage />
      </MemoryRouter>,
    );

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(selectHistoryItemSpy).not.toHaveBeenCalled();
    expect(historyApi.getDetail).not.toHaveBeenCalled();
  });
});
