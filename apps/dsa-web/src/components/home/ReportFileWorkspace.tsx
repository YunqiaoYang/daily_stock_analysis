import type React from 'react';
import { useCallback, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Button, InlineAlert } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import type { ParsedApiError } from '../../api/error';
import type { ReportFileContent } from '../../types/analysis';
import { markdownToPlainText } from '../../utils/markdown';

interface ReportFileWorkspaceProps {
  file: ReportFileContent | null;
  isLoading?: boolean;
  error?: ParsedApiError | null;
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

export const ReportFileWorkspace: React.FC<ReportFileWorkspaceProps> = ({
  file,
  isLoading = false,
  error = null,
}) => {
  const [copied, setCopied] = useState<'markdown' | 'text' | null>(null);

  const handleCopy = useCallback(async (mode: 'markdown' | 'text') => {
    if (!file?.content) {
      return;
    }

    const payload = mode === 'markdown'
      ? file.content
      : markdownToPlainText(file.content);

    await navigator.clipboard.writeText(payload);
    setCopied(mode);
    window.setTimeout(() => setCopied(null), 1500);
  }, [file]);

  if (isLoading) {
    return (
      <div className="dashboard-card flex min-h-[28rem] items-center justify-center p-6">
        <DashboardStateBlock title="正在读取 Markdown 报告..." loading />
      </div>
    );
  }

  if (error) {
    return (
      <div className="dashboard-card p-6">
        <InlineAlert title="Markdown 报告读取失败" message={error.message} variant="warning" />
      </div>
    );
  }

  if (!file) {
    return (
      <div className="dashboard-card flex min-h-[28rem] items-center justify-center p-6">
        <DashboardStateBlock
          title="选择一份 Markdown 报告"
          description="这里会完整展示 reports 目录中对应 .md 文件的全部内容。"
        />
      </div>
    );
  }

  if (!file.content.trim()) {
    return (
      <div className="dashboard-card flex min-h-[28rem] items-center justify-center p-6">
        <DashboardStateBlock
          title="Markdown 报告为空"
          description="该文件已读取成功，但当前没有可展示的 Markdown 内容。"
        />
      </div>
    );
  }

  return (
    <article className="dashboard-card overflow-hidden p-5 md:p-6">
      <DashboardPanelHeader
        eyebrow="Markdown Workspace"
        title={file.title}
        accentEyebrow
        actions={(
          <div className="flex flex-wrap gap-2">
            <Button variant="home-action-report" size="xsm" onClick={() => void handleCopy('markdown')}>
              {copied === 'markdown' ? '已复制源码' : '复制源码'}
            </Button>
            <Button variant="home-action-ai" size="xsm" onClick={() => void handleCopy('text')}>
              {copied === 'text' ? '已复制纯文本' : '复制纯文本'}
            </Button>
          </div>
        )}
      />

      <div className="mb-4 flex flex-wrap items-center gap-3 text-xs text-secondary-text">
        <span>{file.filename}</span>
        <span className="h-1 w-1 rounded-full bg-subtle-hover" />
        <span>更新时间 {formatDateLabel(file.updatedAt)}</span>
      </div>

      <div
        className="home-markdown-prose prose prose-invert prose-sm max-w-none
          prose-headings:text-foreground prose-headings:font-semibold prose-headings:mt-4 prose-headings:mb-2
          prose-h1:text-xl prose-h2:text-lg prose-h3:text-base
          prose-p:leading-relaxed prose-p:mb-3 prose-p:last:mb-0
          prose-strong:text-foreground prose-strong:font-semibold
          prose-ul:my-2 prose-ol:my-2 prose-li:my-1
          prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded prose-code:before:content-none prose-code:after:content-none
          prose-pre:border prose-table:border-collapse prose-hr:my-4 prose-a:no-underline hover:prose-a:underline
          prose-blockquote:text-secondary-text whitespace-pre-line break-words
        "
      >
        <Markdown remarkPlugins={[remarkGfm]}>
          {file.content}
        </Markdown>
      </div>
    </article>
  );
};
