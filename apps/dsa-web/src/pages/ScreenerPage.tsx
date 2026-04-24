import type React from 'react';
import { startTransition, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import type { LucideIcon } from 'lucide-react';
import {
  Activity,
  ArrowUpRight,
  CircleGauge,
  Flame,
  Gem,
  Globe2,
  Layers3,
  ListChecks,
  Newspaper,
  Radar,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Target,
  TrendingUp,
} from 'lucide-react';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import { operationTasksApi } from '../api/operationTasks';
import { screenerApi } from '../api/screener';
import { stocksApi } from '../api/stocks';
import {
  ApiErrorAlert,
  AppPage,
  Badge,
  Button,
  Card,
  Checkbox,
  EmptyState,
  InlineAlert,
  Input,
  PageHeader,
  Select,
} from '../components/common';
import type { FutuStockListResponse } from '../types/analysis';
import type {
  ScreenerItem,
  ScreenerMarket,
  ScreenerRunResponse,
  ScreenerStrategy,
  ScreenerUniverseType,
} from '../types/screener';
import type { OperationTaskAccepted } from '../types/taskManager';
import { useTaskManagerStore } from '../stores/taskManagerStore';
import { cn } from '../utils/cn';
import { normalizeScreenerRunResponse } from '../utils/screenerResult';
import { normalizeCodes } from '../utils/stockMarket';

type StrategyPreset = {
  value: ScreenerStrategy;
  label: string;
  horizon: string;
  thesis: string;
  focus: string[];
  accentClassName: string;
  icon: LucideIcon;
  newsWeight: string;
};

type ScreenerDraft = {
  strategy: ScreenerStrategy;
  market: ScreenerMarket;
  universeType: ScreenerUniverseType;
  watchlistGroup: string;
  candidateLimit: number;
  resultLimit: number;
  includeNews: boolean;
  newsTopK: number;
  newsPerStock: number;
};

const STRATEGY_PRESETS: StrategyPreset[] = [
  {
    value: 'ultra_short',
    label: '超短线',
    horizon: '1-5 日',
    thesis: '捕捉爆量突破、强催化和情绪加速，适合盯盘与快节奏执行。',
    focus: ['量价爆发', '近端突破', '短新闻催化'],
    accentClassName: 'from-orange-400/22 via-amber-400/14 to-transparent',
    icon: Activity,
    newsWeight: '25%',
  },
  {
    value: 'short_term',
    label: '短线',
    horizon: '1-4 周',
    thesis: '优先筛选趋势延续和回踩后的二次启动，强调结构完整与量能确认。',
    focus: ['均线结构', '趋势延续', '回踩买点'],
    accentClassName: 'from-cyan/22 via-sky-400/14 to-transparent',
    icon: TrendingUp,
    newsWeight: '20%',
  },
  {
    value: 'long_term',
    label: '长线',
    horizon: '1-3 月+',
    thesis: '偏基本面与长期趋势，先过滤价值陷阱，再看质量和估值赔率。',
    focus: ['盈利质量', '长期趋势', '风险过滤'],
    accentClassName: 'from-emerald-400/20 via-lime-400/12 to-transparent',
    icon: Gem,
    newsWeight: '15%',
  },
  {
    value: 'hot_theme',
    label: '近期热点',
    horizon: '主线题材',
    thesis: '围绕近期主线热点做强弱排序，适合跟踪板块轮动和资金抱团。',
    focus: ['涨幅强度', '资金流向', '板块热度'],
    accentClassName: 'from-fuchsia-400/20 via-rose-400/12 to-transparent',
    icon: Flame,
    newsWeight: '30%',
  },
  {
    value: 'popular',
    label: '热门股',
    horizon: '高关注度',
    thesis: '聚焦近期成交和波动最活跃的标的，适合做情绪观察和次日跟踪。',
    focus: ['成交活跃', '振幅', '新闻覆盖'],
    accentClassName: 'from-violet-400/18 via-cyan/10 to-transparent',
    icon: Radar,
    newsWeight: '35%',
  },
  {
    value: 'undervalued',
    label: '低估值',
    horizon: '赔率优先',
    thesis: '筛选估值低但质量不差的候选，适合中线布局和价值观察。',
    focus: ['PE / PB', '股息与 ROE', '趋势下限'],
    accentClassName: 'from-emerald-400/18 via-cyan/10 to-transparent',
    icon: CircleGauge,
    newsWeight: '20%',
  },
];

const MARKET_OPTIONS = [
  { value: 'cn', label: 'A股' },
  { value: 'hk', label: '港股' },
  { value: 'us', label: '美股' },
  { value: 'all', label: '全部市场' },
] as const;

const UNIVERSE_OPTIONS = [
  { value: 'stock_list', label: '后端 STOCK_LIST' },
  { value: 'watchlist', label: '富途自选 / 分组' },
  { value: 'local_history', label: '本地历史股票池' },
  { value: 'custom', label: '自定义股票池' },
] as const;

const SIGNAL_BADGE_VARIANT = {
  STRONG_BUY: 'success',
  BUY: 'info',
  WATCH: 'warning',
  AVOID: 'danger',
  HIGH_RISK: 'danger',
} as const;

const COVERAGE_KEY_LABEL: Record<string, string> = {
  history: '历史',
  quote: '行情',
  fundamental: '基本面',
  news: '新闻',
};

const COVERAGE_VALUE_LABEL: Record<string, string> = {
  ok: '已覆盖',
  missing: '缺失',
  disabled: '关闭',
  empty: '为空',
  failed: '失败',
  partial: '部分',
  not_supported: '不支持',
  not_requested: '未请求',
};

const DEFAULT_CUSTOM_CODES = '600519\n300750\n002594\n00700.HK\nAAPL\nNVDA';

const DEFAULT_FORM: ScreenerDraft = {
  strategy: 'hot_theme',
  market: 'all',
  universeType: 'stock_list',
  watchlistGroup: '',
  candidateLimit: 30,
  resultLimit: 10,
  includeNews: true,
  newsTopK: 8,
  newsPerStock: 3,
};

function parseCodesInput(value: string): string[] {
  return normalizeCodes(
    value
      .split(/[\s,，;；]+/)
      .map((item) => item.trim())
      .filter(Boolean),
  );
}

function clampNumber(value: number, min: number, max: number) {
  if (Number.isNaN(value)) {
    return min;
  }
  return Math.min(max, Math.max(min, value));
}

function formatDateTime(value?: string | null) {
  if (!value) {
    return '--';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatNumber(value?: number | null, maximumFractionDigits = 2) {
  if (value === null || value === undefined) {
    return '--';
  }
  return new Intl.NumberFormat('zh-CN', {
    maximumFractionDigits,
  }).format(value);
}

function formatPercent(value?: number | null, maximumFractionDigits = 1) {
  if (value === null || value === undefined) {
    return '--';
  }
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(maximumFractionDigits)}%`;
}

function formatCompact(value?: number | null) {
  if (value === null || value === undefined) {
    return '--';
  }
  return new Intl.NumberFormat('zh-CN', {
    notation: 'compact',
    maximumFractionDigits: 1,
  }).format(value);
}

function signalBadgeVariant(signal: string): 'default' | 'success' | 'warning' | 'danger' | 'info' {
  return SIGNAL_BADGE_VARIANT[signal as keyof typeof SIGNAL_BADGE_VARIANT] ?? 'default';
}

function marketLabel(value: string) {
  return MARKET_OPTIONS.find((item) => item.value === value)?.label ?? value.toUpperCase();
}

function universeLabel(value: string) {
  return UNIVERSE_OPTIONS.find((item) => item.value === value)?.label ?? value;
}

function isOperationTaskAccepted(
  value: ScreenerRunResponse | OperationTaskAccepted,
): value is OperationTaskAccepted {
  return Boolean(value) && typeof value === 'object' && 'taskId' in value;
}

function truncateText(value?: string | null, maxLength = 88) {
  if (!value) {
    return '';
  }
  if (value.length <= maxLength) {
    return value;
  }
  return `${value.slice(0, maxLength - 1)}…`;
}

function buildMetricEntries(item: ScreenerItem) {
  return [
    { key: 'price', label: '现价', value: formatNumber(item.metrics.currentPrice) },
    { key: 'change', label: '涨跌幅', value: formatPercent(item.metrics.changePct) },
    { key: 'volume', label: '量比', value: formatNumber(item.metrics.volumeRatio) },
    { key: 'return20d', label: '20日收益', value: formatPercent(item.metrics.return20dPct) },
    { key: 'signal', label: '技术分', value: formatNumber(item.metrics.technicalSignalScore, 0) },
    { key: 'turnover', label: '换手率', value: formatPercent(item.metrics.turnoverRate) },
    { key: 'pe', label: 'PE', value: formatNumber(item.metrics.peRatio) },
    { key: 'pb', label: 'PB', value: formatNumber(item.metrics.pbRatio) },
    { key: 'roe', label: 'ROE', value: formatPercent(item.metrics.roe) },
    { key: 'dividend', label: '股息率', value: formatPercent(item.metrics.dividendYieldPct) },
    { key: 'inflow', label: '主力净流入', value: formatCompact(item.metrics.mainNetInflow) },
  ].filter((entry) => entry.value !== '--');
}

const OverviewStat: React.FC<{
  label: string;
  value: React.ReactNode;
  hint?: string;
}> = ({ label, value, hint }) => (
  <div className="rounded-2xl border border-border/60 bg-card/60 px-4 py-3 shadow-soft-card">
    <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">{label}</p>
    <div className="mt-2 text-xl font-semibold text-foreground">{value}</div>
    {hint ? <p className="mt-1 text-xs text-secondary-text">{hint}</p> : null}
  </div>
);

const StrategyCard: React.FC<{
  preset: StrategyPreset;
  active: boolean;
  onSelect: () => void;
}> = ({ preset, active, onSelect }) => {
  const Icon = preset.icon;

  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'group relative overflow-hidden rounded-[1.4rem] border px-4 py-4 text-left transition-all duration-200',
        active
          ? 'border-cyan/40 bg-card text-foreground shadow-[0_20px_50px_-24px_rgba(34,211,238,0.55)]'
          : 'border-border/70 bg-card/55 text-secondary-text hover:border-cyan/25 hover:bg-card/75 hover:text-foreground',
      )}
    >
      <div className={cn('pointer-events-none absolute inset-0 bg-gradient-to-br opacity-100', preset.accentClassName)} />
      <div className="relative">
        <div className="flex items-start justify-between gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/10 bg-background/80 shadow-soft-card">
            <Icon className={cn('h-5 w-5', active ? 'text-cyan' : 'text-secondary-text group-hover:text-cyan')} />
          </div>
          <Badge variant="default" className="border-white/10 bg-background/65 text-muted-text">
            {preset.horizon}
          </Badge>
        </div>
        <h3 className="mt-4 text-base font-semibold">{preset.label}</h3>
        <p className="mt-2 text-sm leading-6 text-secondary-text">{preset.thesis}</p>
        <div className="mt-4 flex flex-wrap gap-2">
          {preset.focus.map((focus) => (
            <span
              key={focus}
              className="rounded-full border border-border/60 bg-background/70 px-2.5 py-1 text-[11px] text-secondary-text"
            >
              {focus}
            </span>
          ))}
        </div>
      </div>
    </button>
  );
};

const ResultCard: React.FC<{
  item: ScreenerItem;
  featured?: boolean;
  index: number;
}> = ({ item, featured = false, index }) => {
  const metrics = buildMetricEntries(item);
  const visibleMetrics = featured ? metrics.slice(0, 8) : metrics.slice(0, 4);
  const visibleNews = featured ? item.newsSupport.slice(0, 3) : item.newsSupport.slice(0, 2);

  return (
    <motion.article
      initial={{ opacity: 0, y: 18 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, delay: index * 0.05 }}
      className={cn(
        'relative overflow-hidden rounded-[1.7rem] border shadow-soft-card',
        featured ? 'border-cyan/35 bg-card' : 'border-border/70 bg-card/75',
      )}
    >
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.12),transparent_36%),radial-gradient(circle_at_bottom_right,rgba(16,185,129,0.1),transparent_30%)]" />
      <div className={cn('relative', featured ? 'p-6 md:p-7' : 'p-5')}>
        <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="default" className="bg-background/70 text-muted-text">
                #{item.rank}
              </Badge>
              <Badge variant="default" className="bg-background/70 text-muted-text">
                {item.market}
              </Badge>
              <Badge variant={signalBadgeVariant(item.signal)} glow={item.signal === 'STRONG_BUY'}>
                {item.signal}
              </Badge>
              {item.tags.slice(0, featured ? 4 : 3).map((tag) => (
                <Badge key={tag} variant="default" className="bg-background/60 text-secondary-text">
                  {tag}
                </Badge>
              ))}
            </div>
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <h3 className={cn('font-semibold tracking-tight text-foreground', featured ? 'text-2xl md:text-3xl' : 'text-xl')}>
                {item.stockName}
              </h3>
              <p className="font-mono text-sm text-muted-text">{item.stockCode}</p>
            </div>
            <p className="mt-3 max-w-3xl text-sm leading-6 text-secondary-text">
              {truncateText(item.rationale[0], featured ? 140 : 100) || '量化因子综合评分靠前。'}
            </p>
          </div>

          <div className="grid grid-cols-3 gap-3 md:min-w-[250px]">
            <OverviewStat label="综合分" value={item.totalScore.toFixed(1)} />
            <OverviewStat label="数据分" value={item.dataScore.toFixed(1)} />
            <OverviewStat label="新闻分" value={item.newsScore.toFixed(1)} />
          </div>
        </div>

        <div className="mt-5 h-2 overflow-hidden rounded-full bg-background/80">
          <div
            className="h-full rounded-full bg-gradient-to-r from-cyan via-emerald-400 to-amber-400"
            style={{ width: `${Math.max(8, Math.min(100, item.totalScore))}%` }}
          />
        </div>

        <div className={cn('mt-5 grid gap-3', featured ? 'sm:grid-cols-2 xl:grid-cols-4' : 'sm:grid-cols-2')}>
          {visibleMetrics.map((metric) => (
            <div
              key={metric.key}
              className="rounded-2xl border border-border/60 bg-background/55 px-4 py-3"
            >
              <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">{metric.label}</p>
              <p className="mt-1 text-base font-semibold text-foreground">{metric.value}</p>
            </div>
          ))}
        </div>

        <div className={cn('mt-5 grid gap-4', featured ? 'lg:grid-cols-[1fr_0.95fr]' : 'lg:grid-cols-2')}>
          <div className="rounded-2xl border border-border/60 bg-background/55 p-4">
            <div className="flex items-center gap-2 text-sm font-medium text-foreground">
              <Target className="h-4 w-4 text-cyan" />
              入选理由
            </div>
            <ul className="mt-3 space-y-2 text-sm leading-6 text-secondary-text">
              {item.rationale.slice(0, featured ? 4 : 3).map((reason) => (
                <li key={reason}>• {reason}</li>
              ))}
            </ul>
          </div>

          <div className="rounded-2xl border border-border/60 bg-background/55 p-4">
            <div className="flex items-center gap-2 text-sm font-medium text-foreground">
              <ShieldAlert className="h-4 w-4 text-warning" />
              风险提示
            </div>
            {item.risks.length > 0 ? (
              <ul className="mt-3 space-y-2 text-sm leading-6 text-secondary-text">
                {item.risks.slice(0, featured ? 4 : 3).map((risk) => (
                  <li key={risk}>• {risk}</li>
                ))}
              </ul>
            ) : (
              <p className="mt-3 text-sm leading-6 text-secondary-text">当前未返回明显额外风险，仍需结合仓位和执行纪律判断。</p>
            )}
          </div>
        </div>

        {visibleNews.length > 0 ? (
          <div className="mt-5 rounded-2xl border border-border/60 bg-background/55 p-4">
            <div className="flex items-center gap-2 text-sm font-medium text-foreground">
              <Newspaper className="h-4 w-4 text-cyan" />
              事件与新闻支持
            </div>
            <div className="mt-3 space-y-3">
              {visibleNews.map((news) => (
                <div key={`${news.title}-${news.url}`} className="rounded-2xl border border-border/60 bg-card/65 px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-medium text-foreground">{news.title || '未命名新闻'}</p>
                    {news.source ? <Badge variant="default">{news.source}</Badge> : null}
                    {news.publishedDate ? (
                      <span className="text-xs text-muted-text">{formatDateTime(news.publishedDate)}</span>
                    ) : null}
                  </div>
                  {news.snippet ? (
                    <p className="mt-2 text-sm leading-6 text-secondary-text">{truncateText(news.snippet, featured ? 180 : 110)}</p>
                  ) : null}
                  {news.url ? (
                    <a
                      href={news.url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-cyan transition-colors hover:text-cyan/80"
                    >
                      查看原文
                      <ArrowUpRight className="h-3.5 w-3.5" />
                    </a>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        ) : null}

        <div className="mt-5 flex flex-wrap gap-2">
          {Object.entries(item.coverage).map(([key, value]) => (
            <Badge key={`${key}-${value}`} variant="default" className="bg-background/65 text-secondary-text">
              {COVERAGE_KEY_LABEL[key] ?? key}
              {' · '}
              {COVERAGE_VALUE_LABEL[value] ?? value}
            </Badge>
          ))}
        </div>
      </div>
    </motion.article>
  );
};

const ScreenerPage: React.FC = () => {
  const [form, setForm] = useState<ScreenerDraft>(DEFAULT_FORM);
  const [customCodesInput, setCustomCodesInput] = useState(DEFAULT_CUSTOM_CODES);
  const [result, setResult] = useState<ScreenerRunResponse | null>(null);
  const [requestError, setRequestError] = useState<ParsedApiError | null>(null);
  const [validationMessage, setValidationMessage] = useState<string | null>(null);
  const [watchlistSnapshot, setWatchlistSnapshot] = useState<FutuStockListResponse | null>(null);
  const [watchlistError, setWatchlistError] = useState<ParsedApiError | null>(null);
  const [resultWarning, setResultWarning] = useState<string | null>(null);
  const [isLoadingWatchlist, setIsLoadingWatchlist] = useState(false);
  const [isRunning, setIsRunning] = useState(false);
  const [submittedTaskId, setSubmittedTaskId] = useState<string | null>(null);
  const handledTaskMarkerRef = useRef<string | null>(null);
  const detailRequestMarkerRef = useRef<string | null>(null);
  const watchlistRequestIdRef = useRef(0);
  const managedTasks = useTaskManagerStore((state) => state.tasks);
  const upsertOperationTask = useTaskManagerStore((state) => state.upsertOperationTask);
  const submittedTask = useMemo(() => {
    if (submittedTaskId) {
      return managedTasks.find((task) => task.taskId === submittedTaskId) ?? null;
    }
    return managedTasks.find((task) => task.taskType === 'screener') ?? null;
  }, [managedTasks, submittedTaskId]);

  useEffect(() => {
    document.title = '多策略选股 - DSA';
  }, []);

  useEffect(() => {
    if (form.universeType !== 'watchlist') {
      watchlistRequestIdRef.current += 1;
      if (isLoadingWatchlist) {
        setIsLoadingWatchlist(false);
      }
      return;
    }

    if (watchlistSnapshot || isLoadingWatchlist) {
      return;
    }

    const loadWatchlist = async () => {
      const requestId = watchlistRequestIdRef.current + 1;
      watchlistRequestIdRef.current = requestId;
      setIsLoadingWatchlist(true);
      try {
        const snapshot = await stocksApi.getFutuStockList();
        if (watchlistRequestIdRef.current !== requestId) {
          return;
        }

        setWatchlistSnapshot(snapshot);
        setWatchlistError(null);
        setForm((current) => {
          if (current.universeType !== 'watchlist') {
            return current;
          }
          const hasCurrentGroup = snapshot.groups.some((group) => group.groupName === current.watchlistGroup);
          if (hasCurrentGroup || !snapshot.groups[0]?.groupName) {
            return current;
          }
          return { ...current, watchlistGroup: snapshot.groups[0].groupName };
        });
      } catch (error) {
        if (watchlistRequestIdRef.current !== requestId) {
          return;
        }
        setWatchlistError(getParsedApiError(error));
      } finally {
        if (watchlistRequestIdRef.current === requestId) {
          setIsLoadingWatchlist(false);
        }
      }
    };

    void loadWatchlist();
  }, [form.universeType, watchlistSnapshot, isLoadingWatchlist]);

  const selectedPreset = STRATEGY_PRESETS.find((item) => item.value === form.strategy) ?? STRATEGY_PRESETS[0];
  const HeroIcon = selectedPreset.icon;
  const customCodes = parseCodesInput(customCodesInput);
  const topItem = result?.items[0] ?? null;
  const remainingItems = result?.items.slice(1) ?? [];
  const resolvedUniverseLabel = universeLabel(result?.universe.resolvedType ?? form.universeType);
  const marketBreakdown = result?.summary.marketBreakdown ?? {};

  const handleNumberChange = (key: keyof Pick<ScreenerDraft, 'candidateLimit' | 'resultLimit' | 'newsTopK' | 'newsPerStock'>, value: string) => {
    const parsed = Number.parseInt(value, 10);
    const limits = {
      candidateLimit: { min: 1, max: 200 },
      resultLimit: { min: 1, max: 50 },
      newsTopK: { min: 0, max: 30 },
      newsPerStock: { min: 0, max: 10 },
    }[key];
    setForm((current) => ({
      ...current,
      [key]: clampNumber(Number.isNaN(parsed) ? current[key] : parsed, limits.min, limits.max),
    }));
  };

  const handleRun = async () => {
    setValidationMessage(null);
    setRequestError(null);
    setResultWarning(null);
    setSubmittedTaskId(null);

    if (form.universeType === 'custom' && customCodes.length === 0) {
      setValidationMessage('自定义股票池至少需要输入 1 个有效代码，例如 `600519`、`00700.HK`、`AAPL`。');
      return;
    }

    setIsRunning(true);
    try {
      const response = await screenerApi.run({
        strategy: form.strategy,
        market: form.market,
        universeType: form.universeType,
        codes: form.universeType === 'custom' ? customCodes : [],
        watchlistGroup: form.universeType === 'watchlist' && form.watchlistGroup ? form.watchlistGroup : undefined,
        candidateLimit: form.candidateLimit,
        resultLimit: form.resultLimit,
        includeNews: form.includeNews,
        newsTopK: form.newsTopK,
        newsPerStock: form.newsPerStock,
        asyncMode: true,
      });
      startTransition(() => {
        if (isOperationTaskAccepted(response)) {
          handledTaskMarkerRef.current = null;
          detailRequestMarkerRef.current = null;
          setResult(null);
          upsertOperationTask(response);
          setSubmittedTaskId(response.taskId);
          return;
        }
        const normalizedResult = normalizeScreenerRunResponse(response);
        if (normalizedResult) {
          setResult(normalizedResult);
          return;
        }
        setResultWarning('选股接口返回的结果结构不完整，请稍后重试或重新运行选股。');
      });
    } catch (error) {
      startTransition(() => {
        setRequestError(getParsedApiError(error));
      });
    } finally {
      setIsRunning(false);
    }
  };

  useEffect(() => {
    if (!submittedTask) {
      return;
    }

    const marker = `${submittedTask.taskId}:${submittedTask.status}:${submittedTask.completedAt ?? ''}`;
    if (handledTaskMarkerRef.current === marker) {
      return;
    }

    if (submittedTask.status !== 'completed') {
      if (submittedTask.status === 'failed') {
        handledTaskMarkerRef.current = marker;
        detailRequestMarkerRef.current = null;
      }
      return;
    }

    if (submittedTask.result && !isOperationTaskAccepted(submittedTask.result as ScreenerRunResponse | OperationTaskAccepted)) {
      const normalizedResult = normalizeScreenerRunResponse(submittedTask.result);
      if (normalizedResult) {
        handledTaskMarkerRef.current = marker;
        detailRequestMarkerRef.current = null;
        startTransition(() => {
          setResult(normalizedResult);
          setResultWarning(null);
        });
      }
      return;
    }

    if (detailRequestMarkerRef.current === marker) {
      return;
    }

    detailRequestMarkerRef.current = marker;
    let cancelled = false;

    void (async () => {
      try {
        const detail = await operationTasksApi.get(submittedTask.taskId);
        if (cancelled) {
          return;
        }

        upsertOperationTask(detail);
        if (detail.result && !isOperationTaskAccepted(detail.result as ScreenerRunResponse | OperationTaskAccepted)) {
          const normalizedResult = normalizeScreenerRunResponse(detail.result);
          handledTaskMarkerRef.current = marker;
          detailRequestMarkerRef.current = null;
          startTransition(() => {
            if (normalizedResult) {
              setResult(normalizedResult);
              setResultWarning(null);
              return;
            }
            setResultWarning('后台任务详情没有可展示的选股结果，可能来自旧任务或结果快照缺失。请重新运行选股。');
          });
        }
      } catch (error) {
        if (cancelled) {
          return;
        }
        detailRequestMarkerRef.current = null;
        startTransition(() => {
          setRequestError(getParsedApiError(error));
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [submittedTask, upsertOperationTask]);

  return (
    <AppPage className="space-y-6 pb-10">
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22 }}
      >
        <PageHeader
          eyebrow="Screener Desk"
          title="多策略选股工作台"
          description="把策略、市场、股票池和新闻支持收进一个统一入口。你可以直接在 Web 里跑超短线、短线、长线、热点、热门和低估值六类筛选，并查看量化因子、风险提示和相关新闻证据。"
          actions={(
            <>
              <Badge variant="info" glow>
                Web Frontend
              </Badge>
              <Button
                variant="primary"
                glow
                isLoading={isRunning}
                loadingText="正在筛选..."
                onClick={() => void handleRun()}
              >
                <Sparkles className="h-4 w-4" />
                运行选股
              </Button>
            </>
          )}
        />
      </motion.div>

      {submittedTask ? (
        <InlineAlert
          title={
            submittedTask.status === 'completed'
              ? '后台选股已完成'
              : submittedTask.status === 'failed'
                ? '后台选股失败'
                : '后台选股进行中'
          }
          variant={
            submittedTask.status === 'completed'
              ? 'success'
              : submittedTask.status === 'failed'
                ? 'danger'
                : 'info'
          }
          message={
            <span>
              {submittedTask.error || submittedTask.message || '任务正在后台执行。'}
              {' '}
              当前进度 {submittedTask.progress}%。
              {submittedTask.status === 'pending' || submittedTask.status === 'processing'
                ? ' 现在可以继续浏览别的页面，结果会同步进入任务中心。'
                : ''}
            </span>
          }
        />
      ) : null}

      <motion.section
        initial={{ opacity: 0, y: 14 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.24, delay: 0.04 }}
        className="relative overflow-hidden rounded-[2rem] border border-border/70 bg-card/75 p-6 shadow-soft-card"
      >
        <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.14),transparent_35%),radial-gradient(circle_at_bottom_right,rgba(249,115,22,0.14),transparent_28%)]" />
        <div className="relative grid gap-6 xl:grid-cols-[1.15fr_0.85fr]">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="default" className="bg-background/75 text-muted-text">
                当前策略
              </Badge>
              <Badge variant="default" className="bg-background/75 text-secondary-text">
                {selectedPreset.horizon}
              </Badge>
              <Badge variant="default" className="bg-background/75 text-secondary-text">
                新闻权重 {selectedPreset.newsWeight}
              </Badge>
            </div>
            <div className="mt-4 flex items-start gap-4">
              <div className="flex h-14 w-14 items-center justify-center rounded-[1.4rem] border border-white/10 bg-background/80 shadow-soft-card">
                <HeroIcon className="h-6 w-6 text-cyan" />
              </div>
              <div className="min-w-0">
                <h2 className="text-2xl font-semibold tracking-tight text-foreground md:text-3xl">
                  {selectedPreset.label}
                </h2>
                <p className="mt-2 max-w-3xl text-sm leading-7 text-secondary-text md:text-base">
                  {selectedPreset.thesis}
                </p>
                <div className="mt-4 flex flex-wrap gap-2">
                  {selectedPreset.focus.map((focus) => (
                    <span
                      key={focus}
                      className="rounded-full border border-border/65 bg-background/70 px-3 py-1 text-xs text-secondary-text"
                    >
                      {focus}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <OverviewStat label="市场" value={marketLabel(form.market)} hint="可按 A股 / 港股 / 美股切换" />
            <OverviewStat label="股票池" value={universeLabel(form.universeType)} hint="支持 STOCK_LIST / 富途 / 本地历史 / 自定义" />
            <OverviewStat label="候选数量" value={form.candidateLimit} hint="先评估候选，再排序返回" />
            <OverviewStat label="结果上限" value={form.resultLimit} hint="默认展示 Top 10" />
          </div>
        </div>
      </motion.section>

      <div className="grid gap-6 xl:grid-cols-[1.15fr_0.85fr]">
        <motion.section
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.24, delay: 0.08 }}
          className="space-y-6"
        >
          <Card variant="gradient" padding="lg">
            <div className="flex items-start justify-between gap-4">
              <div>
                <span className="label-uppercase">Strategy Matrix</span>
                <h2 className="mt-2 text-xl font-semibold text-foreground">先选风格，再调参数</h2>
                <p className="mt-2 text-sm leading-6 text-secondary-text">
                  这里不是简单罗列筛选条件，而是把六类策略做成可直接切换的筛选母版。选完之后，再决定市场、股票池和新闻参与比例。
                </p>
              </div>
              <Badge variant="default" className="bg-background/65 text-secondary-text">
                6 种策略
              </Badge>
            </div>

            <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {STRATEGY_PRESETS.map((preset) => (
                <StrategyCard
                  key={preset.value}
                  preset={preset}
                  active={preset.value === form.strategy}
                  onSelect={() => setForm((current) => ({ ...current, strategy: preset.value }))}
                />
              ))}
            </div>
          </Card>

          <Card padding="lg" className="relative overflow-hidden">
            <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_right,rgba(34,211,238,0.08),transparent_30%),radial-gradient(circle_at_bottom_left,rgba(16,185,129,0.08),transparent_24%)]" />
            <div className="relative">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <span className="label-uppercase">Control Panel</span>
                  <h2 className="mt-2 text-xl font-semibold text-foreground">筛选条件与执行参数</h2>
                </div>
                <Badge variant="default" className="bg-background/65 text-secondary-text">
                  可实时调整
                </Badge>
              </div>

              <div className="mt-5 grid gap-4 md:grid-cols-2">
                <Select
                  label="市场"
                  value={form.market}
                  onChange={(value) => setForm((current) => ({ ...current, market: value as ScreenerMarket }))}
                  options={MARKET_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
                />
                <Select
                  label="股票池来源"
                  value={form.universeType}
                  onChange={(value) => setForm((current) => ({ ...current, universeType: value as ScreenerUniverseType }))}
                  options={UNIVERSE_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
                />
                <Input
                  label="候选数量"
                  type="number"
                  min={1}
                  max={200}
                  value={form.candidateLimit}
                  onChange={(event) => handleNumberChange('candidateLimit', event.target.value)}
                />
                <Input
                  label="结果数量"
                  type="number"
                  min={1}
                  max={50}
                  value={form.resultLimit}
                  onChange={(event) => handleNumberChange('resultLimit', event.target.value)}
                />
              </div>

              {form.universeType === 'watchlist' ? (
                <div className="mt-4 grid gap-4 md:grid-cols-[1fr_auto] md:items-end">
                  <Select
                    label="富途分组"
                    value={form.watchlistGroup}
                    onChange={(value) => setForm((current) => ({ ...current, watchlistGroup: value }))}
                    disabled={isLoadingWatchlist}
                    options={(watchlistSnapshot?.groups ?? []).map((group) => ({
                      value: group.groupName,
                      label: `${group.groupName} (${group.items.length})`,
                    }))}
                    placeholder={isLoadingWatchlist ? '正在加载...' : '选择富途分组'}
                  />
                  <Button
                    variant="secondary"
                    size="lg"
                    isLoading={isLoadingWatchlist}
                    loadingText="同步中..."
                    onClick={() => {
                      setWatchlistSnapshot(null);
                      setWatchlistError(null);
                    }}
                  >
                    <RefreshCw className="h-4 w-4" />
                    刷新分组
                  </Button>
                </div>
              ) : null}

              {form.universeType === 'custom' ? (
                <div className="mt-4">
                  <label htmlFor="screener-custom-codes" className="mb-2 block text-sm font-medium text-foreground">
                    候选股票代码
                  </label>
                  <textarea
                    id="screener-custom-codes"
                    value={customCodesInput}
                    onChange={(event) => setCustomCodesInput(event.target.value)}
                    rows={6}
                    className="input-surface input-focus-glow min-h-[150px] w-full rounded-2xl border bg-transparent px-4 py-3 text-sm leading-6 text-foreground transition-all focus:outline-none"
                    placeholder="每行一个，或使用逗号分隔，例如 600519, 00700.HK, AAPL"
                  />
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-3 text-xs text-secondary-text">
                    <span>支持 A股 / 港股 / 美股混合输入，前端会先做基础归一化。</span>
                    <span>已识别 {customCodes.length} 个候选代码</span>
                  </div>
                </div>
              ) : null}

              <div className="mt-5 grid gap-4 md:grid-cols-3">
                <Input
                  label="新闻候选 Top K"
                  type="number"
                  min={0}
                  max={30}
                  value={form.newsTopK}
                  onChange={(event) => handleNumberChange('newsTopK', event.target.value)}
                  disabled={!form.includeNews}
                />
                <Input
                  label="每股新闻条数"
                  type="number"
                  min={0}
                  max={10}
                  value={form.newsPerStock}
                  onChange={(event) => handleNumberChange('newsPerStock', event.target.value)}
                  disabled={!form.includeNews}
                />
                <div className="flex items-end">
                  <div className="w-full rounded-2xl border border-border/60 bg-background/55 px-4 py-3">
                    <Checkbox
                      checked={form.includeNews}
                      onChange={(event) => setForm((current) => ({ ...current, includeNews: event.target.checked }))}
                      label="启用新闻增强"
                    />
                    <p className="mt-2 text-xs leading-5 text-secondary-text">
                      开启后仅对前排候选补新闻评分，兼顾热点验证和搜索成本。
                    </p>
                  </div>
                </div>
              </div>

              {validationMessage ? (
                <InlineAlert
                  variant="warning"
                  className="mt-5"
                  title="输入仍需补充"
                  message={validationMessage}
                />
              ) : null}
            </div>
          </Card>
        </motion.section>

        <motion.aside
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.24, delay: 0.12 }}
          className="space-y-6"
        >
          <Card padding="lg" className="relative overflow-hidden">
            <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.08),transparent_35%)]" />
            <div className="relative">
              <div className="flex items-center gap-2">
                <Layers3 className="h-4 w-4 text-cyan" />
                <span className="text-sm font-medium text-foreground">本次筛选摘要</span>
              </div>
              <div className="mt-4 space-y-4">
                <div className="rounded-2xl border border-border/60 bg-background/55 p-4">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">策略说明</p>
                  <p className="mt-2 text-base font-semibold text-foreground">{selectedPreset.label}</p>
                  <p className="mt-2 text-sm leading-6 text-secondary-text">{selectedPreset.thesis}</p>
                </div>

                <div className="rounded-2xl border border-border/60 bg-background/55 p-4">
                  <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                    <Globe2 className="h-4 w-4 text-cyan" />
                    当前设置
                  </div>
                  <div className="mt-3 space-y-3 text-sm text-secondary-text">
                    <div className="flex items-center justify-between gap-4">
                      <span>市场</span>
                      <span className="font-medium text-foreground">{marketLabel(form.market)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span>股票池</span>
                      <span className="font-medium text-foreground">{universeLabel(form.universeType)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span>候选数量</span>
                      <span className="font-medium text-foreground">{form.candidateLimit}</span>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span>新闻增强</span>
                      <span className="font-medium text-foreground">{form.includeNews ? '开启' : '关闭'}</span>
                    </div>
                    {form.universeType === 'custom' ? (
                      <div className="flex items-center justify-between gap-4">
                        <span>自定义代码</span>
                        <span className="font-medium text-foreground">{customCodes.length}</span>
                      </div>
                    ) : null}
                    {form.universeType === 'watchlist' && form.watchlistGroup ? (
                      <div className="flex items-center justify-between gap-4">
                        <span>分组</span>
                        <span className="font-medium text-foreground">{form.watchlistGroup}</span>
                      </div>
                    ) : null}
                  </div>
                </div>

                <div className="rounded-2xl border border-border/60 bg-background/55 p-4">
                  <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                    <ListChecks className="h-4 w-4 text-cyan" />
                    股票池状态
                  </div>
                  {form.universeType === 'watchlist' ? (
                    <div className="mt-3 space-y-2 text-sm leading-6 text-secondary-text">
                      <p>{watchlistSnapshot?.message ?? '切换到富途自选模式后，会尝试加载可用分组。'}</p>
                      {watchlistSnapshot ? (
                        <div className="flex flex-wrap gap-2">
                          <Badge variant="default">来源 {watchlistSnapshot.source}</Badge>
                          <Badge variant="default">分组 {watchlistSnapshot.groups.length}</Badge>
                          <Badge variant="default">股票 {watchlistSnapshot.items.length}</Badge>
                        </div>
                      ) : null}
                    </div>
                  ) : form.universeType === 'stock_list' ? (
                    <p className="mt-3 text-sm leading-6 text-secondary-text">
                      直接读取后端 `STOCK_LIST`。适合做每日常规池、盯盘池或和现有配置保持一致的工作流。
                    </p>
                  ) : form.universeType === 'local_history' ? (
                    <p className="mt-3 text-sm leading-6 text-secondary-text">
                      从本地数据库里已有较完整历史行情的股票里筛选。适合做离线回放、确定性调试和无富途环境场景。
                    </p>
                  ) : (
                    <p className="mt-3 text-sm leading-6 text-secondary-text">
                      自定义池适合先手动指定关注名单，再交给策略和新闻模块做排序与解释。
                    </p>
                  )}
                </div>
              </div>
            </div>
          </Card>

          {watchlistError && form.universeType === 'watchlist' ? (
            <InlineAlert
              variant="warning"
              title="富途分组暂未加载成功"
              message={watchlistError.message}
            />
          ) : null}

          <Card padding="lg">
            <div className="flex items-center gap-2">
              <Newspaper className="h-4 w-4 text-cyan" />
              <span className="text-sm font-medium text-foreground">筛选逻辑提示</span>
            </div>
            <ul className="mt-4 space-y-3 text-sm leading-6 text-secondary-text">
              <li>• 系统会先算 `data_score`，再只给前排候选补 `news_score`，最后合成 `total_score`。</li>
              <li>• 短线、热点、热门策略会更偏重量价和新闻催化；长线、低估值会更偏重基本面与长期趋势。</li>
              <li>• A 股的基本面支持最完整；港股和美股当前更依赖行情、技术结构、估值字段和新闻。</li>
            </ul>
          </Card>
        </motion.aside>
      </div>

      {requestError ? <ApiErrorAlert error={requestError} /> : null}
      {resultWarning ? (
        <InlineAlert
          variant="warning"
          title="选股结果暂不可展示"
          message={resultWarning}
        />
      ) : null}

      <section className="space-y-4">
        <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
          <div>
            <span className="label-uppercase">Results</span>
            <h2 className="mt-2 text-2xl font-semibold tracking-tight text-foreground">策略榜单与证据面板</h2>
            <p className="mt-2 text-sm leading-6 text-secondary-text">
              {result
                ? `本次于 ${formatDateTime(result.generatedAt)} 生成，共评估 ${result.summary.evaluatedCount} 个候选，当前展示 ${result.summary.returnedCount} 个。`
                : '运行一次选股后，这里会显示入围股票、量化因子、入选理由、风险点以及相关新闻证据。'}
            </p>
          </div>
          {result ? (
            <div className="flex flex-wrap gap-2">
              <Badge variant="default">{resolvedUniverseLabel}</Badge>
              {Object.entries(marketBreakdown).map(([market, count]) => (
                <Badge key={market} variant="default">
                  {market} {count}
                </Badge>
              ))}
            </div>
          ) : null}
        </div>

        {result ? (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <OverviewStat label="返回数量" value={result.summary.returnedCount} />
            <OverviewStat label="评估数量" value={result.summary.evaluatedCount} />
            <OverviewStat label="新闻覆盖" value={result.summary.newsEnrichedCount} hint={result.summary.includeNews ? '仅对前排候选补新闻' : '当前未启用新闻增强'} />
            <OverviewStat label="股票池规模" value={result.universe.poolSize} hint={result.universe.message} />
          </div>
        ) : null}

        {!result ? (
          <EmptyState
            title="还没有运行选股"
            description="先选策略和股票池，再点击顶部的“运行选股”。如果你想快速体验，保留默认 `近期热点 + STOCK_LIST` 就可以直接开始。"
            icon={<Sparkles className="h-10 w-10" />}
            action={(
              <Button
                variant="secondary"
                onClick={() => {
                  setForm(DEFAULT_FORM);
                  setCustomCodesInput(DEFAULT_CUSTOM_CODES);
                }}
              >
                恢复默认参数
              </Button>
            )}
          />
        ) : result.items.length === 0 ? (
          <EmptyState
            title="当前条件没有筛出结果"
            description="可以扩大候选池、放宽市场范围，或切到 `watchlist / local_history / stock_list` 再试一次。"
            icon={<Target className="h-10 w-10" />}
          />
        ) : (
          <div className="space-y-4">
            {topItem ? <ResultCard item={topItem} featured index={0} /> : null}
            {remainingItems.length > 0 ? (
              <div className="grid gap-4 xl:grid-cols-2">
                {remainingItems.map((item, index) => (
                  <ResultCard key={`${item.stockCode}-${item.rank}`} item={item} index={index + 1} />
                ))}
              </div>
            ) : null}
          </div>
        )}
      </section>
    </AppPage>
  );
};

export default ScreenerPage;
