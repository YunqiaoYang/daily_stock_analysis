import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BacktestPage from '../BacktestPage';
import { useTaskManagerStore } from '../../stores/taskManagerStore';

const {
  mockGetResults,
  mockGetOverallPerformance,
  mockGetStockPerformance,
  mockRun,
} = vi.hoisted(() => ({
  mockGetResults: vi.fn(),
  mockGetOverallPerformance: vi.fn(),
  mockGetStockPerformance: vi.fn(),
  mockRun: vi.fn(),
}));

vi.mock('../../api/backtest', () => ({
  backtestApi: {
    getResults: mockGetResults,
    getOverallPerformance: mockGetOverallPerformance,
    getStockPerformance: mockGetStockPerformance,
    run: mockRun,
  },
}));

const basePerformance = {
  scope: 'overall',
  evalWindowDays: 10,
  engineVersion: 'test-engine',
  totalEvaluations: 3,
  completedCount: 2,
  insufficientCount: 1,
  longCount: 2,
  cashCount: 1,
  winCount: 1,
  lossCount: 1,
  neutralCount: 0,
  directionAccuracyPct: 66.7,
  winRatePct: 50,
  neutralRatePct: 0,
  avgStockReturnPct: 2.4,
  avgSimulatedReturnPct: 1.2,
  stopLossTriggerRate: 10,
  takeProfitTriggerRate: 20,
  ambiguousRate: 0,
  avgDaysToFirstHit: 3.5,
  adviceBreakdown: {},
  diagnostics: {},
};

beforeEach(() => {
  vi.clearAllMocks();
  useTaskManagerStore.getState().clear();
  mockGetOverallPerformance.mockResolvedValue(basePerformance);
  mockGetStockPerformance.mockResolvedValue(null);
  mockGetResults.mockResolvedValue({
    total: 1,
    page: 1,
    limit: 20,
    items: [
      {
        analysisHistoryId: 101,
        code: '600519',
        stockName: '贵州茅台',
        analysisDate: '2026-03-20',
        evalWindowDays: 10,
        engineVersion: 'test-engine',
        evalStatus: 'completed',
        operationAdvice: '继续持有',
        trendPrediction: '震荡偏多',
        actualMovement: 'up',
        actualReturnPct: 3.8,
        directionExpected: 'long',
        directionCorrect: true,
        outcome: 'win',
        simulatedReturnPct: 3.8,
        evalReason: 'completed',
        dataFillStatus: 'not_needed',
        evaluationMode: 'signal_close',
        primarySkillId: 'bull_trend',
        skillIds: ['bull_trend'],
      },
    ],
  });
  mockRun.mockResolvedValue({
    taskId: 'task-backtest-1',
    taskType: 'backtest',
    title: '回测任务 · TSLA',
    status: 'pending',
    message: '任务已加入后台队列',
    metadata: {
      code: 'TSLA',
      evalWindowDays: 15,
    },
  });
});

