export type OperationTaskType = 'backtest' | 'screener';
export type ManagedTaskType = 'analysis' | OperationTaskType;
export type ManagedTaskStatus = 'pending' | 'processing' | 'completed' | 'failed';

export interface OperationTaskAccepted {
  taskId: string;
  taskType: OperationTaskType;
  title: string;
  status: 'pending' | 'processing';
  message?: string;
  metadata: Record<string, unknown>;
}

export interface OperationTaskInfo {
  taskId: string;
  taskType: OperationTaskType;
  title: string;
  status: ManagedTaskStatus;
  progress: number;
  message?: string;
  metadata: Record<string, unknown>;
  createdAt: string;
  startedAt?: string;
  completedAt?: string;
  error?: string;
}

export interface OperationTaskDetail extends OperationTaskInfo {
  result?: unknown;
}

export interface OperationTaskListResponse {
  total: number;
  pending: number;
  processing: number;
  tasks: OperationTaskInfo[];
}

export interface ManagedTask {
  taskId: string;
  taskType: ManagedTaskType;
  source: 'analysis' | 'operation';
  title: string;
  status: ManagedTaskStatus;
  progress: number;
  message?: string;
  createdAt: string;
  startedAt?: string;
  completedAt?: string;
  error?: string;
  metadata: Record<string, unknown>;
  result?: unknown;
  stockCode?: string;
  stockName?: string;
  reportType?: string;
}
