import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createApiError, createParsedApiError } from '../../api/error';
import { historyApi } from '../../api/history';
import ReportFilePage from '../ReportFilePage';

vi.mock('../../api/history', () => ({
  historyApi: {
    getReportFileContent: vi.fn(),
  },
}));

describe('ReportFilePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('loads and renders the complete report file content from route params', async () => {
    vi.mocked(historyApi.getReportFileContent).mockResolvedValue({
      filename: 'report_20260420_2325.md',
      title: '分析报告 20260420 2325',
      updatedAt: '2026-04-20T23:25:00Z',
      content: '# 完整日志\n\n这里是完整内容。',
    });

    render(
      <MemoryRouter initialEntries={['/logs/report_20260420_2325.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('完整日志内容')).toBeInTheDocument();
    expect(await screen.findByText('这里是完整内容。')).toBeInTheDocument();
    expect(historyApi.getReportFileContent).toHaveBeenCalledWith('report_20260420_2325.md');
  });

  it('shows an error state when the log request fails', async () => {
    vi.mocked(historyApi.getReportFileContent).mockRejectedValue(new Error('boom'));

    render(
      <MemoryRouter initialEntries={['/logs/report_20260420_2325.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('Markdown 报告读取失败')).toBeInTheDocument();
    });
  });

  it('shows a report-specific timeout message when loading the log file takes too long', async () => {
    vi.mocked(historyApi.getReportFileContent).mockRejectedValue(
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
      <MemoryRouter initialEntries={['/logs/report_20260420_2325.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('读取 Markdown 报告超时，请稍后重试；如果报告较大或服务正忙，重试通常即可恢复。')).toBeInTheDocument();
  });
});
