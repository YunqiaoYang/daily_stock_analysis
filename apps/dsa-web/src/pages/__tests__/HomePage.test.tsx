import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { analysisApi, DuplicateTaskError } from '../../api/analysis';
import { historyApi } from '../../api/history';
import { stocksApi } from '../../api/stocks';
import { systemConfigApi } from '../../api/systemConfig';
import { useStockPoolStore, useTaskManagerStore } from '../../stores';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import HomePage from '../HomePage';

const navigateMock = vi.fn();

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => navigateMock,
  };
});

vi.mock('../../api/history', () => ({
  historyApi: {
    getList: vi.fn(),
    getDetail: vi.fn(),
    deleteRecords: vi.fn(),
    getNews: vi.fn().mockResolvedValue({ total: 0, items: [] }),
    getMarkdown: vi.fn().mockResolvedValue('# report'),
    getReportFiles: vi.fn().mockResolvedValue({ total: 0, items: [] }),
    getReportFileContent: vi.fn(),
  },
}));

vi.mock('../../api/systemConfig', () => ({
  systemConfigApi: {
    getConfig: vi.fn().mockResolvedValue({
      configVersion: 'v1',
      maskToken: '******',
      items: [
        {
          key: 'STOCK_LIST',
          value: '600519,AAPL,00700.HK',
          rawValueExists: true,
          isMasked: false,
        },
      ],
    }),
    getPriceMonitorStatus: vi.fn().mockResolvedValue({
      enabled: true,
      scheduleEnabled: true,
      runtimeActive: true,
      runtimeMode: 'price_monitor_only',
      intervalSeconds: 60,
      maxAnalysisAgeHours: 24,
      monitoredStocks: ['AAPL', '00700.HK'],
      usesStockListFallback: false,
      ruleSource: 'runtime',
      ruleCount: 2,
      activeRuleCount: 1,
      triggeredRuleCount: 1,
      lastRefreshAt: '2026-04-20T23:30:00Z',
      lastCheckAt: '2026-04-20T23:30:00Z',
      lastTriggeredAt: '2026-04-20T23:30:00Z',
      lastTriggeredCount: 1,
      lastError: '',
      message: 'ok',
      rules: [
        {
          stockCode: 'AAPL',
          pointKey: 'take_profit',
          pointLabel: '止盈位',
          signalType: 'take_profit',
          direction: 'above',
          directionLabel: '向上触发',
          price: 210,
          status: 'triggered',
          description: '已命中止盈位',
          analysisTime: '2026-04-20T23:00:00Z',
          referencePrice: 211,
          queryId: 'q-1',
        },
      ],
    }),
  },
}));

