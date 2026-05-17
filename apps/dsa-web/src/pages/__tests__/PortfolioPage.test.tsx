import type React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createApiError, createParsedApiError } from '../../api/error';
import PortfolioPage from '../PortfolioPage';

const {
  getAccounts,
  getSnapshot,
  getRisk,
  getCorrelationRisk,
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
} = vi.hoisted(() => ({
  getAccounts: vi.fn(),
  getSnapshot: vi.fn(),
  getRisk: vi.fn(),
  getCorrelationRisk: vi.fn(),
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
}));

vi.mock('../../api/portfolio', () => ({
  portfolioApi: {
    getAccounts,
    getSnapshot,
    getRisk,
    getCorrelationRisk,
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
  },
}));

// PortfolioPage uses useNavigate for the P1-B "查看分析" jump; mock it
// so the legacy suite does not need to be wrapped in a Router.
const portfolioNavigateMock = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => portfolioNavigateMock,
  };
});

// P1-C — stub the trading-style API so tests for unrelated features
// don't hit the real axios client. Individual P1-C tests override these
// per-case via getLatestStyleMock / listSnapshotsMock below.
const getLatestStyleMock = vi.fn();
const listSnapshotsMock = vi.fn();
vi.mock('../../api/tradingStyle', () => ({
  tradingStyleApi: {
    getLatest: (...args: unknown[]) => getLatestStyleMock(...args),
    listSnapshots: (...args: unknown[]) => listSnapshotsMock(...args),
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

function makeSnapshot(options: {
  accountId?: number;
  fxStale?: boolean;
  accountCount?: number;
  positions?: Array<Record<string, unknown>>;
} = {}) {
  const accountId = options.accountId ?? 1;
  return {
    asOf: '2026-03-19',
    costMethod: 'fifo' as const,
    currency: 'CNY',
    accountCount: options.accountCount ?? 1,
    totalCash: 1000,
    totalMarketValue: 2000,
    totalEquity: 3000,
    realizedPnl: 0,
    unrealizedPnl: 0,
    feeTotal: 0,
    taxTotal: 0,
    fxStale: options.fxStale ?? true,
    accounts: [
      {
        accountId,
        accountName: `Account ${accountId}`,
        ownerId: null,
        broker: 'Demo',
        market: 'us',
        baseCurrency: 'CNY',
        asOf: '2026-03-19',
        costMethod: 'fifo' as const,
        totalCash: 1000,
        totalMarketValue: 2000,
        totalEquity: 3000,
        realizedPnl: 0,
        unrealizedPnl: 0,
        feeTotal: 0,
        taxTotal: 0,
        fxStale: options.fxStale ?? true,
        positions: options.positions ?? [],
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

function applyDefaultTradingStyleMocks() {
  // PortfolioPage mounts the TradingStylePanel whenever a single account
  // is selected. Default to a zero-trade profile so the empty-state path
  // renders silently in suites that aren't asserting on the panel.
  getLatestStyleMock.mockResolvedValue({
    accountId: 1,
    snapshotDate: '2026-05-16',
    sampleWindowDays: null,
    totalTradesConsidered: 0,
    dispositionRatio: { value: null, sampleSize: 0, confidence: 'no_data' },
    holdAsymmetry: { value: null, sampleSize: 0, confidence: 'no_data' },
    fomoScore: { value: null, sampleSize: 0, confidence: 'no_data' },
    planAdherence: { value: null, sampleSize: 0, confidence: 'no_data' },
    revengeGapHours: { value: null, sampleSize: 0, confidence: 'no_data' },
    concentrationHerfindahl: { value: null, sampleSize: 0, confidence: 'no_data' },
    sizingDispersion: { value: null, sampleSize: 0, confidence: 'no_data' },
    summary: '',
    computedAt: '2026-05-16T00:00:00',
  });
  listSnapshotsMock.mockResolvedValue([]);
  // P0-1 (M6): PortfolioPage now also mounts the CorrelationRiskCard.
  // Default to a quiet "no data" payload so unrelated suites do not have
  // to spell out a correlation snapshot in every beforeEach block.
  getCorrelationRisk.mockResolvedValue({
    asOf: '2026-05-15',
    accountId: 1,
    sampleDays: 0,
    var95Pct: null,
    maxDrawdownPct: null,
    topCorrelations: [],
    alerts: [],
    fxStale: false,
  });
}

describe('PortfolioPage FX refresh', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    applyDefaultTradingStyleMocks();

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
  });

  it('renders stale FX status with a manual refresh button', async () => {
    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('过期')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新汇率' })).toBeInTheDocument();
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

  it('renders backend-provided position valuation fields and stale missing-price hint', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({ fxStale: true, positions: [
      { symbol: 'HK00700', market: 'hk', currency: 'HKD', quantity: 10, avgCost: 400, totalCost: 4000, lastPrice: 420, marketValueBase: 4200, unrealizedPnlBase: 200, unrealizedPnlPct: 5, valuationCurrency: 'HKD', priceSource: 'history_close', priceDate: '2026-03-18', priceStale: true, priceAvailable: true },
      { symbol: 'AAPL', market: 'us', currency: 'USD', quantity: 5, avgCost: 100, totalCost: 500, lastPrice: 0, marketValueBase: 0, unrealizedPnlBase: 0, unrealizedPnlPct: null, valuationCurrency: 'USD', priceSource: 'missing', priceDate: null, priceStale: true, priceAvailable: false },
    ] }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('HK00700')).toBeInTheDocument();
    expect(screen.getByText('420.0000')).toBeInTheDocument();
    expect(screen.getByText('HKD 4,200.00')).toBeInTheDocument();
    expect(screen.getByText('+5.00%')).toBeInTheDocument();
    expect(screen.getByText('收盘价 · 2026-03-18')).toBeInTheDocument();
    expect(screen.getByText('缺价')).toBeInTheDocument();
    expect(screen.getAllByText('--').length).toBeGreaterThanOrEqual(2);

    const hkRow = screen.getByText('HK00700').closest('tr');
    const aaplRow = screen.getByText('AAPL').closest('tr');
    expect(hkRow).not.toBeNull();
    expect(aaplRow).not.toBeNull();

    const hkRowCells = within(hkRow as HTMLTableRowElement).getAllByRole('cell');
    const aaplRowCells = within(aaplRow as HTMLTableRowElement).getAllByRole('cell');
    // P0-2 (M6) added three trailing columns (距止损% / 距止盈% / R:R) — the
    // legacy `unrealizedPnlPct` cell now lives at index 7 (0-indexed),
    // not at the row tail.
    expect(hkRowCells[7]).toHaveClass('text-success');
    expect(aaplRowCells[7]).toHaveClass('text-secondary');
  });

  it('renders the FX-converted last_price_base in the price column for cross-currency positions', async () => {
    // P2-FX — backend now ships last_price_base alongside market_value_base so
    // the price column is denominated in the account base currency (HKD),
    // matching what the market-value column shows.
    getSnapshot.mockResolvedValueOnce(makeSnapshot({ fxStale: false, positions: [
      {
        symbol: 'AMD',
        market: 'us',
        currency: 'USD',
        quantity: 10,
        avgCost: 250,
        totalCost: 2500,
        lastPrice: 265,
        lastPriceBase: 265 * 7.8,
        marketValueBase: 10 * 265 * 7.8,
        unrealizedPnlBase: 10 * (265 - 250) * 7.8,
        unrealizedPnlPct: 6,
        valuationCurrency: 'HKD',
        priceSource: 'realtime_quote',
        priceProvider: 'unit-test',
        priceDate: '2026-05-17',
        priceStale: false,
        priceAvailable: true,
      },
    ] }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('AMD')).toBeInTheDocument();
    // Converted price 265 * 7.8 = 2067 — formatPositionPrice must surface
    // this, not the raw 265 USD price that would mislead the reader.
    expect(screen.getByText('2067.0000')).toBeInTheDocument();
    expect(screen.queryByText('265.0000')).not.toBeInTheDocument();
  });

  it('keeps last_price_base equal to last_price for same-currency positions', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({ fxStale: false, positions: [
      {
        symbol: 'HK00700',
        market: 'hk',
        currency: 'HKD',
        quantity: 100,
        avgCost: 300,
        totalCost: 30000,
        lastPrice: 320,
        lastPriceBase: 320,
        marketValueBase: 32000,
        unrealizedPnlBase: 2000,
        unrealizedPnlPct: 6.67,
        valuationCurrency: 'HKD',
        priceSource: 'realtime_quote',
        priceProvider: 'unit-test',
        priceDate: '2026-05-17',
        priceStale: false,
        priceAvailable: true,
      },
    ] }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('HK00700')).toBeInTheDocument();
    expect(screen.getByText('320.0000')).toBeInTheDocument();
  });

  it('falls back to last_price when last_price_base is absent on legacy responses', async () => {
    // Legacy snapshots from older backends may omit last_price_base.
    // The frontend must remain readable rather than rendering NaN or zero.
    getSnapshot.mockResolvedValueOnce(makeSnapshot({ fxStale: true, positions: [
      {
        symbol: 'INTC',
        market: 'us',
        currency: 'USD',
        quantity: 20,
        avgCost: 60,
        totalCost: 1200,
        lastPrice: 65,
        // lastPriceBase deliberately omitted to emulate a legacy response.
        marketValueBase: 65 * 20 * 7.8,
        unrealizedPnlBase: 20 * 5 * 7.8,
        unrealizedPnlPct: 8.33,
        valuationCurrency: 'HKD',
        priceSource: 'history_close',
        priceProvider: null,
        priceDate: '2026-05-15',
        priceStale: false,
        priceAvailable: true,
      },
    ] }));

    render(<PortfolioPage />);

    await waitForInitialLoad();

    expect(await screen.findByText('INTC')).toBeInTheDocument();
    // Without last_price_base we keep the raw last_price so the cell is
    // still informative; the rendered value falls back to 65.0000.
    expect(screen.getByText('65.0000')).toBeInTheDocument();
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

describe('PortfolioPage — trade ↔ analysis jump (P1-B)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    portfolioNavigateMock.mockReset();
    applyDefaultTradingStyleMocks();

    getAccounts.mockResolvedValue(makeAccounts());
    getSnapshot.mockResolvedValue(makeSnapshot({ accountId: 1, fxStale: false }));
    getRisk.mockResolvedValue(makeRisk());
    refreshFx.mockResolvedValue({
      asOf: '2026-03-19', accountCount: 1, pairCount: 1,
      updatedCount: 0, staleCount: 0, errorCount: 0,
    });
    listImportBrokers.mockResolvedValue({
      brokers: [{ broker: 'huatai', aliases: [], displayName: '华泰' }],
    });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
  });

  it('renders a "查看分析" button when a trade carries analysisHistoryId', async () => {
    listTrades.mockResolvedValue({
      items: [{
        id: 9001, accountId: 1, symbol: 'MU', market: 'us', currency: 'USD',
        tradeDate: '2026-05-15', side: 'buy', quantity: 10, price: 100,
        fee: 0, tax: 0, note: null, createdAt: '2026-05-15T00:00:00Z',
        analysisHistoryId: 42, analysisQueryId: 'qid-mu',
      }],
      total: 1, page: 1, pageSize: 20,
    });

    render(<PortfolioPage />);
    await waitForInitialLoad();

    const jumpButton = await screen.findByTestId('trade-view-analysis-9001');
    expect(jumpButton).toBeInTheDocument();
    fireEvent.click(jumpButton);
    expect(portfolioNavigateMock).toHaveBeenCalledWith('/?historyId=42');
  });

  it('shows "无关联分析" hint and no jump button when analysisHistoryId is null', async () => {
    listTrades.mockResolvedValue({
      items: [{
        id: 9002, accountId: 1, symbol: 'HK00100', market: 'hk', currency: 'HKD',
        tradeDate: '2026-05-15', side: 'buy', quantity: 100, price: 5,
        fee: 0, tax: 0, note: null, createdAt: '2026-05-15T00:00:00Z',
        analysisHistoryId: null, analysisQueryId: null,
      }],
      total: 1, page: 1, pageSize: 20,
    });

    render(<PortfolioPage />);
    await waitForInitialLoad();

    expect(await screen.findByTestId('trade-no-analysis-9002')).toBeInTheDocument();
    expect(screen.queryByTestId('trade-view-analysis-9002')).not.toBeInTheDocument();
    expect(portfolioNavigateMock).not.toHaveBeenCalled();
  });
});

describe('PortfolioPage — TradingStylePanel mounting (P1-C)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    portfolioNavigateMock.mockReset();
    applyDefaultTradingStyleMocks();

    getAccounts.mockResolvedValue(makeAccounts());
    getSnapshot.mockResolvedValue(makeSnapshot({ accountId: 1, fxStale: false }));
    getRisk.mockResolvedValue(makeRisk());
    refreshFx.mockResolvedValue({
      asOf: '2026-03-19', accountCount: 1, pairCount: 1,
      updatedCount: 0, staleCount: 0, errorCount: 0,
    });
    listImportBrokers.mockResolvedValue({
      brokers: [{ broker: 'huatai', aliases: [], displayName: '华泰' }],
    });
    listTrades.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
  });

  it('does NOT mount TradingStylePanel in "all accounts" view (no writable account)', async () => {
    render(<PortfolioPage />);
    await waitForInitialLoad();

    expect(screen.queryByTestId('trading-style-panel')).not.toBeInTheDocument();
    expect(getLatestStyleMock).not.toHaveBeenCalled();
  });

  it('mounts TradingStylePanel when a single account is selected and calls the API with that id', async () => {
    render(<PortfolioPage />);
    await waitForInitialLoad();

    const accountSelect = screen.getAllByRole('combobox')[0];
    fireEvent.change(accountSelect, { target: { value: '1' } });

    expect(await screen.findByTestId('trading-style-panel')).toBeInTheDocument();
    await waitFor(() => expect(getLatestStyleMock).toHaveBeenCalledWith({ accountId: 1 }));
    await waitFor(() => expect(listSnapshotsMock).toHaveBeenCalledWith({ accountId: 1, limit: 12 }));
  });
});

describe('PortfolioPage — visual layout (P2-3)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    portfolioNavigateMock.mockReset();
    applyDefaultTradingStyleMocks();

    getAccounts.mockResolvedValue(makeAccounts());
    getSnapshot.mockResolvedValue(makeSnapshot({ accountId: 1, fxStale: false }));
    getRisk.mockResolvedValue(makeRisk());
    refreshFx.mockResolvedValue({
      asOf: '2026-03-19', accountCount: 1, pairCount: 1,
      updatedCount: 0, staleCount: 0, errorCount: 0,
    });
    listImportBrokers.mockResolvedValue({
      brokers: [{ broker: 'huatai', aliases: [], displayName: '华泰' }],
    });
    listTrades.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
  });

  it('renders 4 stat tiles in a single horizontal row container', async () => {
    render(<PortfolioPage />);
    await waitForInitialLoad();

    const tiles = await screen.findByTestId('portfolio-stat-tiles');
    expect(tiles).toBeInTheDocument();
    expect(screen.getByTestId('stat-total-equity')).toBeInTheDocument();
    expect(screen.getByTestId('stat-total-mv')).toBeInTheDocument();
    expect(screen.getByTestId('stat-total-cash')).toBeInTheDocument();
    // Refresh FX button still reachable in the 4th tile
    expect(screen.getByRole('button', { name: '刷新汇率' })).toBeInTheDocument();
  });

  it('consolidates the 3 risk sub-panels into a single risk summary section', async () => {
    render(<PortfolioPage />);
    await waitForInitialLoad();

    const summary = await screen.findByTestId('portfolio-risk-summary');
    expect(summary).toBeInTheDocument();
    // The three sub-headings remain inside one card.
    expect(summary).toHaveTextContent('回撤监控');
    expect(summary).toHaveTextContent('止损接近预警');
    expect(summary).toHaveTextContent('口径');
  });
});

describe('PortfolioPage — event ledger grid rows (P2-4)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    portfolioNavigateMock.mockReset();
    applyDefaultTradingStyleMocks();

    getAccounts.mockResolvedValue(makeAccounts());
    getSnapshot.mockResolvedValue(makeSnapshot({ accountId: 1, fxStale: false }));
    getRisk.mockResolvedValue(makeRisk());
    refreshFx.mockResolvedValue({
      asOf: '2026-03-19', accountCount: 1, pairCount: 1,
      updatedCount: 0, staleCount: 0, errorCount: 0,
    });
    listImportBrokers.mockResolvedValue({
      brokers: [{ broker: 'huatai', aliases: [], displayName: '华泰' }],
    });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
  });

  it('renders trade rows with dedicated grid columns including the analysis jump and delete actions', async () => {
    listTrades.mockResolvedValue({
      items: [{
        id: 7001, accountId: 1, symbol: 'MU', market: 'us', currency: 'USD',
        tradeDate: '2026-05-15', side: 'buy', quantity: 10, price: 100,
        fee: 0, tax: 0, note: null, createdAt: '2026-05-15T00:00:00Z',
        analysisHistoryId: 42, analysisQueryId: 'qid-mu',
      }],
      total: 1, page: 1, pageSize: 20,
    });

    render(<PortfolioPage />);
    await waitForInitialLoad();

    const row = await screen.findByTestId('trade-row-7001');
    expect(row).toHaveTextContent('2026-05-15');
    expect(row).toHaveTextContent('买入');
    expect(row).toHaveTextContent('MU');
    expect(row).toHaveTextContent('100');
    // Analysis link button + delete button both reside in the same row
    expect(screen.getByTestId('trade-view-analysis-7001')).toBeInTheDocument();
  });

  it('renders cash rows in a 5-column grid with direction tone', async () => {
    listTrades.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCashLedger.mockResolvedValue({
      items: [{
        id: 8001, accountId: 1,
        eventDate: '2026-05-10', direction: 'in',
        amount: 5000, currency: 'USD',
        note: null, createdAt: '2026-05-10T00:00:00Z',
      }],
      total: 1, page: 1, pageSize: 20,
    });

    render(<PortfolioPage />);
    await waitForInitialLoad();

    // Switch to cash tab
    const eventTypeSelect = screen.getAllByRole('combobox').find((el) => {
      return Array.from(el.querySelectorAll('option')).some((o) => o.textContent === '资金流水');
    });
    expect(eventTypeSelect).toBeTruthy();
    fireEvent.change(eventTypeSelect!, { target: { value: 'cash' } });

    const row = await screen.findByTestId('cash-row-8001');
    expect(row).toHaveTextContent('2026-05-10');
    expect(row).toHaveTextContent('流入');
    expect(row).toHaveTextContent('5000');
    expect(row).toHaveTextContent('USD');
  });
});

