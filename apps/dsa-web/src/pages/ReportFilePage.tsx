import type React from 'react';
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Button } from '../components/common';
import { ReportFileWorkspace } from '../components/home/ReportFileWorkspace';
import { historyApi } from '../api/history';
import { createParsedApiError, getParsedApiError, type ParsedApiError } from '../api/error';
import type { ReportFileContent } from '../types/analysis';

export const REPORT_FILE_LOAD_STALL_TIMEOUT_MS = 30000;

function decodeFilenameParam(value?: string): string {
  if (!value) {
    return '';
  }

  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

const ReportFilePage: React.FC = () => {
  const navigate = useNavigate();
  const params = useParams<{ filename: string }>();
  const filename = useMemo(() => decodeFilenameParam(params.filename), [params.filename]);
  const invalidFilenameError = useMemo(
    () => (!filename ? getParsedApiError('日志文件名无效') : null),
    [filename],
  );
  const [resolvedFilename, setResolvedFilename] = useState('');
  const [file, setFile] = useState<ReportFileContent | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const activeFile = resolvedFilename === filename ? file : null;
  const activeError = invalidFilenameError ?? (resolvedFilename === filename ? error : null);
  const isLoading = Boolean(filename) && !invalidFilenameError && resolvedFilename !== filename && !activeError;

  useEffect(() => {
    if (!filename) {
      return;
    }

    let cancelled = false;
    let settled = false;
    const stallTimer = window.setTimeout(() => {
      if (cancelled || settled) {
        return;
      }

      settled = true;
      setFile(null);
      setError(createParsedApiError({
        title: 'Markdown 报告读取超时',
        message: '读取 Markdown 报告超时，请稍后重试；如果报告较大或服务正忙，重试通常即可恢复。',
        category: 'request_timeout',
      }));
      setResolvedFilename(filename);
    }, REPORT_FILE_LOAD_STALL_TIMEOUT_MS);

    void historyApi.getReportFileContent(filename)
      .then((payload) => {
        if (cancelled || settled) {
          return;
        }
        settled = true;
        window.clearTimeout(stallTimer);
        setFile(payload);
        setError(null);
        setResolvedFilename(filename);
      })
      .catch((requestError) => {
        if (cancelled || settled) {
          return;
        }
        settled = true;
        window.clearTimeout(stallTimer);
        setFile(null);
        const parsed = getParsedApiError(requestError);
        if (parsed.category === 'request_timeout' || parsed.category === 'upstream_timeout') {
          setError(createParsedApiError({
            title: 'Markdown 报告读取超时',
            message: '读取 Markdown 报告超时，请稍后重试；如果报告较大或服务正忙，重试通常即可恢复。',
            rawMessage: parsed.rawMessage,
            status: parsed.status,
            category: parsed.category,
          }));
        } else {
          setError(parsed);
        }
        setResolvedFilename(filename);
      });

    return () => {
      cancelled = true;
      window.clearTimeout(stallTimer);
    };
  }, [filename]);

  useEffect(() => {
    const title = activeFile?.title || filename || '日志查看';
    document.title = `${title} - DSA`;
  }, [activeFile?.title, filename]);

  return (
    <div className="mx-auto flex min-h-[calc(100vh-5rem)] w-full max-w-[1100px] flex-col gap-4 px-3 pb-4 md:min-h-[calc(100vh-2rem)] md:px-4 md:pb-6">
      <div className="flex items-center justify-between gap-3 pt-1 md:pt-0">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-text">Log Viewer</p>
          <h1 className="mt-1 text-xl font-semibold text-foreground">完整日志内容</h1>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            if (window.history.length > 1) {
              navigate(-1);
              return;
            }
            navigate('/');
          }}
        >
          返回
        </Button>
      </div>

      <ReportFileWorkspace
        file={activeFile}
        isLoading={isLoading}
        error={activeError}
      />
    </div>
  );
};

export default ReportFilePage;
