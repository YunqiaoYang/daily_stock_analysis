import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Pie, PieChart, ResponsiveContainer, Tooltip, Legend, Cell } from 'recharts';
import { portfolioApi } from '../api/portfolio';
import type { ParsedApiError } from '../api/error';
import { getParsedApiError } from '../api/error';
import { ApiErrorAlert, Card, Badge, ConfirmDialog, EmptyState, InlineAlert } from '../components/common';
import { toDateInputValue } from '../utils/format';
import type {
  PortfolioAccountItem,
  PortfolioCashDirection,
  PortfolioCashLedgerListItem,
  PortfolioCorporateActionListItem,
  PortfolioCorporateActionType,
  PortfolioCostMethod,
  PortfolioFxRefreshResponse,
  PortfolioFutuSyncResponse,
  PortfolioImportBrokerItem,
  PortfolioImportCommitResponse,
  PortfolioImportParseResponse,
  PortfolioPositionItem,
  PortfolioRiskResponse,
  PortfolioSide,
  PortfolioSnapshotResponse,
  PortfolioTradeListItem,
} from '../types/portfolio';

const PIE_COLORS = ['#00d4ff', '#00ff88', '#ffaa00', '#ff7a45', '#7f8cff', '#ff4466'];
const DEFAULT_PAGE_SIZE = 20;
const FUTU_AUTO_SYNC_INTERVAL_MS = 15000;
const FALLBACK_BROKERS: PortfolioImportBrokerItem[] = [
  { broker: 'huatai', aliases: [], displayName: '华泰' },
  { broker: 'citic', aliases: ['zhongxin'], displayName: '中信' },
  { broker: 'cmb', aliases: ['cmbchina', 'zhaoshang'], displayName: '招商' },
];

type AccountOption = 'all' | number;
type EventType = 'trade' | 'cash' | 'corporate';

type FlatPosition = PortfolioPositionItem & {
  accountId: number;
  accountName: string;
};

type EnrichedPosition = FlatPosition & {
  assetCategory: string;
  marketLabel: string;
  returnPct: number | null;
  localMarketValue: number;
  localUnrealizedPnl: number;
};

type PendingDelete =
  | { eventType: 'trade'; id: number; message: string }
  | { eventType: 'cash'; id: number; message: string }
  | { eventType: 'corporate'; id: number; message: string };

type FxRefreshFeedback = {
  tone: 'neutral' | 'success' | 'warning';
  text: string;
};

type FxRefreshContext = {
  viewKey: string;
  requestId: number;
};

type FutuSyncFeedback = {
  variant: PortfolioAlertVariant;
  title: string;
  message: string;
};

type PortfolioAlertVariant = 'info' | 'success' | 'warning' | 'danger';

const PORTFOLIO_INPUT_CLASS =
  'input-surface input-focus-glow h-11 w-full rounded-xl border bg-transparent px-4 text-sm transition-all focus:outline-none disabled:cursor-not-allowed disabled:opacity-60';
const PORTFOLIO_SELECT_CLASS = `${PORTFOLIO_INPUT_CLASS} appearance-none pr-10`;
const PORTFOLIO_FILE_PICKER_CLASS =
  'input-surface input-focus-glow flex h-11 w-full cursor-pointer items-center justify-center rounded-xl border bg-transparent px-4 text-sm transition-all focus:outline-none disabled:cursor-not-allowed disabled:opacity-60';
const MARKET_DISPLAY_ORDER = ['us', 'hk', 'cn'] as const;
const CN_ETF_PREFIXES = ['15', '16', '18', '51', '52', '56', '58'];

function normalizePortfolioMarket(value: string | undefined | null): 'cn' | 'hk' | 'us' | 'other' {
  const normalized = String(value || '').trim().toLowerCase();
  if (normalized === 'cn' || normalized === 'hk' || normalized === 'us') {
    return normalized;
  }
  return 'other';
}

function getMarketLabel(value: string | undefined | null): string {
  const normalized = normalizePortfolioMarket(value);
  if (normalized === 'us') return '美股';
  if (normalized === 'hk') return '港股';
  if (normalized === 'cn') return 'A股';
  return '其他市场';
}

function getMarketBadgeVariant(value: string | undefined | null): 'success' | 'warning' | 'info' | 'default' {
  const normalized = normalizePortfolioMarket(value);
  if (normalized === 'cn') return 'success';
  if (normalized === 'hk') return 'warning';
  if (normalized === 'us') return 'info';
  return 'default';
}

function getMarketSortOrder(value: string | undefined | null): number {
  const normalized = normalizePortfolioMarket(value);
  const order = MARKET_DISPLAY_ORDER.indexOf(normalized as typeof MARKET_DISPLAY_ORDER[number]);
  return order >= 0 ? order : MARKET_DISPLAY_ORDER.length;
}

function inferAssetCategory(symbol: string | undefined | null, market: string | undefined | null): string {
  const normalizedMarket = normalizePortfolioMarket(market);
  const normalizedSymbol = String(symbol || '').trim().toUpperCase();
  if (!normalizedSymbol) {
    return `${getMarketLabel(normalizedMarket)}资产`;
  }

  if (
    normalizedMarket === 'cn'
    && /^\d{6}$/.test(normalizedSymbol)
    && CN_ETF_PREFIXES.some((prefix) => normalizedSymbol.startsWith(prefix))
  ) {
    return 'A股ETF';
  }

  if (normalizedMarket === 'hk' && /^0?(?:28|30|31|34|90)\d{2,3}$/.test(normalizedSymbol)) {
    return '港股ETF';
  }

  if (normalizedMarket === 'us' && (normalizedSymbol.endsWith('Y') || normalizedSymbol.endsWith('F'))) {
    return '美股ADR / OTC';
  }

  if (normalizedMarket === 'us') return '美股股票';
  if (normalizedMarket === 'hk') return '港股股票';
  if (normalizedMarket === 'cn') return 'A股股票';
  return '其他资产';
}

function calculateReturnPct(
  marketValueBase: number | undefined | null,
  unrealizedPnlBase: number | undefined | null,
): number | null {
  const marketValue = Number(marketValueBase || 0);
  const pnl = Number(unrealizedPnlBase || 0);
  const costBasis = marketValue - pnl;
  if (!Number.isFinite(costBasis) || Math.abs(costBasis) < 1e-8) {
    return null;
  }
  return (pnl / costBasis) * 100;
}

function calculateLocalMarketValue(position: Pick<PortfolioPositionItem, 'quantity' | 'lastPrice'>): number {
  return Number(position.quantity || 0) * Number(position.lastPrice || 0);
}

function calculateLocalUnrealizedPnl(
  position: Pick<PortfolioPositionItem, 'quantity' | 'lastPrice' | 'totalCost'>,
): number {
  return calculateLocalMarketValue(position) - Number(position.totalCost || 0);
}

function formatGroupMetricLabel(
  positions: Array<{ currency: string; localMarketValue: number }>,
): string {
  if (positions.length === 0) return '暂无持仓';
  const currencies = Array.from(new Set(
    positions
      .map((item) => String(item.currency || '').trim().toUpperCase())
      .filter(Boolean),
  ));
  if (currencies.length !== 1) {
    return `${positions.length} 项 · 多币种持仓`;
  }
  const totalMarketValue = positions.reduce((sum, item) => sum + Number(item.localMarketValue || 0), 0);
  return `${positions.length} 项 · 市值 ${formatMoney(totalMarketValue, currencies[0])}`;
}

function isMeaningfulSectorLabel(value: string | undefined | null): boolean {
  const normalized = String(value || '').trim().toLowerCase();
  return Boolean(normalized) && normalized !== 'unclassified';
}

function getTodayIso(): string {
  return toDateInputValue(new Date());
}

