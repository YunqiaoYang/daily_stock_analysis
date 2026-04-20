import type React from 'react';
import type { ParsedApiError } from '../../api/error';
import type {
  ConfigValidationIssue,
  PriceMonitorStatusResponse,
  SystemConfigItem,
} from '../../types/systemConfig';
import { ApiErrorAlert, Badge, InlineAlert } from '../common';
import { SettingsField } from './SettingsField';

interface PriceMonitorPanelProps {
  items: SystemConfigItem[];
  issueByKey: Record<string, ConfigValidationIssue[]>;
  onChange: (key: string, value: string) => void;
  disabled?: boolean;
  status: PriceMonitorStatusResponse | null;
  isLoading?: boolean;
  error?: ParsedApiError | null;
}

function formatTimeLabel(value: string): string {
  if (!value.trim()) {
    return '未记录';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString('zh-CN', { hour12: false });
}

function formatNumber(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  return value.toLocaleString('en-US', { maximumFractionDigits: 4 });
}

function getRuntimeModeLabel(runtimeMode: string): string {
  if (runtimeMode === 'price_monitor_only') {
    return '纯监控模式';
  }
  if (runtimeMode === 'schedule') {
    return '随定时任务运行';
  }
  return '未运行';
}

function getRuleStatusVariant(status: string): 'default' | 'success' | 'warning' | 'info' {
  if (status === 'triggered') {
    return 'success';
  }
  if (status === 'expired') {
    return 'warning';
  }
  if (status === 'active') {
    return 'info';
  }
  return 'default';
}

export const PriceMonitorPanel: React.FC<PriceMonitorPanelProps> = ({
  items,
  issueByKey,
  onChange,
  disabled = false,
  status,
  isLoading = false,
  error = null,
}) => {
  const topBadges = status ? (
    <div className="flex flex-wrap items-center gap-2">
      <Badge variant={status.enabled ? 'success' : 'default'}>
        {status.enabled ? '已启用' : '已关闭'}
      </Badge>
      <Badge variant={status.runtimeActive ? 'info' : 'warning'}>
        {status.runtimeActive ? '当前进程运行中' : '当前进程未运行'}
      </Badge>
      <Badge variant={status.ruleSource === 'runtime' ? 'info' : 'default'}>
        {status.ruleSource === 'runtime' ? '实时规则' : '规则预览'}
      </Badge>
      <Badge variant="default">{getRuntimeModeLabel(status.runtimeMode)}</Badge>
    </div>
  ) : null;

  return (
    <div className="space-y-4">
      {topBadges}

      {error ? (
        <ApiErrorAlert error={error} />
      ) : null}

      {status ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border settings-border bg-background/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-text">
              监控标的
            </p>
            <p className="mt-2 text-sm text-foreground">
              {status.monitoredStocks.length ? status.monitoredStocks.join(', ') : '未配置'}
            </p>
            <p className="mt-2 text-xs text-muted-text">
              {status.usesStockListFallback ? '当前继承 STOCK_LIST' : '使用独立监控列表'}
            </p>
          </div>
          <div className="rounded-2xl border settings-border bg-background/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-text">
              轮询与规则
            </p>
            <p className="mt-2 text-sm text-foreground">
              {status.intervalSeconds}s / {status.ruleCount} 条
            </p>
            <p className="mt-2 text-xs text-muted-text">
              Active {status.activeRuleCount} / Triggered {status.triggeredRuleCount}
            </p>
          </div>
          <div className="rounded-2xl border settings-border bg-background/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-text">
              最近轮询
            </p>
            <p className="mt-2 text-sm text-foreground">
              {formatTimeLabel(status.lastCheckAt)}
            </p>
            <p className="mt-2 text-xs text-muted-text">
              最近刷新 {formatTimeLabel(status.lastRefreshAt)}
            </p>
          </div>
          <div className="rounded-2xl border settings-border bg-background/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-text">
              最近触发
            </p>
            <p className="mt-2 text-sm text-foreground">
              {formatTimeLabel(status.lastTriggeredAt)}
            </p>
            <p className="mt-2 text-xs text-muted-text">
              本轮/最近触发 {status.lastTriggeredCount} 条
            </p>
          </div>
        </div>
      ) : isLoading ? (
        <div className="rounded-2xl border settings-border bg-background/40 px-4 py-5 text-sm text-muted-text">
          正在加载价格监控状态...
        </div>
      ) : (
        <InlineAlert
          title="状态暂不可用"
          message="尚未拿到价格监控状态，请稍后刷新。"
          variant="warning"
        />
      )}

      {status ? (
        <InlineAlert
          title="运行说明"
          message={status.message}
          variant={status.enabled ? 'info' : 'warning'}
        />
      ) : null}

      <div className="space-y-3">
        <div>
          <p className="text-sm font-semibold text-foreground">监控配置</p>
          <p className="text-xs leading-6 text-muted-text">
            下面的字段直接控制后台价格监控。保存后，当前页面会重新读取最新状态和规则预览。
          </p>
        </div>
        {items.length ? items.map((item) => (
          <SettingsField
            key={item.key}
            item={item}
            value={item.value}
            disabled={disabled}
            onChange={onChange}
            issues={issueByKey[item.key] || []}
          />
        )) : (
          <InlineAlert
            title="未找到控制字段"
            message="当前系统分类下没有可编辑的价格监控字段。"
            variant="warning"
          />
        )}
      </div>

      <div className="space-y-3">
        <div>
          <p className="text-sm font-semibold text-foreground">当前规则</p>
          <p className="text-xs leading-6 text-muted-text">
            显示当前进程中的实时规则；若当前进程未运行监控，则回退显示基于最近分析结果计算出的规则预览。
          </p>
        </div>
        {status?.rules.length ? (
          <div className="space-y-3">
            {status.rules.map((rule) => (
              <div
                key={`${rule.stockCode}-${rule.pointKey}-${rule.price}-${rule.queryId || rule.analysisTime}`}
                className="rounded-2xl border settings-border bg-background/35 px-4 py-4"
              >
                <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-semibold text-foreground">
                        {rule.stockCode} {rule.pointLabel || rule.pointKey || '价格点位'}
                      </p>
                      <Badge variant={getRuleStatusVariant(rule.status)}>{rule.status}</Badge>
                      <Badge variant={rule.signalType === 'take_profit' ? 'success' : rule.signalType === 'stop_loss' ? 'danger' : 'info'}>
                        {rule.signalType || 'signal'}
                      </Badge>
                    </div>
                    <p className="text-xs leading-6 text-muted-text">
                      {rule.directionLabel || rule.direction}，目标价 {formatNumber(rule.price)}
                    </p>
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-muted-text md:text-right">
                    <span>分析时间</span>
                    <span>{formatTimeLabel(rule.analysisTime)}</span>
                    <span>参考价</span>
                    <span>{formatNumber(rule.referencePrice)}</span>
                  </div>
                </div>
                {rule.description ? (
                  <p className="mt-3 text-xs leading-6 text-muted-text">{rule.description}</p>
                ) : null}
              </div>
            ))}
          </div>
        ) : (
          <InlineAlert
            title="暂无规则"
            message={status?.enabled ? '当前没有可用监控规则，请先生成最近一次分析结果。' : '价格监控未开启。'}
            variant={status?.enabled ? 'warning' : 'info'}
          />
        )}
      </div>
    </div>
  );
};