vi.mock('../../api/stocks', () => ({
  stocksApi: {
    getFutuStockList: vi.fn().mockResolvedValue({
      source: 'futu_watchlist',
      available: true,
      connected: true,
      message: 'ok',
      items: [
        {
          stockCode: '00700.HK',
          stockName: '腾讯控股',
          market: 'HK',
          rawCode: 'HK.00700',
        },
        {
          stockCode: 'AAPL',
          stockName: 'Apple',
          market: 'US',
          rawCode: 'US.AAPL',
        },
      ],
      groups: [
        {
          groupName: '美股自选',
          groupType: 'CUSTOM',
          items: [
            {
              stockCode: 'AAPL',
              stockName: 'Apple',
              market: 'US',
              rawCode: 'US.AAPL',
            },
            {
              stockCode: 'NVDA',
              stockName: 'NVIDIA',
              market: 'US',
              rawCode: 'US.NVDA',
            },
          ],
        },
      ],
    }),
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
    reportLanguage: 'zh' as const,
    createdAt: '2026-03-18T08:00:00Z',
  },
  summary: {
    analysisSummary: '趋势维持强势',
    operationAdvice: '继续观察买点',
    trendPrediction: '短线震荡偏强',
    sentimentScore: 78,
  },
};

describe('HomePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigateMock.mockReset();
    localStorage.clear();
    useStockPoolStore.getState().resetDashboardState();
    useTaskManagerStore.getState().clear();
  });

  it('renders the dashboard workspace and auto-loads the first report', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-1',
      status: 'pending',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const dashboard = await screen.findByTestId('home-dashboard');
    expect(dashboard).toBeInTheDocument();
    expect(dashboard.className).toContain('h-[calc(100vh-5rem)]');
    expect(dashboard.className).toContain('lg:h-[calc(100vh-2rem)]');
    expect(dashboard.firstElementChild?.className).toContain('min-h-0');
    expect(dashboard.querySelector('.flex-1.flex.min-h-0.overflow-hidden')).toBeTruthy();
    expect(screen.getByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL')).toBeInTheDocument();
    expect(await screen.findByText('趋势维持强势')).toBeInTheDocument();
    expect(await screen.findByText('股票列表')).toBeInTheDocument();
    expect(await screen.findByText('可立刻操作')).toBeInTheDocument();
    expect(await screen.findByText('日志文件')).toBeInTheDocument();
    const topPanels = screen.getByTestId('home-top-panels');
    expect(topPanels.className).toContain('grid-flow-col');
    expect(topPanels.className).toContain('auto-rows-[18rem]');
    expect(topPanels.className).toContain('overflow-x-auto');
    expect(topPanels.className).toContain('xl:grid-flow-row');
    expect(topPanels.className).toContain('xl:grid-cols-[minmax(0,0.95fr)_minmax(0,1fr)_minmax(0,1.05fr)]');
    expect(screen.getByText('股票列表').closest('aside')?.className).toContain('h-full');
    expect(screen.getByText('可立刻操作').closest('aside')?.className).toContain('min-h-0');
    expect(screen.getByText('日志文件').closest('aside')?.className).toContain('overflow-hidden');
    expect(
      screen.getByRole('button', {
        name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport,
      }),
    ).toBeInTheDocument();
  });

  it('shows the empty report workspace when history is empty', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('开始分析')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '开始分析', level: 3 })).toBeInTheDocument();
    expect(screen.getByText('输入股票代码进行分析，或切换股票列表后一键批量提交分析。')).toBeInTheDocument();
    expect(screen.getByText('暂无历史分析记录')).toBeInTheDocument();
  });

  it('surfaces duplicate task warnings from dashboard submission', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockRejectedValue(
      new DuplicateTaskError('600519', 'task-1', '股票 600519 正在分析中'),
    );

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const input = await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    await waitFor(() => {
      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();
    });
    expect(screen.getByText(/股票 600519 正在分析中/).closest('[role="alert"]')).toBeInTheDocument();
  });

  it('navigates to chat with report context when asking a follow-up question', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const followUpButton = await screen.findByRole('button', { name: '追问 AI' });
    fireEvent.click(followUpButton);

    expect(navigateMock).toHaveBeenCalledWith(
      '/chat?stock=600519&name=%E8%B4%B5%E5%B7%9E%E8%8C%85%E5%8F%B0&recordId=1',
    );
  });

  it('confirms and deletes selected history from the dashboard state flow', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(historyApi.deleteRecords).mockResolvedValue({ deleted: 1 });

    useStockPoolStore.setState({
      historyItems: [historyItem],
      selectedHistoryIds: [1],
      selectedReport: historyReport,
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '删除' }));

    expect(
      await screen.findByText('确认删除这条历史记录吗？删除后将不可恢复。'),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '确认删除' }));

    await waitFor(() => {
      expect(historyApi.deleteRecords).toHaveBeenCalledWith([1]);
    });
  });

  it('opens and closes the mobile history drawer without changing dashboard styles', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    const { container } = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const trigger = await screen.findByRole('button', { name: '历史记录' });
    fireEvent.click(trigger);

    expect(container.querySelector('.page-drawer-overlay')).toBeTruthy();
    expect(container.querySelector('.dashboard-card')).toBeTruthy();

    fireEvent.click(container.querySelector('.fixed.inset-0.z-40') as HTMLElement);

    await waitFor(() => {
      expect(container.querySelector('.page-drawer-overlay')).toBeFalsy();
    });
  });

  it('renders active task panel content from the global task manager', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    useTaskManagerStore.getState().upsertAnalysisTask({
      taskId: 'task-1',
      stockCode: '600519',
      stockName: '贵州茅台',
      status: 'processing',
      progress: 45,
      message: '正在抓取最新行情',
      reportType: 'detailed',
      createdAt: '2026-03-18T08:00:00Z',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('分析任务')).toBeInTheDocument();
    expect(screen.getByText('正在抓取最新行情')).toBeInTheDocument();
  });

  it('loads home workspace side panels for stock lists, monitor signals, and report files', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(historyApi.getReportFiles).mockResolvedValue({
      total: 1,
      items: [
        {
          filename: 'report_20260420_2325.md',
          title: '分析报告 20260420 2325',
          fileSize: 1024,
          updatedAt: '2026-04-20T23:25:00Z',
          preview: '完整日报内容',
        },
      ],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('自选股')).toBeInTheDocument();
    expect(await screen.findByText('美股自选')).toBeInTheDocument();
    expect(await screen.findByText('AAPL')).toBeInTheDocument();
    expect(await screen.findByText('report_20260420_2325.md')).toBeInTheDocument();
    expect(systemConfigApi.getConfig).toHaveBeenCalledTimes(1);
    expect(systemConfigApi.getPriceMonitorStatus).toHaveBeenCalledTimes(1);
    expect(stocksApi.getFutuStockList).toHaveBeenCalledTimes(1);
  });

  it('keeps long home side-panel lists inside fixed-height scroll areas', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(historyApi.getReportFiles).mockResolvedValue({
      total: 24,
      items: Array.from({ length: 24 }, (_, index) => ({
        filename: `report_20260420_${String(index).padStart(2, '0')}.md`,
        title: `分析报告 ${index}`,
        fileSize: 1024 + index,
        updatedAt: '2026-04-20T23:25:00Z',
        preview: `完整日报内容 ${index}`,
      })),
    });
    vi.mocked(systemConfigApi.getPriceMonitorStatus).mockResolvedValue({
      enabled: true,
      scheduleEnabled: true,
      runtimeActive: true,
      runtimeMode: 'price_monitor_only',
      intervalSeconds: 60,
      maxAnalysisAgeHours: 24,
      monitoredStocks: ['AAPL', 'NVDA'],
      usesStockListFallback: false,
      ruleSource: 'runtime',
      ruleCount: 16,
      activeRuleCount: 16,
      triggeredRuleCount: 8,
      lastRefreshAt: '2026-04-20T23:30:00Z',
      lastCheckAt: '2026-04-20T23:30:00Z',
      lastTriggeredAt: '2026-04-20T23:30:00Z',
      lastTriggeredCount: 8,
      lastError: '',
      message: 'ok',
      rules: Array.from({ length: 16 }, (_, index) => ({
        stockCode: index % 2 === 0 ? 'AAPL' : 'NVDA',
        pointKey: `take_profit_${index}`,
        pointLabel: '止盈位',
        signalType: 'take_profit' as const,
        direction: 'above' as const,
        directionLabel: '向上触发',
        price: 210 + index,
        status: index % 2 === 0 ? 'triggered' as const : 'active' as const,
        description: `第 ${index} 条监控信号`,
        analysisTime: '2026-04-20T23:00:00Z',
        referencePrice: 211 + index,
        queryId: `q-${index}`,
      })),
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('report_20260420_23.md')).toBeInTheDocument();
    expect(await screen.findByText('第 14 条监控信号')).toBeInTheDocument();
    expect(screen.getByText('开始分析')).toBeInTheDocument();

    const topPanels = screen.getByTestId('home-top-panels');
    expect(topPanels.className).toContain('auto-rows-[18rem]');

    for (const panelTitle of ['股票列表', '可立刻操作', '日志文件']) {
      const panel = screen.getByText(panelTitle).closest('aside');
      expect(panel).toBeTruthy();
      expect(panel?.className).toContain('h-full');
      expect(panel?.className).toContain('min-h-0');
      expect(panel?.className).toContain('overflow-hidden');
    }

    for (const testId of [
      'home-stock-list-panel-scroll',
      'home-actionable-panel-scroll',
      'home-report-file-panel-scroll',
    ]) {
      const scrollViewport = screen.getByTestId(testId);
      expect(scrollViewport.className).toContain('h-full');
      expect(scrollViewport.className).toContain('overflow-y-auto');
    }
  });

  it('supports one-click analysis for the currently selected stock list', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      accepted: [
        { taskId: 'task-1', stockCode: 'AAPL', status: 'pending', message: 'accepted' },
        { taskId: 'task-2', stockCode: 'NVDA', status: 'pending', message: 'accepted' },
      ],
      duplicates: [],
      message: 'ok',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const futuGroupLabel = await screen.findByText('美股自选');
    const futuGroupButton = futuGroupLabel.closest('button');
    expect(futuGroupButton).toBeTruthy();
    fireEvent.click(futuGroupButton as HTMLButtonElement);
    fireEvent.click(await screen.findByRole('button', { name: '一键分析 美股自选' }));

    await waitFor(() => {
      expect(analysisApi.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
        stockCodes: ['AAPL', 'NVDA'],
      }));
    });
  });

  it('supports selecting part of a stock list before analysis', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      accepted: [
        { taskId: 'task-1', stockCode: 'NVDA', status: 'pending', message: 'accepted' },
      ],
      duplicates: [],
      message: 'ok',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const futuGroupLabel = await screen.findByText('美股自选');
    const futuGroupButton = futuGroupLabel.closest('button');
    expect(futuGroupButton).toBeTruthy();
    fireEvent.click(futuGroupButton as HTMLButtonElement);
    fireEvent.click(await screen.findByRole('button', { name: '选择后分析' }));

    expect(await screen.findByText('当前列表共 2 只股票')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Apple · AAPL'));
    fireEvent.click(screen.getByRole('button', { name: '分析选中 (1)' }));

    await waitFor(() => {
      expect(analysisApi.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
        stockCodes: ['NVDA'],
      }));
    });
  });

  it('opens the log viewer page in a new tab when clicking a log file', async () => {
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null);
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(historyApi.getReportFiles).mockResolvedValue({
      total: 1,
      items: [
        {
          filename: 'report_20260420_2325.md',
          title: '分析报告 20260420 2325',
          fileSize: 1024,
          updatedAt: '2026-04-20T23:25:00Z',
          preview: '完整日报内容',
        },
      ],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByText('report_20260420_2325.md'));

    expect(historyApi.getReportFileContent).not.toHaveBeenCalled();
    expect(openSpy).toHaveBeenCalledWith(
      expect.stringContaining('/logs/report_20260420_2325.md'),
      '_blank',
      'noopener,noreferrer',
    );
    openSpy.mockRestore();
  });
});
