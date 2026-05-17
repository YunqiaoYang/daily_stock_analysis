import { create } from 'zustand';
import { analysisApi, DuplicateTaskError } from '../api/analysis';
import type { ParsedApiError } from '../api/error';
import { createParsedApiError, getParsedApiError } from '../api/error';
import { historyApi } from '../api/history';
import { stocksApi } from '../api/stocks';
import { systemConfigApi } from '../api/systemConfig';
import { useTaskManagerStore } from './taskManagerStore';
import type {
  AnalysisReport,
  FutuStockListGroup,
  FutuStockListItem,
  FutuStockListResponse,
  HistoryItem,
  HistoryListResponse,
  HomeMarket,
  ReportFileContent,
  ReportFileSummary,
  TaskInfo,
} from '../types/analysis';
import type { PriceMonitorStatusResponse } from '../types/systemConfig';
import { getRecentStartDate, getTodayInShanghai } from '../utils/format';
import { expandCodeList, filterCodesByMarket, normalizeCodes, detectStockMarket } from '../utils/stockMarket';
import { isObviouslyInvalidStockQuery, looksLikeStockCode, validateStockCode } from '../utils/validation';

const PAGE_SIZE = 40;
const REPORT_FILE_LIMIT = 24;
const CUSTOM_LIST_STORAGE_KEY = 'dsa.home.custom-stock-lists.v1';
const NOTIFY_STORAGE_KEY = 'dsa.home.notify.v1';
const ACTIVE_LIST_STORAGE_KEY = 'dsa.home.active-list.v1';
const LEGACY_PLACEHOLDER_LIST_IDS = new Set(['us-watch', 'hk-watch']);
// Default to silent submission so a stray analyse click never spams the
// configured push channels. The user can flip it once and that choice is
// remembered across reloads via localStorage.
const NOTIFY_DEFAULT = false;

type SelectionSource = 'manual' | 'autocomplete' | 'import' | 'image';
type WorkspaceMode = 'history' | 'reportFile';
type BuiltinStockListId = 'all' | 'watch' | 'monitor' | 'cn' | 'hk' | 'us';

type FetchHistoryOptions = {
  autoSelectFirst?: boolean;
  reset?: boolean;
  silent?: boolean;
};

type SubmitAnalysisOptions = {
  stockCode?: string;
  stockName?: string;
  originalQuery?: string;
  selectionSource?: SelectionSource;
  notify?: boolean;
  forceRefresh?: boolean;
  personaEnabled?: boolean;
};

type SubmitBatchAnalysisOptions = {
  stockCodes: string[];
  originalQuery?: string;
  selectionSource?: SelectionSource;
  notify?: boolean;
  personaEnabled?: boolean;
};

type NormalizedBatchAnalysisPayload = {
  stockCodes: string[];
  skippedCodes: string[];
};

export interface CustomStockList {
  id: string;
  name: string;
  codes: string[];
}

export interface StockListCandidate {
  stockCode: string;
  stockName?: string | null;
  market: string;
}

export interface ActionableSignalItem {
  key: string;
  stockCode: string;
  pointLabel: string;
  signalType: string;
  status: string;
  price: number;
  referencePrice?: number | null;
  description: string;
  queryId: string;
  deltaPct?: number | null;
  priority: 'urgent' | 'ready' | 'watch';
}

let reportRequestSeq = 0;
let analyzeRequestSeq = 0;
let historyRequestSeq = 0;
let reportFileRequestSeq = 0;
let homePanelsRequestSeq = 0;

const DEFAULT_CUSTOM_LISTS: CustomStockList[] = [];

function stripLegacyPlaceholderLists(lists: CustomStockList[]): CustomStockList[] {
  return lists.filter((item) => !(LEGACY_PLACEHOLDER_LIST_IDS.has(item.id) && item.codes.length === 0));
}

function loadCustomStockLists(): CustomStockList[] {
  if (typeof localStorage === 'undefined') {
    return DEFAULT_CUSTOM_LISTS;
  }

  try {
    const raw = localStorage.getItem(CUSTOM_LIST_STORAGE_KEY);
    if (!raw) {
      return DEFAULT_CUSTOM_LISTS;
    }

    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) {
      return DEFAULT_CUSTOM_LISTS;
    }

    const lists = parsed
      .map((item) => {
        if (!item || typeof item !== 'object') {
          return null;
        }

        const value = item as { id?: unknown; name?: unknown; codes?: unknown };
        if (typeof value.id !== 'string' || typeof value.name !== 'string') {
          return null;
        }

        return {
          id: value.id,
          name: value.name,
          codes: normalizeCodes(Array.isArray(value.codes) ? value.codes.map(String) : []),
        } satisfies CustomStockList;
      })
      .filter((item): item is CustomStockList => Boolean(item));

    const normalizedLists = stripLegacyPlaceholderLists(lists);
    return normalizedLists.length > 0 ? normalizedLists : DEFAULT_CUSTOM_LISTS;
  } catch {
    return DEFAULT_CUSTOM_LISTS;
  }
}

