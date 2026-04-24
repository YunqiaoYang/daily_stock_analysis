import { beforeEach, describe, expect, it, vi } from 'vitest';
import { analysisApi, DuplicateTaskError } from '../../api/analysis';
import { historyApi } from '../../api/history';
import { stocksApi } from '../../api/stocks';
import { systemConfigApi } from '../../api/systemConfig';
import { useStockPoolStore } from '../stockPoolStore';
import { useTaskManagerStore } from '../taskManagerStore';

vi.mock('../../api/history', () => ({
  historyApi: {
    getList: vi.fn(),
    getDetail: vi.fn(),
    deleteRecords: vi.fn(),
    getReportFiles: vi.fn(),
    getReportFileContent: vi.fn(),
  },
}));

vi.mock('../../api/analysis', async () => {
  const actual = await vi.importActual<typeof import('../../api/analysis')>('../../api/analysis');
  return {
    ...actual,
    analysisApi: {
      analyzeAsync: vi.fn(),
    },
  };
});

vi.mock('../../api/systemConfig', () => ({
  systemConfigApi: {
    getConfig: vi.fn(),
    getPriceMonitorStatus: vi.fn(),
  },
}));

vi.mock('../../api/stocks', () => ({
  stocksApi: {
    getFutuStockList: vi.fn(),
  },
}));

const historyItem = {
  id: 1,
  queryId: 'q-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  sentimentScore: 82,
  operationAdvice: '买入',
  createdAt: '2026-03-18T08:00:00Z',
};

