import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ScreenerPage from '../ScreenerPage';
import { useTaskManagerStore } from '../../stores/taskManagerStore';

const { mockRun, mockGetFutuStockList, mockGetOperationTask } = vi.hoisted(() => ({
  mockRun: vi.fn(),
  mockGetFutuStockList: vi.fn(),
  mockGetOperationTask: vi.fn(),
}));

vi.mock('../../api/screener', () => ({
  screenerApi: {
    run: mockRun,
  },
}));

vi.mock('../../api/stocks', () => ({
  stocksApi: {
    getFutuStockList: mockGetFutuStockList,
  },
}));

vi.mock('../../api/operationTasks', () => ({
  operationTasksApi: {
    get: mockGetOperationTask,
  },
}));

beforeEach(() => {
  vi.clearAllMocks();
  useTaskManagerStore.getState().clear();

  mockGetFutuStockList.mockResolvedValue({
    source: 'futu_watchlist',
    available: true,
    connected: true,
    message: '已连接富途自选股。',
    items: [
      { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'AAPL' },
    ],
    groups: [
      {
        groupName: '美股自选',
        groupType: 'CUSTOM',
        items: [{ stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'AAPL' }],
      },
    ],
  });

  mockRun.mockResolvedValue({
    taskId: 'task-screener-1',
    taskType: 'screener',
    title: '选股任务 · hot_theme · ALL',
    status: 'pending',
    message: '任务已加入后台队列',
    metadata: {
      strategy: 'hot_theme',
      market: 'all',
      universeType: 'custom',
    },
  });

  mockGetOperationTask.mockResolvedValue({
    taskId: 'task-screener-1',
    taskType: 'screener',
    title: '选股任务 · hot_theme · ALL',
    status: 'completed',
    progress: 100,
    message: '选股完成，正在生成结果',
    metadata: {
      strategy: 'hot_theme',
      market: 'all',
      universeType: 'custom',
    },
    createdAt: '2026-04-22T10:00:00',
    startedAt: '2026-04-22T10:00:01',
    completedAt: '2026-04-22T10:00:08',
    result: {
      strategy: 'hot_theme',
      strategyDescription: '寻找近期主线热点。',
      market: 'cn',
      generatedAt: '2026-04-21T13:30:00',
      universe: {
        requestedType: 'custom',
        resolvedType: 'custom',
        poolSize: 2,
        message: '股票池解析完成。',
        watchlistGroup: null,
      },
      summary: {
        evaluatedCount: 2,
        returnedCount: 1,
        includeNews: true,
        newsEnrichedCount: 1,
        marketBreakdown: { CN: 1 },
      },
      items: [
        {
          rank: 1,
          stockCode: '600519',
          stockName: '贵州茅台',
          market: 'CN',
          strategy: 'hot_theme',
          signal: 'STRONG_BUY',
          dataScore: 83.4,
          newsScore: 78.1,
          totalScore: 81.8,
          tags: ['热点观察', '资金流入'],
          rationale: ['成交与涨幅同步放大，且有事件催化。'],
          risks: ['短线追高波动较大。'],
          coverage: {
            history: 'ok',
            quote: 'ok',
            fundamental: 'partial',
            news: 'ok',
          },
          metrics: {
            currentPrice: 1650,
            changePct: 2.1,
            volumeRatio: 1.8,
            return20dPct: 11.5,
            technicalSignalScore: 83,
            mainNetInflow: 120000000,
          },
          newsSupport: [
            {
              title: '茅台回购预期升温',
              source: 'Example',
              url: 'https://example.com/news',
              publishedDate: '2026-04-21',
              snippet: '公司回购预期与行业景气改善。',
            },
          ],
        },
      ],
    },
  });
});