function persistCustomStockLists(customStockLists: CustomStockList[]): void {
  if (typeof localStorage === 'undefined') {
    return;
  }

  localStorage.setItem(CUSTOM_LIST_STORAGE_KEY, JSON.stringify(customStockLists));
}

function loadNotifyPreference(): boolean {
  if (typeof localStorage === 'undefined') {
    return NOTIFY_DEFAULT;
  }
  try {
    const raw = localStorage.getItem(NOTIFY_STORAGE_KEY);
    if (raw === 'true') return true;
    if (raw === 'false') return false;
  } catch {
    // localStorage may throw in private mode — fall through to the default.
  }
  return NOTIFY_DEFAULT;
}

function persistNotifyPreference(notify: boolean): void {
  if (typeof localStorage === 'undefined') {
    return;
  }
  try {
    localStorage.setItem(NOTIFY_STORAGE_KEY, notify ? 'true' : 'false');
  } catch {
    // Ignore storage failures; the in-memory state stays authoritative.
  }
}

function loadActiveStockListId(): string {
  if (typeof localStorage === 'undefined') {
    return 'all';
  }
  try {
    const raw = localStorage.getItem(ACTIVE_LIST_STORAGE_KEY);
    if (typeof raw === 'string' && raw.length > 0) {
      return raw;
    }
  } catch {
    /* fall through */
  }
  return 'all';
}

function persistActiveStockListId(listId: string): void {
  if (typeof localStorage === 'undefined') {
    return;
  }
  try {
    localStorage.setItem(ACTIVE_LIST_STORAGE_KEY, listId);
  } catch {
    // Ignore storage failures.
  }
}

function createInitialState() {
  return {
    query: '',
    selectionSource: 'manual' as SelectionSource,
    notify: loadNotifyPreference(),
    inputError: undefined as string | undefined,
    duplicateError: null as string | null,
    error: null as ParsedApiError | null,
    isAnalyzing: false,
    historyItems: [] as HistoryItem[],
    selectedHistoryIds: [] as number[],
    isDeletingHistory: false,
    isLoadingHistory: false,
    isLoadingMore: false,
    hasMore: true,
    currentPage: 1,
    selectedReport: null as AnalysisReport | null,
    isLoadingReport: false,
    markdownDrawerOpen: false,
    configuredStockList: [] as string[],
    futuStockItems: [] as FutuStockListItem[],
    futuStockGroups: [] as FutuStockListGroup[],
    activeStockListId: loadActiveStockListId(),
    customStockLists: loadCustomStockLists(),
    reportFiles: [] as ReportFileSummary[],
    selectedReportFileName: null as string | null,
    selectedReportFile: null as ReportFileContent | null,
    isLoadingReportFiles: false,
    isLoadingReportFile: false,
    reportFilesError: null as ParsedApiError | null,
    workspaceMode: 'history' as WorkspaceMode,
    priceMonitorStatus: null as PriceMonitorStatusResponse | null,
    actionableSignals: [] as ActionableSignalItem[],
    isLoadingPriceMonitor: false,
    priceMonitorError: null as ParsedApiError | null,
    activeTasks: [] as TaskInfo[],
    removedTaskIds: [] as string[],
  };
}

function buildBuiltinStockListCodes(
  state: Pick<StockPoolState, 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists'>,
  listId: BuiltinStockListId,
): string[] {
  const configured = normalizeCodes(state.configuredStockList);
  const monitored = normalizeCodes(state.priceMonitorStatus?.monitoredStocks ?? []);
  const custom = normalizeCodes(state.customStockLists.flatMap((item) => item.codes));
  const union = normalizeCodes([...configured, ...monitored, ...custom]);

  switch (listId) {
    case 'watch':
      return configured;
    case 'monitor':
      return monitored;
    case 'cn':
      return filterCodesByMarket(union, 'CN');
    case 'hk':
      return filterCodesByMarket(union, 'HK');
    case 'us':
      return filterCodesByMarket(union, 'US');
    default:
      return [];
  }
}

export function buildFutuGroupListId(groupName: string): string {
  return `futu:${encodeURIComponent(groupName)}`;
}

function parseFutuGroupName(listId: string): string | null {
  if (!listId.startsWith('futu:')) {
    return null;
  }

  try {
    return decodeURIComponent(listId.slice(5));
  } catch {
    return listId.slice(5) || null;
  }
}

function getFutuGroupCodes(
  state: Pick<StockPoolState, 'futuStockGroups'>,
  listId: string,
): string[] {
  const groupName = parseFutuGroupName(listId);
  if (!groupName) {
    return [];
  }

  const target = state.futuStockGroups.find((group) => group.groupName === groupName);
  return normalizeCodes((target?.items ?? []).map((item) => item.stockCode));
}

