import type React from 'react';
import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  BrainCircuit,
  CheckCircle2,
  LoaderCircle,
  Radar,
  RefreshCw,
  Siren,
} from 'lucide-react';
import { analysisApi } from '../../api/analysis';
import { operationTasksApi } from '../../api/operationTasks';
import { Badge, Button, Drawer, EmptyState, InlineAlert, StatusDot } from '../common';
import { useTaskStream } from '../../hooks/useTaskStream';
import { useOperationTaskStream } from '../../hooks/useOperationTaskStream';
import { useTaskManagerStore } from '../../stores/taskManagerStore';
import type { BacktestRunResponse } from '../../types/backtest';
import type { ManagedTask } from '../../types/taskManager';
import { cn } from '../../utils/cn';
import { normalizeScreenerRunResponse } from '../../utils/screenerResult';

const TASK_TYPE_META = {
  analysis: { label: '分析', icon: BrainCircuit, accent: 'text-cyan' },
  backtest: { label: '回测', icon: BarChart3, accent: 'text-emerald-400' },
  screener: { label: '选股', icon: Radar, accent: 'text-amber-300' },
} as const;

const STATUS_META = {
  pending: { label: '等待中', variant: 'default' as const, tone: 'neutral' as const },
  processing: { label: '执行中', variant: 'info' as const, tone: 'info' as const },
  completed: { label: '已完成', variant: 'success' as const, tone: 'success' as const },
  failed: { label: '失败', variant: 'danger' as const, tone: 'danger' as const },
} as const;