describe('ScreenerPage', () => {
  it('loads screener task detail when a completed task reaches the page without embedded result', async () => {
    render(<ScreenerPage />);

    fireEvent.change(screen.getByLabelText('股票池来源'), { target: { value: 'custom' } });
    fireEvent.change(screen.getByLabelText('候选股票代码'), {
      target: { value: '600519, AAPL' },
    });
    fireEvent.click(screen.getByRole('button', { name: '运行选股' }));

    await waitFor(() => {
      expect(mockRun).toHaveBeenCalledWith(expect.objectContaining({
        universeType: 'custom',
        codes: ['600519', 'AAPL'],
        strategy: 'hot_theme',
        market: 'all',
      }));
    });

    expect(await screen.findByText('后台选股进行中')).toBeInTheDocument();

    act(() => {
      useTaskManagerStore.getState().upsertOperationTask({
        taskId: 'task-screener-1',
        taskType: 'screener',
        title: '选股任务 · hot_theme · ALL',
        status: 'completed',
        progress: 100,
        message: '选股完成，正在生成结果',
        metadata: {
          strategy: 'hot_theme',
          market: 'all',
          universeType: 'custom',
        },
        createdAt: '2026-04-22T10:00:00',
        startedAt: '2026-04-22T10:00:01',
        completedAt: '2026-04-22T10:00:08',
      });
    });

    await waitFor(() => {
      expect(mockGetOperationTask).toHaveBeenCalledWith('task-screener-1');
    });
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('STRONG_BUY')).toBeInTheDocument();
    expect(screen.getByText('茅台回购预期升温')).toBeInTheDocument();
  });

  it('rehydrates the latest screener result from task center state after remount', async () => {
    act(() => {
      useTaskManagerStore.getState().upsertOperationTask({
        taskId: 'task-screener-history-1',
        taskType: 'screener',
        title: '选股任务 · hot_theme · ALL',
        status: 'completed',
        progress: 100,
        message: '选股完成',
        metadata: {
          strategy: 'hot_theme',
          market: 'all',
          universeType: 'stock_list',
        },
        createdAt: '2026-04-22T11:00:00',
        startedAt: '2026-04-22T11:00:02',
        completedAt: '2026-04-22T11:00:10',
      });
    });

    mockGetOperationTask.mockResolvedValueOnce({
      taskId: 'task-screener-history-1',
      taskType: 'screener',
      title: '选股任务 · hot_theme · ALL',
      status: 'completed',
      progress: 100,
      message: '选股完成',
      metadata: {
        strategy: 'hot_theme',
        market: 'all',
        universeType: 'stock_list',
      },
      createdAt: '2026-04-22T11:00:00',
      startedAt: '2026-04-22T11:00:02',
      completedAt: '2026-04-22T11:00:10',
      result: {
        strategy: 'hot_theme',
        strategyDescription: '寻找近期主线热点。',
        market: 'cn',
        generatedAt: '2026-04-22T11:00:10',
        universe: {
          requestedType: 'stock_list',
          resolvedType: 'stock_list',
          poolSize: 12,
          message: '已从 STOCK_LIST 读取股票池。',
          watchlistGroup: null,
        },
        summary: {
          evaluatedCount: 12,
          returnedCount: 1,
          includeNews: true,
          newsEnrichedCount: 1,
          marketBreakdown: { CN: 1 },
        },
        items: [
          {
            rank: 1,
            stockCode: '300750',
            stockName: '宁德时代',
            market: 'CN',
            strategy: 'hot_theme',
            signal: 'BUY',
            dataScore: 79.2,
            newsScore: 75.6,
            totalScore: 78.1,
            tags: ['趋势强化'],
            rationale: ['量价结构改善，板块热度抬升。'],
            risks: ['短线波动加大。'],
            coverage: {
              history: 'ok',
              quote: 'ok',
              fundamental: 'partial',
              news: 'ok',
            },
            metrics: {
              currentPrice: 218.5,
              changePct: 1.6,
              volumeRatio: 1.4,
              return20dPct: 8.3,
              technicalSignalScore: 79,
            },
            newsSupport: [],
          },
        ],
      },
    });

    render(<ScreenerPage />);

    await waitFor(() => {
      expect(mockGetOperationTask).toHaveBeenCalledWith('task-screener-history-1');
    });

    expect(await screen.findByText('宁德时代')).toBeInTheDocument();
    expect(screen.getByText('BUY')).toBeInTheDocument();
    expect(screen.getByText('后台选股已完成')).toBeInTheDocument();
  });

  it('does not crash when a completed historical task has an empty result snapshot', async () => {
    act(() => {
      useTaskManagerStore.getState().upsertOperationTask({
        taskId: 'task-screener-empty-result',
        taskType: 'screener',
        title: '选股任务 · hot_theme · ALL',
        status: 'completed',
        progress: 100,
        message: '选股完成',
        metadata: {
          strategy: 'hot_theme',
          market: 'all',
          universeType: 'stock_list',
        },
        createdAt: '2026-04-22T12:00:00',
        completedAt: '2026-04-22T12:00:08',
      });
    });

    mockGetOperationTask.mockResolvedValueOnce({
      taskId: 'task-screener-empty-result',
      taskType: 'screener',
      title: '选股任务 · hot_theme · ALL',
      status: 'completed',
      progress: 100,
      message: '选股完成',
      metadata: {
        strategy: 'hot_theme',
        market: 'all',
        universeType: 'stock_list',
      },
      createdAt: '2026-04-22T12:00:00',
      completedAt: '2026-04-22T12:00:08',
      result: {},
    });

    render(<ScreenerPage />);

    await waitFor(() => {
      expect(mockGetOperationTask).toHaveBeenCalledWith('task-screener-empty-result');
    });

    expect(await screen.findByText('选股结果暂不可展示')).toBeInTheDocument();
    expect(screen.getByText('还没有运行选股')).toBeInTheDocument();
  });

  it('loads watchlist groups when switching to futu universe', async () => {
    render(<ScreenerPage />);

    fireEvent.change(screen.getByLabelText('股票池来源'), { target: { value: 'watchlist' } });

    await waitFor(() => {
      expect(mockGetFutuStockList).toHaveBeenCalledTimes(1);
    });

    expect(await screen.findByLabelText('富途分组')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: '刷新分组' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '美股自选 (1)' })).toBeInTheDocument();
    expect(screen.getByText('已连接富途自选股。')).toBeInTheDocument();
  });
});