function getRawListCodes(
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockGroups'>,
  listId: string,
): string[] {
  if (listId.startsWith('custom:')) {
    const customId = listId.replace('custom:', '');
    const customList = state.customStockLists.find((item) => item.id === customId);
    return normalizeCodes(customList?.codes ?? []);
  }

  if (listId.startsWith('futu:')) {
    return getFutuGroupCodes(state, listId);
  }

  return normalizeCodes(buildBuiltinStockListCodes(state, listId as BuiltinStockListId));
}

function getActiveListCodes(
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockGroups'>,
): string[] {
  return expandCodeList(getRawListCodes(state, state.activeStockListId));
}

function buildKnownStockItemMap(
  state: Pick<StockPoolState, 'futuStockItems' | 'futuStockGroups'>,
): Map<string, StockListCandidate> {
  const itemMap = new Map<string, StockListCandidate>();

  for (const item of state.futuStockItems) {
    itemMap.set(item.stockCode, {
      stockCode: item.stockCode,
      stockName: item.stockName,
      market: item.market,
    });
  }

  for (const group of state.futuStockGroups) {
    for (const item of group.items) {
      if (!itemMap.has(item.stockCode)) {
        itemMap.set(item.stockCode, {
          stockCode: item.stockCode,
          stockName: item.stockName,
          market: item.market,
        });
      }
    }
  }

  return itemMap;
}

function normalizeBatchAnalysisPayload(rawCodes: string[]): NormalizedBatchAnalysisPayload {
  const normalizedCodes = normalizeCodes(rawCodes);
  const accepted: string[] = [];
  const skipped: string[] = [];

  for (const stockCode of normalizedCodes) {
    const { valid, normalized } = validateStockCode(stockCode);
    if (valid) {
      accepted.push(normalized);
    } else {
      skipped.push(stockCode);
    }
  }

  return {
    stockCodes: accepted,
    skippedCodes: skipped,
  };
}

function getStockListCandidatesById(
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockItems' | 'futuStockGroups'>,
  listId: string,
): StockListCandidate[] {
  if (listId.startsWith('futu:')) {
    const groupName = parseFutuGroupName(listId);
    const target = state.futuStockGroups.find((group) => group.groupName === groupName);
    return (target?.items ?? []).map((item) => ({
      stockCode: item.stockCode,
      stockName: item.stockName,
      market: item.market,
    }));
  }

  const codes = getRawListCodes(state, listId);
  const knownMap = buildKnownStockItemMap(state);
  return codes.map((stockCode) => {
    const known = knownMap.get(stockCode);
    return {
      stockCode,
      stockName: known?.stockName,
      market: known?.market ?? detectStockMarket(stockCode),
    } satisfies StockListCandidate;
  });
}

function getActiveListMarket(activeStockListId: string): HomeMarket {
  if (activeStockListId === 'cn') {
    return 'CN';
  }
  if (activeStockListId === 'hk') {
    return 'HK';
  }
  if (activeStockListId === 'us') {
    return 'US';
  }
  return 'ALL';
}

function isCodeScopedEmptyHistoryList(
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockGroups'>,
): boolean {
  if (state.activeStockListId === 'all') {
    return false;
  }

  if (getActiveListMarket(state.activeStockListId) !== 'ALL') {
    return false;
  }

  return getActiveListCodes(state).length === 0;
}

function filterHistoryItemsByActiveList(
  items: HistoryItem[],
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockGroups'>,
): HistoryItem[] {
  const market = getActiveListMarket(state.activeStockListId);
  if (market !== 'ALL') {
    return items.filter((item) => detectStockMarket(item.stockCode) === market);
  }

  if (state.activeStockListId === 'all') {
    return items;
  }

  if (isCodeScopedEmptyHistoryList(state)) {
    return [];
  }

  const codes = new Set(getActiveListCodes(state));
  return items.filter((item) => codes.has(item.stockCode.toUpperCase()));
}

function buildHistoryParams(
  page: number,
  state: Pick<StockPoolState, 'activeStockListId' | 'configuredStockList' | 'priceMonitorStatus' | 'customStockLists' | 'futuStockGroups'>,
) {
  const stockCodes = getActiveListCodes(state);
  return {
    stockCodes: stockCodes.length > 0 ? stockCodes : undefined,
    startDate: getRecentStartDate(30),
    endDate: getTodayInShanghai(),
    page,
    limit: PAGE_SIZE,
  };
}

