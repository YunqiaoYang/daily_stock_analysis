import type React from 'react';
import { Badge, Button, InlineAlert, ScrollArea } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import type { ParsedApiError } from '../../api/error';
import type { PriceMonitorStatusResponse } from '../../types/systemConfig';
import type { ActionableSignalItem } from '../../stores/stockPoolStore';

interface ActionableSignalsPanelProps {
  items: ActionableSignalItem[];
  status: PriceMonitorStatusResponse | null;
  isLoading?: boolean;
  error?: ParsedApiError | null;
  onOpenStock: (stockCode: string) => void;
}

function formatPrice(value?: number | null): string {
  if (value === undefined || value === null || Number.isNaN(value)) {
    return '—';
  }
  return value.toLocaleString('en-US', { maximumFractionDigits: 4 });
}

function getPriorityMeta(priority: ActionableSignalItem['priority']): {
  label: string;
  variant: 'success' | 'warning' | 'info';
} {
  if (priority === 'urgent') {
    return { label: '立即关注', variant: 'success' };
  }
  if (priority === 'ready') {
    return { label: '接近触发', variant: 'warning' };
  }
  return { label: '持续跟踪', variant: 'info' };
}

export const ActionableSignalsPanel: React.FC<ActionableSignalsPanelProps> = ({
  items,
  status,
  isLoading = false,
  error = null,
  onOpenStock,
}) => {
  return (
    <aside className="dashboard-card flex h-full min-h-0 flex-col overflow-hidden">
      <ScrollArea viewportClassName="p-4" testId="home-actionable-panel-scroll">
        <DashboardPanelHeader
          eyebrow="Live"
          title="可立刻操作"
          accentEyebrow
          titleClassName="text-sm"
          actions={status ? <Badge variant={status.runtimeActive ? 'success' : 'warning'}>{status.runtimeActive ? '监控中' : '预览中'}</Badge> : undefined}
        />

        {error ? (
          <InlineAlert
            variant="warning"
            title="监控状态暂不可用"
            message={error.message}
            className="rounded-xl px-3 py-2 text-xs"
          />
        ) : null}

        {isLoading ? (
          <DashboardStateBlock title="正在同步实时监控..." loading compact />
        ) : null}

        {!isLoading && !items.length ? (
          <DashboardStateBlock
            title="暂时没有立即动作"
            description="当后台价格监控命中买点、止盈或止损附近时，这里会优先显示。"
            compact
          />
        ) : null}

        <div className="space-y-3">
          {items.map((item) => {
            const priority = getPriorityMeta(item.priority);
            return (
              <div key={item.key} className="home-subpanel space-y-3 p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-foreground">{item.stockCode}</p>
                    <p className="mt-1 text-xs text-muted-text">
                      {item.pointLabel} / {item.signalType}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Badge variant={priority.variant}>{priority.label}</Badge>
                    <Badge variant={item.status === 'triggered' ? 'success' : 'info'}>{item.status}</Badge>
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs text-secondary-text">
                  <div>
                    <p>目标价</p>
                    <p className="mt-1 text-sm font-semibold text-foreground">{formatPrice(item.price)}</p>
                  </div>
                  <div>
                    <p>参考价</p>
                    <p className="mt-1 text-sm font-semibold text-foreground">{formatPrice(item.referencePrice)}</p>
                  </div>
                </div>
                {item.deltaPct !== null && item.deltaPct !== undefined ? (
                  <p className="text-xs text-muted-text">当前距离目标约 {item.deltaPct.toFixed(2)}%</p>
                ) : null}
                {item.description ? (
                  <p className="text-xs leading-5 text-muted-text">{item.description}</p>
                ) : null}
                <Button variant="home-action-ai" size="xsm" onClick={() => onOpenStock(item.stockCode)}>
                  查看对应报告
                </Button>
              </div>
            );
          })}
        </div>
      </ScrollArea>
    </aside>
  );
};