const historyReport = {
  meta: {
    id: 1,
    queryId: 'q-1',
    stockCode: '600519',
    stockName: '贵州茅台',
    reportType: 'detailed' as const,
    createdAt: '2026-03-18T08:00:00Z',
  },
  summary: {
    analysisSummary: '趋势维持强势',
    operationAdvice: '继续观察买点',
    trendPrediction: '短线震荡偏强',
    sentimentScore: 78,
  },
};

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('stockPoolStore', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    useStockPoolStore.getState().resetDashboardState();
    useTaskManagerStore.getState().clear();

    vi.mocked(historyApi.getReportFiles).mockResolvedValue({
      total: 0,
      items: [],
    });
    vi.mocked(systemConfigApi.getConfig).mockResolvedValue({
      configVersion: 'v1',
      maskToken: '******',
      items: [
        {
          key: 'STOCK_LIST',
          value: '600519,AAPL',
          rawValueExists: true,
          isMasked: false,
        },
      ],
    });
    vi.mocked(systemConfigApi.getPriceMonitorStatus).mockResolvedValue({
      enabled: false,
      scheduleEnabled: false,
      runtimeActive: false,
      runtimeMode: 'off',
      intervalSeconds: 60,
      maxAnalysisAgeHours: 24,
      monitoredStocks: [],
      usesStockListFallback: true,
      ruleSource: 'stock_list',
      ruleCount: 0,
      activeRuleCount: 0,
      triggeredRuleCount: 0,
      lastRefreshAt: '',
      lastCheckAt: '',
      lastTriggeredAt: '',
      lastTriggeredCount: 0,
      lastError: '',
      message: 'ok',
      rules: [],
    });
    vi.mocked(stocksApi.getFutuStockList).mockResolvedValue({
      source: 'none',
      available: true,
      connected: false,
      message: 'no snapshot',
      items: [],
      groups: [],
    });
  });

  it('loads initial history and auto-selects the first report', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    await useStockPoolStore.getState().loadInitialHistory();

    const state = useStockPoolStore.getState();
    expect(state.historyItems).toHaveLength(1);
    expect(state.selectedReport?.meta.stockCode).toBe('600519');
    expect(state.isLoadingHistory).toBe(false);
    expect(state.isLoadingReport).toBe(false);
  });

  it('deletes selected history and clears the selected report when nothing remains', async () => {
    useStockPoolStore.setState({
      historyItems: [historyItem],
      selectedHistoryIds: [1],
      selectedReport: historyReport,
    });

    vi.mocked(historyApi.deleteRecords).mockResolvedValue({ deleted: 1 });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    await useStockPoolStore.getState().deleteSelectedHistory();

    const state = useStockPoolStore.getState();
    expect(state.historyItems).toHaveLength(0);
    expect(state.selectedHistoryIds).toHaveLength(0);
    expect(state.selectedReport).toBeNull();
    expect(historyApi.getList).toHaveBeenCalledTimes(1);
  });

  it('falls back to the next history report after deleting the currently selected item', async () => {
    const nextHistoryItem = {
      ...historyItem,
      id: 2,
      queryId: 'q-2',
      stockCode: 'AAPL',
      stockName: 'Apple',
    };
    const nextHistoryReport = {
      ...historyReport,
      meta: {
        ...historyReport.meta,
        id: 2,
        queryId: 'q-2',
        stockCode: 'AAPL',
        stockName: 'Apple',
      },
    };

    useStockPoolStore.setState({
      historyItems: [historyItem, nextHistoryItem],
      selectedHistoryIds: [1],
      selectedReport: historyReport,
    });

    vi.mocked(historyApi.deleteRecords).mockResolvedValue({ deleted: 1 });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [nextHistoryItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(nextHistoryReport);

    await useStockPoolStore.getState().deleteSelectedHistory();

    const state = useStockPoolStore.getState();
    expect(state.historyItems).toHaveLength(1);
    expect(state.historyItems[0].id).toBe(2);
    expect(state.selectedReport?.meta.id).toBe(2);
    expect(state.selectedReport?.meta.stockCode).toBe('AAPL');
  });

  it('shows an empty history state for code-scoped lists without stocks', async () => {
    useStockPoolStore.setState({
      configuredStockList: [],
      historyItems: [historyItem],
      selectedReport: historyReport,
      workspaceMode: 'history',
    });

    await useStockPoolStore.getState().selectStockList('watch');

    const state = useStockPoolStore.getState();
    expect(historyApi.getList).not.toHaveBeenCalled();
    expect(state.historyItems).toEqual([]);
    expect(state.selectedReport).toBeNull();
    expect(state.hasMore).toBe(false);
  });

  it('surfaces duplicate task errors without replacing the dashboard error state', async () => {
    vi.mocked(analysisApi.analyzeAsync).mockRejectedValue(
      new DuplicateTaskError('600519', 'task-1', '股票 600519 正在分析中'),
    );

    useStockPoolStore.getState().setQuery('600519');
    await useStockPoolStore.getState().submitAnalysis();

    const state = useStockPoolStore.getState();
    expect(state.duplicateError).toContain('600519');
    expect(state.error).toBeNull();
    expect(state.isAnalyzing).toBe(false);
  });

  it('rejects obviously invalid mixed alphanumeric input before calling the API', async () => {
    useStockPoolStore.getState().setQuery('00aaaaa');

    await useStockPoolStore.getState().submitAnalysis();

    const state = useStockPoolStore.getState();
    expect(state.inputError).toBe('请输入有效的股票代码或股票名称');
    expect(state.isAnalyzing).toBe(false);
    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
  });

  it('accepts HK suffix codes from autocomplete without local validation errors', async () => {
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-hk-1',
      status: 'pending',
      message: 'accepted',
    } as never);

    await useStockPoolStore.getState().submitAnalysis({
      stockCode: '00700.HK',
      stockName: '腾讯控股',
      originalQuery: '00700',
      selectionSource: 'autocomplete',
    });

    const state = useStockPoolStore.getState();
    expect(state.inputError).toBeUndefined();
    expect(state.isAnalyzing).toBe(false);
    expect(analysisApi.analyzeAsync).toHaveBeenCalledWith({
      stockCode: '00700.HK',
      reportType: 'detailed',
      stockName: '腾讯控股',
      originalQuery: '00700',
      selectionSource: 'autocomplete',
      notify: true,
    });
    expect(useTaskManagerStore.getState().tasks[0]?.taskId).toBe('task-hk-1');
    expect(useTaskManagerStore.getState().tasks[0]?.stockCode).toBe('00700.HK');
  });

  it('supports batch analysis for a selected stock list', async () => {
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      accepted: [
        { taskId: 'task-1', stockCode: 'AAPL', status: 'pending', message: 'accepted' },
        { taskId: 'task-2', stockCode: 'NVDA', status: 'pending', message: 'accepted' },
      ],
      duplicates: [],
      message: 'ok',
    } as never);

    await useStockPoolStore.getState().submitBatchAnalysis({
      stockCodes: ['AAPL', 'NVDA'],
      originalQuery: '美股自选',
      selectionSource: 'manual',
    });

    expect(analysisApi.analyzeAsync).toHaveBeenCalledWith({
      stockCodes: ['AAPL', 'NVDA'],
      reportType: 'detailed',
      notify: true,
    });
    expect(useStockPoolStore.getState().isAnalyzing).toBe(false);
    expect(useTaskManagerStore.getState().tasks).toHaveLength(2);
  });

  it('skips invalid batch entries instead of failing the whole request', async () => {
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      accepted: [
        { taskId: 'task-1', stockCode: 'AAPL', status: 'pending', message: 'accepted' },
        { taskId: 'task-2', stockCode: 'BRK-B', status: 'pending', message: 'accepted' },
      ],
      duplicates: [],
      message: 'ok',
    } as never);

    await useStockPoolStore.getState().submitBatchAnalysis({
      stockCodes: ['AAPL', 'bad input', 'BRK-B'],
      originalQuery: '美股自选',
      selectionSource: 'manual',
    });

    expect(analysisApi.analyzeAsync).toHaveBeenCalledWith({
      stockCodes: ['AAPL', 'BRK-B'],
      reportType: 'detailed',
      notify: true,
    });
    expect(useStockPoolStore.getState().duplicateError).toContain('已跳过 1 条无效代码');
  });

  it('returns futu group candidates for the active list', () => {
    useStockPoolStore.setState({
      activeStockListId: 'futu:%E7%BE%8E%E8%82%A1%E8%87%AA%E9%80%89',
      futuStockGroups: [
        {
          groupName: '美股自选',
          groupType: 'CUSTOM',
          items: [
            { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
            { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US', rawCode: 'US.NVDA' },
          ],
        },
      ],
    });

    expect(useStockPoolStore.getState().getStockListCandidates()).toEqual([
      { stockCode: 'AAPL', stockName: 'Apple', market: 'US' },
      { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US' },
    ]);
  });

  it('preserves the last successful futu groups during a degraded panel refresh', async () => {
    useStockPoolStore.setState({
      configuredStockList: ['AAPL', 'NVDA'],
      futuStockItems: [
        { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
        { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US', rawCode: 'US.NVDA' },
      ],
      futuStockGroups: [
        {
          groupName: '美股自选',
          groupType: 'CUSTOM',
          items: [
            { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
            { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US', rawCode: 'US.NVDA' },
          ],
        },
      ],
    });

    vi.mocked(systemConfigApi.getConfig).mockResolvedValue({
      configVersion: 'v2',
      maskToken: '******',
      items: [
        {
          key: 'STOCK_LIST',
          value: '600519,00700.HK',
          rawValueExists: true,
          isMasked: false,
        },
      ],
    });
    vi.mocked(stocksApi.getFutuStockList).mockResolvedValue({
      source: 'config_stock_list',
      available: true,
      connected: false,
      message: '读取富途股票列表失败，已回退到后端 STOCK_LIST。',
      items: [
        { stockCode: '600519', stockName: null, market: 'CN', rawCode: '600519' },
        { stockCode: '00700.HK', stockName: '腾讯控股', market: 'HK', rawCode: '00700.HK' },
      ],
      groups: [],
    });

    await useStockPoolStore.getState().refreshHomePanels(true);

    const state = useStockPoolStore.getState();
    expect(state.configuredStockList).toEqual(['600519', '00700.HK']);
    expect(state.futuStockGroups).toEqual([
      {
        groupName: '美股自选',
        groupType: 'CUSTOM',
        items: [
          { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
          { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US', rawCode: 'US.NVDA' },
        ],
      },
    ]);
    expect(useStockPoolStore.getState().getStockListCandidates('futu:%E7%BE%8E%E8%82%A1%E8%87%AA%E9%80%89')).toEqual([
      { stockCode: 'AAPL', stockName: 'Apple', market: 'US' },
      { stockCode: 'NVDA', stockName: 'NVIDIA', market: 'US' },
    ]);
  });

  it('clears stale futu groups when the backend reports no current snapshot', async () => {
    useStockPoolStore.setState({
      futuStockItems: [
        { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
      ],
      futuStockGroups: [
        {
          groupName: '美股自选',
          groupType: 'CUSTOM',
          items: [
            { stockCode: 'AAPL', stockName: 'Apple', market: 'US', rawCode: 'US.AAPL' },
          ],
        },
      ],
    });

    vi.mocked(stocksApi.getFutuStockList).mockResolvedValue({
      source: 'none',
      available: true,
      connected: false,
      message: 'no snapshot',
      items: [],
      groups: [],
    });

    await useStockPoolStore.getState().refreshHomePanels(true);

    const state = useStockPoolStore.getState();
    expect(state.futuStockItems).toEqual([]);
    expect(state.futuStockGroups).toEqual([]);
  });

  it('merges newly discovered history items during silent refresh', async () => {
    useStockPoolStore.setState({
      historyItems: [historyItem],
      currentPage: 1,
      hasMore: true,
    });

    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 2,
      page: 1,
      limit: 20,
      items: [
        { ...historyItem, id: 2, queryId: 'q-2', stockCode: 'AAPL', stockName: 'Apple' },
        historyItem,
      ],
    });

    await useStockPoolStore.getState().refreshHistory(true);

    const state = useStockPoolStore.getState();
    expect(state.historyItems.map((item) => item.id)).toEqual([2, 1]);
    expect(state.currentPage).toBe(1);
  });

  it('ignores late history responses after dashboard reset', async () => {
    const deferred = createDeferred<{
      total: number;
      page: number;
      limit: number;
      items: typeof historyItem[];
    }>();

    vi.mocked(historyApi.getList).mockImplementation(() => deferred.promise);

    const loadPromise = useStockPoolStore.getState().loadInitialHistory();
    useStockPoolStore.getState().resetDashboardState();

    deferred.resolve({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });

    await loadPromise;

    const state = useStockPoolStore.getState();
    expect(state.historyItems).toHaveLength(0);
    expect(state.isLoadingHistory).toBe(false);
    expect(state.currentPage).toBe(1);
  });

  it('resets dashboard state and clears the global task manager', () => {
    useTaskManagerStore.getState().upsertAnalysisTask({
      taskId: 'task-1',
      stockCode: '600519',
      stockName: '贵州茅台',
      status: 'processing',
      progress: 60,
      reportType: 'detailed',
      createdAt: '2026-03-18T08:00:00Z',
    });

    useStockPoolStore.setState({
      query: 'AAPL',
      selectedHistoryIds: [1],
      selectedReport: historyReport,
      markdownDrawerOpen: true,
    });

    useStockPoolStore.getState().resetDashboardState();
    const state = useStockPoolStore.getState();
    expect(state.query).toBe('');
    expect(state.selectedHistoryIds).toHaveLength(0);
    expect(state.selectedReport).toBeNull();
    expect(state.markdownDrawerOpen).toBe(false);
    expect(useTaskManagerStore.getState().tasks).toHaveLength(0);
  });
});