function buildActionableSignals(status: PriceMonitorStatusResponse | null): ActionableSignalItem[] {
  if (!status?.rules?.length) {
    return [];
  }

  const actionable = status.rules
    .filter((rule) => rule.status === 'triggered' || rule.status === 'active')
    .map((rule) => {
      const deltaPct = rule.referencePrice && rule.price
        ? Math.abs((rule.referencePrice - rule.price) / rule.price) * 100
        : null;

      let priority: ActionableSignalItem['priority'] = 'watch';
      if (rule.status === 'triggered') {
        priority = 'urgent';
      } else if (deltaPct !== null && deltaPct <= 1) {
        priority = 'ready';
      }

      return {
        key: `${rule.stockCode}-${rule.pointKey}-${rule.queryId || rule.analysisTime}`,
        stockCode: rule.stockCode,
        pointLabel: rule.pointLabel || rule.pointKey,
        signalType: rule.signalType,
        status: rule.status,
        price: rule.price,
        referencePrice: rule.referencePrice,
        description: rule.description,
        queryId: rule.queryId,
        deltaPct,
        priority,
      } satisfies ActionableSignalItem;
    });

  const priorityOrder: Record<ActionableSignalItem['priority'], number> = {
    urgent: 0,
    ready: 1,
    watch: 2,
  };

  return actionable
    .sort((left, right) => {
      const priorityGap = priorityOrder[left.priority] - priorityOrder[right.priority];
      if (priorityGap !== 0) {
        return priorityGap;
      }

      const leftDelta = left.deltaPct ?? Number.POSITIVE_INFINITY;
      const rightDelta = right.deltaPct ?? Number.POSITIVE_INFINITY;
      return leftDelta - rightDelta;
    })
    .slice(0, 8);
}

function hasExistingFutuSnapshot(
  state: Pick<StockPoolState, 'futuStockItems' | 'futuStockGroups'>,
): boolean {
  return state.futuStockItems.length > 0 || state.futuStockGroups.length > 0;
}

function shouldPreserveFutuSnapshot(
  state: Pick<StockPoolState, 'futuStockItems' | 'futuStockGroups'>,
  payload: Pick<FutuStockListResponse, 'source'>,
): boolean {
  return payload.source === 'config_stock_list' && hasExistingFutuSnapshot(state);
}

async function fetchHomePanels(
  get: () => StockPoolState,
  set: (partial: Partial<StockPoolState>) => void,
  silent = false,
): Promise<void> {
  const requestId = ++homePanelsRequestSeq;

  if (!silent) {
    set({
      isLoadingReportFiles: true,
      isLoadingPriceMonitor: true,
    });
  }

  const [configResult, priceMonitorResult, reportFilesResult, futuListResult] = await Promise.allSettled([
    systemConfigApi.getConfig(false),
    systemConfigApi.getPriceMonitorStatus(),
    historyApi.getReportFiles(REPORT_FILE_LIMIT),
    stocksApi.getFutuStockList(),
  ]);

  if (requestId !== homePanelsRequestSeq) {
    return;
  }

  const currentState = get();
  const nextState: Partial<StockPoolState> = {};

  if (configResult.status === 'fulfilled') {
    const stockListItem = configResult.value.items.find((item) => item.key === 'STOCK_LIST');
    nextState.configuredStockList = normalizeCodes(
      (stockListItem?.value ?? '')
        .split(',')
        .map((entry) => entry.trim()),
    );
  }

  if (futuListResult.status === 'fulfilled') {
    if (!shouldPreserveFutuSnapshot(currentState, futuListResult.value)) {
      nextState.futuStockItems = futuListResult.value.items;
      nextState.futuStockGroups = futuListResult.value.groups;
    }

    if (futuListResult.value.source === 'futu_watchlist') {
      nextState.configuredStockList = normalizeCodes(
        futuListResult.value.items.map((item) => item.stockCode),
      );
    } else if (
      futuListResult.value.items.length > 0
      && configResult.status !== 'fulfilled'
    ) {
      nextState.configuredStockList = normalizeCodes(
        futuListResult.value.items.map((item) => item.stockCode),
      );
    }
  }

  if (priceMonitorResult.status === 'fulfilled') {
    nextState.priceMonitorStatus = priceMonitorResult.value;
    nextState.actionableSignals = buildActionableSignals(priceMonitorResult.value);
    nextState.priceMonitorError = null;
  } else {
    nextState.priceMonitorError = getParsedApiError(priceMonitorResult.reason);
  }

  if (reportFilesResult.status === 'fulfilled') {
    nextState.reportFiles = reportFilesResult.value.items;
    nextState.reportFilesError = null;

    const stillExists = get().selectedReportFileName
      && reportFilesResult.value.items.some((item) => item.filename === get().selectedReportFileName);

    if (!stillExists && get().workspaceMode === 'reportFile') {
      nextState.selectedReportFileName = null;
      nextState.selectedReportFile = null;
      nextState.workspaceMode = 'history';
    }
  } else {
    nextState.reportFilesError = getParsedApiError(reportFilesResult.reason);
  }

  nextState.isLoadingReportFiles = false;
  nextState.isLoadingPriceMonitor = false;
  set(nextState);
}

