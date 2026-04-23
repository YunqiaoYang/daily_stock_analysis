import type React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createApiError, createParsedApiError } from '../../api/error';
import PortfolioPage from '../PortfolioPage';

const {
  getAccounts,
  getSnapshot,
  getRisk,
  refreshFx,
  listImportBrokers,
  listTrades,
  listCashLedger,
  listCorporateActions,
  createTrade,
  deleteTrade,
  createCashLedger,
  deleteCashLedger,
  createCorporateAction,
  deleteCorporateAction,
  parseCsvImport,
  commitCsvImport,
  createAccount,
  updateAccount,
  syncFutuAccount,
} = vi.hoisted(() => ({
  getAccounts: vi.fn(),
  getSnapshot: vi.fn(),
  getRisk: vi.fn(),
  refreshFx: vi.fn(),
  listImportBrokers: vi.fn(),
  listTrades: vi.fn(),
  listCashLedger: vi.fn(),
  listCorporateActions: vi.fn(),
  createTrade: vi.fn(),
  deleteTrade: vi.fn(),
  createCashLedger: vi.fn(),
  deleteCashLedger: vi.fn(),
  createCorporateAction: vi.fn(),
  deleteCorporateAction: vi.fn(),
  parseCsvImport: vi.fn(),
  commitCsvImport: vi.fn(),
  createAccount: vi.fn(),
  updateAccount: vi.fn(),
  syncFutuAccount: vi.fn(),
}));

vi.mock('../../api/portfolio', () => ({
  portfolioApi: {
    getAccounts,
    getSnapshot,
    getRisk,
    refreshFx,
    listImportBrokers,
    listTrades,
    listCashLedger,
    listCorporateActions,
    createTrade,
    deleteTrade,
    createCashLedger,
    deleteCashLedger,
    createCorporateAction,
    deleteCorporateAction,
    parseCsvImport,
    commitCsvImport,
    createAccount,
    updateAccount,
    syncFutuAccount,
  },
}));

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PieChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Pie: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Tooltip: () => null,
  Legend: () => null,
  Cell: () => null,
}));

type AccountItem = {
  id: number;
  name: string;
  market?: 'cn' | 'hk' | 'us';
  baseCurrency?: string;
};

function makeAccounts(items: AccountItem[] = [{ id: 1, name: 'Main' }]) {
  return {
    accounts: items.map((item) => ({
      id: item.id,
      name: item.name,
      broker: 'Demo',
      market: item.market ?? 'us',
      baseCurrency: item.baseCurrency ?? 'CNY',
      isActive: true,
      ownerId: null,
      createdAt: '2026-03-19T00:00:00Z',
      updatedAt: '2026-03-19T00:00:00Z',
    })),
  };
}

type SnapshotPosition = {
  symbol: string;
  market?: 'cn' | 'hk' | 'us';
  currency?: string;
  quantity?: number;
  avgCost?: number;
  totalCost?: number;
  lastPrice?: number;
  marketValueBase?: number;
  unrealizedPnlBase?: number;
  valuationCurrency?: string;
  marketValueBaseReliable?: boolean;
  unrealizedPnlBaseReliable?: boolean;
};

