import type React from 'react';
import { useCallback } from 'react';
import { InlineAlert, ScrollArea } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import type { ParsedApiError } from '../../api/error';
import type { ReportFileSummary } from '../../types/analysis';

interface ReportFilePanelProps {
  items: ReportFileSummary[];
  selectedFilename: string | null;
  isLoading?: boolean;
  error?: ParsedApiError | null;
  onSelectFile: (filename: string) => void;
}

function formatDateLabel(value?: string | null): string {
  if (!value) {
    return '未记录';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString('zh-CN', { hour12: false });
}

export const ReportFilePanel: React.FC<ReportFilePanelProps> = ({
  items,
  selectedFilename,
  isLoading = false,
  error = null,
  onSelectFile,
}) => {
  const openLogPage = useCallback((filename: string) => {
    const targetUrl = new URL(`/logs/${encodeURIComponent(filename)}`, window.location.origin).toString();
    window.open(targetUrl, '_blank', 'noopener,noreferrer');
  }, []);

  return (
    <aside className="dashboard-card flex min-h-[18rem] flex-col overflow-hidden">
      <ScrollArea viewportClassName="p-4">
        <DashboardPanelHeader
          eyebrow="Logs"
          title="日志文件"
          accentEyebrow
          titleClassName="text-sm"
        />

        {error ? (
          <InlineAlert
            variant="warning"
            title="文件列表加载失败"
            message={error.message}
            className="rounded-xl px-3 py-2 text-xs"
          />
        ) : null}

        {isLoading ? (
          <DashboardStateBlock title="正在扫描 reports 目录..." loading compact />
        ) : null}

        {!isLoading && !items.length ? (
          <DashboardStateBlock
            title="尚未发现日志文件"
            description="后端写出的完整 Markdown 日志会列在这里，点击后会新开页面查看。"
            compact
          />
        ) : null}

        <div className="space-y-2">
          {items.map((item) => (
            <button
              key={item.filename}
              type="button"
              onClick={() => {
                onSelectFile(item.filename);
                openLogPage(item.filename);
              }}
              className={`home-history-item w-full p-3 text-left ${selectedFilename === item.filename ? 'home-history-item-selected' : ''}`}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-foreground">{item.title}</p>
                  <p className="mt-1 text-[11px] text-secondary-text">{item.filename}</p>
                </div>
                <span className="text-[10px] text-muted-text">{formatDateLabel(item.updatedAt)}</span>
              </div>
              {item.preview ? (
                <p className="mt-2 line-clamp-3 text-xs leading-5 text-muted-text">{item.preview}</p>
              ) : null}
            </button>
          ))}
        </div>
      </ScrollArea>
    </aside>
  );
};