async function fetchHistory(
  get: () => StockPoolState,
  set: (partial: Partial<StockPoolState>) => void,
  options: FetchHistoryOptions = {},
): Promise<HistoryListResponse | null> {
  const { autoSelectFirst = false, reset = true, silent = false } = options;
  const currentState = get();
  const page = reset ? 1 : currentState.currentPage + 1;
  const requestId = ++historyRequestSeq;

  if (!silent) {
    set(
      reset
        ? { isLoadingHistory: true, isLoadingMore: false, currentPage: 1 }
        : { isLoadingMore: true },
    );
  }

  try {
    if (reset && isCodeScopedEmptyHistoryList(currentState)) {
      if (requestId !== historyRequestSeq) {
        return null;
      }

      set({
        historyItems: [],
        currentPage: 1,
        hasMore: false,
        selectedHistoryIds: [],
        selectedReport: currentState.workspaceMode === 'history' ? null : currentState.selectedReport,
        isLoadingHistory: false,
        isLoadingMore: false,
      });
      return {
        total: 0,
        page,
        limit: PAGE_SIZE,
        items: [],
      };
    }

    const response = await historyApi.getList(buildHistoryParams(page, get()));
    if (requestId !== historyRequestSeq) {
      return null;
    }

    const filteredItems = filterHistoryItemsByActiveList(response.items, get());

    if (silent && reset) {
      const existingIds = new Set(get().historyItems.map((item) => item.id));
      const newItems = filteredItems.filter((item) => !existingIds.has(item.id));
      if (newItems.length > 0) {
        set({ historyItems: [...newItems, ...get().historyItems] });
      }
    } else if (reset) {
      set({
        historyItems: filteredItems,
        currentPage: 1,
      });
    } else {
      set({
        historyItems: [...get().historyItems, ...filteredItems],
        currentPage: page,
      });
    }

    if (!silent) {
      const totalLoaded = reset ? filteredItems.length : get().historyItems.length;
      set({ hasMore: totalLoaded < response.total });
    }

    const visibleIds = new Set(get().historyItems.map((item) => item.id));
    set({
      selectedHistoryIds: get().selectedHistoryIds.filter((id) => visibleIds.has(id)),
    });

    const selectedReportId = get().selectedReport?.meta.id;
    const selectedStillVisible = selectedReportId !== undefined
      && get().historyItems.some((item) => item.id === selectedReportId);

    if (get().workspaceMode === 'history' && reset && !selectedStillVisible) {
      const nextItem = filteredItems[0];
      if (nextItem) {
        await get().selectHistoryItem(nextItem.id);
      } else {
        set({ selectedReport: null });
      }
    } else if (autoSelectFirst && filteredItems.length > 0 && !get().selectedReport && get().workspaceMode === 'history') {
      await get().selectHistoryItem(filteredItems[0].id);
    }

    return response;
  } catch (error) {
    if (requestId !== historyRequestSeq) {
      return null;
    }
    set({ error: getParsedApiError(error) });
    return null;
  } finally {
    if (requestId === historyRequestSeq) {
      set({
        isLoadingHistory: false,
        isLoadingMore: false,
      });
    }
  }
}

export interface StockPoolState {
  query: string;
  selectionSource: SelectionSource;
  notify: boolean;
  inputError?: string;
  duplicateError: string | null;
  error: ParsedApiError | null;
  isAnalyzing: boolean;
  historyItems: HistoryItem[];
  selectedHistoryIds: number[];
  isDeletingHistory: boolean;
  isLoadingHistory: boolean;
  isLoadingMore: boolean;
  hasMore: boolean;
  currentPage: number;
  selectedReport: AnalysisReport | null;
  isLoadingReport: boolean;
  markdownDrawerOpen: boolean;
  configuredStockList: string[];
  futuStockItems: FutuStockListItem[];
  futuStockGroups: FutuStockListGroup[];
  activeStockListId: string;
  customStockLists: CustomStockList[];
  reportFiles: ReportFileSummary[];
  selectedReportFileName: string | null;
  selectedReportFile: ReportFileContent | null;
  isLoadingReportFiles: boolean;
  isLoadingReportFile: boolean;
  reportFilesError: ParsedApiError | null;
  workspaceMode: WorkspaceMode;
  priceMonitorStatus: PriceMonitorStatusResponse | null;
  actionableSignals: ActionableSignalItem[];
  isLoadingPriceMonitor: boolean;
  priceMonitorError: ParsedApiError | null;
  activeTasks: TaskInfo[];
  removedTaskIds: string[];
  setQuery: (query: string) => void;
  clearError: () => void;
  clearInlineMessages: () => void;
  openMarkdownDrawer: () => void;
  closeMarkdownDrawer: () => void;
  loadInitialHistory: () => Promise<void>;
  refreshHistory: (silent?: boolean) => Promise<void>;
  loadMoreHistory: () => Promise<void>;
  selectHistoryItem: (recordId: number) => Promise<void>;
  toggleHistorySelection: (recordId: number) => void;
  toggleSelectAllVisible: () => void;
  deleteSelectedHistory: () => Promise<void>;
  submitAnalysis: (options?: SubmitAnalysisOptions) => Promise<void>;
  submitBatchAnalysis: (options: SubmitBatchAnalysisOptions) => Promise<void>;
  getStockListCandidates: (listId?: string) => StockListCandidate[];
  setNotify: (notify: boolean) => void;
  loadHomePanels: () => Promise<void>;
  refreshHomePanels: (silent?: boolean) => Promise<void>;
  selectStockList: (listId: string) => Promise<void>;
  upsertCustomStockList: (list: Partial<CustomStockList> & Pick<CustomStockList, 'name' | 'codes'>) => string;
  removeCustomStockList: (listId: string) => Promise<void>;
  selectReportFile: (filename: string) => Promise<void>;
  focusLatestHistoryByStock: (stockCode: string) => Promise<void>;
  resetDashboardState: () => void;
  syncTaskCreated: (task: TaskInfo) => void;
  syncTaskUpdated: (task: TaskInfo) => void;
  syncTaskFailed: (task: TaskInfo) => void;
  removeTask: (taskId: string) => void;
}

