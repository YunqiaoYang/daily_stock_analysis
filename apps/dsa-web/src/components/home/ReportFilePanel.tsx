import type React from 'react';
import { useCallback, useMemo, useState } from 'react';
import { Badge, InlineAlert, ScrollArea } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import type { ParsedApiError } from '../../api/error';
import type { ReportFileSummary } from '../../types/analysis';
import { classifyReportFile, type ReportFileKind } from './reportFileKind';

interface ReportFilePanelProps {
  items: ReportFileSummary[];
  selectedFilename: string | null;
  isLoading?: boolean;
  error?: ParsedApiError | null;
}

const KIND_LABEL: Record<ReportFileKind, string> = {
  daily: '日报',
  market: '复盘',
  weekly: '周报',
  other: '其他',
};

const KIND_BADGE_VARIANT: Record<ReportFileKind, 'info' | 'history' | 'success' | 'default'> = {
  daily: 'info',
  market: 'history',
  weekly: 'success',
  other: 'default',
};

type KindFilter = 'all' | ReportFileKind;

// P2-5 — pair each filter pill with the same chromatic family as its
// Badge so a "周报" chip in the toolbar matches the green Badge next to
// the row title. The "all" pill stays neutral so it doesn't compete.
const KIND_PILL_INACTIVE: Record<ReportFileKind, string> = {
  daily: 'border-cyan/25 text-cyan/80 hover:bg-cyan/10',
  market: 'border-purple/25 text-purple/80 hover:bg-purple/10',
  weekly: 'border-success/25 text-success/80 hover:bg-success/10',
  other: 'border-border/55 text-secondary-text hover:bg-foreground/[0.04]',
};

const KIND_PILL_ACTIVE: Record<ReportFileKind, string> = {
  daily: 'border-cyan/40 bg-cyan/15 text-cyan',
  market: 'border-purple/40 bg-purple/15 text-purple',
  weekly: 'border-success/40 bg-success/15 text-success',
  other: 'border-border/55 bg-elevated/75 text-secondary-text',
};

const ALL_PILL_INACTIVE = 'border-border/55 text-secondary-text hover:bg-foreground/[0.04]';
const ALL_PILL_ACTIVE = 'border-foreground/30 bg-foreground/10 text-foreground';

function pillClass(kind: KindFilter, active: boolean): string {
  if (kind === 'all') return active ? ALL_PILL_ACTIVE : ALL_PILL_INACTIVE;
  return active ? KIND_PILL_ACTIVE[kind] : KIND_PILL_INACTIVE[kind];
}

function formatDateLabel(value?: string | null): string {
  if (!value) {
    return '未记录';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString('zh-CN', { hour12: false });
}

export const ReportFilePanel: React.FC<ReportFilePanelProps> = ({
  items,
  selectedFilename,
  isLoading = false,
  error = null,
}) => {
  const [filter, setFilter] = useState<KindFilter>('all');

  const openLogPage = useCallback((filename: string) => {
    const targetUrl = new URL(`/logs/${encodeURIComponent(filename)}`, window.location.origin).toString();
    window.open(targetUrl, '_blank', 'noopener,noreferrer');
  }, []);

  // Tally per-kind counts so the filter buttons only surface when there
  // are matching reports, and so the count badge is accurate.
  const kindCounts = useMemo(() => {
    const counts: Record<ReportFileKind, number> = { daily: 0, market: 0, weekly: 0, other: 0 };
    for (const item of items) {
      counts[classifyReportFile(item.filename)] += 1;
    }
    return counts;
  }, [items]);

  const availableFilters = useMemo<KindFilter[]>(() => {
    const ordered: ReportFileKind[] = ['daily', 'weekly', 'market', 'other'];
    const presentKinds = ordered.filter((kind) => kindCounts[kind] > 0);
    // Single-kind libraries don't need a filter — hide the toolbar.
    if (presentKinds.length < 2) return [];
    return ['all', ...presentKinds];
  }, [kindCounts]);

  const filteredItems = useMemo(() => {
    if (filter === 'all') return items;
    return items.filter((item) => classifyReportFile(item.filename) === filter);
  }, [filter, items]);

  return (
    <aside className="dashboard-card flex h-full min-h-0 flex-col overflow-hidden">
      <ScrollArea viewportClassName="p-4" testId="home-report-file-panel-scroll">
        <DashboardPanelHeader
          eyebrow="Logs"
          title="日志文件"
          accentEyebrow
          titleClassName="text-sm"
        />

        {error ? (
          <InlineAlert
            variant="warning"
            title="文件列表加载失败"
            message={error.message}
            className="rounded-xl px-3 py-2 text-xs"
          />
        ) : null}

        {availableFilters.length > 1 ? (
          <div
            className="mb-3 flex flex-wrap gap-1.5"
            role="toolbar"
            aria-label="按类型筛选日志文件"
            data-testid="report-file-filter"
          >
            {availableFilters.map((kind) => {
              const isActive = filter === kind;
              const count = kind === 'all' ? items.length : kindCounts[kind];
              const label = kind === 'all' ? '全部' : KIND_LABEL[kind];
              return (
                <button
                  key={kind}
                  type="button"
                  onClick={() => setFilter(kind)}
                  data-testid={`report-file-filter-${kind}`}
                  aria-pressed={isActive}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium backdrop-blur-sm transition-colors ${pillClass(kind, isActive)}`}
                >
                  <span>{label}</span>
                  <span className="rounded-full bg-foreground/10 px-1.5 text-[10px] tabular-nums text-foreground/80">
                    {count}
                  </span>
                </button>
              );
            })}
          </div>
        ) : null}

        {isLoading ? (
          <DashboardStateBlock title="正在扫描 reports 目录..." loading compact />
        ) : null}

        {!isLoading && !items.length ? (
          <DashboardStateBlock
            title="尚未发现日志文件"
            description="后端写出的完整 Markdown 日志会列在这里，点击后会新开页面查看。"
            compact
          />
        ) : null}

        {!isLoading && items.length > 0 && !filteredItems.length ? (
          <DashboardStateBlock
            title="当前筛选下无日志文件"
            description="切换到其它类型，或点击「全部」查看完整列表。"
            compact
          />
        ) : null}

        <div className="space-y-2">
          {filteredItems.map((item) => {
            const kind = classifyReportFile(item.filename);
            return (
              <button
                key={item.filename}
                type="button"
                onClick={() => openLogPage(item.filename)}
                data-testid={`report-file-item-${kind}`}
                className={`home-history-item w-full p-3 text-left ${selectedFilename === item.filename ? 'home-history-item-selected' : ''}`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <Badge variant={KIND_BADGE_VARIANT[kind]} className="!px-1.5 !py-0 !text-[10px]">
                        {KIND_LABEL[kind]}
                      </Badge>
                      <p className="truncate text-sm font-semibold text-foreground">{item.title}</p>
                    </div>
                    <p className="mt-1 text-[11px] text-secondary-text">{item.filename}</p>
                  </div>
                  <span className="text-[10px] text-muted-text">{formatDateLabel(item.updatedAt)}</span>
                </div>
                {item.preview ? (
                  <p className="mt-2 line-clamp-3 text-xs leading-5 text-muted-text">{item.preview}</p>
                ) : null}
              </button>
            );
          })}
        </div>
      </ScrollArea>
    </aside>
  );
};
