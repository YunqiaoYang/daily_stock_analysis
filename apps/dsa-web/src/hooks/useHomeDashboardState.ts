import { useMemo } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { useStockPoolStore } from '../stores';

/**
 * Keep HomePage focused on local UI state while the store owns dashboard business state.
 * This preserves the current visual contract and only centralizes state selection.
 */
export function useHomeDashboardState() {
  const dashboardState = useStockPoolStore(
    useShallow((state) => ({
      query: state.query,
      inputError: state.inputError,
      duplicateError: state.duplicateError,
      error: state.error,
      isAnalyzing: state.isAnalyzing,
      historyItems: state.historyItems,
      selectedHistoryIds: state.selectedHistoryIds,
      isDeletingHistory: state.isDeletingHistory,
      isLoadingHistory: state.isLoadingHistory,
      isLoadingMore: state.isLoadingMore,
      hasMore: state.hasMore,
      selectedReport: state.selectedReport,
      isLoadingReport: state.isLoadingReport,
      activeTasks: state.activeTasks,
      markdownDrawerOpen: state.markdownDrawerOpen,
      notify: state.notify,
      configuredStockList: state.configuredStockList,
      futuStockGroups: state.futuStockGroups,
      activeStockListId: state.activeStockListId,
      customStockLists: state.customStockLists,
      reportFiles: state.reportFiles,
      selectedReportFileName: state.selectedReportFileName,
      selectedReportFile: state.selectedReportFile,
      isLoadingReportFiles: state.isLoadingReportFiles,
      isLoadingReportFile: state.isLoadingReportFile,
      reportFilesError: state.reportFilesError,
      workspaceMode: state.workspaceMode,
      priceMonitorStatus: state.priceMonitorStatus,
      actionableSignals: state.actionableSignals,
      isLoadingPriceMonitor: state.isLoadingPriceMonitor,
      priceMonitorError: state.priceMonitorError,
      setQuery: state.setQuery,
      setNotify: state.setNotify,
      clearError: state.clearError,
      loadInitialHistory: state.loadInitialHistory,
      refreshHistory: state.refreshHistory,
      loadMoreHistory: state.loadMoreHistory,
      selectHistoryItem: state.selectHistoryItem,
      toggleHistorySelection: state.toggleHistorySelection,
      toggleSelectAllVisible: state.toggleSelectAllVisible,
      deleteSelectedHistory: state.deleteSelectedHistory,
      submitAnalysis: state.submitAnalysis,
      submitBatchAnalysis: state.submitBatchAnalysis,
      syncTaskCreated: state.syncTaskCreated,
      syncTaskUpdated: state.syncTaskUpdated,
      syncTaskFailed: state.syncTaskFailed,
      removeTask: state.removeTask,
      openMarkdownDrawer: state.openMarkdownDrawer,
      closeMarkdownDrawer: state.closeMarkdownDrawer,
      loadHomePanels: state.loadHomePanels,
      refreshHomePanels: state.refreshHomePanels,
      selectStockList: state.selectStockList,
      upsertCustomStockList: state.upsertCustomStockList,
      removeCustomStockList: state.removeCustomStockList,
      selectReportFile: state.selectReportFile,
      focusLatestHistoryByStock: state.focusLatestHistoryByStock,
      getStockListCandidates: state.getStockListCandidates,
    })),
  );

  const selectedIds = useMemo(
    () => new Set(dashboardState.selectedHistoryIds),
    [dashboardState.selectedHistoryIds],
  );

  return {
    ...dashboardState,
    selectedIds,
  };
}

export default useHomeDashboardState;
