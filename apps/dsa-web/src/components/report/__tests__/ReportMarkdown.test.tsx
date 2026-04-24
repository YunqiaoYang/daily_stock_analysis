import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createApiError, createParsedApiError } from '../../../api/error';
import { historyApi } from '../../../api/history';
import { ReportMarkdown } from '../ReportMarkdown';

vi.mock('../../../api/history', () => ({
  historyApi: {
    getMarkdown: vi.fn(),
  },
}));

describe('ReportMarkdown', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('uses localized copy labels for English reports', async () => {
    vi.mocked(historyApi.getMarkdown).mockResolvedValue('# Full report');

    render(
      <ReportMarkdown
        recordId={1}
        stockName="Apple"
        stockCode="AAPL"
        reportLanguage="en"
        onClose={() => {}}
      />
    );

    expect(await screen.findByRole('button', { name: 'Copy Markdown Source' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy Plain Text' })).toBeInTheDocument();
  });

  it('shows a report-specific timeout message when markdown generation times out', async () => {
    vi.mocked(historyApi.getMarkdown).mockRejectedValue(
      createApiError(
        createParsedApiError({
          title: '请求超时',
          message: '本地服务响应超时，请稍后重试。',
          category: 'request_timeout',
        }),
        { code: 'ECONNABORTED' },
      ),
    );

    render(
      <ReportMarkdown
        recordId={1}
        stockName="Apple"
        stockCode="AAPL"
        onClose={() => {}}
      />
    );

    expect(await screen.findByText('加载完整分析报告超时，请稍后重试；如果历史记录较大或服务正忙，重试通常即可恢复。')).toBeInTheDocument();
  });
});
