import { useCallback, useEffect, useRef, useState } from 'react';
import { operationTasksApi } from '../api/operationTasks';
import type { OperationTaskDetail } from '../types/taskManager';
import { toCamelCase } from '../api/utils';

export type OperationSSEEventType =
  | 'connected'
  | 'task_created'
  | 'task_started'
  | 'task_progress'
  | 'task_completed'
  | 'task_failed'
  | 'heartbeat';

export interface UseOperationTaskStreamOptions {
  onTaskCreated?: (task: OperationTaskDetail) => void;
  onTaskStarted?: (task: OperationTaskDetail) => void;
  onTaskProgress?: (task: OperationTaskDetail) => void;
  onTaskCompleted?: (task: OperationTaskDetail) => void;
  onTaskFailed?: (task: OperationTaskDetail) => void;
  onConnected?: () => void;
  onError?: (error: Event) => void;
  autoReconnect?: boolean;
  reconnectDelay?: number;
  enabled?: boolean;
}

export interface UseOperationTaskStreamResult {
  isConnected: boolean;
  reconnect: () => void;
  disconnect: () => void;
}

export function useOperationTaskStream(
  options: UseOperationTaskStreamOptions = {},
): UseOperationTaskStreamResult {
  const {
    onTaskCreated,
    onTaskStarted,
    onTaskProgress,
    onTaskCompleted,
    onTaskFailed,
    onConnected,
    onError,
    autoReconnect = true,
    reconnectDelay = 3000,
    enabled = true,
  } = options;

  const eventSourceRef = useRef<EventSource | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const connectRef = useRef<() => void>(() => {});
  const callbacksRef = useRef({
    onTaskCreated,
    onTaskStarted,
    onTaskProgress,
    onTaskCompleted,
    onTaskFailed,
    onConnected,
    onError,
  });

  useEffect(() => {
    callbacksRef.current = {
      onTaskCreated,
      onTaskStarted,
      onTaskProgress,
      onTaskCompleted,
      onTaskFailed,
      onConnected,
      onError,
    };
  });

  const parseEventData = useCallback((eventData: string): OperationTaskDetail | null => {
    try {
      return toCamelCase<OperationTaskDetail>(JSON.parse(eventData));
    } catch (error) {
      console.error('Failed to parse operation SSE event data:', error);
      return null;
    }
  }, []);

  const connect = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
    }

    const eventSource = new EventSource(operationTasksApi.getTaskStreamUrl(), { withCredentials: true });
    eventSourceRef.current = eventSource;

    eventSource.addEventListener('connected', () => {
      setIsConnected(true);
      callbacksRef.current.onConnected?.();
    });

    eventSource.addEventListener('task_created', (event) => {
      const task = parseEventData(event.data);
      if (task) callbacksRef.current.onTaskCreated?.(task);
    });

    eventSource.addEventListener('task_started', (event) => {
      const task = parseEventData(event.data);
      if (task) callbacksRef.current.onTaskStarted?.(task);
    });

    eventSource.addEventListener('task_progress', (event) => {
      const task = parseEventData(event.data);
      if (task) callbacksRef.current.onTaskProgress?.(task);
    });

    eventSource.addEventListener('task_completed', (event) => {
      const task = parseEventData(event.data);
      if (task) callbacksRef.current.onTaskCompleted?.(task);
    });

    eventSource.addEventListener('task_failed', (event) => {
      const task = parseEventData(event.data);
      if (task) callbacksRef.current.onTaskFailed?.(task);
    });

    eventSource.onerror = (error) => {
      setIsConnected(false);
      callbacksRef.current.onError?.(error);

      if (autoReconnect && enabled) {
        eventSource.close();
        reconnectTimeoutRef.current = setTimeout(() => {
          connectRef.current();
        }, reconnectDelay);
      }
    };
  }, [autoReconnect, enabled, parseEventData, reconnectDelay]);

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  const disconnect = useCallback(() => {
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
      reconnectTimeoutRef.current = null;
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    queueMicrotask(() => setIsConnected(false));
  }, []);

  const reconnect = useCallback(() => {
    disconnect();
    connect();
  }, [connect, disconnect]);

  useEffect(() => {
    if (enabled) {
      connect();
    } else {
      disconnect();
    }

    return () => {
      disconnect();
    };
  }, [enabled, connect, disconnect]);

  return {
    isConnected,
    reconnect,
    disconnect,
  };
}

export default useOperationTaskStream;
