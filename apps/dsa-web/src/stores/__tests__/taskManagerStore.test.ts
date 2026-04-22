import { beforeEach, describe, expect, it } from 'vitest';
import { useTaskManagerStore } from '../taskManagerStore';

describe('taskManagerStore', () => {
  beforeEach(() => {
    useTaskManagerStore.getState().clear();
  });

  it('stores accepted operation tasks immediately and merges later progress/result updates', () => {
    useTaskManagerStore.getState().upsertOperationTask({
      taskId: 'task-1',
      taskType: 'screener',
      title: '选股任务 · hot_theme · CN',
      status: 'pending',
      message: '任务已加入后台队列',
      metadata: {
        strategy: 'hot_theme',
      },
    });

    expect(useTaskManagerStore.getState().tasks).toHaveLength(1);
    expect(useTaskManagerStore.getState().tasks[0].progress).toBe(0);

    useTaskManagerStore.getState().upsertOperationTask({
      taskId: 'task-1',
      taskType: 'screener',
      title: '选股任务 · hot_theme · CN',
      status: 'completed',
      progress: 100,
      message: '选股完成，正在生成结果',
      metadata: {
        strategy: 'hot_theme',
      },
      createdAt: '2026-04-22T10:00:00',
      startedAt: '2026-04-22T10:00:01',
      completedAt: '2026-04-22T10:00:08',
      result: {
        summary: {
          evaluatedCount: 12,
        },
      },
    });

    const task = useTaskManagerStore.getState().tasks[0];
    expect(task.status).toBe('completed');
    expect(task.progress).toBe(100);
    expect(task.result).toEqual({
      summary: {
        evaluatedCount: 12,
      },
    });
  });
});
