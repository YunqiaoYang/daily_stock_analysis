import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  OperationTaskDetail,
  OperationTaskListResponse,
} from '../types/taskManager';

export const operationTasksApi = {
  list: async (): Promise<OperationTaskListResponse> => {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/tasks');
    return toCamelCase<OperationTaskListResponse>(response.data);
  },

  get: async (taskId: string): Promise<OperationTaskDetail> => {
    const response = await apiClient.get<Record<string, unknown>>(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
    return toCamelCase<OperationTaskDetail>(response.data);
  },

  getTaskStreamUrl: (): string => {
    const baseUrl = apiClient.defaults.baseURL || '';
    return `${baseUrl}/api/v1/tasks/stream`;
  },
};