export const useStockPoolStore = create<StockPoolState>((set, get) => ({
  ...createInitialState(),

  setQuery: (query) => {
    set({
      query,
      selectionSource: 'manual',
      inputError: undefined,
      duplicateError: null,
    });
  },

  clearError: () => set({ error: null }),

  clearInlineMessages: () => set({ inputError: undefined, duplicateError: null }),

  setNotify: (notify) => {
    persistNotifyPreference(notify);
    set({ notify });
  },

  openMarkdownDrawer: () => set({ markdownDrawerOpen: true }),

  closeMarkdownDrawer: () => set({ markdownDrawerOpen: false }),

  loadInitialHistory: async () => {
    await fetchHistory(get, set, { autoSelectFirst: true, reset: true });
  },

  refreshHistory: async (silent = false) => {
    await fetchHistory(get, set, { reset: true, silent });
  },

  loadMoreHistory: async () => {
    const state = get();
    if (state.isLoadingMore || !state.hasMore) {
      return;
    }
    await fetchHistory(get, set, { reset: false });
  },

  selectHistoryItem: async (recordId) => {
    const requestId = ++reportRequestSeq;
    const shouldShowInitialLoading = !get().selectedReport || get().workspaceMode !== 'history';

    if (shouldShowInitialLoading) {
      set({ isLoadingReport: true });
    }

    try {
      const report = await historyApi.getDetail(recordId);
      if (requestId !== reportRequestSeq) {
        return;
      }

      set({
        selectedReport: report,
        workspaceMode: 'history',
        error: null,
        isLoadingReport: false,
      });
    } catch (error) {
      if (requestId !== reportRequestSeq) {
        return;
      }

      set({
        error: getParsedApiError(error),
        isLoadingReport: false,
      });
    }
  },

  toggleHistorySelection: (recordId) => {
    const selected = new Set(get().selectedHistoryIds);
    if (selected.has(recordId)) {
      selected.delete(recordId);
    } else {
      selected.add(recordId);
    }

    set({ selectedHistoryIds: Array.from(selected) });
  },

  toggleSelectAllVisible: () => {
    const visibleIds = get().historyItems.map((item) => item.id);
    const selectedIds = get().selectedHistoryIds;
    const visibleSet = new Set(visibleIds);
    const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));

    set({
      selectedHistoryIds: allSelected
        ? selectedIds.filter((id) => !visibleSet.has(id))
        : Array.from(new Set([...selectedIds, ...visibleIds])),
    });
  },

  deleteSelectedHistory: async () => {
    const state = get();
    const recordIds = Array.from(new Set(state.selectedHistoryIds));
    if (recordIds.length === 0 || state.isDeletingHistory) {
      return;
    }

    set({ isDeletingHistory: true });
    try {
      await historyApi.deleteRecords(recordIds);

      const deletedIds = new Set(recordIds);
      const selectedWasDeleted = state.selectedReport?.meta.id !== undefined
        && deletedIds.has(state.selectedReport.meta.id);

      set({ selectedHistoryIds: [] });

      await fetchHistory(get, set, { reset: true });

      if (selectedWasDeleted && get().workspaceMode === 'history') {
        const nextItem = get().historyItems[0];
        if (nextItem) {
          await get().selectHistoryItem(nextItem.id);
        } else {
          set({ selectedReport: null });
        }
      }
    } catch (error) {
      set({ error: getParsedApiError(error) });
    } finally {
      set({ isDeletingHistory: false });
    }
  },

  submitAnalysis: async (options) => {
    const state = get();
    const rawStockCode = options?.stockCode ?? state.query;
    const stockCodeInput = rawStockCode.trim();
    const stockName = options?.stockName;
    const selectionSource = options?.selectionSource ?? state.selectionSource;
    const originalQuery = (options?.originalQuery ?? state.query).trim();
    const notify = options?.notify ?? state.notify;
    const forceRefresh = options?.forceRefresh ?? false;
    const personaEnabled = options?.personaEnabled;

    if (!stockCodeInput) {
      set({ inputError: '请输入股票代码', duplicateError: null });
      return;
    }

    if (selectionSource !== 'autocomplete' && isObviouslyInvalidStockQuery(stockCodeInput)) {
      set({ inputError: '请输入有效的股票代码或股票名称', duplicateError: null });
      return;
    }

    let normalizedStockCode = stockCodeInput;
    if (selectionSource === 'autocomplete' || looksLikeStockCode(stockCodeInput)) {
      const { valid, message, normalized } = validateStockCode(stockCodeInput);
      if (!valid) {
        set({ inputError: message, duplicateError: null });
        return;
      }
      normalizedStockCode = normalized;
    }

    set({
      inputError: undefined,
      duplicateError: null,
      error: null,
      isAnalyzing: true,
    });

    const requestId = ++analyzeRequestSeq;
    try {
      const acceptedAt = new Date().toISOString();
      const acceptedResponse = await analysisApi.analyzeAsync({
        stockCode: normalizedStockCode,
        reportType: 'detailed',
        stockName,
        originalQuery: originalQuery || stockCodeInput,
        selectionSource,
        notify,
        forceRefresh,
        personaEnabled,
      });

      if ('taskId' in acceptedResponse) {
        useTaskManagerStore.getState().upsertAnalysisTask({
          taskId: acceptedResponse.taskId,
          stockCode: normalizedStockCode,
          stockName,
          status: acceptedResponse.status,
          progress: 0,
          message: acceptedResponse.message || '分析任务已加入队列',
          reportType: 'detailed',
          createdAt: acceptedAt,
          originalQuery: originalQuery || stockCodeInput,
          selectionSource,
        });
      }

      if (requestId !== analyzeRequestSeq) {
        return;
      }

      set({
        query: '',
        selectionSource: 'manual',
      });
    } catch (error) {
      if (requestId !== analyzeRequestSeq) {
        return;
      }

      if (error instanceof DuplicateTaskError) {
        set({
          duplicateError: `股票 ${error.stockCode} 正在分析中，请等待完成`,
        });
        return;
      }

      set({ error: getParsedApiError(error) });
    } finally {
      if (requestId === analyzeRequestSeq) {
        set({ isAnalyzing: false });
      }
    }
  },

  submitBatchAnalysis: async (options) => {
    const state = get();
    const { stockCodes, skippedCodes } = normalizeBatchAnalysisPayload(options.stockCodes);
    const selectionSource = options.selectionSource ?? state.selectionSource;
    const notify = options.notify ?? state.notify;
    const personaEnabled = options.personaEnabled;
    const preserveBatchMetadata = selectionSource === 'import' || selectionSource === 'image';

    if (stockCodes.length === 0) {
      set({
        inputError: skippedCodes.length > 0
          ? '当前列表里的条目不是有效股票代码，请先修正后再试'
          : '当前列表没有可分析的股票',
        duplicateError: null,
      });
      return;
    }

    set({
      inputError: undefined,
      duplicateError: skippedCodes.length > 0 ? `已跳过 ${skippedCodes.length} 条无效代码` : null,
      error: null,
      isAnalyzing: true,
    });

    const requestId = ++analyzeRequestSeq;
    try {
      const acceptedAt = new Date().toISOString();
      const result = await analysisApi.analyzeAsync({
        stockCodes,
        reportType: 'detailed',
        originalQuery: preserveBatchMetadata ? options.originalQuery : undefined,
        selectionSource: preserveBatchMetadata ? selectionSource : undefined,
        notify,
        personaEnabled,
      });

      if (requestId !== analyzeRequestSeq) {
        return;
      }

      if ('accepted' in result) {
        const acceptedCount = result.accepted.length;
        const duplicateCount = result.duplicates.length;

        result.accepted.forEach((task) => {
          useTaskManagerStore.getState().upsertAnalysisTask({
            taskId: task.taskId,
            stockCode: task.stockCode,
            status: task.status,
            progress: 0,
            message: task.message || '分析任务已加入队列',
            reportType: 'detailed',
            createdAt: acceptedAt,
            originalQuery: preserveBatchMetadata ? options.originalQuery : undefined,
            selectionSource: preserveBatchMetadata ? selectionSource : undefined,
          });
        });

        if (duplicateCount > 0) {
          const suffix = acceptedCount > 0
            ? `，另有 ${duplicateCount} 只已在分析中`
            : `${duplicateCount} 只股票已在分析中`;
          const skippedPrefix = skippedCodes.length > 0 ? `已跳过 ${skippedCodes.length} 条无效代码，` : '';
          set({ duplicateError: acceptedCount > 0 ? `${skippedPrefix}已提交 ${acceptedCount} 只股票${suffix}` : `${skippedPrefix}${suffix}` });
        } else {
          set({
            duplicateError: skippedCodes.length > 0
              ? `已跳过 ${skippedCodes.length} 条无效代码，已提交 ${acceptedCount} 只股票`
              : null,
          });
        }
      }

      set({
        query: '',
        selectionSource: 'manual',
      });
    } catch (error) {
      if (requestId !== analyzeRequestSeq) {
        return;
      }

      if (error instanceof DuplicateTaskError) {
        set({
          duplicateError: `股票 ${error.stockCode} 正在分析中，请等待完成`,
        });
        return;
      }

      set({ error: getParsedApiError(error) });
    } finally {
      if (requestId === analyzeRequestSeq) {
        set({ isAnalyzing: false });
      }
    }
  },

  getStockListCandidates: (listId) => {
    const state = get();
    return getStockListCandidatesById(state, listId ?? state.activeStockListId);
  },

  loadHomePanels: async () => {
    await fetchHomePanels(get, set, false);
  },

  refreshHomePanels: async (silent = true) => {
    await fetchHomePanels(get, set, silent);
  },

  selectStockList: async (listId) => {
    persistActiveStockListId(listId);
    set({ activeStockListId: listId });
    await fetchHistory(get, set, { reset: true, autoSelectFirst: get().workspaceMode === 'history' });
  },

  upsertCustomStockList: (list) => {
    const current = get().customStockLists;
    const targetId = list.id ?? `custom-${Date.now()}`;
    const nextList: CustomStockList = {
      id: targetId,
      name: list.name.trim() || '自定义列表',
      codes: normalizeCodes(list.codes),
    };

    const nextLists = current.some((item) => item.id === targetId)
      ? current.map((item) => (item.id === targetId ? nextList : item))
      : [...current, nextList];

    persistCustomStockLists(nextLists);
    set({ customStockLists: nextLists });
    return targetId;
  },

  removeCustomStockList: async (listId) => {
    const nextLists = get().customStockLists.filter((item) => item.id !== listId);
    persistCustomStockLists(nextLists);

    const nextState: Partial<StockPoolState> = {
      customStockLists: nextLists,
    };

    if (get().activeStockListId === `custom:${listId}`) {
      nextState.activeStockListId = 'all';
      persistActiveStockListId('all');
    }

    set(nextState);
    await fetchHistory(get, set, { reset: true, autoSelectFirst: get().workspaceMode === 'history' });
  },

  selectReportFile: async (filename) => {
    const requestId = ++reportFileRequestSeq;
    set({
      selectedReportFileName: filename,
      isLoadingReportFile: true,
      workspaceMode: 'reportFile',
    });

    try {
      const payload = await historyApi.getReportFileContent(filename);
      if (requestId !== reportFileRequestSeq) {
        return;
      }

      set({
        selectedReportFile: payload,
        isLoadingReportFile: false,
      });
    } catch (error) {
      if (requestId !== reportFileRequestSeq) {
        return;
      }

      set({
        reportFilesError: getParsedApiError(error),
        isLoadingReportFile: false,
      });
    }
  },

  focusLatestHistoryByStock: async (stockCode) => {
    const normalized = stockCode.trim().toUpperCase();
    if (!normalized) {
      return;
    }

    const existing = get().historyItems.find((item) => item.stockCode.toUpperCase() === normalized);
    if (existing) {
      await get().selectHistoryItem(existing.id);
      return;
    }

    try {
      const response = await historyApi.getList({
        stockCodes: [normalized],
        page: 1,
        limit: 1,
      });

      const nextItem = response.items[0];
      if (nextItem) {
        await get().selectHistoryItem(nextItem.id);
      } else {
        set({ query: normalized });
      }
    } catch (error) {
      set({ error: getParsedApiError(error), query: normalized });
    }
  },

  resetDashboardState: () => {
    historyRequestSeq += 1;
    homePanelsRequestSeq += 1;
    reportFileRequestSeq = 0;
    reportRequestSeq = 0;
    analyzeRequestSeq = 0;
    useTaskManagerStore.getState().clear();
    set({ ...createInitialState() });
  },

  syncTaskCreated: (task) => {
    set((state) => {
      if (state.removedTaskIds.includes(task.taskId)) {
        return {};
      }

      const alreadyExists = state.activeTasks.some((item) => item.taskId === task.taskId);
      if (alreadyExists) {
        return {};
      }

      return { activeTasks: [...state.activeTasks, task] };
    });
  },

  syncTaskUpdated: (task) => {
    set((state) => {
      if (state.removedTaskIds.includes(task.taskId)) {
        return {};
      }

      const index = state.activeTasks.findIndex((item) => item.taskId === task.taskId);
      if (index === -1) {
        return {};
      }

      const nextTasks = [...state.activeTasks];
      nextTasks[index] = { ...nextTasks[index], ...task };
      return { activeTasks: nextTasks };
    });
  },

  syncTaskFailed: (task) => {
    set((state) => {
      const index = state.activeTasks.findIndex((item) => item.taskId === task.taskId);
      if (index !== -1) {
        const nextTasks = [...state.activeTasks];
        nextTasks[index] = { ...nextTasks[index], ...task };
        return { activeTasks: nextTasks };
      }

      if (state.removedTaskIds.includes(task.taskId)) {
        return {};
      }

      return { error: createParsedApiError({
        title: '分析失败',
        message: task.error ?? '未知错误',
        status: 500,
      }) };
    });
  },

  removeTask: (taskId) => {
    set((state) => ({
      activeTasks: state.activeTasks.filter((item) => item.taskId !== taskId),
      removedTaskIds: state.removedTaskIds.includes(taskId)
        ? state.removedTaskIds
        : [...state.removedTaskIds, taskId],
    }));
  },
}));
