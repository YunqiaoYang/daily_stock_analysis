/**
 * P1-C — Senior Trader Persona M2: Trading Style panel.
 *
 * Renders the seven deterministic style metrics computed by
 * TradingStyleService (backend M2) plus a sparkline of recent snapshots
 * so the user can see how their fingerprint evolves over time.
 *
 * Mounted on PortfolioPage when a single account is selected (the
 * metrics are inherently per-account). Disabled accounts get a friendly
 * empty state instead of a broken loading spinner.
 */
import type React from 'react';
import { useEffect, useMemo, useState } from 'react';
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { tradingStyleApi } from '../../api/tradingStyle';
import type {
  StyleMetricValue,
  TradingStyleProfile,
  TradingStyleSnapshot,
} from '../../api/tradingStyle';
import { getParsedApiError } from '../../api/error';
import type { ParsedApiError } from '../../api/error';
import { Badge, Card, EmptyState, InlineAlert } from '../common';
import { deriveMetricTone, type MetricDirection, type MetricTone } from './tradingStyleTone';

interface TradingStylePanelProps {
  accountId: number;
}

interface MetricDescriptor {
  key: keyof Pick<
    TradingStyleProfile,
    | 'dispositionRatio'
    | 'holdAsymmetry'
    | 'fomoScore'
    | 'planAdherence'
    | 'revengeGapHours'
    | 'concentrationHerfindahl'
    | 'sizingDispersion'
  >;
  label: string;
  hint: string;
  direction: MetricDirection;
  /** Threshold pairs in value-units used to derive the value tone. The
   *  first element is the "good" bound, the second is the "caution"
   *  bound, oriented per ``direction``. */
  thresholds?: { good: number; caution: number };
  /** Optional value formatter; defaults to 3-dp number. */
  format?: (value: number) => string;
}

const METRICS: ReadonlyArray<MetricDescriptor> = [
  {
    key: 'dispositionRatio',
    label: '止盈/止损比',
    hint: '卖出盈利交易数 ÷ 卖出亏损交易数。> 1 倾向止盈；< 1 倾向"落袋为安、扛亏不卖"。',
    direction: 'neutral',
  },
  {
    key: 'holdAsymmetry',
    label: '盈亏持仓时长不对称',
    hint: 'median(盈利持仓天数) ÷ median(亏损持仓天数)。< 1 是经典"持亏久、卖盈快"的损失厌恶反模式。',
    direction: 'higher_better',
    thresholds: { good: 1.0, caution: 0.7 },
  },
  {
    key: 'fomoScore',
    label: 'FOMO 倾向',
    hint: '买入前 5 日累计涨幅 > 8% 的占比，越高代表越追涨。',
    direction: 'lower_better',
    thresholds: { good: 0.15, caution: 0.35 },
    format: (v) => `${(v * 100).toFixed(1)}%`,
  },
  {
    key: 'planAdherence',
    label: '计划遵循度',
    hint: '成交价落在算法 ideal_buy ± 3% 内的占比，越高代表越按计划执行。',
    direction: 'higher_better',
    thresholds: { good: 0.7, caution: 0.4 },
    format: (v) => `${(v * 100).toFixed(1)}%`,
  },
  {
    key: 'revengeGapHours',
    label: '复仇交易冷却间隔',
    hint: '上一笔亏损平仓 → 下一笔新开仓的小时数中位数。< 24h 触发冷静期。',
    direction: 'higher_better',
    thresholds: { good: 24, caution: 8 },
    format: (v) => `${v.toFixed(1)} h`,
  },
  {
    key: 'concentrationHerfindahl',
    label: '集中度（Herfindahl）',
    hint: '当前持仓权重平方和。1.0 = 单一仓位；0.1 ≈ 10 只均衡。',
    direction: 'lower_better',
    thresholds: { good: 0.25, caution: 0.5 },
  },
  {
    key: 'sizingDispersion',
    label: '仓位波动（CV）',
    hint: '每笔交易金额占总资产比例的变异系数。值越高说明仓位忽大忽小。',
    direction: 'lower_better',
    thresholds: { good: 0.5, caution: 1.5 },
  },
];

const TONE_VALUE_CLASS: Record<MetricTone, string> = {
  good: 'text-success',
  caution: 'text-warning',
  bad: 'text-danger',
  neutral: 'text-foreground',
};

const TONE_RAIL_CLASS: Record<MetricTone, string> = {
  good: 'border-l-success/70',
  caution: 'border-l-warning/70',
  bad: 'border-l-danger/70',
  neutral: 'border-l-white/10',
};

const CONFIDENCE_LABEL: Record<StyleMetricValue['confidence'], string> = {
  ok: '可信',
  low_sample: '样本不足',
  no_data: '无数据',
};

const CONFIDENCE_VARIANT: Record<StyleMetricValue['confidence'], 'success' | 'warning' | 'default'> = {
  ok: 'success',
  low_sample: 'warning',
  no_data: 'default',
};

function formatMetricValue(metric: StyleMetricValue, format?: (v: number) => string): string {
  if (metric.value === null || metric.value === undefined || Number.isNaN(metric.value)) {
    return '—';
  }
  return format ? format(metric.value) : metric.value.toFixed(3);
}

interface SparklineProps {
  metricKey: MetricDescriptor['key'];
  snapshots: TradingStyleSnapshot[];
}

