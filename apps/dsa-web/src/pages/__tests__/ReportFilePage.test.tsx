import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createApiError, createParsedApiError } from '../../api/error';
import { historyApi } from '../../api/history';
import ReportFilePage, { REPORT_FILE_LOAD_STALL_TIMEOUT_MS } from '../ReportFilePage';

vi.mock('../../api/history', () => ({
  historyApi: {
    getReportFileContent: vi.fn(),
  },
}));

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const ReportFileRouteWithSwitch = () => {
  const navigate = useNavigate();
  return (
    <>
      <button type="button" onClick={() => navigate('/logs/report_b.md')}>切换日志</button>
      <ReportFilePage />
    </>
  );
};

describe('ReportFilePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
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

  it('keeps the loading state only until the report request resolves', async () => {
    const deferred = createDeferred<Awaited<ReturnType<typeof historyApi.getReportFileContent>>>();
    vi.mocked(historyApi.getReportFileContent).mockReturnValue(deferred.promise);

    render(
      <MemoryRouter initialEntries={['/logs/report_20260420_2325.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByText('正在读取 Markdown 报告...')).toBeInTheDocument();

    await act(async () => {
      deferred.resolve({
        filename: 'report_20260420_2325.md',
        title: '分析报告 20260420 2325',
        updatedAt: '2026-04-20T23:25:00Z',
        content: '# 完整日志\n\n请求完成后展示。',
      });
      await deferred.promise;
    });

    expect(screen.queryByText('正在读取 Markdown 报告...')).not.toBeInTheDocument();
    expect(await screen.findByText('请求完成后展示。')).toBeInTheDocument();
  });

  it('fails out of the loading state when the report request never settles', async () => {
    vi.useFakeTimers();
    vi.mocked(historyApi.getReportFileContent).mockReturnValue(new Promise(() => undefined));

    render(
      <MemoryRouter initialEntries={['/logs/report_20260420_2325.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByText('正在读取 Markdown 报告...')).toBeInTheDocument();

    await act(async () => {
      vi.advanceTimersByTime(REPORT_FILE_LOAD_STALL_TIMEOUT_MS);
    });

    expect(screen.queryByText('正在读取 Markdown 报告...')).not.toBeInTheDocument();
    expect(screen.getByText('Markdown 报告读取失败')).toBeInTheDocument();
    expect(screen.getByText('读取 Markdown 报告超时，请稍后重试；如果报告较大或服务正忙，重试通常即可恢复。')).toBeInTheDocument();
  });

  it('shows an explicit empty state for empty Markdown files', async () => {
    vi.mocked(historyApi.getReportFileContent).mockResolvedValue({
      filename: 'report_empty.md',
      title: '空报告',
      updatedAt: '2026-04-20T23:25:00Z',
      content: '   \n',
    });

    render(
      <MemoryRouter initialEntries={['/logs/report_empty.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('Markdown 报告为空')).toBeInTheDocument();
    expect(screen.getByText('该文件已读取成功，但当前没有可展示的 Markdown 内容。')).toBeInTheDocument();
  });

  it('passes URL-decoded filenames to the report file API', async () => {
    vi.mocked(historyApi.getReportFileContent).mockResolvedValue({
      filename: 'report_茅台 2026.md',
      title: '茅台报告',
      updatedAt: '2026-04-20T23:25:00Z',
      content: '# 茅台报告\n\n内容。',
    });

    render(
      <MemoryRouter initialEntries={['/logs/report_%E8%8C%85%E5%8F%B0%202026.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('内容。')).toBeInTheDocument();
    expect(historyApi.getReportFileContent).toHaveBeenCalledWith('report_茅台 2026.md');
  });

  it('ignores a stale report response after switching to another log route', async () => {
    const first = createDeferred<Awaited<ReturnType<typeof historyApi.getReportFileContent>>>();
    const second = createDeferred<Awaited<ReturnType<typeof historyApi.getReportFileContent>>>();
    vi.mocked(historyApi.getReportFileContent).mockImplementation((requestFilename) => (
      requestFilename === 'report_a.md' ? first.promise : second.promise
    ));

    render(
      <MemoryRouter initialEntries={['/logs/report_a.md']}>
        <Routes>
          <Route path="/logs/:filename" element={<ReportFileRouteWithSwitch />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '切换日志' }));

    await act(async () => {
      second.resolve({
        filename: 'report_b.md',
        title: '报告 B',
        updatedAt: '2026-04-20T23:25:00Z',
        content: '# 报告 B\n\n新的日志内容。',
      });
      await second.promise;
    });

    expect(await screen.findByText('新的日志内容。')).toBeInTheDocument();

    await act(async () => {
      first.resolve({
        filename: 'report_a.md',
        title: '报告 A',
        updatedAt: '2026-04-20T23:25:00Z',
        content: '# 报告 A\n\n旧的日志内容。',
      });
      await first.promise;
    });

    expect(screen.queryByText('旧的日志内容。')).not.toBeInTheDocument();
    expect(screen.getByText('新的日志内容。')).toBeInTheDocument();
    expect(historyApi.getReportFileContent).toHaveBeenCalledWith('report_a.md');
    expect(historyApi.getReportFileContent).toHaveBeenCalledWith('report_b.md');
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