function formatMoney(value: number | undefined | null, currency = 'CNY'): string {
  if (value == null || Number.isNaN(value)) return '--';
  return `${currency} ${Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatPrice(value: number | undefined | null, currency = 'CNY'): string {
  if (value == null || Number.isNaN(value)) return '--';
  return `${currency} ${Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  })}`;
}

function formatFxPairHint(fromCurrency: string, toCurrency: string): string {
  return `缺少 ${fromCurrency}/${toCurrency} 汇率`;
}

function formatNumber(value: number | undefined | null): string {
  if (value == null || Number.isNaN(value)) return '--';
  return Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function formatOptionalMoney(value: number | undefined | null, currency?: string | null): string {
  if (value == null || Number.isNaN(value)) return '--';
  if (currency && currency.trim()) {
    return formatMoney(value, currency.trim());
  }
  return formatNumber(value);
}

function formatPct(value: number | undefined | null): string {
  if (value == null || Number.isNaN(value)) return '--';
  return `${value.toFixed(2)}%`;
}

function formatSideLabel(value: PortfolioSide): string {
  return value === 'buy' ? '买入' : '卖出';
}

function formatCashDirectionLabel(value: PortfolioCashDirection): string {
  return value === 'in' ? '流入' : '流出';
}

function formatCorporateActionLabel(value: PortfolioCorporateActionType): string {
  return value === 'cash_dividend' ? '现金分红' : '拆并股调整';
}

function formatBrokerLabel(value: string, displayName?: string): string {
  if (displayName && displayName.trim()) return `${value}（${displayName.trim()}）`;
  if (value === 'huatai') return 'huatai（华泰）';
  if (value === 'citic') return 'citic（中信）';
  if (value === 'cmb') return 'cmb（招商）';
  return value;
}

function buildFxRefreshFeedback(data: PortfolioFxRefreshResponse): FxRefreshFeedback {
  if (data.refreshEnabled === false) {
    return {
      tone: 'neutral',
      text: '汇率在线刷新已被禁用。',
    };
  }

  if (data.pairCount === 0) {
    return {
      tone: 'neutral',
      text: '当前范围无可刷新的汇率对。',
    };
  }

  if (data.updatedCount > 0 && data.staleCount === 0 && data.errorCount === 0) {
    return {
      tone: 'success',
      text: `汇率已刷新，共更新 ${data.updatedCount} 对。`,
    };
  }

  const summary = `更新 ${data.updatedCount} 对，仍过期 ${data.staleCount} 对，失败 ${data.errorCount} 对。`;
  if (data.staleCount > 0) {
    return {
      tone: 'warning',
      text: `已尝试刷新，但仍有部分货币对使用 stale/fallback 汇率。${summary}`,
    };
  }

  return {
    tone: 'warning',
    text: `在线刷新未完全成功。${summary}`,
  };
}

function getFxRefreshFeedbackVariant(tone: FxRefreshFeedback['tone']): PortfolioAlertVariant {
  if (tone === 'success') return 'success';
  if (tone === 'warning') return 'warning';
  return 'info';
}

function getCsvParseVariant(result: PortfolioImportParseResponse): PortfolioAlertVariant {
  return result.errorCount > 0 || result.skippedCount > 0 ? 'warning' : 'info';
}

function getCsvCommitVariant(result: PortfolioImportCommitResponse, isDryRun: boolean): PortfolioAlertVariant {
  if (isDryRun) return 'info';
  return result.failedCount > 0 || result.duplicateCount > 0 ? 'warning' : 'success';
}

function buildFutuSyncFeedback(result: PortfolioFutuSyncResponse, autoSync = false): FutuSyncFeedback {
  const title = autoSync ? '自动同步完成' : 'Futu 同步完成';
  if ((result.warnings?.length || 0) > 0 || result.skippedPositions > 0) {
    return {
      variant: 'warning',
      title,
      message: result.message,
    };
  }
  return {
    variant: 'success',
    title,
    message: result.message,
  };
}

function isRetryableFutuAutoSyncError(error: ParsedApiError): boolean {
  if (
    error.category === 'portfolio_busy'
    || error.category === 'request_timeout'
    || error.category === 'upstream_timeout'
    || error.category === 'upstream_network'
    || error.category === 'local_connection_failed'
  ) {
    return true;
  }

  return (
    error.status === 408
    || error.status === 425
    || error.status === 429
    || error.status === 500
    || error.status === 502
    || error.status === 503
    || error.status === 504
  );
}

const PortfolioPage: React.FC = () => {
  // Set page title
  useEffect(() => {
    document.title = '持仓分析 - DSA';
  }, []);

  const [accounts, setAccounts] = useState<PortfolioAccountItem[]>([]);
  const [selectedAccount, setSelectedAccount] = useState<AccountOption>('all');
  const [showCreateAccount, setShowCreateAccount] = useState(false);
  const [accountCreating, setAccountCreating] = useState(false);
  const [accountCreateError, setAccountCreateError] = useState<string | null>(null);
  const [accountCreateSuccess, setAccountCreateSuccess] = useState<string | null>(null);
  const [accountForm, setAccountForm] = useState({
    name: '',
    broker: 'Demo',
    market: 'cn' as 'cn' | 'hk' | 'us',
    baseCurrency: 'CNY',
  });
  const [costMethod, setCostMethod] = useState<PortfolioCostMethod>('fifo');
  const [snapshot, setSnapshot] = useState<PortfolioSnapshotResponse | null>(null);
  const [risk, setRisk] = useState<PortfolioRiskResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [fxRefreshing, setFxRefreshing] = useState(false);
  const [fxRefreshFeedback, setFxRefreshFeedback] = useState<FxRefreshFeedback | null>(null);
  const [futuSyncing, setFutuSyncing] = useState(false);
  const [futuAutoSyncEnabled, setFutuAutoSyncEnabled] = useState(false);
  const [futuSyncFeedback, setFutuSyncFeedback] = useState<FutuSyncFeedback | null>(null);
  const [futuLastSyncedAt, setFutuLastSyncedAt] = useState<string | null>(null);
  const [futuSummary, setFutuSummary] = useState<PortfolioFutuSyncResponse | null>(null);
  const [accountBaseCurrencyInput, setAccountBaseCurrencyInput] = useState('CNY');
  const [accountUpdating, setAccountUpdating] = useState(false);
  const [accountUpdateFeedback, setAccountUpdateFeedback] = useState<string | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const [riskWarning, setRiskWarning] = useState<string | null>(null);
  const [writeWarning, setWriteWarning] = useState<string | null>(null);

  const [brokers, setBrokers] = useState<PortfolioImportBrokerItem[]>([]);
  const [selectedBroker, setSelectedBroker] = useState('huatai');
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvDryRun, setCsvDryRun] = useState(true);
  const [csvParsing, setCsvParsing] = useState(false);
  const [csvCommitting, setCsvCommitting] = useState(false);
  const [csvParseResult, setCsvParseResult] = useState<PortfolioImportParseResponse | null>(null);
  const [csvCommitResult, setCsvCommitResult] = useState<PortfolioImportCommitResponse | null>(null);
  const [brokerLoadWarning, setBrokerLoadWarning] = useState<string | null>(null);

  const [eventType, setEventType] = useState<EventType>('trade');
  const [eventDateFrom, setEventDateFrom] = useState('');
  const [eventDateTo, setEventDateTo] = useState('');
  const [eventSymbol, setEventSymbol] = useState('');
  const [eventSide, setEventSide] = useState<'' | PortfolioSide>('');
  const [eventDirection, setEventDirection] = useState<'' | PortfolioCashDirection>('');
  const [eventActionType, setEventActionType] = useState<'' | PortfolioCorporateActionType>('');
  const [eventPage, setEventPage] = useState(1);
  const [eventTotal, setEventTotal] = useState(0);
  const [eventLoading, setEventLoading] = useState(false);
  const [tradeEvents, setTradeEvents] = useState<PortfolioTradeListItem[]>([]);
  const [cashEvents, setCashEvents] = useState<PortfolioCashLedgerListItem[]>([]);
  const [corporateEvents, setCorporateEvents] = useState<PortfolioCorporateActionListItem[]>([]);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const [tradeForm, setTradeForm] = useState({
    symbol: '',
    tradeDate: getTodayIso(),
    side: 'buy' as PortfolioSide,
    quantity: '',
    price: '',
    fee: '',
    tax: '',
    tradeUid: '',
    note: '',
  });
  const [cashForm, setCashForm] = useState({
    eventDate: getTodayIso(),
    direction: 'in' as PortfolioCashDirection,
    amount: '',
    currency: '',
    note: '',
  });
  const [corpForm, setCorpForm] = useState({
    symbol: '',
    effectiveDate: getTodayIso(),
    actionType: 'cash_dividend' as PortfolioCorporateActionType,
    cashDividendPerShare: '',
    splitRatio: '',
    note: '',
  });

  const queryAccountId = selectedAccount === 'all' ? undefined : selectedAccount;
  const refreshViewKey = `${selectedAccount === 'all' ? 'all' : `account:${selectedAccount}`}:cost:${costMethod}`;
  const futuSyncViewKey = [
    refreshViewKey,
    `event:${eventType}`,
    `from:${eventDateFrom || '-'}`,
    `to:${eventDateTo || '-'}`,
    `symbol:${eventSymbol || '-'}`,
    `side:${eventSide || '-'}`,
    `direction:${eventDirection || '-'}`,
    `action:${eventActionType || '-'}`,
    `page:${eventPage}`,
  ].join(':');
  const refreshContextRef = useRef<FxRefreshContext>({ viewKey: refreshViewKey, requestId: 0 });
  const futuSyncContextRef = useRef<FxRefreshContext>({ viewKey: futuSyncViewKey, requestId: 0 });
  const futuSyncingRef = useRef(false);
  const hasAccounts = accounts.length > 0;
  const implicitSingleAccount = selectedAccount === 'all' && accounts.length === 1 ? accounts[0] : undefined;
  const writableAccount = selectedAccount === 'all'
    ? implicitSingleAccount
    : accounts.find((item) => item.id === selectedAccount);
  const writableAccountId = writableAccount?.id;
  const writeBlocked = !writableAccountId;
  const totalEventPages = Math.max(1, Math.ceil(eventTotal / DEFAULT_PAGE_SIZE));
  const currentEventCount = eventType === 'trade'
    ? tradeEvents.length
    : eventType === 'cash'
      ? cashEvents.length
      : corporateEvents.length;

  const isActiveRefreshContext = (requestedViewKey: string, requestedRequestId: number) => {
    return (
      refreshContextRef.current.viewKey === requestedViewKey
      && refreshContextRef.current.requestId === requestedRequestId
    );
  };

  const isActiveFutuSyncContext = (requestedViewKey: string, requestedRequestId: number) => {
    return (
      futuSyncContextRef.current.viewKey === requestedViewKey
      && futuSyncContextRef.current.requestId === requestedRequestId
    );
  };

  const loadAccounts = useCallback(async () => {
    try {
      const response = await portfolioApi.getAccounts(false);
      const items = response.accounts || [];
      setAccounts(items);
      setSelectedAccount((prev) => {
        if (items.length === 0) return 'all';
        if (prev !== 'all' && !items.some((item) => item.id === prev)) return items[0].id;
        return prev;
      });
      if (items.length === 0) setShowCreateAccount(true);
    } catch (err) {
      setError(getParsedApiError(err));
    }
  }, []);

  const loadBrokers = useCallback(async () => {
    try {
      const response = await portfolioApi.listImportBrokers();
      const brokerItems = response.brokers || [];
      if (brokerItems.length === 0) {
        setBrokers(FALLBACK_BROKERS);
        setBrokerLoadWarning('券商列表接口返回为空，已回退为内置券商列表（华泰/中信/招商）。');
        if (!FALLBACK_BROKERS.some((item) => item.broker === selectedBroker)) {
          setSelectedBroker(FALLBACK_BROKERS[0].broker);
        }
        return;
      }
      setBrokers(brokerItems);
      setBrokerLoadWarning(null);
      if (!brokerItems.some((item) => item.broker === selectedBroker)) {
        setSelectedBroker(brokerItems[0].broker);
      }
    } catch {
      setBrokers(FALLBACK_BROKERS);
      setBrokerLoadWarning('券商列表接口不可用，已回退为内置券商列表（华泰/中信/招商）。');
      if (!FALLBACK_BROKERS.some((item) => item.broker === selectedBroker)) {
        setSelectedBroker(FALLBACK_BROKERS[0].broker);
      }
    }
  }, [selectedBroker]);

  const loadSnapshotAndRisk = useCallback(async () => {
    setIsLoading(true);
    setRiskWarning(null);
    try {
      const snapshotData = await portfolioApi.getSnapshot({
        accountId: queryAccountId,
        costMethod,
      });
      setSnapshot(snapshotData);
      setError(null);

      try {
        const riskData = await portfolioApi.getRisk({
          accountId: queryAccountId,
          costMethod,
        });
        setRisk(riskData);
      } catch (riskErr) {
        setRisk(null);
        const parsed = getParsedApiError(riskErr);
        setRiskWarning(parsed.message || '风险数据获取失败，已降级为仅展示快照数据。');
      }
    } catch (err) {
      setSnapshot(null);
      setRisk(null);
      setError(getParsedApiError(err));
    } finally {
      setIsLoading(false);
    }
  }, [queryAccountId, costMethod]);

  const loadEventsPage = useCallback(async (page: number) => {
    setEventLoading(true);
    try {
      if (eventType === 'trade') {
        const response = await portfolioApi.listTrades({
          accountId: queryAccountId,
          dateFrom: eventDateFrom || undefined,
          dateTo: eventDateTo || undefined,
          symbol: eventSymbol || undefined,
          side: eventSide || undefined,
          page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        setTradeEvents(response.items || []);
        setEventTotal(response.total || 0);
      } else if (eventType === 'cash') {
        const response = await portfolioApi.listCashLedger({
          accountId: queryAccountId,
          dateFrom: eventDateFrom || undefined,
          dateTo: eventDateTo || undefined,
          direction: eventDirection || undefined,
          page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        setCashEvents(response.items || []);
        setEventTotal(response.total || 0);
      } else {
        const response = await portfolioApi.listCorporateActions({
          accountId: queryAccountId,
          dateFrom: eventDateFrom || undefined,
          dateTo: eventDateTo || undefined,
          symbol: eventSymbol || undefined,
          actionType: eventActionType || undefined,
          page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        setCorporateEvents(response.items || []);
        setEventTotal(response.total || 0);
      }
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setEventLoading(false);
    }
  }, [
    eventActionType,
    eventDateFrom,
    eventDateTo,
    eventDirection,
    eventSide,
    eventSymbol,
    eventType,
    queryAccountId,
  ]);

  const loadEvents = useCallback(async () => {
    await loadEventsPage(eventPage);
  }, [eventPage, loadEventsPage]);

  const refreshPortfolioData = useCallback(async (page = eventPage) => {
    await Promise.all([loadSnapshotAndRisk(), loadEventsPage(page)]);
  }, [eventPage, loadEventsPage, loadSnapshotAndRisk]);

  useEffect(() => {
    void loadAccounts();
    void loadBrokers();
  }, [loadAccounts, loadBrokers]);

  useEffect(() => {
    void loadSnapshotAndRisk();
  }, [loadSnapshotAndRisk]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  useEffect(() => {
    refreshContextRef.current = {
      viewKey: refreshViewKey,
      requestId: refreshContextRef.current.requestId + 1,
    };
    setFxRefreshing(false);
    setFxRefreshFeedback(null);
  }, [refreshViewKey]);

  useEffect(() => {
    const hadInFlightFutuSync = futuSyncingRef.current;
    futuSyncContextRef.current = {
      viewKey: futuSyncViewKey,
      requestId: futuSyncContextRef.current.requestId + 1,
    };
    futuSyncingRef.current = false;
    setFutuSyncing(false);
    if (hadInFlightFutuSync) {
      setEventLoading(false);
    }
  }, [futuSyncViewKey]);

  useEffect(() => {
    futuSyncingRef.current = futuSyncing;
  }, [futuSyncing]);

  useEffect(() => {
    setEventPage(1);
  }, [eventType, queryAccountId, eventDateFrom, eventDateTo, eventSymbol, eventSide, eventDirection, eventActionType]);

  useEffect(() => {
    if (!writeBlocked) {
      setWriteWarning(null);
    }
  }, [writeBlocked]);

  useEffect(() => {
    if (!writableAccountId) {
      setFutuAutoSyncEnabled(false);
    }
    setFutuSyncFeedback(null);
    setFutuSummary(null);
    setFutuLastSyncedAt(null);
    setAccountUpdateFeedback(null);
  }, [writableAccountId]);

  useEffect(() => {
    if (!writableAccount) {
      setAccountBaseCurrencyInput('CNY');
      return;
    }
    setAccountBaseCurrencyInput((writableAccount.baseCurrency || 'CNY').toUpperCase());
  }, [writableAccount]);

  const portfolioReturnPct = useMemo(() => {
    if (!snapshot) return null;
    return calculateReturnPct(snapshot.totalMarketValue, snapshot.unrealizedPnl);
  }, [snapshot]);

  const positionRows: EnrichedPosition[] = useMemo(() => {
    if (!snapshot) return [];
    const rows: EnrichedPosition[] = [];
    for (const account of snapshot.accounts || []) {
      for (const position of account.positions || []) {
        const localMarketValue = calculateLocalMarketValue(position);
        const localUnrealizedPnl = calculateLocalUnrealizedPnl(position);
        rows.push({
          ...position,
          accountId: account.accountId,
          accountName: account.accountName,
          assetCategory: inferAssetCategory(position.symbol, position.market || account.market),
          marketLabel: getMarketLabel(position.market || account.market),
          returnPct: calculateReturnPct(localMarketValue, localUnrealizedPnl),
          localMarketValue,
          localUnrealizedPnl,
        });
      }
    }
    rows.sort((a, b) => {
      const marketOrderDiff = getMarketSortOrder(a.market) - getMarketSortOrder(b.market);
      if (marketOrderDiff !== 0) return marketOrderDiff;
      return Number(b.marketValueBase || 0) - Number(a.marketValueBase || 0);
    });
    return rows;
  }, [snapshot]);

  const positionGroups = useMemo(() => {
    const groups = new Map<string, { market: string; marketLabel: string; positions: EnrichedPosition[] }>();
    for (const row of positionRows) {
      const marketKey = normalizePortfolioMarket(row.market);
      if (!groups.has(marketKey)) {
        groups.set(marketKey, {
          market: marketKey,
          marketLabel: getMarketLabel(marketKey),
          positions: [],
        });
      }
      groups.get(marketKey)?.positions.push(row);
    }
    return Array.from(groups.values()).sort((a, b) => getMarketSortOrder(a.market) - getMarketSortOrder(b.market));
  }, [positionRows]);

  const sectorPieData = useMemo(() => {
    const sectors = risk?.sectorConcentration?.topSectors || [];
    return sectors
      .slice(0, 6)
      .map((item) => ({
        name: item.sector,
        value: Number(item.weightPct || 0),
      }))
      .filter((item) => item.value > 0);
  }, [risk]);

  const categoryPieData = useMemo(() => {
    if (!snapshot || positionRows.length === 0) {
      return [];
    }
    if (positionRows.some((item) => item.valuationCurrency !== snapshot.currency)) {
      return [];
    }
    const totalMarketValue = Number(snapshot.totalMarketValue || 0);
    if (totalMarketValue <= 0) {
      return [];
    }
    const exposures = new Map<string, number>();
    for (const row of positionRows) {
      exposures.set(
        row.assetCategory,
        (exposures.get(row.assetCategory) || 0) + Number(row.marketValueBase || 0),
      );
    }
    return Array.from(exposures.entries())
      .map(([name, amount]) => ({
        name,
        value: (amount / totalMarketValue) * 100,
      }))
      .filter((item) => item.value > 0)
      .sort((a, b) => b.value - a.value)
      .slice(0, 6);
  }, [positionRows, snapshot]);

  const positionFallbackPieData = useMemo(() => {
    if (!risk?.concentration?.topPositions?.length) {
      return [];
    }
    return risk.concentration.topPositions
      .slice(0, 6)
      .map((item) => ({
        name: item.symbol,
        value: Number(item.weightPct || 0),
      }))
      .filter((item) => item.value > 0);
  }, [risk]);

  const hasMeaningfulSectorData = sectorPieData.some((item) => isMeaningfulSectorLabel(item.name));
  const concentrationPieData = hasMeaningfulSectorData
    ? sectorPieData
    : categoryPieData.length > 0
      ? categoryPieData
      : positionFallbackPieData;
  const concentrationMode = hasMeaningfulSectorData
    ? 'sector'
    : categoryPieData.length > 0
      ? 'category'
      : 'position';
  const topConcentrationWeightPct = concentrationPieData.length > 0 ? concentrationPieData[0].value : 0;

  const tradeEventGroups = useMemo(() => {
    const groups = new Map<string, { market: string; marketLabel: string; items: PortfolioTradeListItem[] }>();
    for (const item of tradeEvents) {
      const marketKey = normalizePortfolioMarket(item.market);
      if (!groups.has(marketKey)) {
        groups.set(marketKey, {
          market: marketKey,
          marketLabel: getMarketLabel(marketKey),
          items: [],
        });
      }
      groups.get(marketKey)?.items.push(item);
    }
    return Array.from(groups.values()).sort((a, b) => getMarketSortOrder(a.market) - getMarketSortOrder(b.market));
  }, [tradeEvents]);

  const corporateEventGroups = useMemo(() => {
    const groups = new Map<string, { market: string; marketLabel: string; items: PortfolioCorporateActionListItem[] }>();
    for (const item of corporateEvents) {
      const marketKey = normalizePortfolioMarket(item.market);
      if (!groups.has(marketKey)) {
        groups.set(marketKey, {
          market: marketKey,
          marketLabel: getMarketLabel(marketKey),
          items: [],
        });
      }
      groups.get(marketKey)?.items.push(item);
    }
    return Array.from(groups.values()).sort((a, b) => getMarketSortOrder(a.market) - getMarketSortOrder(b.market));
  }, [corporateEvents]);

  const handleTradeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行录入或导入提交。');
      return;
    }
    try {
      setWriteWarning(null);
      await portfolioApi.createTrade({
        accountId: writableAccountId,
        symbol: tradeForm.symbol,
        tradeDate: tradeForm.tradeDate,
        side: tradeForm.side,
        quantity: Number(tradeForm.quantity),
        price: Number(tradeForm.price),
        fee: Number(tradeForm.fee || 0),
        tax: Number(tradeForm.tax || 0),
        tradeUid: tradeForm.tradeUid || undefined,
        note: tradeForm.note || undefined,
      });
      await refreshPortfolioData();
      setTradeForm((prev) => ({ ...prev, symbol: '', tradeUid: '', note: '' }));
    } catch (err) {
      setError(getParsedApiError(err));
    }
  };

  const handleCashSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行录入或导入提交。');
      return;
    }
    try {
      setWriteWarning(null);
      await portfolioApi.createCashLedger({
        accountId: writableAccountId,
        eventDate: cashForm.eventDate,
        direction: cashForm.direction,
        amount: Number(cashForm.amount),
        currency: cashForm.currency || undefined,
        note: cashForm.note || undefined,
      });
      await refreshPortfolioData();
      setCashForm((prev) => ({ ...prev, note: '' }));
    } catch (err) {
      setError(getParsedApiError(err));
    }
  };

  const handleCorporateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行录入或导入提交。');
      return;
    }
    try {
      setWriteWarning(null);
      await portfolioApi.createCorporateAction({
        accountId: writableAccountId,
        symbol: corpForm.symbol,
        effectiveDate: corpForm.effectiveDate,
        actionType: corpForm.actionType,
        cashDividendPerShare: corpForm.cashDividendPerShare ? Number(corpForm.cashDividendPerShare) : undefined,
        splitRatio: corpForm.splitRatio ? Number(corpForm.splitRatio) : undefined,
        note: corpForm.note || undefined,
      });
      await refreshPortfolioData();
      setCorpForm((prev) => ({ ...prev, symbol: '', note: '' }));
    } catch (err) {
      setError(getParsedApiError(err));
    }
  };

  const handleParseCsv = async () => {
    if (!csvFile) return;
    try {
      setCsvParsing(true);
      const parsed = await portfolioApi.parseCsvImport(selectedBroker, csvFile);
      setCsvParseResult(parsed);
      setCsvCommitResult(null);
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setCsvParsing(false);
    }
  };

  const handleCommitCsv = async () => {
    if (!csvFile) return;
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行录入或导入提交。');
      return;
    }
    try {
      setWriteWarning(null);
      setCsvCommitting(true);
      const committed = await portfolioApi.commitCsvImport(writableAccountId, selectedBroker, csvFile, csvDryRun);
      setCsvCommitResult(committed);
      if (!csvDryRun) {
        await refreshPortfolioData();
      }
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setCsvCommitting(false);
    }
  };

  const openDeleteDialog = (item: PendingDelete) => {
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行删除修正。');
      return;
    }
    setPendingDelete(item);
  };

  const handleConfirmDelete = async () => {
    if (!pendingDelete || deleteLoading) return;
    if (!writableAccountId) {
      setWriteWarning('请先在右上角选择具体账户，再进行删除修正。');
      setPendingDelete(null);
      return;
    }

    const nextPage = currentEventCount === 1 && eventPage > 1 ? eventPage - 1 : eventPage;
    try {
      setDeleteLoading(true);
      setWriteWarning(null);
      if (pendingDelete.eventType === 'trade') {
        await portfolioApi.deleteTrade(pendingDelete.id);
      } else if (pendingDelete.eventType === 'cash') {
        await portfolioApi.deleteCashLedger(pendingDelete.id);
      } else {
        await portfolioApi.deleteCorporateAction(pendingDelete.id);
      }
      setPendingDelete(null);
      if (nextPage !== eventPage) {
        setEventPage(nextPage);
      }
      await refreshPortfolioData(nextPage);
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setDeleteLoading(false);
    }
  };

  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    const name = accountForm.name.trim();
    if (!name) {
      setAccountCreateError('账户名称不能为空。');
      setAccountCreateSuccess(null);
      return;
    }
    try {
      setAccountCreating(true);
      setAccountCreateError(null);
      setAccountCreateSuccess(null);
      const created = await portfolioApi.createAccount({
        name,
        broker: accountForm.broker.trim() || undefined,
        market: accountForm.market,
        baseCurrency: accountForm.baseCurrency.trim() || 'CNY',
      });
      await loadAccounts();
      setSelectedAccount(created.id);
      setShowCreateAccount(false);
      setWriteWarning(null);
      setAccountForm({
        name: '',
        broker: 'Demo',
        market: accountForm.market,
        baseCurrency: accountForm.baseCurrency,
      });
      setAccountCreateSuccess('账户创建成功，已自动切换到该账户。');
    } catch (err) {
      const parsed = getParsedApiError(err);
      setAccountCreateError(parsed.message || '创建账户失败，请稍后重试。');
      setAccountCreateSuccess(null);
    } finally {
      setAccountCreating(false);
    }
  };

  const handleRefresh = async () => {
    await Promise.all([loadAccounts(), loadSnapshotAndRisk(), loadEvents(), loadBrokers()]);
  };

  const handleUpdateAccountBaseCurrency = async () => {
    if (!writableAccountId || !writableAccount) {
      setWriteWarning('请先选择具体账户，再修改账户基准币。');
      return;
    }

    const nextCurrency = accountBaseCurrencyInput.trim().toUpperCase();
    if (nextCurrency.length < 3 || nextCurrency.length > 8) {
      setWriteWarning('账户基准币需为 3-8 位币种代码，例如 USD / HKD / CNY。');
      return;
    }

    try {
      setAccountUpdating(true);
      setWriteWarning(null);
      setAccountUpdateFeedback(null);
      await portfolioApi.updateAccount(writableAccountId, {
        baseCurrency: nextCurrency,
      });
      await loadAccounts();
      await refreshPortfolioData();
      setAccountUpdateFeedback(`账户基准币已更新为 ${nextCurrency}。`);
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setAccountUpdating(false);
    }
  };

  const reloadSnapshotAndRiskForScope = useCallback(async (
    requestedViewKey: string,
    requestedRequestId: number,
    requestedAccountId: number | undefined,
    requestedCostMethod: PortfolioCostMethod,
  ): Promise<boolean> => {
    if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
      return false;
    }

    setRiskWarning(null);

    try {
      const snapshotData = await portfolioApi.getSnapshot({
        accountId: requestedAccountId,
        costMethod: requestedCostMethod,
      });
      if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        return false;
      }
      setSnapshot(snapshotData);
      setError(null);

      try {
        const riskData = await portfolioApi.getRisk({
          accountId: requestedAccountId,
          costMethod: requestedCostMethod,
        });
        if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setRisk(riskData);
        setRiskWarning(null);
      } catch (riskErr) {
        if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setRisk(null);
        const parsed = getParsedApiError(riskErr);
        setRiskWarning(parsed.message || '风险数据获取失败，已降级为仅展示快照数据。');
      }
      return true;
    } catch (err) {
      if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        return false;
      }
      setSnapshot(null);
      setRisk(null);
      setError(getParsedApiError(err));
      return false;
    }
  }, []);

  const reloadSnapshotAndRiskForFutuScope = useCallback(async (
    requestedViewKey: string,
    requestedRequestId: number,
    requestedAccountId: number | undefined,
    requestedCostMethod: PortfolioCostMethod,
  ): Promise<boolean> => {
    if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
      return false;
    }

    setRiskWarning(null);

    try {
      const snapshotData = await portfolioApi.getSnapshot({
        accountId: requestedAccountId,
        costMethod: requestedCostMethod,
      });
      if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return false;
      }
      setSnapshot(snapshotData);
      setError(null);

      try {
        const riskData = await portfolioApi.getRisk({
          accountId: requestedAccountId,
          costMethod: requestedCostMethod,
        });
        if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setRisk(riskData);
        setRiskWarning(null);
      } catch (riskErr) {
        if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setRisk(null);
        const parsed = getParsedApiError(riskErr);
        setRiskWarning(parsed.message || '风险数据获取失败，已降级为仅展示快照数据。');
      }
      return true;
    } catch (err) {
      if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return false;
      }
      setSnapshot(null);
      setRisk(null);
      setError(getParsedApiError(err));
      return false;
    }
  }, []);

  const reloadEventsPageForScope = useCallback(async (
    requestedViewKey: string,
    requestedRequestId: number,
    options: {
      accountId: number | undefined;
      eventType: EventType;
      dateFrom?: string;
      dateTo?: string;
      symbol?: string;
      side?: PortfolioSide;
      direction?: PortfolioCashDirection;
      actionType?: PortfolioCorporateActionType;
      page: number;
    },
  ): Promise<boolean> => {
    if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
      return false;
    }

    setEventLoading(true);

    try {
      if (options.eventType === 'trade') {
        const response = await portfolioApi.listTrades({
          accountId: options.accountId,
          dateFrom: options.dateFrom,
          dateTo: options.dateTo,
          symbol: options.symbol,
          side: options.side,
          page: options.page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setTradeEvents(response.items || []);
        setEventTotal(response.total || 0);
      } else if (options.eventType === 'cash') {
        const response = await portfolioApi.listCashLedger({
          accountId: options.accountId,
          dateFrom: options.dateFrom,
          dateTo: options.dateTo,
          direction: options.direction,
          page: options.page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setCashEvents(response.items || []);
        setEventTotal(response.total || 0);
      } else {
        const response = await portfolioApi.listCorporateActions({
          accountId: options.accountId,
          dateFrom: options.dateFrom,
          dateTo: options.dateTo,
          symbol: options.symbol,
          actionType: options.actionType,
          page: options.page,
          pageSize: DEFAULT_PAGE_SIZE,
        });
        if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
          return false;
        }
        setCorporateEvents(response.items || []);
        setEventTotal(response.total || 0);
      }
      return true;
    } catch (err) {
      if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return false;
      }
      setError(getParsedApiError(err));
      return false;
    } finally {
      if (isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        setEventLoading(false);
      }
    }
  }, []);

  const syncFutuAccount = useCallback(async (options?: { silent?: boolean }) => {
    const silent = options?.silent ?? false;
    if (!writableAccountId || futuSyncingRef.current) {
      return;
    }

    const requestedViewKey = futuSyncViewKey;
    const requestedAccountId = writableAccountId;
    const requestedCostMethod = costMethod;
    const requestedEventType = eventType;
    const requestedDateFrom = eventDateFrom || undefined;
    const requestedDateTo = eventDateTo || undefined;
    const requestedSymbol = eventSymbol || undefined;
    const requestedSide = eventSide || undefined;
    const requestedDirection = eventDirection || undefined;
    const requestedActionType = eventActionType || undefined;
    const requestedPage = eventPage;
    const requestedRequestId = futuSyncContextRef.current.requestId + 1;
    futuSyncContextRef.current = {
      viewKey: requestedViewKey,
      requestId: requestedRequestId,
    };

    try {
      futuSyncingRef.current = true;
      setFutuSyncing(true);
      if (!silent) {
        setWriteWarning(null);
        setFutuSyncFeedback(null);
      }

      const result = await portfolioApi.syncFutuAccount({ accountId: requestedAccountId });
      if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return;
      }

      const [snapshotReloaded, eventsReloaded] = await Promise.all([
        reloadSnapshotAndRiskForFutuScope(
          requestedViewKey,
          requestedRequestId,
          requestedAccountId,
          requestedCostMethod,
        ),
        reloadEventsPageForScope(
          requestedViewKey,
          requestedRequestId,
          {
            accountId: requestedAccountId,
            eventType: requestedEventType,
            dateFrom: requestedDateFrom,
            dateTo: requestedDateTo,
            symbol: requestedSymbol,
            side: requestedSide,
            direction: requestedDirection,
            actionType: requestedActionType,
            page: requestedPage,
          },
        ),
      ]);
      if (!snapshotReloaded || !eventsReloaded || !isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return;
      }

      setFutuSyncFeedback(buildFutuSyncFeedback(result, silent));
      setFutuLastSyncedAt(new Date().toLocaleTimeString('zh-CN', { hour12: false }));
      setFutuSummary(result);
      setError(null);
    } catch (err) {
      if (!isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        return;
      }
      const parsed = getParsedApiError(err);
      if (silent) {
        const retryable = isRetryableFutuAutoSyncError(parsed);
        if (!retryable) {
          setFutuAutoSyncEnabled(false);
        }
        const baseMessage = parsed.message || 'Futu 自动同步失败，请检查 OpenD 或账户配置后重试。';
        setFutuSyncFeedback({
          variant: 'warning',
          title: retryable ? '自动同步待重试' : '自动同步已停止',
          message: retryable
            ? `${baseMessage}${baseMessage.endsWith('。') ? '' : '。'}自动同步会在下个轮询周期继续重试。`
            : baseMessage,
        });
      } else {
        setError(parsed);
      }
    } finally {
      if (isActiveFutuSyncContext(requestedViewKey, requestedRequestId)) {
        futuSyncingRef.current = false;
        setFutuSyncing(false);
      }
    }
  }, [
    costMethod,
    eventActionType,
    eventDateFrom,
    eventDateTo,
    eventDirection,
    eventPage,
    eventSide,
    eventSymbol,
    eventType,
    futuSyncViewKey,
    reloadEventsPageForScope,
    reloadSnapshotAndRiskForFutuScope,
    writableAccountId,
  ]);

  useEffect(() => {
    if (!futuAutoSyncEnabled || !writableAccountId) {
      return undefined;
    }

    const intervalId = window.setInterval(() => {
      void syncFutuAccount({ silent: true });
    }, FUTU_AUTO_SYNC_INTERVAL_MS);

    return () => {
      window.clearInterval(intervalId);
    };
  }, [futuAutoSyncEnabled, syncFutuAccount, writableAccountId]);

  const handleRefreshFx = async () => {
    if (!hasAccounts || isLoading || fxRefreshing) {
      return;
    }

    const requestedViewKey = refreshViewKey;
    const requestedAccountId = queryAccountId;
    const requestedCostMethod = costMethod;
    const requestedRequestId = refreshContextRef.current.requestId + 1;
    refreshContextRef.current = {
      viewKey: requestedViewKey,
      requestId: requestedRequestId,
    };

    try {
      setFxRefreshing(true);
      setFxRefreshFeedback(null);
      const result = await portfolioApi.refreshFx({
        accountId: requestedAccountId,
      });
      if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        return;
      }
      const reloaded = await reloadSnapshotAndRiskForScope(
        requestedViewKey,
        requestedRequestId,
        requestedAccountId,
        requestedCostMethod,
      );
      if (!reloaded || !isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        return;
      }
      setFxRefreshFeedback(buildFxRefreshFeedback(result));
    } catch (err) {
      if (!isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        return;
      }
      setError(getParsedApiError(err));
    } finally {
      if (isActiveRefreshContext(requestedViewKey, requestedRequestId)) {
        setFxRefreshing(false);
      }
    }
  };

  return (
    <div className="portfolio-page min-h-screen space-y-4 p-4 md:p-6">
      <section className="space-y-3">
        <div className="space-y-2">
          <h1 className="text-xl md:text-2xl font-semibold text-foreground">持仓管理</h1>
          <p className="text-xs md:text-sm text-secondary">
            组合快照、手工录入、CSV 导入与风险分析（支持全组合 / 单账户切换）
          </p>
        </div>
        {hasAccounts ? (
          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
            <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_220px_280px] gap-2 items-end">
              <div>
                <p className="text-xs text-secondary mb-1">账户视图</p>
                <select
                  value={String(selectedAccount)}
                  onChange={(e) => setSelectedAccount(e.target.value === 'all' ? 'all' : Number(e.target.value))}
                  className={PORTFOLIO_SELECT_CLASS}
                >
                  <option value="all">全部账户</option>
                  {accounts.map((account) => (
                    <option key={account.id} value={account.id}>
                      {account.name} (#{account.id})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <p className="text-xs text-secondary mb-1">成本口径</p>
                <select
                  value={costMethod}
                  onChange={(e) => setCostMethod(e.target.value as PortfolioCostMethod)}
                  className={PORTFOLIO_SELECT_CLASS}
                >
                  <option value="fifo">先进先出（FIFO）</option>
                  <option value="avg">均价成本（AVG）</option>
                </select>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  className="btn-secondary text-sm flex-1"
                  onClick={() => {
                    setShowCreateAccount((prev) => !prev);
                    setAccountCreateError(null);
                    setAccountCreateSuccess(null);
                  }}
                >
                  {showCreateAccount ? '收起新建' : '新建账户'}
                </button>
                <button
                  type="button"
                  onClick={() => void handleRefresh()}
                  disabled={isLoading || fxRefreshing}
                  className="btn-secondary text-sm flex-1"
                >
                  {isLoading ? '刷新中...' : '刷新数据'}
                </button>
              </div>
            </div>
          </div>
        ) : (
          <InlineAlert
            variant="warning"
            className="inline-block rounded-lg px-3 py-2 text-xs shadow-none"
            message="还没有可用账户，请先创建账户后再录入交易或导入 CSV。"
          />
        )}
      </section>

      {error ? <ApiErrorAlert error={error} onDismiss={() => setError(null)} /> : null}
      {riskWarning ? (
        <InlineAlert
          variant="warning"
          title="风险模块降级"
          message={riskWarning}
        />
      ) : null}
      {writeWarning ? (
        <InlineAlert
          variant="warning"
          title="操作提示"
          message={writeWarning}
        />
      ) : null}

      {writableAccount ? (
        <Card padding="md">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
            <div className="space-y-1">
              <h2 className="text-sm font-semibold text-foreground">Futu 账户同步</h2>
              <p className="text-xs text-secondary">
                将 OpenD 当前持仓与现金写入当前账户的 portfolio 台账。自动同步为页面存活期间轮询，每 {Math.round(FUTU_AUTO_SYNC_INTERVAL_MS / 1000)} 秒刷新一次。
              </p>
              <p className="text-xs text-secondary">
                当前账户：{writableAccount.name}（#{writableAccount.id}） 建议为专用 Futu 账户，避免与手工录入事件混用。
              </p>
              {futuLastSyncedAt ? (
                <p className="text-xs text-secondary">最近同步：{futuLastSyncedAt}</p>
              ) : null}
            </div>
            <div className="w-full max-w-md space-y-2">
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="btn-secondary text-sm"
                  onClick={() => {
                    setFutuAutoSyncEnabled((prev) => !prev);
                    setFutuSyncFeedback(null);
                  }}
                  disabled={futuSyncing}
                >
                  {futuAutoSyncEnabled ? '关闭自动同步' : '开启自动同步'}
                </button>
                <button
                  type="button"
                  className="btn-secondary text-sm"
                  onClick={() => void syncFutuAccount()}
                  disabled={futuSyncing}
                >
                  {futuSyncing ? '同步中...' : '立即同步 Futu'}
                </button>
              </div>
              <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                <p className="text-xs text-secondary">账户基准币</p>
                <p className="mt-1 text-xs text-secondary">
                  单账户视图下，顶部台账总权益 / 市值 / 现金会按这个币种计价。
                </p>
                <div className="mt-2 flex gap-2">
                  <input
                    className={PORTFOLIO_INPUT_CLASS}
                    value={accountBaseCurrencyInput}
                    onChange={(e) => setAccountBaseCurrencyInput(e.target.value.toUpperCase())}
                    placeholder="USD / HKD / CNY"
                    maxLength={8}
                  />
                  <button
                    type="button"
                    className="btn-secondary shrink-0 text-sm"
                    onClick={() => void handleUpdateAccountBaseCurrency()}
                    disabled={accountUpdating || !writableAccountId}
                  >
                    {accountUpdating ? '保存中...' : '保存基准币'}
                  </button>
                </div>
                {accountUpdateFeedback ? (
                  <p className="mt-2 text-xs text-emerald-300">{accountUpdateFeedback}</p>
                ) : null}
              </div>
            </div>
          </div>
          {futuAutoSyncEnabled ? (
            <InlineAlert
              variant="info"
              className="mt-3 rounded-xl px-3 py-2 text-xs shadow-none"
              title="自动同步已开启"
              message="自动同步只在当前页面打开期间生效；切走到“全部账户”视图或关闭本页后会自动停止。"
            />
          ) : null}
          {futuSyncFeedback ? (
            <InlineAlert
              variant={futuSyncFeedback.variant}
              className="mt-3 rounded-xl px-3 py-2 text-xs shadow-none"
              title={futuSyncFeedback.title}
              message={futuSyncFeedback.message}
            />
          ) : null}
          {futuSummary ? (
            <div className="mt-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground">Futu 原始账户摘要</h3>
                <span className="text-xs text-secondary">
                  OpenD 原始口径，用于和下方台账快照对照
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                  <p className="text-xs text-secondary">Futu 总资产</p>
                  <p className="mt-1 text-lg font-semibold text-foreground">
                    {formatOptionalMoney(futuSummary.totalAssets, futuSummary.summaryCurrency)}
                  </p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                  <p className="text-xs text-secondary">Futu 证券市值</p>
                  <p className="mt-1 text-lg font-semibold text-foreground">
                    {formatOptionalMoney(futuSummary.marketVal, futuSummary.summaryCurrency)}
                  </p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                  <p className="text-xs text-secondary">同步现金分录</p>
                  <p className="mt-1 text-lg font-semibold text-foreground">
                    {futuSummary.cashItems.length > 1
                      ? `${futuSummary.cashItems.length} 个币种`
                      : formatOptionalMoney(futuSummary.cashAmount, futuSummary.cashCurrency)}
                  </p>
                </div>
              </div>
              <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-medium text-foreground">现金明细</p>
                  <span className="text-xs text-secondary">
                    cash / frozen / 可提 / 购买力
                  </span>
                </div>
                {futuSummary.cashItems.length > 0 ? (
                  <div className="mt-3 space-y-2">
                    {futuSummary.cashItems.map((item) => (
                      <div
                        key={item.currency}
                        className="rounded-lg border border-white/10 bg-black/10 px-3 py-2 text-sm"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-foreground">{item.currency}</span>
                          <span className="text-secondary">{formatMoney(item.cash, item.currency)}</span>
                        </div>
                        <div className="mt-1 grid grid-cols-1 md:grid-cols-3 gap-1 text-xs text-secondary">
                          <span>冻结: {formatMoney(item.frozenCash, item.currency)}</span>
                          <span>可提: {formatMoney(item.avlWithdrawalCash, item.currency)}</span>
                          <span>购买力: {formatMoney(item.power, item.currency)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-secondary">
                    本次同步未返回现金明细，请检查 OpenD 账户信息是否可读。
                  </p>
                )}
              </div>
            </div>
          ) : (
            <InlineAlert
              variant="info"
              className="mt-3 rounded-xl px-3 py-2 text-xs shadow-none"
              title="Futu 原始账户摘要"
              message="点击“立即同步 Futu”后，这里会展示 OpenD 返回的总资产、证券市值和逐币种现金明细，便于和台账口径对照。"
            />
          )}
        </Card>
      ) : hasAccounts ? (
        <InlineAlert
          variant="info"
          title="Futu 同步"
          message="切换到具体账户后，可直接从 Futu OpenD 同步当前持仓与现金。"
        />
      ) : null}

      {(showCreateAccount || !hasAccounts) ? (
        <Card padding="md">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-foreground">新建账户</h2>
            {hasAccounts ? (
              <button
                type="button"
                className="btn-secondary text-xs px-3 py-1"
                onClick={() => {
                  setShowCreateAccount(false);
                  setAccountCreateError(null);
                  setAccountCreateSuccess(null);
                }}
              >
                收起
              </button>
            ) : (
              <span className="text-xs text-secondary">创建后自动切换到该账户</span>
            )}
          </div>
          {accountCreateError ? (
            <InlineAlert
              variant="danger"
              className="mt-2 rounded-lg px-2 py-1 text-xs shadow-none"
              title="创建账户失败"
              message={accountCreateError}
            />
          ) : null}
          {accountCreateSuccess ? (
            <InlineAlert
              variant="success"
              className="mt-2 rounded-lg px-2 py-1 text-xs shadow-none"
              title="创建账户成功"
              message={accountCreateSuccess}
            />
          ) : null}
          <form className="mt-3 grid grid-cols-1 md:grid-cols-2 gap-2" onSubmit={handleCreateAccount}>
            <input
              className={`${PORTFOLIO_INPUT_CLASS} md:col-span-2`}
              placeholder="账户名称（必填）"
              value={accountForm.name}
              onChange={(e) => setAccountForm((prev) => ({ ...prev, name: e.target.value }))}
            />
            <input
              className={PORTFOLIO_INPUT_CLASS}
              placeholder="券商（可选，如 Demo/华泰）"
              value={accountForm.broker}
              onChange={(e) => setAccountForm((prev) => ({ ...prev, broker: e.target.value }))}
            />
            <input
              className={PORTFOLIO_INPUT_CLASS}
              placeholder="基准币（如 CNY/USD/HKD）"
              value={accountForm.baseCurrency}
              onChange={(e) => setAccountForm((prev) => ({ ...prev, baseCurrency: e.target.value.toUpperCase() }))}
            />
            <select
              className={PORTFOLIO_SELECT_CLASS}
              value={accountForm.market}
              onChange={(e) => setAccountForm((prev) => ({ ...prev, market: e.target.value as 'cn' | 'hk' | 'us' }))}
            >
              <option value="cn">市场：A 股（cn）</option>
              <option value="hk">市场：港股（hk）</option>
              <option value="us">市场：美股（us）</option>
            </select>
            <button type="submit" className="btn-secondary text-sm" disabled={accountCreating}>
              {accountCreating ? '创建中...' : '创建账户'}
            </button>
          </form>
        </Card>
      ) : null}

      <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 gap-3">
        <Card variant="gradient" padding="md">
          <p className="text-xs text-secondary">台账总权益</p>
          <p className="mt-1 text-xl font-semibold text-foreground">{formatMoney(snapshot?.totalEquity, snapshot?.currency || 'CNY')}</p>
        </Card>
        <Card variant="gradient" padding="md">
          <p className="text-xs text-secondary">台账总市值</p>
          <p className="mt-1 text-xl font-semibold text-foreground">{formatMoney(snapshot?.totalMarketValue, snapshot?.currency || 'CNY')}</p>
        </Card>
        <Card variant="gradient" padding="md">
          <p className="text-xs text-secondary">台账总现金</p>
          <p className="mt-1 text-xl font-semibold text-foreground">{formatMoney(snapshot?.totalCash, snapshot?.currency || 'CNY')}</p>
        </Card>
        <Card variant="gradient" padding="md">
          <p className="text-xs text-secondary">台账收益率</p>
          <p className={`mt-1 text-xl font-semibold ${Number(portfolioReturnPct || 0) >= 0 ? 'text-success' : 'text-danger'}`}>
            {formatPct(portfolioReturnPct)}
          </p>
          <p className="mt-1 text-[11px] text-secondary">
            基于当前持仓市值与浮动盈亏估算
          </p>
        </Card>
        <Card variant="gradient" padding="md">
          <div className="flex items-start justify-between gap-3">
            <p className="text-xs text-secondary">汇率状态</p>
            <button
              type="button"
              className="btn-secondary !px-3 !py-1 !text-xs shrink-0"
              onClick={() => void handleRefreshFx()}
              disabled={!hasAccounts || isLoading || fxRefreshing}
            >
              {fxRefreshing ? '刷新中...' : '刷新汇率'}
            </button>
          </div>
          <div className="mt-2">{snapshot?.fxStale ? <Badge variant="warning">过期</Badge> : <Badge variant="success">最新</Badge>}</div>
          {fxRefreshFeedback ? (
            <InlineAlert
              variant={getFxRefreshFeedbackVariant(fxRefreshFeedback.tone)}
              title="汇率刷新结果"
              message={fxRefreshFeedback.text}
              className="mt-3 rounded-xl px-3 py-2 text-xs shadow-none"
            />
          ) : null}
        </Card>
      </section>

      <section className="grid grid-cols-1 xl:grid-cols-3 gap-3">
        <Card className="xl:col-span-2" padding="md">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-foreground">持仓明细</h2>
            <span className="text-xs text-secondary">共 {positionRows.length} 项</span>
          </div>
          {positionRows.length === 0 ? (
            <EmptyState
              title="当前无持仓数据"
              description="录入交易或导入 CSV 后，这里会展示按账户汇总的持仓明细。"
              className="border-none bg-transparent px-4 py-8 shadow-none"
            />
          ) : (
            <div className="space-y-4">
              {positionGroups.map((group) => (
                <div key={group.market} className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge variant={getMarketBadgeVariant(group.market)}>{group.marketLabel}</Badge>
                      <span className="text-xs text-secondary">{formatGroupMetricLabel(group.positions)}</span>
                    </div>
                    <span className="text-xs text-secondary">
                      已按市场拆分展示，价格与盈亏优先按股票本币显示
                    </span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead className="border-b border-white/10 text-xs text-secondary">
                        <tr>
                          <th className="text-left py-2 pr-2">账户</th>
                          <th className="text-left py-2 pr-2">分类</th>
                          <th className="text-left py-2 pr-2">代码</th>
                          <th className="text-right py-2 pr-2">数量</th>
                          <th className="text-right py-2 pr-2">均价</th>
                          <th className="text-right py-2 pr-2">现价</th>
                          <th className="text-right py-2 pr-2">市值</th>
                          <th className="text-right py-2 pr-2">未实现盈亏</th>
                          <th className="text-right py-2">收益率</th>
                        </tr>
                      </thead>
                      <tbody>
                        {group.positions.map((row) => (
                          <tr key={`${row.accountId}-${row.symbol}-${row.market}`} className="border-b border-white/5">
                            <td className="py-2 pr-2 text-secondary">{row.accountName}</td>
                            <td className="py-2 pr-2">
                              <Badge variant="default" className="align-middle">{row.assetCategory}</Badge>
                            </td>
                            <td className="py-2 pr-2 font-mono text-foreground">{row.symbol}</td>
                            <td className="py-2 pr-2 text-right">{row.quantity.toFixed(2)}</td>
                            <td className="py-2 pr-2 text-right">{formatPrice(row.avgCost, row.currency)}</td>
                            <td className="py-2 pr-2 text-right">{formatPrice(row.lastPrice, row.currency)}</td>
                            <td className="py-2 pr-2 text-right">
                              <div>{formatMoney(row.localMarketValue, row.currency)}</div>
                              {row.currency !== row.valuationCurrency ? (
                                row.marketValueBaseReliable !== false ? (
                                  <div className="text-[11px] text-secondary">约 {formatMoney(row.marketValueBase, row.valuationCurrency)}</div>
                                ) : (
                                  <div className="text-[11px] text-warning">{formatFxPairHint(row.currency, row.valuationCurrency)}</div>
                                )
                              ) : null}
                            </td>
                            <td className={`py-2 pr-2 text-right ${row.localUnrealizedPnl >= 0 ? 'text-success' : 'text-danger'}`}>
                              <div>{formatMoney(row.localUnrealizedPnl, row.currency)}</div>
                              {row.currency !== row.valuationCurrency ? (
                                row.unrealizedPnlBaseReliable !== false ? (
                                  <div className="text-[11px] text-secondary">约 {formatMoney(row.unrealizedPnlBase, row.valuationCurrency)}</div>
                                ) : (
                                  <div className="text-[11px] text-warning">{formatFxPairHint(row.currency, row.valuationCurrency)}</div>
                                )
                              ) : null}
                            </td>
                            <td className={`py-2 text-right ${Number(row.returnPct || 0) >= 0 ? 'text-success' : 'text-danger'}`}>
                              {formatPct(row.returnPct)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card padding="md">
          <h2 className="text-sm font-semibold text-foreground mb-3">
            {concentrationMode === 'sector'
              ? '行业集中度分布'
              : concentrationMode === 'category'
                ? '资产类别分布'
                : '行业数据暂不可用，当前展示个股集中度'}
          </h2>
          {concentrationPieData.length > 0 ? (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={concentrationPieData} dataKey="value" nameKey="name" cx="50%" cy="50%" outerRadius={90}>
                    {concentrationPieData.map((entry, index) => (
                      <Cell key={`cell-${entry.name}`} fill={PIE_COLORS[index % PIE_COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip formatter={(value) => `${Number(value).toFixed(2)}%`} />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <EmptyState
              title="暂无集中度数据"
              description="风险模块完成计算后，这里会展示行业或个股维度的集中度分布。"
              className="border-none bg-transparent px-4 py-10 shadow-none"
            />
          )}
          <div className="mt-3 text-xs text-secondary space-y-1">
            <div>
              展示口径: {concentrationMode === 'sector'
                ? '行业维度'
                : concentrationMode === 'category'
                  ? '资产类别维度（前端回退显示）'
                  : '个股维度（降级显示）'}
            </div>
            <div>集中度告警: {risk?.sectorConcentration?.alert ? '是' : '否'}</div>
            <div>Top1 权重: {formatPct(topConcentrationWeightPct)}</div>
          </div>
        </Card>
      </section>

      {writeBlocked && hasAccounts ? (
        <InlineAlert
          variant="warning"
          className="rounded-lg px-3 py-2 text-xs shadow-none"
          message="当前处于“全部账户”视图。为避免误写，请先选择一个具体账户后再进行手工录入或 CSV 提交。"
        />
      ) : null}

      <section className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-2">回撤监控</h3>
          <div className="text-xs text-secondary space-y-1">
            <div>最大回撤: {formatPct(risk?.drawdown?.maxDrawdownPct)}</div>
            <div>当前回撤: {formatPct(risk?.drawdown?.currentDrawdownPct)}</div>
            <div>告警: {risk?.drawdown?.alert ? '是' : '否'}</div>
          </div>
        </Card>
        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-2">止损接近预警</h3>
          <div className="text-xs text-secondary space-y-1">
            <div>触发数: {risk?.stopLoss?.triggeredCount ?? 0}</div>
            <div>接近数: {risk?.stopLoss?.nearCount ?? 0}</div>
            <div>告警: {risk?.stopLoss?.nearAlert ? '是' : '否'}</div>
          </div>
        </Card>
        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-2">口径</h3>
          <div className="text-xs text-secondary space-y-1">
            <div>账户数: {snapshot?.accountCount ?? 0}</div>
            <div>计价币种: {snapshot?.currency || 'CNY'}</div>
            <div>成本法: {(snapshot?.costMethod || costMethod).toUpperCase()}</div>
          </div>
        </Card>
      </section>

      <section className="grid grid-cols-1 xl:grid-cols-3 gap-3">
        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-3">手工录入：交易</h3>
          <form className="space-y-2" onSubmit={handleTradeSubmit}>
            <input className={PORTFOLIO_INPUT_CLASS} placeholder="股票代码（例如 600519）" value={tradeForm.symbol}
              onChange={(e) => setTradeForm((prev) => ({ ...prev, symbol: e.target.value }))} required />
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="date" value={tradeForm.tradeDate}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, tradeDate: e.target.value }))} required />
              <select className={PORTFOLIO_SELECT_CLASS} value={tradeForm.side}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, side: e.target.value as PortfolioSide }))}>
                <option value="buy">买入</option>
                <option value="sell">卖出</option>
              </select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.0001" placeholder="数量（必填）" value={tradeForm.quantity}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, quantity: e.target.value }))} required />
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.0001" placeholder="成交价（必填）" value={tradeForm.price}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, price: e.target.value }))} required />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.0001" placeholder="手续费（可选）" value={tradeForm.fee}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, fee: e.target.value }))} />
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.0001" placeholder="税费（可选）" value={tradeForm.tax}
                onChange={(e) => setTradeForm((prev) => ({ ...prev, tax: e.target.value }))} />
            </div>
            <p className="text-xs text-secondary">手续费和税费可留空，系统将按 0 处理。</p>
            <button type="submit" className="btn-secondary w-full" disabled={!writableAccountId}>提交交易</button>
          </form>
        </Card>

        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-3">手工录入：资金流水</h3>
          <form className="space-y-2" onSubmit={handleCashSubmit}>
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="date" value={cashForm.eventDate}
                onChange={(e) => setCashForm((prev) => ({ ...prev, eventDate: e.target.value }))} required />
              <select className={PORTFOLIO_SELECT_CLASS} value={cashForm.direction}
                onChange={(e) => setCashForm((prev) => ({ ...prev, direction: e.target.value as PortfolioCashDirection }))}>
                <option value="in">流入</option>
                <option value="out">流出</option>
              </select>
            </div>
            <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.0001" placeholder="金额"
              value={cashForm.amount} onChange={(e) => setCashForm((prev) => ({ ...prev, amount: e.target.value }))} required />
            <input className={PORTFOLIO_INPUT_CLASS} placeholder={`币种（可选，默认 ${writableAccount?.baseCurrency || '账户基准币'}）`} value={cashForm.currency}
              onChange={(e) => setCashForm((prev) => ({ ...prev, currency: e.target.value }))} />
            <button type="submit" className="btn-secondary w-full" disabled={!writableAccountId}>提交资金流水</button>
          </form>
        </Card>

        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-3">手工录入：公司行为</h3>
          <form className="space-y-2" onSubmit={handleCorporateSubmit}>
            <input className={PORTFOLIO_INPUT_CLASS} placeholder="股票代码" value={corpForm.symbol}
              onChange={(e) => setCorpForm((prev) => ({ ...prev, symbol: e.target.value }))} required />
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="date" value={corpForm.effectiveDate}
                onChange={(e) => setCorpForm((prev) => ({ ...prev, effectiveDate: e.target.value }))} required />
              <select className={PORTFOLIO_SELECT_CLASS} value={corpForm.actionType}
                onChange={(e) => setCorpForm((prev) => ({ ...prev, actionType: e.target.value as PortfolioCorporateActionType }))}>
                <option value="cash_dividend">现金分红</option>
                <option value="split_adjustment">拆并股调整</option>
              </select>
            </div>
            {corpForm.actionType === 'cash_dividend' ? (
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.000001" placeholder="每股分红"
                value={corpForm.cashDividendPerShare}
                onChange={(e) => setCorpForm((prev) => ({ ...prev, cashDividendPerShare: e.target.value, splitRatio: '' }))} required />
            ) : (
              <input className={PORTFOLIO_INPUT_CLASS} type="number" min="0" step="0.000001" placeholder="拆并股比例"
                value={corpForm.splitRatio}
                onChange={(e) => setCorpForm((prev) => ({ ...prev, splitRatio: e.target.value, cashDividendPerShare: '' }))} required />
            )}
            <button type="submit" className="btn-secondary w-full" disabled={!writableAccountId}>提交企业行为</button>
          </form>
        </Card>
      </section>

      <section className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-3">券商 CSV 导入</h3>
          <div className="space-y-2">
            {brokerLoadWarning ? (
              <InlineAlert
                variant="warning"
                className="rounded-lg px-2 py-1 text-xs shadow-none"
                message={brokerLoadWarning}
              />
            ) : null}
            <div className="grid grid-cols-2 gap-2">
              <select className={PORTFOLIO_SELECT_CLASS} value={selectedBroker} onChange={(e) => setSelectedBroker(e.target.value)}>
                {brokers.length > 0 ? (
                  brokers.map((item) => <option key={item.broker} value={item.broker}>{formatBrokerLabel(item.broker, item.displayName)}</option>)
                ) : (
                  <option value="huatai">huatai（华泰）</option>
                )}
              </select>
              <label className={PORTFOLIO_FILE_PICKER_CLASS}>
                选择 CSV
                <input type="file" accept=".csv" className="hidden"
                  onChange={(e) => setCsvFile(e.target.files && e.target.files[0] ? e.target.files[0] : null)} />
              </label>
            </div>
            <div className="flex items-center gap-2 text-xs text-secondary">
              <input id="csv-dry-run" type="checkbox" checked={csvDryRun} onChange={(e) => setCsvDryRun(e.target.checked)} />
              <label htmlFor="csv-dry-run">仅预演（不写入）</label>
            </div>
            <div className="flex gap-2">
              <button type="button" className="btn-secondary flex-1" disabled={!csvFile || csvParsing} onClick={() => void handleParseCsv()}>
                {csvParsing ? '解析中...' : '解析文件'}
              </button>
              <button type="button" className="btn-secondary flex-1"
                disabled={!csvFile || !writableAccountId || csvCommitting} onClick={() => void handleCommitCsv()}>
                {csvCommitting ? '提交中...' : '提交导入'}
              </button>
            </div>
            {csvParseResult ? (
              <InlineAlert
                variant={getCsvParseVariant(csvParseResult)}
                title="CSV 解析结果"
                message={`有效 ${csvParseResult.recordCount} 条，跳过 ${csvParseResult.skippedCount} 条，错误 ${csvParseResult.errorCount} 条。`}
                className="rounded-lg px-3 py-2 text-xs shadow-none"
              />
            ) : null}
            {csvCommitResult ? (
              <InlineAlert
                variant={getCsvCommitVariant(csvCommitResult, csvDryRun)}
                title={csvDryRun ? 'CSV 预演结果' : 'CSV 提交结果'}
                message={`${csvDryRun ? '预演检查' : '实际写入'}：写入 ${csvCommitResult.insertedCount} 条，重复 ${csvCommitResult.duplicateCount} 条，失败 ${csvCommitResult.failedCount} 条。`}
                className="rounded-lg px-3 py-2 text-xs shadow-none"
              />
            ) : null}
          </div>
        </Card>

        <Card padding="md">
          <h3 className="text-sm font-semibold text-foreground mb-3">事件记录</h3>
          <div className="space-y-2">
            <div className="grid grid-cols-2 gap-2">
              <select className={PORTFOLIO_SELECT_CLASS} value={eventType} onChange={(e) => setEventType(e.target.value as EventType)}>
                <option value="trade">交易流水</option>
                <option value="cash">资金流水</option>
                <option value="corporate">公司行为</option>
              </select>
              <button type="button" className="btn-secondary text-sm" onClick={() => void loadEvents()} disabled={eventLoading}>
                {eventLoading ? '加载中...' : '刷新流水'}
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input className={PORTFOLIO_INPUT_CLASS} type="date" value={eventDateFrom} onChange={(e) => setEventDateFrom(e.target.value)} />
              <input className={PORTFOLIO_INPUT_CLASS} type="date" value={eventDateTo} onChange={(e) => setEventDateTo(e.target.value)} />
            </div>
            {(eventType === 'trade' || eventType === 'corporate') ? (
              <input className={PORTFOLIO_INPUT_CLASS} placeholder="按股票代码筛选" value={eventSymbol}
                onChange={(e) => setEventSymbol(e.target.value)} />
            ) : null}
            {eventType === 'trade' ? (
              <select className={PORTFOLIO_SELECT_CLASS} value={eventSide} onChange={(e) => setEventSide(e.target.value as '' | PortfolioSide)}>
                <option value="">全部买卖方向</option>
                <option value="buy">买入</option>
                <option value="sell">卖出</option>
              </select>
            ) : null}
            {eventType === 'cash' ? (
              <select className={PORTFOLIO_SELECT_CLASS} value={eventDirection}
                onChange={(e) => setEventDirection(e.target.value as '' | PortfolioCashDirection)}>
                <option value="">全部资金方向</option>
                <option value="in">流入</option>
                <option value="out">流出</option>
              </select>
            ) : null}
            {eventType === 'corporate' ? (
              <select className={PORTFOLIO_SELECT_CLASS} value={eventActionType}
                onChange={(e) => setEventActionType(e.target.value as '' | PortfolioCorporateActionType)}>
                <option value="">全部公司行为</option>
                <option value="cash_dividend">现金分红</option>
                <option value="split_adjustment">拆并股调整</option>
              </select>
            ) : null}
            <div className="text-[11px] text-secondary">
              {writeBlocked ? '删除修正仅在单账户视图可用。请先选择具体账户后再删除错误流水。' : '如有错误流水，可直接删除后重新录入。'}
            </div>
            <div className="max-h-64 overflow-auto rounded-lg border border-white/10 p-2">
              {eventType === 'trade' && tradeEventGroups.map((group) => (
                <div key={`trade-group-${group.market}`} className="mb-3 last:mb-0">
                  <div className="mb-2 flex items-center gap-2">
                    <Badge variant={getMarketBadgeVariant(group.market)}>{group.marketLabel}交易</Badge>
                    <span className="text-[11px] text-secondary">{group.items.length} 条记录</span>
                  </div>
                  {group.items.map((item) => (
                    <div key={`t-${item.id}`} className="flex items-start justify-between gap-3 border-b border-white/5 py-2 text-xs text-secondary">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant="default">{inferAssetCategory(item.symbol, item.market)}</Badge>
                          <span className="font-mono text-foreground">{item.symbol}</span>
                        </div>
                        <div className="mt-1">
                          {item.tradeDate} {formatSideLabel(item.side)} 数量={item.quantity} 价格={item.price} {item.currency}
                        </div>
                      </div>
                      {!writeBlocked ? (
                        <button
                          type="button"
                          className="btn-secondary shrink-0 !px-3 !py-1 !text-[11px]"
                          onClick={() => openDeleteDialog({
                            eventType: 'trade',
                            id: item.id,
                            message: `确认删除 ${item.tradeDate} 的${formatSideLabel(item.side)}流水 ${item.symbol}（数量 ${item.quantity}，价格 ${item.price}）吗？`,
                          })}
                        >
                          删除
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              ))}
              {eventType === 'cash' && cashEvents.map((item) => (
                <div key={`c-${item.id}`} className="flex items-start justify-between gap-3 border-b border-white/5 py-2 text-xs text-secondary">
                  <div className="min-w-0">
                    {item.eventDate} {formatCashDirectionLabel(item.direction)} {item.amount} {item.currency}
                  </div>
                  {!writeBlocked ? (
                    <button
                      type="button"
                      className="btn-secondary shrink-0 !px-3 !py-1 !text-[11px]"
                      onClick={() => openDeleteDialog({
                        eventType: 'cash',
                        id: item.id,
                        message: `确认删除 ${item.eventDate} 的资金流水（${formatCashDirectionLabel(item.direction)} ${item.amount} ${item.currency}）吗？`,
                      })}
                    >
                      删除
                    </button>
                  ) : null}
                </div>
              ))}
              {eventType === 'corporate' && corporateEventGroups.map((group) => (
                <div key={`corp-group-${group.market}`} className="mb-3 last:mb-0">
                  <div className="mb-2 flex items-center gap-2">
                    <Badge variant={getMarketBadgeVariant(group.market)}>{group.marketLabel}公司行为</Badge>
                    <span className="text-[11px] text-secondary">{group.items.length} 条记录</span>
                  </div>
                  {group.items.map((item) => (
                    <div key={`ca-${item.id}`} className="flex items-start justify-between gap-3 border-b border-white/5 py-2 text-xs text-secondary">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant="default">{inferAssetCategory(item.symbol, item.market)}</Badge>
                          <span className="font-mono text-foreground">{item.symbol}</span>
                        </div>
                        <div className="mt-1">
                          {item.effectiveDate} {formatCorporateActionLabel(item.actionType)}
                        </div>
                      </div>
                      {!writeBlocked ? (
                        <button
                          type="button"
                          className="btn-secondary shrink-0 !px-3 !py-1 !text-[11px]"
                          onClick={() => openDeleteDialog({
                            eventType: 'corporate',
                            id: item.id,
                            message: `确认删除 ${item.effectiveDate} 的公司行为 ${formatCorporateActionLabel(item.actionType)}（${item.symbol}）吗？`,
                          })}
                        >
                          删除
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              ))}
              {!eventLoading
                && ((eventType === 'trade' && tradeEvents.length === 0)
                  || (eventType === 'cash' && cashEvents.length === 0)
                  || (eventType === 'corporate' && corporateEvents.length === 0)) ? (
                    <EmptyState
                      title="暂无流水"
                      description="调整筛选条件或先录入一笔交易、资金流水或公司行为。"
                      className="border-none bg-transparent px-3 py-6 shadow-none"
                    />
                  ) : null}
            </div>
            <div className="flex items-center justify-between text-xs text-secondary">
              <span>第 {eventPage} / {totalEventPages} 页</span>
              <div className="flex gap-2">
                <button type="button" className="btn-secondary text-xs px-3 py-1" disabled={eventPage <= 1}
                  onClick={() => setEventPage((prev) => Math.max(1, prev - 1))}>
                  上一页
                </button>
                <button type="button" className="btn-secondary text-xs px-3 py-1" disabled={eventPage >= totalEventPages}
                  onClick={() => setEventPage((prev) => Math.min(totalEventPages, prev + 1))}>
                  下一页
                </button>
              </div>
            </div>
          </div>
        </Card>
      </section>
      <ConfirmDialog
        isOpen={Boolean(pendingDelete)}
        title="删除错误流水"
        message={pendingDelete?.message || '确认删除这条流水吗？'}
        confirmText={deleteLoading ? '删除中...' : '确认删除'}
        cancelText="取消"
        isDanger
        onConfirm={() => void handleConfirmDelete()}
        onCancel={() => {
          if (!deleteLoading) {
            setPendingDelete(null);
          }
        }}
      />
    </div>
  );
};

export default PortfolioPage;