function formatDateTime(value?: string) {
  if (!value) {
    return '--';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function isBacktestResult(result: unknown): result is BacktestRunResponse {
  return Boolean(result) && typeof result === 'object' && 'processed' in (result as Record<string, unknown>);
}

const ResultSummary: React.FC<{ task: ManagedTask }> = ({ task }) => {
  if (isBacktestResult(task.result)) {
    return (
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        <MetricChip label="处理" value={task.result.processed} />
        <MetricChip label="保存" value={task.result.saved} />
        <MetricChip label="完成" value={task.result.completed} />
        <MetricChip label="不足" value={task.result.insufficient} />
        <MetricChip label="错误" value={task.result.errors} />
      </div>
    );
  }

  const screenerResult = normalizeScreenerRunResponse(task.result);
  if (screenerResult) {
    return (
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <MetricChip label="评估" value={screenerResult.summary.evaluatedCount} />
          <MetricChip label="返回" value={screenerResult.summary.returnedCount} />
          <MetricChip label="新闻增强" value={screenerResult.summary.newsEnrichedCount} />
          <MetricChip label="股票池" value={screenerResult.universe.poolSize} />
        </div>
        {screenerResult.items.length > 0 ? (
          <div className="rounded-2xl border border-border/60 bg-background/55 p-3">
            <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">Top Picks</p>
            <div className="mt-2 space-y-2">
              {screenerResult.items.slice(0, 3).map((item) => (
                <div key={item.stockCode} className="flex items-center justify-between gap-3 text-sm">
                  <div className="min-w-0">
                    <span className="font-medium text-foreground">{item.stockName}</span>
                    <span className="ml-2 font-mono text-xs text-muted-text">{item.stockCode}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="default">{item.signal}</Badge>
                    <span className="text-xs text-secondary-text">{item.totalScore.toFixed(1)}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    );
  }

  return null;
};

const MetricChip: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <div className="rounded-2xl border border-border/60 bg-background/55 px-3 py-2">
    <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">{label}</p>
    <p className="mt-1 text-sm font-semibold text-foreground">{value}</p>
  </div>
);

const TaskCard: React.FC<{
  task: ManagedTask;
  onLoadDetail: (taskId: string) => void;
  loadingDetailTaskId: string | null;
}> = ({ task, onLoadDetail, loadingDetailTaskId }) => {
  const typeMeta = TASK_TYPE_META[task.taskType];
  const statusMeta = STATUS_META[task.status];
  const Icon = typeMeta.icon;
  const progressValue = task.status === 'failed' ? Math.max(task.progress, 10) : Math.max(task.progress, 6);
  const canLoadDetail = task.source === 'operation' && task.status === 'completed' && task.result === undefined;

  return (
    <article className="rounded-[1.35rem] border border-border/70 bg-card/75 p-4 shadow-soft-card">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="default" className="bg-background/70 text-muted-text">
              {typeMeta.label}
            </Badge>
            <Badge variant={statusMeta.variant} className="gap-1.5">
              <StatusDot tone={statusMeta.tone} pulse={task.status === 'processing'} className="h-1.5 w-1.5" />
              {statusMeta.label}
            </Badge>
            {task.stockCode ? (
              <span className="rounded-full border border-border/60 bg-background/65 px-2.5 py-1 font-mono text-[11px] text-secondary-text">
                {task.stockCode}
              </span>
            ) : null}
          </div>
          <div className="mt-3 flex items-start gap-3">
            <div className="mt-0.5 flex h-10 w-10 items-center justify-center rounded-2xl border border-border/60 bg-background/60">
              <Icon className={cn('h-4.5 w-4.5', typeMeta.accent)} />
            </div>
            <div className="min-w-0 flex-1">
              <h3 className="text-sm font-semibold text-foreground">{task.title}</h3>
              <p className="mt-1 text-sm text-secondary-text">
                {task.error || task.message || '任务已提交到后台执行。'}
              </p>
            </div>
          </div>
        </div>

        <div className="min-w-[88px] rounded-2xl border border-border/60 bg-background/60 px-3 py-2 text-right">
          <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">Progress</p>
          <p className="mt-1 text-lg font-semibold text-foreground">{task.progress}%</p>
        </div>
      </div>

      <div className="mt-4 h-2 overflow-hidden rounded-full bg-background/80">
        <div
          className={cn(
            'h-full rounded-full transition-all duration-300',
            task.status === 'failed'
              ? 'bg-[linear-gradient(90deg,rgba(248,113,113,0.9),rgba(251,191,36,0.75))]'
              : 'bg-[linear-gradient(90deg,rgba(34,211,238,0.95),rgba(16,185,129,0.85),rgba(251,191,36,0.82))]',
          )}
          style={{ width: `${Math.min(100, progressValue)}%` }}
        />
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-text">
        <span>创建于 {formatDateTime(task.createdAt)}</span>
        {task.startedAt ? <span>开始于 {formatDateTime(task.startedAt)}</span> : null}
        {task.completedAt ? <span>结束于 {formatDateTime(task.completedAt)}</span> : null}
      </div>

      {task.result ? (
        <div className="mt-4">
          <ResultSummary task={task} />
        </div>
      ) : null}

      {canLoadDetail ? (
        <div className="mt-4 flex justify-end">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void onLoadDetail(task.taskId)}
            disabled={loadingDetailTaskId === task.taskId}
          >
            {loadingDetailTaskId === task.taskId ? (
              <>
                <LoaderCircle className="h-4 w-4 animate-spin" />
                加载中
              </>
            ) : (
              <>
                <ArrowUpRight className="h-4 w-4" />
                加载结果
              </>
            )}
          </Button>
        </div>
      ) : null}
    </article>
  );
};

export const TaskManagerDock: React.FC = () => {
  const [isOpen, setIsOpen] = useState(false);
  const [analysisConnected, setAnalysisConnected] = useState(false);
  const [operationConnected, setOperationConnected] = useState(false);
  const [analysisLoadError, setAnalysisLoadError] = useState<string | null>(null);
  const [operationLoadError, setOperationLoadError] = useState<string | null>(null);
  const [detailLoadError, setDetailLoadError] = useState<string | null>(null);
  const [loadingDetailTaskId, setLoadingDetailTaskId] = useState<string | null>(null);
  const tasks = useTaskManagerStore((state) => state.tasks);
  const bootstrapAnalysisTasks = useTaskManagerStore((state) => state.bootstrapAnalysisTasks);
  const bootstrapOperationTasks = useTaskManagerStore((state) => state.bootstrapOperationTasks);
  const upsertAnalysisTask = useTaskManagerStore((state) => state.upsertAnalysisTask);
  const upsertOperationTask = useTaskManagerStore((state) => state.upsertOperationTask);
  const queryClient = useQueryClient();

  const loadError = useMemo(() => {
    const messages = [analysisLoadError, operationLoadError, detailLoadError].filter(
      (message): message is string => Boolean(message),
    );

    return messages.length > 0 ? messages.join('；') : null;
  }, [analysisLoadError, operationLoadError, detailLoadError]);

  const analysisTasksQuery = useQuery({
    queryKey: ['analysis', 'tasks'],
    queryFn: () => analysisApi.getTasks(),
  });

  const operationTasksQuery = useQuery({
    queryKey: ['operation', 'tasks'],
    queryFn: () => operationTasksApi.list(),
  });

  useEffect(() => {
    if (analysisTasksQuery.error) {
      const error = analysisTasksQuery.error instanceof Error ? analysisTasksQuery.error : null;
      setAnalysisLoadError(error?.message || '分析任务列表加载失败');
      return;
    }

    if (analysisTasksQuery.data) {
      bootstrapAnalysisTasks(analysisTasksQuery.data.tasks);
      setAnalysisLoadError(null);
    }
  }, [analysisTasksQuery.data, analysisTasksQuery.error, bootstrapAnalysisTasks]);

  useEffect(() => {
    if (operationTasksQuery.error) {
      const error = operationTasksQuery.error instanceof Error ? operationTasksQuery.error : null;
      setOperationLoadError(error?.message || '操作任务列表加载失败');
      return;
    }

    if (operationTasksQuery.data) {
      bootstrapOperationTasks(operationTasksQuery.data.tasks);
      setOperationLoadError(null);
    }
  }, [operationTasksQuery.data, operationTasksQuery.error, bootstrapOperationTasks]);

  useTaskStream({
    onTaskCreated: upsertAnalysisTask,
    onTaskStarted: upsertAnalysisTask,
    onTaskCompleted: upsertAnalysisTask,
    onTaskFailed: upsertAnalysisTask,
    onConnected: () => setAnalysisConnected(true),
    onError: () => setAnalysisConnected(false),
    enabled: true,
  });

  useOperationTaskStream({
    onTaskCreated: upsertOperationTask,
    onTaskStarted: upsertOperationTask,
    onTaskProgress: upsertOperationTask,
    onTaskCompleted: upsertOperationTask,
    onTaskFailed: upsertOperationTask,
    onConnected: () => {
      setOperationConnected(true);
      void operationTasksQuery.refetch();
    },
    onError: () => setOperationConnected(false),
    enabled: true,
  });

  const summary = useMemo(() => {
    const pending = tasks.filter((task) => task.status === 'pending').length;
    const processing = tasks.filter((task) => task.status === 'processing').length;
    const completed = tasks.filter((task) => task.status === 'completed').length;
    const failed = tasks.filter((task) => task.status === 'failed').length;

    return {
      pending,
      processing,
      completed,
      failed,
      active: pending + processing,
    };
  }, [tasks]);

  const handleLoadDetail = async (taskId: string) => {
    setLoadingDetailTaskId(taskId);
    setDetailLoadError(null);
    try {
      const detail = await queryClient.fetchQuery({
        queryKey: ['operation', 'tasks', taskId],
        queryFn: () => operationTasksApi.get(taskId),
      });
      upsertOperationTask(detail);
    } catch (error) {
      const message = error instanceof Error ? error.message : '加载任务详情失败';
      setDetailLoadError(message);
    } finally {
      setLoadingDetailTaskId(null);
    }
  };

  return (
    <>
      <div className="pointer-events-none fixed bottom-4 right-4 z-[85] sm:bottom-5 sm:right-5">
        <button
          type="button"
          onClick={() => setIsOpen(true)}
          className={cn(
            'pointer-events-auto group relative overflow-hidden rounded-[1.4rem] border px-4 py-3 text-left shadow-[0_22px_50px_-28px_rgba(15,23,42,0.85)] backdrop-blur-xl transition-all duration-200',
            summary.active > 0
              ? 'border-cyan/35 bg-[linear-gradient(145deg,rgba(10,20,30,0.92),rgba(8,32,38,0.88))] hover:-translate-y-0.5'
              : 'border-border/70 bg-card/88 hover:border-cyan/20',
          )}
          aria-label="打开任务中心"
        >
          <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.18),transparent_34%),radial-gradient(circle_at_bottom_right,rgba(251,191,36,0.14),transparent_28%)] opacity-100" />
          <div className="relative flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/10 bg-background/65">
              {summary.active > 0 ? (
                <Activity className="h-5 w-5 text-cyan" />
              ) : (
                <CheckCircle2 className="h-5 w-5 text-secondary-text group-hover:text-cyan" />
              )}
            </div>
            <div>
              <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">Task Hub</p>
              <div className="mt-1 flex items-center gap-2">
                <span className="text-sm font-semibold text-foreground">任务中心</span>
                <Badge variant={summary.active > 0 ? 'info' : 'default'} className="min-w-[2.2rem] justify-center">
                  {summary.active}
                </Badge>
              </div>
            </div>
          </div>
        </button>
      </div>

      <Drawer
        isOpen={isOpen}
        onClose={() => setIsOpen(false)}
        title="任务中心"
        width="max-w-xl"
        zIndex={96}
      >
        <div className="space-y-4">
          <section className="relative overflow-hidden rounded-[1.6rem] border border-border/70 bg-card p-5 shadow-soft-card">
            <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.16),transparent_32%),radial-gradient(circle_at_bottom_right,rgba(250,204,21,0.12),transparent_28%)]" />
            <div className="relative">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-[11px] uppercase tracking-[0.18em] text-muted-text">Background Operations</p>
                  <h3 className="mt-2 text-xl font-semibold text-foreground">切页不打断，任务继续跑</h3>
                  <p className="mt-2 max-w-lg text-sm leading-6 text-secondary-text">
                    分析、回测、选股现在都可以在后台继续执行。你可以切换页面，结果和进度会在这里持续更新。
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <StreamBadge label="分析流" connected={analysisConnected} />
                  <StreamBadge label="后台流" connected={operationConnected} />
                </div>
              </div>

              <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <MetricChip label="进行中" value={summary.active} />
                <MetricChip label="已完成" value={summary.completed} />
                <MetricChip label="失败" value={summary.failed} />
                <MetricChip label="历史任务" value={tasks.length} />
              </div>
            </div>
          </section>

          {loadError ? (
            <InlineAlert
              title="任务中心提示"
              message={loadError}
              variant="warning"
              action={(
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    void analysisTasksQuery.refetch();
                    void operationTasksQuery.refetch();
                  }}
                >
                  <RefreshCw className="h-4 w-4" />
                  重新连接
                </Button>
              )}
            />
          ) : null}

          {tasks.length === 0 ? (
            <EmptyState
              title="暂时没有后台任务"
              description="当你发起分析、回测或选股后，这里会显示实时进度和最近完成结果。"
              className="border-dashed bg-card/40"
              icon={<Siren className="h-6 w-6" />}
            />
          ) : (
            <div className="space-y-3">
              {tasks.map((task) => (
                <TaskCard
                  key={task.taskId}
                  task={task}
                  onLoadDetail={handleLoadDetail}
                  loadingDetailTaskId={loadingDetailTaskId}
                />
              ))}
            </div>
          )}
        </div>
      </Drawer>
    </>
  );
};

const StreamBadge: React.FC<{ label: string; connected: boolean }> = ({ label, connected }) => (
  <Badge variant={connected ? 'success' : 'warning'} className="gap-1.5">
    <StatusDot tone={connected ? 'success' : 'warning'} pulse={connected} className="h-1.5 w-1.5" />
    {label}
  </Badge>
);

export default TaskManagerDock;
