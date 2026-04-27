import type React from 'react';
import { useState } from 'react';
import { Badge, Button, InlineAlert, ScrollArea } from '../common';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import type { CustomStockList } from '../../stores/stockPoolStore';

export interface StockListViewItem {
  id: string;
  label: string;
  description: string;
  count: number;
  kind: 'builtin' | 'custom' | 'futu';
}

interface StockListControlPanelProps {
  items: StockListViewItem[];
  activeListId: string;
  customLists: CustomStockList[];
  onSelectList: (listId: string) => void;
  onUpsertCustomList: (list: { id?: string; name: string; codes: string[] }) => string;
  onDeleteCustomList: (listId: string) => void;
}

function stringifyCodes(codes: string[]): string {
  return codes.join(', ');
}

export const StockListControlPanel: React.FC<StockListControlPanelProps> = ({
  items,
  activeListId,
  customLists,
  onSelectList,
  onUpsertCustomList,
  onDeleteCustomList,
}) => {
  const [editorOpen, setEditorOpen] = useState(false);
  const [draftId, setDraftId] = useState<string | undefined>(undefined);
  const [draftName, setDraftName] = useState('');
  const [draftCodes, setDraftCodes] = useState('');

  const resetDraft = () => {
    setDraftId(undefined);
    setDraftName('');
    setDraftCodes('');
  };

  const openEditorForList = (list: CustomStockList) => {
    setEditorOpen(true);
    setDraftId(list.id);
    setDraftName(list.name);
    setDraftCodes(stringifyCodes(list.codes));
  };

  const handleCreate = () => {
    setEditorOpen(true);
    resetDraft();
  };

  const handleSave = () => {
    const id = onUpsertCustomList({
      id: draftId,
      name: draftName.trim() || '自定义列表',
      codes: draftCodes.split(/[,\n]/).map((item) => item.trim()).filter(Boolean),
    });
    setEditorOpen(false);
    onSelectList(`custom:${id}`);
  };

  const handleDelete = () => {
    if (!draftId) {
      return;
    }
    setEditorOpen(false);
    onDeleteCustomList(draftId);
    resetDraft();
  };

  return (
    <aside className="dashboard-card flex h-full min-h-0 flex-col overflow-hidden">
      <ScrollArea viewportClassName="p-4" testId="home-stock-list-panel-scroll">
        <DashboardPanelHeader
          eyebrow="Workspace"
          title="股票列表"
          accentEyebrow
          titleClassName="text-sm"
          actions={(
            <Button variant="ghost" size="xsm" onClick={handleCreate}>
              新建
            </Button>
          )}
        />

        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-1">
          {items.map((item) => {
            const isActive = item.id === activeListId;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  onSelectList(item.id);

                  if (item.kind === 'custom') {
                    const customId = item.id.replace('custom:', '');
                    const target = customLists.find((entry) => entry.id === customId);
                    if (target) {
                      openEditorForList(target);
                    }
                  } else {
                    setEditorOpen(false);
                    resetDraft();
                  }
                }}
                className={`home-subpanel p-3 text-left ${isActive ? 'border-[var(--home-panel-border-selected)] shadow-[var(--home-panel-selected-shadow)]' : ''}`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-foreground">{item.label}</p>
                    <p className="mt-1 text-xs leading-5 text-muted-text">{item.description}</p>
                  </div>
                  <Badge variant={isActive ? 'info' : 'default'}>{item.count}</Badge>
                </div>
              </button>
            );
          })}
        </div>

        <div className="mt-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-text">自定义列表</p>
            <span className="text-[11px] text-secondary-text">{customLists.length} 个</span>
          </div>

          {!editorOpen ? (
            <InlineAlert
              variant="info"
              title="前端本地列表"
              message="这里的自定义列表仅用于首页视图切换，不会覆盖后端的 STOCK_LIST。"
              className="rounded-xl px-3 py-2 text-xs"
            />
          ) : (
            <div className="home-subpanel space-y-3 p-3">
              <div className="grid gap-3">
                <label className="space-y-1">
                  <span className="text-xs text-secondary-text">列表名称</span>
                  <input
                    value={draftName}
                    onChange={(event) => setDraftName(event.target.value)}
                    className="w-full rounded-xl border border-subtle bg-surface/70 px-3 py-2 text-sm text-foreground outline-none transition-colors focus:border-primary/40"
                    placeholder="例如：美股波段、自选港股"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-xs text-secondary-text">股票代码</span>
                  <textarea
                    value={draftCodes}
                    onChange={(event) => setDraftCodes(event.target.value)}
                    rows={4}
                    className="w-full rounded-xl border border-subtle bg-surface/70 px-3 py-2 text-sm text-foreground outline-none transition-colors focus:border-primary/40"
                    placeholder="AAPL, NVDA, 00700.HK"
                  />
                </label>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="primary" size="xsm" onClick={handleSave}>
                  保存并切换
                </Button>
                <Button
                  variant="ghost"
                  size="xsm"
                  onClick={() => {
                    setEditorOpen(false);
                    resetDraft();
                  }}
                >
                  收起
                </Button>
                {draftId ? (
                  <Button variant="danger-subtle" size="xsm" onClick={handleDelete}>
                    删除
                  </Button>
                ) : null}
              </div>
            </div>
          )}
        </div>

        {!items.length ? (
          <DashboardStateBlock
            title="暂无可切换列表"
            description="加载配置或创建一个自定义列表后，这里会展示可切换的股票视图。"
            compact
            className="mt-4"
          />
        ) : null}
      </ScrollArea>
    </aside>
  );
};