function makeSnapshot(options: {
  accountId?: number;
  fxStale?: boolean;
  accountCount?: number;
  positions?: SnapshotPosition[];
  market?: 'cn' | 'hk' | 'us';
  baseCurrency?: string;
  totalCash?: number;
  totalMarketValue?: number;
  totalEquity?: number;
  unrealizedPnl?: number;
} = {}) {
  const accountId = options.accountId ?? 1;
  const positions = (options.positions || []).map((item) => ({
    symbol: item.symbol,
    market: item.market ?? options.market ?? 'us',
    currency: item.currency ?? 'USD',
    quantity: item.quantity ?? 0,
    avgCost: item.avgCost ?? 0,
    totalCost: item.totalCost ?? 0,
    lastPrice: item.lastPrice ?? 0,
    marketValueBase: item.marketValueBase ?? 0,
    unrealizedPnlBase: item.unrealizedPnlBase ?? 0,
    valuationCurrency: item.valuationCurrency ?? options.baseCurrency ?? 'CNY',
    marketValueBaseReliable: item.marketValueBaseReliable ?? true,
    unrealizedPnlBaseReliable: item.unrealizedPnlBaseReliable ?? true,
  }));
  return {
    asOf: '2026-03-19',
    costMethod: 'fifo' as const,
    currency: options.baseCurrency ?? 'CNY',
    accountCount: options.accountCount ?? 1,
    totalCash: options.totalCash ?? 1000,
    totalMarketValue: options.totalMarketValue ?? 2000,
    totalEquity: options.totalEquity ?? 3000,
    realizedPnl: 0,
    unrealizedPnl: options.unrealizedPnl ?? 0,
    feeTotal: 0,
    taxTotal: 0,
    fxStale: options.fxStale ?? true,
    accounts: [
      {
        accountId,
        accountName: `Account ${accountId}`,
        ownerId: null,
        broker: 'Demo',
        market: options.market ?? 'us',
        baseCurrency: options.baseCurrency ?? 'CNY',
        asOf: '2026-03-19',
        costMethod: 'fifo' as const,
        totalCash: options.totalCash ?? 1000,
        totalMarketValue: options.totalMarketValue ?? 2000,
        totalEquity: options.totalEquity ?? 3000,
        realizedPnl: 0,
        unrealizedPnl: options.unrealizedPnl ?? 0,
        feeTotal: 0,
        taxTotal: 0,
        fxStale: options.fxStale ?? true,
        positions,
      },
    ],
  };
}

function makeRisk() {
  return {
    asOf: '2026-03-19',
    accountId: null,
    costMethod: 'fifo' as const,
    currency: 'CNY',
    thresholds: {},
    concentration: {
      totalMarketValue: 0,
      topWeightPct: 0,
      alert: false,
      topPositions: [],
    },
    sectorConcentration: {
      totalMarketValue: 0,
      topWeightPct: 0,
      alert: false,
      topSectors: [],
      coverage: {},
      errors: [],
    },
    drawdown: {
      seriesPoints: 0,
      maxDrawdownPct: 0,
      currentDrawdownPct: 0,
      alert: false,
      fxStale: false,
    },
    stopLoss: {
      nearAlert: false,
      triggeredCount: 0,
      nearCount: 0,
      items: [],
    },
  };
}

function deferredPromise<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function waitForInitialLoad() {
  await waitFor(() => expect(getAccounts).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(getSnapshot).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(getRisk).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(listTrades).toHaveBeenCalledTimes(1));
}