const Sparkline: React.FC<SparklineProps> = ({ metricKey, snapshots }) => {
  const series = useMemo(() => {
    return snapshots
      .slice()
      .reverse() // oldest → newest for L-R reading
      .map((snap) => {
        const metric = snap.profile?.[metricKey];
        return {
          date: snap.snapshotDate,
          value: metric?.value ?? null,
        };
      })
      .filter((point) => point.value !== null) as Array<{ date: string; value: number }>;
  }, [metricKey, snapshots]);

  if (series.length < 2) {
    return null;
  }

  // P2-6 — resolve --primary at render so dark / light themes both pick
  // up the right stroke colour instead of a hard-coded cyan.
  const stroke = 'hsl(var(--primary))';

  return (
    <div className="h-10 w-full" data-testid={`style-sparkline-${metricKey}`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={series}>
          <defs>
            <linearGradient id={`spark-${metricKey}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={stroke} stopOpacity={0.5} />
              <stop offset="100%" stopColor={stroke} stopOpacity={0.05} />
            </linearGradient>
          </defs>
          <XAxis dataKey="date" hide />
          <YAxis hide domain={['auto', 'auto']} />
          <Tooltip
            formatter={(value) => {
              const num = Number(value);
              return Number.isFinite(num) ? num.toFixed(3) : String(value);
            }}
            labelStyle={{ color: 'hsl(var(--muted-text))', fontSize: 11 }}
            contentStyle={{
              background: 'hsl(var(--popover))',
              color: 'hsl(var(--popover-foreground))',
              border: '1px solid hsl(var(--border))',
              fontSize: 11,
            }}
          />
          <Area
            type="monotone"
            dataKey="value"
            stroke={stroke}
            strokeWidth={1.5}
            fill={`url(#spark-${metricKey})`}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
};

export const TradingStylePanel: React.FC<TradingStylePanelProps> = ({ accountId }) => {
  const [profile, setProfile] = useState<TradingStyleProfile | null>(null);
  const [snapshots, setSnapshots] = useState<TradingStyleSnapshot[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<ParsedApiError | null>(null);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError(null);
    void (async () => {
      try {
        const [latest, history] = await Promise.all([
          tradingStyleApi.getLatest({ accountId }),
          tradingStyleApi.listSnapshots({ accountId, limit: 12 }),
        ]);
        if (cancelled) return;
        setProfile(latest);
        setSnapshots(history);
      } catch (err) {
        if (cancelled) return;
        setError(getParsedApiError(err));
        setProfile(null);
        setSnapshots([]);
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [accountId]);

  return (
    <div data-testid="trading-style-panel">
    <Card padding="md">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span aria-hidden="true">🧬</span>
          <h2 className="text-sm font-semibold text-foreground">交易风格画像</h2>
        </div>
        {profile ? (
          <span className="text-[11px] text-secondary">
            基于 {profile.totalTradesConsidered} 笔历史交易 · 更新于 {profile.snapshotDate}
          </span>
        ) : null}
      </div>

      {isLoading ? (
        <p className="text-xs text-secondary" data-testid="trading-style-loading">
          正在计算交易风格指标…
        </p>
      ) : error ? (
        <InlineAlert
          variant="warning"
          title="交易风格指标获取失败"
          message={error.message || '请稍后重试，或检查后端日志。'}
        />
      ) : !profile || profile.totalTradesConsidered === 0 ? (
        <EmptyState
          title="还没有可分析的交易记录"
          description="录入或导入若干笔交易后，这里会展示损失厌恶、FOMO、计划遵循度等 7 个风格指标。"
          className="border-none bg-transparent px-3 py-6 shadow-none"
        />
      ) : (
        <>
          {profile.summary ? (
            <div className="mb-3 rounded-lg border border-l-4 border-primary/20 border-l-primary/60 bg-foreground/[0.04] p-3 text-xs leading-6 text-foreground">
              <span className="font-semibold">本期总结：</span>
              {profile.summary}
            </div>
          ) : null}
          {/* P2-2 — denser 2x4 grid (3-col on md so 7 metrics flow into
              3+3+1 instead of an oversized 2x4) with directional tone
              rails so good / caution / bad reads at a glance. */}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {METRICS.map((descriptor) => {
              const metric = profile[descriptor.key];
              const confidence = metric.confidence;
              const tone = deriveMetricTone(metric, descriptor);
              return (
                <div
                  key={descriptor.key}
                  className={`rounded-md border border-l-4 border-white/10 ${TONE_RAIL_CLASS[tone]} bg-foreground/[0.03] px-3 py-2`}
                  data-testid={`style-metric-${descriptor.key}`}
                  data-tone={tone}
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-[11px] font-semibold text-foreground">{descriptor.label}</p>
                    <Badge variant={CONFIDENCE_VARIANT[confidence]} className="!px-1.5 !py-0 !text-[10px]">
                      {CONFIDENCE_LABEL[confidence]}
                    </Badge>
                  </div>
                  <p
                    className={`mt-0.5 text-lg font-semibold tabular-nums ${TONE_VALUE_CLASS[tone]}`}
                    data-testid={`style-metric-value-${descriptor.key}`}
                  >
                    {formatMetricValue(metric, descriptor.format)}
                  </p>
                  <p className="mt-1 text-[11px] leading-4 text-muted-text line-clamp-2" title={descriptor.hint}>
                    {descriptor.hint}
                  </p>
                  {metric.notes ? (
                    <p className="mt-1 text-[10px] italic text-muted-text">备注：{metric.notes}</p>
                  ) : null}
                  <Sparkline metricKey={descriptor.key} snapshots={snapshots} />
                </div>
              );
            })}
          </div>
          {snapshots.length === 0 ? (
            <p className="mt-3 text-[11px] text-muted-text">
              暂无历史快照。后端每月 1 号 / 累计 50 笔交易后自动生成；也可手动调用
              <code className="ml-1 rounded bg-foreground/10 px-1 py-0.5 text-[10px]">
                GET /api/v1/portfolio/style/latest?persist=true
              </code>
              触发。
            </p>
          ) : null}
        </>
      )}
    </Card>
    </div>
  );
};
