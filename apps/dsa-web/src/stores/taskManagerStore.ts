import { create } from 'zustand';
import type { TaskInfo as AnalysisTaskInfo } from '../types/analysis';
import type {
  ManagedTask,
  OperationTaskAccepted,
  OperationTaskDetail,
  OperationTaskInfo,
} from '../types/taskManager';

function sortTasks(tasks: ManagedTask[]): ManagedTask[] {
  return [...tasks].sort((left, right) => (
    new Date(right.createdAt).getTime() - new Date(left.createdAt).getTime()
  ));
}

function mergeTask(tasks: ManagedTask[], nextTask: ManagedTask): ManagedTask[] {
  const currentIndex = tasks.findIndex((task) => task.taskId === nextTask.taskId);
  if (currentIndex === -1) {
    return sortTasks([...tasks, nextTask]);
  }

  const current = tasks[currentIndex];
  const merged: ManagedTask = {
    ...current,
    ...nextTask,
    metadata: {
      ...current.metadata,
      ...nextTask.metadata,
    },
    result: nextTask.result ?? current.result,
  };

  const nextTasks = [...tasks];
  nextTasks[currentIndex] = merged;
  return sortTasks(nextTasks);
}

function normalizeAnalysisTask(task: AnalysisTaskInfo): ManagedTask {
  return {
    taskId: task.taskId,
    taskType: 'analysis',
    source: 'analysis',
    title: `分析任务 · ${task.stockName || task.stockCode}`,
    status: task.status,
    progress: task.progress,
    message: task.message,
    createdAt: task.createdAt,
    startedAt: task.startedAt,
    completedAt: task.completedAt,
    error: task.error,
    metadata: {
      reportType: task.reportType,
      originalQuery: task.originalQuery,
      selectionSource: task.selectionSource,
    },
    stockCode: task.stockCode,
    stockName: task.stockName,
    reportType: task.reportType,
  };
}

function normalizeOperationTask(task: OperationTaskAccepted | OperationTaskInfo | OperationTaskDetail): ManagedTask {
  const createdAt = 'createdAt' in task ? task.createdAt : new Date().toISOString();
  return {
    taskId: task.taskId,
    taskType: task.taskType,
    source: 'operation',
    title: task.title,
    status: task.status,
    progress: 'progress' in task ? task.progress : 0,
    message: task.message,
    createdAt,
    startedAt: 'startedAt' in task ? task.startedAt : undefined,
    completedAt: 'completedAt' in task ? task.completedAt : undefined,
    error: 'error' in task ? task.error : undefined,
    metadata: task.metadata || {},
    result: 'result' in task ? task.result : undefined,
  };
}

type TaskManagerState = {
  tasks: ManagedTask[];
  bootstrapAnalysisTasks: (tasks: AnalysisTaskInfo[]) => void;
  bootstrapOperationTasks: (tasks: OperationTaskInfo[]) => void;
  upsertAnalysisTask: (task: AnalysisTaskInfo) => void;
  upsertOperationTask: (task: OperationTaskAccepted | OperationTaskInfo | OperationTaskDetail) => void;
  clear: () => void;
};

export const useTaskManagerStore = create<TaskManagerState>((set) => ({
  tasks: [],

  bootstrapAnalysisTasks: (tasks) => {
    set((state) => ({
      tasks: tasks.reduce(
        (current, task) => mergeTask(current, normalizeAnalysisTask(task)),
        state.tasks,
      ),
    }));
  },

  bootstrapOperationTasks: (tasks) => {
    set((state) => ({
      tasks: tasks.reduce(
        (current, task) => mergeTask(current, normalizeOperationTask(task)),
        state.tasks,
      ),
    }));
  },

  upsertAnalysisTask: (task) => {
    set((state) => ({
      tasks: mergeTask(state.tasks, normalizeAnalysisTask(task)),
    }));
  },

  upsertOperationTask: (task) => {
    set((state) => ({
      tasks: mergeTask(state.tasks, normalizeOperationTask(task)),
    }));
  },

  clear: () => {
    set({ tasks: [] });
  },
}));