describe('PortfolioPage — distance-to-stop / target / R:R columns (P0-2 M6)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    applyDefaultTradingStyleMocks();
    getAccounts.mockResolvedValue(makeAccounts());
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
    listImportBrokers.mockResolvedValue({ brokers: [] });
    listTrades.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCashLedger.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    listCorporateActions.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 });
    createAccount.mockResolvedValue({ id: 1 });
  });

  it('renders distance-to-stop / distance-to-target / R:R values for an enriched position', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      positions: [
        {
          symbol: 'AAPL', market: 'us', currency: 'USD',
          quantity: 10, avgCost: 100, totalCost: 1000,
          lastPrice: 110, lastPriceBase: 110, marketValueBase: 1100,
          unrealizedPnlBase: 100, unrealizedPnlPct: 10,
          valuationCurrency: 'USD',
          priceSource: 'realtime_quote', priceAvailable: true,
          stopLoss: 100, takeProfit: 150, idealBuy: 105,
          lastAnalysisAt: '2026-05-15T00:00:00',
          lastAnalysisHistoryId: 99,
        },
      ],
    }));

    render(<PortfolioPage />);
    await waitForInitialLoad();

    expect(await screen.findByText('AAPL')).toBeInTheDocument();
    // distance to stop = (110-100)/110 = 9.09%
    expect(screen.getByText('9.1%')).toBeInTheDocument();
    // distance to target = (150-110)/110 = 36.36%
    expect(screen.getByText('36.4%')).toBeInTheDocument();
    // R:R = (150-110)/(110-100) = 4.00
    expect(screen.getByText('4.00')).toBeInTheDocument();
  });

  it('renders em-dash when the backend has no recent analysis', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      positions: [
        {
          symbol: 'NOANA', market: 'us', currency: 'USD',
          quantity: 10, avgCost: 100, totalCost: 1000,
          lastPrice: 110, lastPriceBase: 110, marketValueBase: 1100,
          unrealizedPnlBase: 100, unrealizedPnlPct: 10,
          valuationCurrency: 'USD',
          priceSource: 'realtime_quote', priceAvailable: true,
          // analysis fields intentionally omitted — pre-P0-2 backend shape.
        },
      ],
    }));

    render(<PortfolioPage />);
    await waitForInitialLoad();

    const noAnaRow = (await screen.findByText('NOANA')).closest('tr');
    expect(noAnaRow).not.toBeNull();
    const cells = within(noAnaRow as HTMLTableRowElement).getAllByRole('cell');
    // three derived columns at the tail must render the em-dash.
    expect(cells[cells.length - 1].textContent).toBe('—');
    expect(cells[cells.length - 2].textContent).toBe('—');
    expect(cells[cells.length - 3].textContent).toBe('—');
  });

  it('default sort puts the most-at-risk position on top', async () => {
    getSnapshot.mockResolvedValueOnce(makeSnapshot({
      positions: [
        // Distance-to-stop = 9.09% (far from stop)
        {
          symbol: 'SAFE', market: 'us', currency: 'USD',
          quantity: 10, avgCost: 100, totalCost: 1000,
          lastPrice: 110, lastPriceBase: 110, marketValueBase: 1100,
          unrealizedPnlBase: 100, unrealizedPnlPct: 10,
          valuationCurrency: 'USD',
          priceSource: 'realtime_quote', priceAvailable: true,
          stopLoss: 100, takeProfit: 150,
          lastAnalysisAt: '2026-05-15T00:00:00', lastAnalysisHistoryId: 1,
        },
        // Distance-to-stop = 1.96% — closest to its stop and should bubble up
        {
          symbol: 'CLOSE', market: 'us', currency: 'USD',
          quantity: 10, avgCost: 100, totalCost: 1000,
          lastPrice: 102, lastPriceBase: 102, marketValueBase: 1020,
          unrealizedPnlBase: 20, unrealizedPnlPct: 2,
          valuationCurrency: 'USD',
          priceSource: 'realtime_quote', priceAvailable: true,
          stopLoss: 100, takeProfit: 150,
          lastAnalysisAt: '2026-05-15T00:00:00', lastAnalysisHistoryId: 2,
        },
      ],
    }));

    render(<PortfolioPage />);
    await waitForInitialLoad();

    // Wait for the rows to render and then check ordering.
    await screen.findByText('CLOSE');
    const allSymbols = screen.getAllByText(/^(SAFE|CLOSE)$/).map((el) => el.textContent);
    expect(allSymbols[0]).toBe('CLOSE');
    expect(allSymbols[1]).toBe('SAFE');
  });
});