describe('BacktestPage', () => {
  it('renders shared surface inputs and prediction tracking outputs', async () => {
    render(<BacktestPage />);

    const filterInput = await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');
    const windowInput = screen.getByPlaceholderText('10');

    expect(filterInput).toHaveClass('input-surface');
    expect(filterInput).toHaveClass('input-focus-glow');
    expect(windowInput).toHaveClass('input-surface');
    expect(windowInput).toHaveClass('input-focus-glow');

    expect(await screen.findByText('WIN')).toBeInTheDocument();
    expect(screen.getByText('completed')).toBeInTheDocument();
    expect(screen.getByText('600519')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('震荡偏多')).toBeInTheDocument();
    expect(screen.getByText('UP')).toBeInTheDocument();
    expect(screen.getByText('Window Return')).toBeInTheDocument();
    expect(screen.getByText('Direction Match')).toBeInTheDocument();
    expect(screen.getAllByLabelText('yes').length).toBeGreaterThan(0);
  });

  it('filters results with stock code, window, and analysis date range when clicking Filter', async () => {
    render(<BacktestPage />);

    const filterInput = await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');
    const windowInput = screen.getByPlaceholderText('10');
    const fromInput = screen.getByLabelText('Analysis date from');
    const toInput = screen.getByLabelText('Analysis date to');

    fireEvent.change(filterInput, { target: { value: 'aapl' } });
    fireEvent.change(windowInput, { target: { value: '20' } });
    fireEvent.change(fromInput, { target: { value: '2026-03-01' } });
    fireEvent.change(toInput, { target: { value: '2026-03-31' } });
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));

    await waitFor(() => {
      expect(mockGetResults).toHaveBeenLastCalledWith({
        code: 'AAPL',
        evalWindowDays: 20,
        analysisDateFrom: '2026-03-01',
        analysisDateTo: '2026-03-31',
        page: 1,
        limit: 20,
      });
      expect(mockGetStockPerformance).toHaveBeenLastCalledWith('AAPL', {
        evalWindowDays: 20,
        analysisDateFrom: '2026-03-01',
        analysisDateTo: '2026-03-31',
      });
    });
  });

  it('passes status, outcome, and skill filters to the result query', async () => {
    render(<BacktestPage />);

    await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'completed' } });
    fireEvent.change(screen.getByLabelText('Outcome'), { target: { value: 'win' } });
    fireEvent.change(screen.getByPlaceholderText('Skill ID'), { target: { value: 'bull_trend' } });
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));

    await waitFor(() => {
      expect(mockGetResults).toHaveBeenLastCalledWith({
        code: undefined,
        evalWindowDays: 10,
        evalStatus: 'completed',
        outcome: 'win',
        skillId: 'bull_trend',
        page: 1,
        limit: 20,
      });
    });
  });

  it('submits backtest to the background queue and refreshes when the task completes', async () => {
    render(<BacktestPage />);

    const filterInput = await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');
    const windowInput = screen.getByPlaceholderText('10');

    fireEvent.change(filterInput, { target: { value: 'tsla' } });
    fireEvent.change(windowInput, { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run Backtest' }));

    await waitFor(() => {
      expect(mockRun).toHaveBeenCalledWith({
        code: 'TSLA',
        force: undefined,
        asyncMode: true,
        minAgeDays: undefined,
        evalWindowDays: 15,
      });
    });

    expect(await screen.findByText('后台回测进行中')).toBeInTheDocument();

    act(() => {
      useTaskManagerStore.getState().upsertOperationTask({
        taskId: 'task-backtest-1',
        taskType: 'backtest',
        title: '回测任务 · TSLA',
        status: 'completed',
        progress: 100,
        message: '回测已完成，正在整理结果',
        metadata: {
          code: 'TSLA',
          evalWindowDays: 15,
        },
        createdAt: '2026-04-22T10:00:00',
        startedAt: '2026-04-22T10:00:02',
        completedAt: '2026-04-22T10:00:20',
        result: {
          processed: 1,
          saved: 1,
          completed: 1,
          insufficient: 0,
          errors: 0,
        },
      });
    });

    await waitFor(() => {
      expect(mockGetResults).toHaveBeenLastCalledWith({
        code: 'TSLA',
        evalWindowDays: 15,
        analysisDateFrom: undefined,
        analysisDateTo: undefined,
        page: 1,
        limit: 20,
      });
      expect(mockGetStockPerformance).toHaveBeenLastCalledWith('TSLA', {
        evalWindowDays: 15,
        analysisDateFrom: undefined,
        analysisDateTo: undefined,
      });
    });

    expect(await screen.findByText('Processed:')).toBeInTheDocument();
    expect(screen.getByText('Saved:')).toBeInTheDocument();
    expect(screen.getByText('后台回测已完成')).toBeInTheDocument();
  });

  it('keeps using the submitted filters when the form changes before async completion', async () => {
    render(<BacktestPage />);

    const filterInput = await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');
    const windowInput = screen.getByPlaceholderText('10');

    fireEvent.change(filterInput, { target: { value: 'tsla' } });
    fireEvent.change(windowInput, { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run Backtest' }));

    await waitFor(() => {
      expect(mockRun).toHaveBeenCalledWith({
        code: 'TSLA',
        force: undefined,
        asyncMode: true,
        minAgeDays: undefined,
        evalWindowDays: 15,
      });
    });

    fireEvent.change(filterInput, { target: { value: 'aapl' } });
    fireEvent.change(windowInput, { target: { value: '20' } });

    act(() => {
      useTaskManagerStore.getState().upsertOperationTask({
        taskId: 'task-backtest-1',
        taskType: 'backtest',
        title: '回测任务 · TSLA',
        status: 'completed',
        progress: 100,
        message: '回测已完成，正在整理结果',
        metadata: {
          code: 'TSLA',
          evalWindowDays: 15,
        },
        createdAt: '2026-04-22T10:00:00',
        startedAt: '2026-04-22T10:00:02',
        completedAt: '2026-04-22T10:00:20',
        result: {
          processed: 1,
          saved: 1,
          completed: 1,
          insufficient: 0,
          errors: 0,
        },
      });
    });

    await waitFor(() => {
      expect(mockGetResults).toHaveBeenLastCalledWith({
        code: 'TSLA',
        evalWindowDays: 15,
        page: 1,
        limit: 20,
      });
      expect(mockGetStockPerformance).toHaveBeenLastCalledWith('TSLA', 15);
    });
  });

  it('switches to next-day validation with the 1D shortcut', async () => {
    render(<BacktestPage />);

    await screen.findByPlaceholderText('Filter by stock code (leave empty for all)');
    fireEvent.click(screen.getByRole('button', { name: '1D Validation' }));

    await waitFor(() => {
      expect(mockGetResults).toHaveBeenLastCalledWith({
        code: undefined,
        evalWindowDays: 1,
        analysisDateFrom: undefined,
        analysisDateTo: undefined,
        page: 1,
        limit: 20,
      });
      expect(mockGetOverallPerformance).toHaveBeenLastCalledWith({
        evalWindowDays: 1,
        analysisDateFrom: undefined,
        analysisDateTo: undefined,
      });
    });

    expect(screen.getByText('Actual')).toBeInTheDocument();
    expect(screen.getByText('Accuracy')).toBeInTheDocument();
    expect(screen.getByText('Next-day validation mode compares AI predictions with the next trading day close.')).toBeInTheDocument();
  });
});