describe('PortfolioPage FX refresh', () => {
  beforeEach(() => {
    vi.clearAllMocks();

    getAccounts.mockResolvedValue(makeAccounts());
    getSnapshot.mockImplementation(async ({ accountId }: { accountId?: number } = {}) => makeSnapshot({ accountId, fxStale: true }));
    getRisk.mockResolvedValue(makeRisk());
    refreshFx.mockResolvedValue({
      asOf: '2026-03-19',
      accountCount: 1,
      refreshEnabled: true,
      disabledReason: null,
      pairCount: 1,
      updatedCount: 1,
      staleCount: 0,
      errorCount: 0,
    });
    listImportBrokers.mockResolvedValue({
      brokers: [{ broker: 'huatai', aliases: [], displayName: '华泰' }],
    });
    listTrades.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    createTrade.mockResolvedValue({ id: 1 });
    deleteTrade.mockResolvedValue({ deleted: 1 });
    createCashLedger.mockResolvedValue({ id: 1 });
    deleteCashLedger.mockResolvedValue({ deleted: 1 });
    createCorporateAction.mockResolvedValue({ id: 1 });
    deleteCorporateAction.mockResolvedValue({ deleted: 1 });
    parseCsvImport.mockResolvedValue({ broker: 'huatai', recordCount: 0, skippedCount: 0, errorCount: 0, records: [], errors: [] });
    commitCsvImport.mockResolvedValue({
      accountId: 1,
      recordCount: 0,
      insertedCount: 0,
      duplicateCount: 0,
      failedCount: 0,
      dryRun: true,
      errors: [],
    });
    createAccount.mockResolvedValue({ id: 1 });
    updateAccount.mockResolvedValue({
      id: 1,
      name: 'Main',
      broker: 'Demo',
      market: 'us',
      baseCurrency: 'USD',
      isActive: true,
      ownerId: null,
    });
    syncFutuAccount.mockResolvedValue({
      accountId: 1,
      asOf: '2026-03-19',
      connected: true,
      positionsCount: 1,
      seedTradeCount: 1,
      removedTradeCount: 0,
      removedCashCount: 0,
      cashAmount: 500,
      cashCurrency: 'USD',
      cashDirection: 'in',
      cashEntryCount: 1,
      summaryCurrency: 'USD',
      cashItems: [
        {
          currency: 'USD',
          cash: 500,
          frozenCash: 20,
          avlWithdrawalCash: 480,
          power: 900,
        },
      ],
      quotesUpdatedCount: 1,
      skippedPositions: 0,
      totalAssets: 720,
      marketVal: 220,
      warnings: [],
      message: '已从 Futu 同步 1 个持仓 和 1 条现金分录（in）',
    });
  });

  it('renders stale FX status with a manual refresh button', async () => {
    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('过期')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新汇率' })).toBeInTheDocument();
  });

  it('groups holdings by market, shows return rates, and falls back to asset-category concentration when sectors are unclassified', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      baseCurrency: 'CNY',
      totalCash: 500,
      totalMarketValue: 3200,
      totalEquity: 3700,
      unrealizedPnl: 400,
      positions: [
        {
          symbol: 'AAPL',
          market: 'us',
          currency: 'USD',
          quantity: 10,
          avgCost: 100,
          totalCost: 1000,
          lastPrice: 120,
          marketValueBase: 1200,
          unrealizedPnlBase: 200,
          valuationCurrency: 'CNY',
        },
        {
          symbol: '00700',
          market: 'hk',
          currency: 'HKD',
          quantity: 5,
          avgCost: 200,
          totalCost: 1000,
          lastPrice: 180,
          marketValueBase: 900,
          unrealizedPnlBase: -100,
          valuationCurrency: 'CNY',
        },
        {
          symbol: '510300',
          market: 'cn',
          currency: 'CNY',
          quantity: 100,
          avgCost: 10,
          totalCost: 1000,
          lastPrice: 11,
          marketValueBase: 1100,
          unrealizedPnlBase: 100,
          valuationCurrency: 'CNY',
        },
      ],
    }));
    getRisk.mockResolvedValueOnce({
      ...makeRisk(),
      sectorConcentration: {
        totalMarketValue: 3200,
        topWeightPct: 100,
        alert: true,
        topSectors: [
          {
            sector: 'UNCLASSIFIED',
            marketValueBase: 3200,
            weightPct: 100,
            symbolCount: 3,
            isAlert: true,
          },
        ],
        coverage: {},
        errors: [],
      },
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(screen.getByText('资产类别分布')).toBeInTheDocument();
    expect(screen.getByText('美股')).toBeInTheDocument();
    expect(screen.getByText('港股')).toBeInTheDocument();
    expect(screen.getByText('A股')).toBeInTheDocument();
    expect(screen.getByText('美股股票')).toBeInTheDocument();
    expect(screen.getByText('港股股票')).toBeInTheDocument();
    expect(screen.getByText('A股ETF')).toBeInTheDocument();
    expect(screen.getAllByText('USD 120.00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('USD 1,200.00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('HKD 900.00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('约 CNY 1,200.00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('约 CNY -100.00').length).toBeGreaterThan(0);
    expect(screen.getByText('14.29%')).toBeInTheDocument();
    expect(screen.getByText('20.00%')).toBeInTheDocument();
    expect(screen.getByText('-10.00%')).toBeInTheDocument();
  });

  it('groups trade events by market and renders category badges', async () => {
    listTrades.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          accountId: 1,
          tradeUid: null,
          symbol: 'AAPL',
          market: 'us',
          currency: 'USD',
          tradeDate: '2026-03-18',
          side: 'buy',
          quantity: 10,
          price: 120,
          fee: 0,
          tax: 0,
          note: null,
          createdAt: '2026-03-18T00:00:00Z',
        },
        {
          id: 2,
          accountId: 1,
          tradeUid: null,
          symbol: '00700',
          market: 'hk',
          currency: 'HKD',
          tradeDate: '2026-03-17',
          side: 'sell',
          quantity: 5,
          price: 380,
          fee: 0,
          tax: 0,
          note: null,
          createdAt: '2026-03-17T00:00:00Z',
        },
      ],
      total: 2,
      page: 1,
      pageSize: 20,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(screen.getByText('美股交易')).toBeInTheDocument();
    expect(screen.getByText('港股交易')).toBeInTheDocument();
    expect(screen.getAllByText('美股股票').length).toBeGreaterThan(0);
    expect(screen.getAllByText('港股股票').length).toBeGreaterThan(0);
  });

  it('hides misleading base-currency approximation when fx conversion fell back to 1:1', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      baseCurrency: 'HKD',
      positions: [
        {
          symbol: 'AAPL',
          market: 'us',
          currency: 'USD',
          quantity: 2,
          avgCost: 180,
          totalCost: 360,
          lastPrice: 201.39,
          marketValueBase: 402.78,
          unrealizedPnlBase: 42.78,
          valuationCurrency: 'HKD',
          marketValueBaseReliable: false,
          unrealizedPnlBaseReliable: false,
        },
      ],
    }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(screen.getByText('USD 402.78')).toBeInTheDocument();
    expect(screen.getAllByText('缺少 USD/HKD 汇率').length).toBeGreaterThan(0);
    expect(screen.queryByText('约 HKD 402.78')).not.toBeInTheDocument();
  });

  it('computes cross-currency position returns from local values instead of FX-driven base totals', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      baseCurrency: 'HKD',
      totalCash: 0,
      totalMarketValue: 1000,
      totalEquity: 1000,
      unrealizedPnl: 0,
      positions: [
        {
          symbol: 'AAPL',
          market: 'us',
          currency: 'USD',
          quantity: 10,
          avgCost: 100,
          totalCost: 1000,
          lastPrice: 100,
          marketValueBase: 1100,
          unrealizedPnlBase: 100,
          valuationCurrency: 'HKD',
        },
      ],
    }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(screen.getByText('USD 0.00')).toBeInTheDocument();
    expect(screen.getAllByText('0.00%').length).toBeGreaterThan(0);
    expect(screen.queryByText('10.00%')).not.toBeInTheDocument();
  });

  it('syncs the selected account from Futu and renders success feedback', async () => {
    render(<PortfolioPage />);

    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: '立即同步 Futu' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '立即同步 Futu' }));

    await waitFor(() => expect(syncFutuAccount).toHaveBeenCalledWith({ accountId: 1 }));
    expect(await screen.findByText('已从 Futu 同步 1 个持仓 和 1 条现金分录（in）')).toBeInTheDocument();
  });

  it('renders Futu raw summary after sync and saves account base currency', async () => {
    getAccounts.mockResolvedValueOnce(makeAccounts([{ id: 1, name: 'Main', baseCurrency: 'CNY' }]));
    getSnapshot.mockResolvedValueOnce(makeSnapshot({ accountId: 1, fxStale: true }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '立即同步 Futu' }));

    await waitFor(() => expect(syncFutuAccount).toHaveBeenCalledWith({ accountId: 1 }));
    expect(await screen.findByText('Futu 原始账户摘要')).toBeInTheDocument();
    expect(screen.getByText('USD 720.00')).toBeInTheDocument();
    expect(screen.getByText('冻结: USD 20.00')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('USD / HKD / CNY'), { target: { value: 'usd' } });
    fireEvent.click(screen.getByRole('button', { name: '保存基准币' }));

    await waitFor(() => expect(updateAccount).toHaveBeenCalledWith(1, { baseCurrency: 'USD' }));
  });

  it('clears the previous Futu summary and sync banner when switching to another account', async () => {
    getAccounts.mockResolvedValueOnce(makeAccounts([{ id: 1, name: 'Main' }, { id: 2, name: 'Alt' }]));
    getSnapshot.mockImplementation(async ({ accountId }: { accountId?: number } = {}) => (
      makeSnapshot({ accountId: accountId ?? 1, fxStale: true, accountCount: accountId ? 1 : 2 })
    ));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 1, costMethod: 'fifo' }));

    fireEvent.click(screen.getByRole('button', { name: '立即同步 Futu' }));

    await waitFor(() => expect(syncFutuAccount).toHaveBeenCalledWith({ accountId: 1 }));
    expect(await screen.findByText('USD 720.00')).toBeInTheDocument();
    expect(screen.getByText('已从 Futu 同步 1 个持仓 和 1 条现金分录（in）')).toBeInTheDocument();
    expect(screen.getByText(/最近同步：/)).toBeInTheDocument();

    fireEvent.change(accountSelect, { target: { value: '2' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 2, costMethod: 'fifo' }));

    expect(screen.queryByText('USD 720.00')).not.toBeInTheDocument();
    expect(screen.queryByText('已从 Futu 同步 1 个持仓 和 1 条现金分录（in）')).not.toBeInTheDocument();
    expect(screen.queryByText(/最近同步：/)).not.toBeInTheDocument();
    expect(
      screen.getByText('点击“立即同步 Futu”后，这里会展示 OpenD 返回的总资产、证券市值和逐币种现金明细，便于和台账口径对照。'),
    ).toBeInTheDocument();
  });

  it('drops late Futu sync results after switching to another account scope', async () => {
    getAccounts.mockResolvedValueOnce(makeAccounts([{ id: 1, name: 'Main' }, { id: 2, name: 'Alt' }]));
    getSnapshot.mockImplementation(async ({ accountId }: { accountId?: number } = {}) => {
      if (accountId === 2) {
        return makeSnapshot({ accountId: 2, fxStale: false });
      }
      return makeSnapshot({ accountId: accountId ?? 1, fxStale: true, accountCount: accountId ? 1 : 2 });
    });

    const pendingSync = deferredPromise<{
      accountId: number;
      asOf: string;
      connected: boolean;
      positionsCount: number;
      seedTradeCount: number;
      removedTradeCount: number;
      removedCashCount: number;
      cashAmount: number;
      cashCurrency: string;
      cashDirection: 'in' | 'out' | null;
      cashEntryCount: number;
      summaryCurrency: string | null;
      cashItems: Array<{
        currency: string;
        cash: number;
        frozenCash: number;
        avlWithdrawalCash: number;
        power: number;
      }>;
      quotesUpdatedCount: number;
      skippedPositions: number;
      totalAssets: number;
      marketVal: number;
      warnings: string[];
      message: string;
    }>();
    syncFutuAccount.mockImplementationOnce(() => pendingSync.promise);

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 1, costMethod: 'fifo' }));

    fireEvent.click(screen.getByRole('button', { name: '立即同步 Futu' }));
    await waitFor(() => expect(syncFutuAccount).toHaveBeenCalledWith({ accountId: 1 }));
    expect(await screen.findByRole('button', { name: '同步中...' })).toBeDisabled();

    fireEvent.change(accountSelect, { target: { value: '2' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 2, costMethod: 'fifo' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '立即同步 Futu' })).not.toBeDisabled());

    const snapshotCallsAfterSwitch = getSnapshot.mock.calls.length;
    const riskCallsAfterSwitch = getRisk.mock.calls.length;
    const tradeCallsAfterSwitch = listTrades.mock.calls.length;

    await act(async () => {
      pendingSync.resolve({
        accountId: 1,
        asOf: '2026-03-19',
        connected: true,
        positionsCount: 1,
        seedTradeCount: 1,
        removedTradeCount: 0,
        removedCashCount: 0,
        cashAmount: 500,
        cashCurrency: 'USD',
        cashDirection: 'in',
        cashEntryCount: 1,
        summaryCurrency: 'USD',
        cashItems: [],
        quotesUpdatedCount: 1,
        skippedPositions: 0,
        totalAssets: 720,
        marketVal: 220,
        warnings: [],
        message: '已从 Futu 同步 1 个持仓 和 1 条现金分录（in）',
      });
      await pendingSync.promise;
    });

    expect(getSnapshot).toHaveBeenCalledTimes(snapshotCallsAfterSwitch);
    expect(getRisk).toHaveBeenCalledTimes(riskCallsAfterSwitch);
    expect(listTrades).toHaveBeenCalledTimes(tradeCallsAfterSwitch);
    expect(screen.queryByText('已从 Futu 同步 1 个持仓 和 1 条现金分录（in）')).not.toBeInTheDocument();
  });

  it('keeps Futu auto-sync enabled across retryable busy errors', async () => {
    render(<PortfolioPage />);

    await waitForInitialLoad();
    syncFutuAccount
      .mockRejectedValueOnce(
        createApiError(
          createParsedApiError({
            title: '持仓账本正忙',
            message: '持仓账本正在处理另一笔变更，请稍后重试。',
            status: 409,
            category: 'portfolio_busy',
          }),
          {
            response: {
              status: 409,
              data: {
                error: 'portfolio_busy',
                message: 'Portfolio ledger is busy; please retry shortly.',
              },
            },
          },
        ),
      )
      .mockResolvedValueOnce({
        accountId: 1,
        asOf: '2026-03-19',
        connected: true,
        positionsCount: 1,
        seedTradeCount: 1,
        removedTradeCount: 0,
        removedCashCount: 0,
        cashAmount: 500,
        cashCurrency: 'USD',
        cashDirection: 'in',
        cashEntryCount: 1,
        summaryCurrency: 'USD',
        cashItems: [],
        quotesUpdatedCount: 1,
        skippedPositions: 0,
        totalAssets: 720,
        marketVal: 220,
        warnings: [],
        message: '已从 Futu 同步 1 个持仓 和 1 条现金分录（in）',
      });

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 1, costMethod: 'fifo' }));

    vi.useFakeTimers();

    try {
      fireEvent.click(screen.getByRole('button', { name: '开启自动同步' }));
      expect(screen.getByRole('button', { name: '关闭自动同步' })).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(15000);
      });
      expect(syncFutuAccount).toHaveBeenCalledTimes(1);
      expect(screen.getByText('自动同步待重试')).toBeInTheDocument();
      expect(
        screen.getByText('持仓账本正在处理另一笔变更，请稍后重试。自动同步会在下个轮询周期继续重试。'),
      ).toBeInTheDocument();
      expect(screen.queryByText('自动同步已停止')).not.toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(15000);
      });
      expect(syncFutuAccount).toHaveBeenCalledTimes(2);
      expect(screen.getByText('自动同步完成')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '关闭自动同步' })).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: '关闭自动同步' }));
    } finally {
      vi.useRealTimers();
    }
  });

  it('refreshes FX for a single selected account and only reloads snapshot/risk', async () => {
    getSnapshot
      .mockResolvedValueOnce(makeSnapshot({ fxStale: true }))
      .mockResolvedValueOnce(makeSnapshot({ accountId: 1, fxStale: true }))
      .mockResolvedValueOnce(makeSnapshot({ accountId: 1, fxStale: false }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });

    await waitFor(() => {
      expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 1, costMethod: 'fifo' });
    });

    const snapshotCallsBeforeRefresh = getSnapshot.mock.calls.length;
    const riskCallsBeforeRefresh = getRisk.mock.calls.length;
    const tradeCallsBeforeRefresh = listTrades.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    await waitFor(() => expect(refreshFx).toHaveBeenCalledWith({ accountId: 1 }));
    expect(await screen.findByText('汇率已刷新，共更新 1 对。')).toBeInTheDocument();
    await waitFor(() => expect(getSnapshot).toHaveBeenCalledTimes(snapshotCallsBeforeRefresh + 1));
    await waitFor(() => expect(getRisk).toHaveBeenCalledTimes(riskCallsBeforeRefresh + 1));
    expect(listTrades).toHaveBeenCalledTimes(tradeCallsBeforeRefresh);
    expect(listCashLedger).not.toHaveBeenCalled();
    expect(listCorporateActions).not.toHaveBeenCalled();
    expect(screen.getByText('最新')).toBeInTheDocument();
  });

  it('refreshes FX for the full portfolio without sending accountId and shows neutral feedback when no pair exists', async () => {
    refreshFx.mockResolvedValueOnce({
      asOf: '2026-03-19',
      accountCount: 1,
      refreshEnabled: true,
      disabledReason: null,
      pairCount: 0,
      updatedCount: 0,
      staleCount: 0,
      errorCount: 0,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    await waitFor(() => expect(refreshFx).toHaveBeenCalledWith({ accountId: undefined }));
    expect(await screen.findByText('当前范围无可刷新的汇率对。')).toBeInTheDocument();
  });

  it('shows disabled feedback when FX online refresh is disabled even without a disabled reason', async () => {
    refreshFx.mockResolvedValueOnce({
      asOf: '2026-03-19',
      accountCount: 1,
      refreshEnabled: false,
      pairCount: 1,
      updatedCount: 0,
      staleCount: 0,
      errorCount: 0,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    expect(await screen.findByText('汇率在线刷新已被禁用。')).toBeInTheDocument();
  });

  it('prefers disabled feedback over empty-pair feedback when refresh is disabled', async () => {
    refreshFx.mockResolvedValueOnce({
      asOf: '2026-03-19',
      accountCount: 1,
      refreshEnabled: false,
      disabledReason: 'portfolio_fx_update_disabled',
      pairCount: 0,
      updatedCount: 0,
      staleCount: 0,
      errorCount: 0,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    expect(await screen.findByText('汇率在线刷新已被禁用。')).toBeInTheDocument();
    expect(screen.queryByText('当前范围无可刷新的汇率对。')).not.toBeInTheDocument();
  });

  it('shows warning feedback when FX refresh still falls back to stale rates', async () => {
    refreshFx.mockResolvedValueOnce({
      asOf: '2026-03-19',
      accountCount: 1,
      pairCount: 2,
      updatedCount: 1,
      staleCount: 1,
      errorCount: 0,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    expect(await screen.findByText(/stale\/fallback 汇率/)).toBeInTheDocument();
  });

  it('shows warning feedback when FX refresh returns online errors without stale pairs', async () => {
    refreshFx.mockResolvedValueOnce({
      asOf: '2026-03-19',
      accountCount: 1,
      pairCount: 1,
      updatedCount: 0,
      staleCount: 0,
      errorCount: 1,
    });

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const snapshotCallsBeforeRefresh = getSnapshot.mock.calls.length;
    const riskCallsBeforeRefresh = getRisk.mock.calls.length;
    const tradeCallsBeforeRefresh = listTrades.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    expect(await screen.findByText(/在线刷新未完全成功/)).toBeInTheDocument();
    await waitFor(() => expect(getSnapshot).toHaveBeenCalledTimes(snapshotCallsBeforeRefresh + 1));
    await waitFor(() => expect(getRisk).toHaveBeenCalledTimes(riskCallsBeforeRefresh + 1));
    expect(listTrades).toHaveBeenCalledTimes(tradeCallsBeforeRefresh);
    expect(listCashLedger).not.toHaveBeenCalled();
    expect(listCorporateActions).not.toHaveBeenCalled();
  });

  it('restores the button state and shows the existing error alert when FX refresh fails', async () => {
    refreshFx.mockRejectedValueOnce(
      createApiError(
        createParsedApiError({
          title: '刷新失败',
          message: '汇率服务暂时不可用',
        }),
      ),
    );

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const refreshButton = screen.getByRole('button', { name: '刷新汇率' });
    fireEvent.click(refreshButton);

    const fxAlertTitle = await screen.findByText('刷新失败');
    expect(fxAlertTitle.closest('[role="alert"]')).toHaveTextContent('汇率服务暂时不可用');
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新汇率' })).not.toBeDisabled());
  });

  it('does not keep success feedback when snapshot reload fails after FX refresh succeeds', async () => {
    getSnapshot
      .mockResolvedValueOnce(makeSnapshot({ fxStale: true }))
      .mockRejectedValueOnce(
        createApiError(
          createParsedApiError({
            title: '快照刷新失败',
            message: '无法加载最新持仓快照',
          }),
        ),
      );

    render(<PortfolioPage />);

    await waitForInitialLoad();

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));

    const fxAlertTitle = await screen.findByText('快照刷新失败');
    expect(fxAlertTitle.closest('[role="alert"]')).toHaveTextContent('无法加载最新持仓快照');
    await waitFor(() => expect(screen.queryByText('汇率已刷新，共更新 1 对。')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新汇率' })).not.toBeDisabled());
  });

  it('drops late FX refresh results after switching to another account scope', async () => {
    getAccounts.mockResolvedValueOnce(makeAccounts([{ id: 1, name: 'Main' }, { id: 2, name: 'Alt' }]));
    getSnapshot.mockImplementation(async ({ accountId }: { accountId?: number } = {}) => {
      if (accountId === 2) {
        return makeSnapshot({ accountId: 2, fxStale: false });
      }
      return makeSnapshot({ accountId: accountId ?? 1, fxStale: true, accountCount: accountId ? 1 : 2 });
    });

    const pendingRefresh = deferredPromise<{
      asOf: string;
      accountCount: number;
      pairCount: number;
      updatedCount: number;
      staleCount: number;
      errorCount: number;
    }>();
    refreshFx.mockImplementationOnce(() => pendingRefresh.promise);

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 1, costMethod: 'fifo' }));

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));
    expect(await screen.findByRole('button', { name: '刷新中...' })).toBeDisabled();

    fireEvent.change(accountSelect, { target: { value: '2' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: 2, costMethod: 'fifo' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新汇率' })).not.toBeDisabled());

    const snapshotCallsAfterSwitch = getSnapshot.mock.calls.length;
    const riskCallsAfterSwitch = getRisk.mock.calls.length;

    await act(async () => {
      pendingRefresh.resolve({
        asOf: '2026-03-19',
        accountCount: 1,
        pairCount: 1,
        updatedCount: 1,
        staleCount: 0,
        errorCount: 0,
      });
      await pendingRefresh.promise;
    });

    expect(getSnapshot).toHaveBeenCalledTimes(snapshotCallsAfterSwitch);
    expect(getRisk).toHaveBeenCalledTimes(riskCallsAfterSwitch);
    expect(screen.queryByText('汇率已刷新，共更新 1 对。')).not.toBeInTheDocument();
  });

  it('drops late FX refresh results after switching cost method', async () => {
    const pendingRefresh = deferredPromise<{
      asOf: string;
      accountCount: number;
      pairCount: number;
      updatedCount: number;
      staleCount: number;
      errorCount: number;
    }>();
    refreshFx.mockImplementationOnce(() => pendingRefresh.promise);

    render(<PortfolioPage />);

    await waitForInitialLoad();

    const costMethodSelect = screen.getAllByRole('combobox')[1];

    fireEvent.click(screen.getByRole('button', { name: '刷新汇率' }));
    expect(await screen.findByRole('button', { name: '刷新中...' })).toBeDisabled();

    fireEvent.change(costMethodSelect, { target: { value: 'avg' } });
    await waitFor(() => expect(getSnapshot).toHaveBeenLastCalledWith({ accountId: undefined, costMethod: 'avg' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新汇率' })).not.toBeDisabled());

    const snapshotCallsAfterSwitch = getSnapshot.mock.calls.length;
    const riskCallsAfterSwitch = getRisk.mock.calls.length;

    await act(async () => {
      pendingRefresh.resolve({
        asOf: '2026-03-19',
        accountCount: 1,
        pairCount: 1,
        updatedCount: 1,
        staleCount: 0,
        errorCount: 0,
      });
      await pendingRefresh.promise;
    });

    expect(getSnapshot).toHaveBeenCalledTimes(snapshotCallsAfterSwitch);
    expect(getRisk).toHaveBeenCalledTimes(riskCallsAfterSwitch);
    expect(screen.queryByText('汇率已刷新，共更新 1 对。')).not.toBeInTheDocument();
  });
});
