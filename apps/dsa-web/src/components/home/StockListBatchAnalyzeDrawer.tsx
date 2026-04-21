import type React from 'react';
import { Button, Checkbox, Drawer, EmptyState } from '../common';
import type { StockListCandidate } from '../../stores/stockPoolStore';

interface StockListBatchAnalyzeDrawerProps {
  isOpen: boolean;
  listLabel: string;
  candidates: StockListCandidate[];
  selectedCodes: string[];
  isAnalyzing: boolean;
  onToggleCode: (stockCode: string) => void;
  onSelectAll: () => void;
  onClear: () => void;
  onConfirm: () => void;
  onClose: () => void;
}

export const StockListBatchAnalyzeDrawer: React.FC<StockListBatchAnalyzeDrawerProps> = ({
  isOpen,
  listLabel,
  candidates,
  selectedCodes,
  isAnalyzing,
  onToggleCode,
  onSelectAll,
  onClear,
  onConfirm,
  onClose,
}) => {
  const selectedSet = new Set(selectedCodes);

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={`选择后分析 · ${listLabel}`}
      width="max-w-xl"
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-sm font-medium text-foreground">当前列表共 {candidates.length} 只股票</p>
            <p className="mt-1 text-xs text-secondary-text">勾选后会批量提交异步分析任务。</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="ghost" size="xsm" onClick={onSelectAll} disabled={candidates.length === 0}>
              全选
            </Button>
            <Button variant="ghost" size="xsm" onClick={onClear} disabled={selectedCodes.length === 0}>
              清空
            </Button>
          </div>
        </div>

        {candidates.length === 0 ? (
          <EmptyState
            title="当前列表为空"
            description="先切换到有股票的列表，或在富途 / 本地列表里补充股票后再试。"
            className="border-dashed"
          />
        ) : (
          <div className="max-h-[60vh] space-y-2 overflow-y-auto rounded-2xl border border-subtle bg-surface/50 p-3">
            {candidates.map((item) => (
              <div
                key={item.stockCode}
                className="flex items-center justify-between gap-3 rounded-xl border border-subtle/60 bg-base/40 px-3 py-2"
              >
                <Checkbox
                  checked={selectedSet.has(item.stockCode)}
                  onChange={() => onToggleCode(item.stockCode)}
                  label={`${item.stockName ? `${item.stockName} · ` : ''}${item.stockCode}`}
                  containerClassName="min-w-0 flex-1"
                />
                <span className="rounded-full border border-subtle bg-surface/70 px-2 py-1 text-[11px] uppercase tracking-[0.16em] text-secondary-text">
                  {item.market}
                </span>
              </div>
            ))}
          </div>
        )}

        <div className="flex flex-wrap justify-end gap-2 border-t border-subtle pt-4">
          <Button variant="ghost" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            isLoading={isAnalyzing}
            loadingText="提交中..."
            disabled={selectedCodes.length === 0}
            onClick={onConfirm}
          >
            分析选中 ({selectedCodes.length})
          </Button>
        </div>
      </div>
    </Drawer>
  );
};
