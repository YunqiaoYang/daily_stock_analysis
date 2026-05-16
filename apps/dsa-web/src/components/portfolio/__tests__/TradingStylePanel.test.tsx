/**
 * P1-C — TradingStylePanel unit coverage.
 */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TradingStylePanel } from '../TradingStylePanel';
import type {
  TradingStyleProfile,
  TradingStyleSnapshot,
} from '../../../api/tradingStyle';

const getLatestMock = vi.fn();
const listSnapshotsMock = vi.fn();

vi.mock('../../../api/tradingStyle', () => ({
  tradingStyleApi: {
    getLatest: (...args: unknown[]) => getLatestMock(...args),
    listSnapshots: (...args: unknown[]) => listSnapshotsMock(...args),
  },
}));

// recharts requires DOM measurement APIs that JSDOM doesn't ship; the
// panel test focuses on the metric cards, not chart pixels.
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  AreaChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Area: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
}));

const profile: TradingStyleProfile = {
  accountId: 1,
  snapshotDate: '2026-05-16',
  sampleWindowDays: null,
  totalTradesConsidered: 13,
  dispositionRatio: { value: 1.5, sampleSize: 8, confidence: 'ok' },
  holdAsymmetry: { value: null, sampleSize: 2, confidence: 'low_sample', notes: '<5 closed lots' },
  fomoScore: { value: 0.308, sampleSize: 13, confidence: 'ok' },
  planAdherence: { value: 0.72, sampleSize: 9, confidence: 'ok' },
  revengeGapHours: { value: null, sampleSize: 0, confidence: 'no_data' },
  concentrationHerfindahl: { value: 0.376, sampleSize: 1, confidence: 'ok' },
  sizingDispersion: { value: 2.055, sampleSize: 13, confidence: 'ok' },
  summary: 'FOMO 倾向中等以上；仓位金额波动较大。',
  computedAt: '2026-05-16T20:00:00',
};

const snapshots: TradingStyleSnapshot[] = [
  {
    id: 2,
    snapshotDate: '2026-05-15',
    sampleWindowDays: null,
    totalTradesConsidered: 12,
    summary: '',
    profile: { ...profile, snapshotDate: '2026-05-15', fomoScore: { value: 0.28, sampleSize: 12, confidence: 'ok' } },
  },
  {
    id: 1,
    snapshotDate: '2026-05-01',
    sampleWindowDays: null,
    totalTradesConsidered: 10,
    summary: '',
    profile: { ...profile, snapshotDate: '2026-05-01', fomoScore: { value: 0.20, sampleSize: 10, confidence: 'ok' } },
  },
];

describe('TradingStylePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders all seven metric tiles with their values when the API returns a full profile', async () => {
    getLatestMock.mockResolvedValueOnce(profile);
    listSnapshotsMock.mockResolvedValueOnce(snapshots);

    render(<TradingStylePanel accountId={1} />);

    await waitFor(() => {
      expect(screen.queryByTestId('trading-style-loading')).not.toBeInTheDocument();
    });

    // Header summary line
    expect(screen.getByText(/基于 13 笔历史交易/)).toBeInTheDocument();
    expect(screen.getByText(/FOMO 倾向中等以上/)).toBeInTheDocument();

    // Seven tiles
    expect(screen.getByTestId('style-metric-dispositionRatio')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-holdAsymmetry')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-fomoScore')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-planAdherence')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-revengeGapHours')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-concentrationHerfindahl')).toBeInTheDocument();
    expect(screen.getByTestId('style-metric-sizingDispersion')).toBeInTheDocument();

    // Value formatting
    expect(screen.getByTestId('style-metric-value-dispositionRatio')).toHaveTextContent('1.500');
    expect(screen.getByTestId('style-metric-value-fomoScore')).toHaveTextContent('30.8%');
    expect(screen.getByTestId('style-metric-value-planAdherence')).toHaveTextContent('72.0%');

    // null values render as em-dash, not NaN or "null"
    expect(screen.getByTestId('style-metric-value-holdAsymmetry')).toHaveTextContent('—');
    expect(screen.getByTestId('style-metric-value-revengeGapHours')).toHaveTextContent('—');
  });

  it('exposes confidence badges that match each metric state', async () => {
    getLatestMock.mockResolvedValueOnce(profile);
    listSnapshotsMock.mockResolvedValueOnce([]);

    render(<TradingStylePanel accountId={1} />);

    await waitFor(() => {
      expect(screen.queryByTestId('trading-style-loading')).not.toBeInTheDocument();
    });

    // Low-sample metric surfaces the warning badge text.
    const low = screen.getByTestId('style-metric-holdAsymmetry');
    expect(low).toHaveTextContent('样本不足');

    const noData = screen.getByTestId('style-metric-revengeGapHours');
    expect(noData).toHaveTextContent('无数据');
  });

  it('renders an empty state when the API reports zero historical trades', async () => {
    getLatestMock.mockResolvedValueOnce({
      ...profile,
      totalTradesConsidered: 0,
    });
    listSnapshotsMock.mockResolvedValueOnce([]);

    render(<TradingStylePanel accountId={1} />);

    expect(await screen.findByText(/还没有可分析的交易记录/)).toBeInTheDocument();
    expect(screen.queryByTestId('style-metric-fomoScore')).not.toBeInTheDocument();
  });

  it('surfaces a warning alert when the API call fails', async () => {
    getLatestMock.mockRejectedValueOnce(new Error('500 boom'));
    listSnapshotsMock.mockResolvedValueOnce([]);

    render(<TradingStylePanel accountId={1} />);

    expect(await screen.findByText('交易风格指标获取失败')).toBeInTheDocument();
    expect(screen.queryByTestId('style-metric-fomoScore')).not.toBeInTheDocument();
  });

  it('renders a sparkline only for metrics with at least two non-null history points', async () => {
    getLatestMock.mockResolvedValueOnce(profile);
    listSnapshotsMock.mockResolvedValueOnce(snapshots);

    render(<TradingStylePanel accountId={1} />);

    await waitFor(() => {
      expect(screen.queryByTestId('trading-style-loading')).not.toBeInTheDocument();
    });

    // fomoScore has three points across profile + 2 snapshots → sparkline visible
    expect(screen.getByTestId('style-sparkline-fomoScore')).toBeInTheDocument();
    // holdAsymmetry is null in profile and not present in snapshots → no spark
    expect(screen.queryByTestId('style-sparkline-holdAsymmetry')).not.toBeInTheDocument();
  });

  it('re-fetches when the accountId prop changes', async () => {
    getLatestMock.mockResolvedValue(profile);
    listSnapshotsMock.mockResolvedValue([]);

    const { rerender } = render(<TradingStylePanel accountId={1} />);
    await waitFor(() => expect(getLatestMock).toHaveBeenCalledTimes(1));
    expect(getLatestMock).toHaveBeenLastCalledWith({ accountId: 1 });

    rerender(<TradingStylePanel accountId={2} />);
    await waitFor(() => expect(getLatestMock).toHaveBeenCalledTimes(2));
    expect(getLatestMock).toHaveBeenLastCalledWith({ accountId: 2 });
  });
});
