import { describe, expect, it } from 'vitest';
import { parseApiError } from '../error';

describe('parseApiError', () => {
  it('maps client-side request timeout to a local timeout message', () => {
    const parsed = parseApiError({
      code: 'ECONNABORTED',
      message: 'timeout of 30000ms exceeded',
    });

    expect(parsed.category).toBe('request_timeout');
    expect(parsed.title).toBe('请求超时');
    expect(parsed.message).toContain('本地服务响应超时');
  });

  it('maps report timeout responses to a report-specific timeout message', () => {
    const parsed = parseApiError({
      response: {
        status: 500,
        data: {
          detail: {
            error: 'internal_error',
            message: '读取报告文件失败: read timeout',
          },
        },
      },
      message: 'Request failed with status code 500',
    });

    expect(parsed.category).toBe('request_timeout');
    expect(parsed.title).toBe('报告读取超时');
    expect(parsed.message).toContain('Markdown 报告');
  });
});
