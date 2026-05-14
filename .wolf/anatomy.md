# anatomy.md

> Auto-maintained by OpenWolf. Last scanned: 2026-05-14T19:33:32.687Z
> Files: 534 tracked | Anatomy hits: 0 | Misses: 0

## ../../../../tmp/

- `p5_verdict.md` — ## Northstar enforcement verdict (final, Session 2026-05-15) (~217 tok)

## ./

- `.codex` (~0 tok)
- `.dockerignore` — Docker ignore rules (~64 tok)
- `.gitattributes` — Git attributes (~40 tok)
- `.gitignore` — Git ignore rules (~273 tok)
- `AGENTS.md` — AGENTS.md (~2272 tok)
- `analyzer_service.py` — -*- coding: utf-8 -*- (~833 tok)
- `LICENSE` — Project license (~285 tok)
- `litellm_config.example.yaml` — 高级模型路由 YAML 模板（底层兼容 LiteLLM Router） (~874 tok)
- `litellm_config.yaml` — LiteLLM Router 配置 - 支持模型切换 (~337 tok)
- `main.py` — -*- coding: utf-8 -*- (~13260 tok)
- `mini_max.sh` (~117 tok)
- `pyproject.toml` — Python project configuration (~132 tok)
- `README.md` — Project documentation (~4544 tok)
- `requirements-ci.txt` — Backend CI dependencies. (~27 tok)
- `requirements.txt` — Python dependencies (~697 tok)
- `review.md` — DSA 项目问题梳理与优先级总结（已核验版） (~1919 tok)
- `server.py` — -*- coding: utf-8 -*- (~297 tok)
- `setup.cfg` — Python package configuration (~292 tok)
- `SKILL.md` — 股票分析器 (~584 tok)
- `test_env.py` — -*- coding: utf-8 -*- (~4153 tok)
- `test_mini_max.py` — import anthropic (~335 tok)
- `test_report.py` — Verify enriched position report rendering. (~589 tok)
- `test.sh` — A股/港股/美股 智能分析系统 - 测试脚本 (~2602 tok)
- `webui.py` — -*- coding: utf-8 -*- (~329 tok)

## .claude/

- `settings.json` (~441 tok)
- `settings.local.json` (~308 tok)

## .claude/reviews/

- `b-001-rereview-2026-04-28.md` — B-001 Re-review (~392 tok)
- `t-006-rereview-2026-04-28.md` — T-006 Re-review (~634 tok)
- `t-007-review-2026-04-28.md` — T-007 Review (~723 tok)

## .claude/reviews/local/

- `current-changes-review-2026-04-24.md` — Current Changes Review (~378 tok)

## .claude/rules/

- `openwolf.md` (~313 tok)

## .claude/skills/

- `README.md` — Project documentation (~75 tok)

## .claude/skills/analyze-issue/

- `SKILL.md` — Analyze Issue (~451 tok)

## .claude/skills/analyze-pr/

- `SKILL.md` — Analyze PR (~604 tok)

## .claude/skills/fix-issue/

- `SKILL.md` — Fix Issue (~446 tok)

## .github/

- `CODEOWNERS` (~4 tok)
- `copilot-instructions.md` — Repository Instructions (~658 tok)
- `FUNDING.yml` (~20 tok)
- `PULL_REQUEST_TEMPLATE.md` — PR Type (~829 tok)
- `release.yml` (~245 tok)

## .github/ISSUE_TEMPLATE/

- `bug_report.md` — ⚠️ 提交前必读 / Before You Submit (~370 tok)
- `config.yml` (~160 tok)
- `feature_request.md` — 功能描述 / Feature Description (~190 tok)

## .github/instructions/

- `backend.instructions.md` — Backend Instructions (~415 tok)
- `client.instructions.md` — Client Instructions (~200 tok)
- `governance.instructions.md` — Governance Instructions (~345 tok)

## .github/scripts/

- `ai_review.py` — run_git, get_diff, get_changed_files, get_pr_context + 6 more (~2677 tok)

## .github/workflows/

- `auto-tag.yml` — CI: Auto Tag (~295 tok)
- `ci.yml` — CI: CI (~1099 tok)
- `create-release.yml` — CI: Create GitHub Release from Tag (~351 tok)
- `daily_analysis.yml` — CI: 每日股票分析 (~7400 tok)
- `desktop-release.yml` — CI: Desktop Release (~1963 tok)
- `docker-publish.yml` — CI: Docker Release Publish (~1750 tok)
- `ghcr-dockerhub.yml` — CI: Docker Manual Publish (~1326 tok)
- `network-smoke.yml` — CI: Network Smoke (~367 tok)
- `pr-review.yml` — PR 自动审查 - 语法检查 + AI 语义审查 (~4456 tok)
- `stale.yml` — 自动关闭过期的 Issues 和 PR (~569 tok)

## .pytest_cache/

- `.gitignore` — Git ignore rules (~10 tok)
- `CACHEDIR.TAG` (~51 tok)
- `README.md` — Project documentation (~76 tok)

## .pytest_cache/v/cache/

- `lastfailed` (~280 tok)
- `nodeids` (~5020 tok)

## api/

- `__init__.py` — -*- coding: utf-8 -*- (~49 tok)
- `app.py` — -*- coding: utf-8 -*- (~3532 tok)
- `deps.py` — -*- coding: utf-8 -*- (~438 tok)

## api/middlewares/

- `__init__.py` — -*- coding: utf-8 -*- (~92 tok)
- `auth.py` — -*- coding: utf-8 -*- (~612 tok)
- `error_handler.py` — -*- coding: utf-8 -*- (~1147 tok)
- `request_id.py` — -*- coding: utf-8 -*- (~319 tok)

## api/v1/

- `__init__.py` — -*- coding: utf-8 -*- (~64 tok)
- `router.py` — -*- coding: utf-8 -*- (~436 tok)

## api/v1/endpoints/

- `__init__.py` — -*- coding: utf-8 -*- (~163 tok)
- `agent.py` — -*- coding: utf-8 -*- (~4388 tok)
- `analysis.py` — -*- coding: utf-8 -*- (~8243 tok)
- `auth.py` — Authentication endpoints for Web admin login. (~4891 tok)
- `backtest.py` — Backtest endpoints. (~3026 tok)
- `health.py` — -*- coding: utf-8 -*- (~172 tok)
- `history.py` — -*- coding: utf-8 -*- (~6081 tok)
- `portfolio.py` — Portfolio endpoints (P0 core account + snapshot workflow). (~6183 tok)
- `screener.py` — API endpoints for the multi-strategy stock screener. (~932 tok)
- `sentiment.py` — 市场情绪 API 端点 — T-018 (~996 tok)
- `stocks.py` — -*- coding: utf-8 -*- (~3742 tok)
- `system_config.py` — System configuration endpoints. (~3812 tok)
- `tasks.py` — Generic background operation task endpoints. (~1056 tok)
- `usage.py` — LLM usage tracking endpoint. (~528 tok)

## api/v1/schemas/

- `__init__.py` — -*- coding: utf-8 -*- (~1451 tok)
- `analysis.py` — -*- coding: utf-8 -*- (~2768 tok)
- `backtest.py` — Backtest API schemas. (~1096 tok)
- `common.py` — -*- coding: utf-8 -*- (~578 tok)
- `history.py` — -*- coding: utf-8 -*- (~2390 tok)
- `operation_tasks.py` — Schemas for generic background operation tasks. (~424 tok)
- `portfolio.py` — Portfolio API schemas. (~2392 tok)
- `screener.py` — Schemas for stock screener APIs. (~1296 tok)
- `sentiment.py` — 市场情绪 API Schema — T-018 (~736 tok)
- `stocks.py` — -*- coding: utf-8 -*- (~1336 tok)
- `system_config.py` — System configuration API schemas. (~2098 tok)
- `usage.py` — Schemas for LLM usage tracking API. (~220 tok)

## apps/dsa-desktop/

- `installer.nsh` (~332 tok)
- `main.js` — path: resolveWindowBackgroundColor, normalizeVersionString, parseSemver + 16 more (~8440 tok)
- `package.json` — Node.js package manifest (~296 tok)
- `preload.js` — DESKTOP_VERSION_ARG_PREFIX: readDesktopVersion, createDesktopBridge (~505 tok)

## apps/dsa-desktop/renderer/

- `loading.html` — Daily Stock Analysis (~996 tok)

## apps/dsa-desktop/tests/

- `main.test.js` — assert: loadMainModule, patchedLoad (~1866 tok)
- `preload.test.js` — assert: patchedLoad, patchedLoad, patchedLoad (~1517 tok)

## apps/dsa-web/

- `.gitignore` — Git ignore rules (~76 tok)
- `eslint.config.js` — ESLint flat configuration (~187 tok)
- `index.html` — dsa-web (~207 tok)
- `package-lock.json` — npm lock file (~78628 tok)
- `package.json` — Node.js package manifest (~458 tok)
- `playwright.config.ts` — Playwright test configuration (~486 tok)
- `postcss.config.js` — PostCSS configuration (~26 tok)
- `tailwind.config.js` — Tailwind CSS configuration (~1713 tok)
- `tsconfig.app.json` (~230 tok)
- `tsconfig.json` — TypeScript configuration (~34 tok)
- `tsconfig.node.json` (~187 tok)
- `vite.config.ts` — Vite build configuration (~651 tok)
- `vitest.config.ts` — Vitest test configuration (~96 tok)

## apps/dsa-web/e2e/

- `report-markdown.spec.ts` — Page: login (~2601 tok)
- `smoke.spec.ts` — Page: login (~1695 tok)

## apps/dsa-web/src/

- `App.css` — root { (~14 tok)
- `App.tsx` — HomePage — uses useEffect (~974 tok)
- `index.css` — Styles: 2 rules, 221 vars (~22112 tok)
- `main.tsx` — queryClient (~188 tok)
- `setupTests.ts` — IntersectionObserverMock: createStorageMock, length (~419 tok)

## apps/dsa-web/src/api/

- `agent.ts` — API routes: DELETE, GET (2 endpoints) (~1110 tok)
- `analysis.ts` — Trigger stock analysis. (~1276 tok)
- `auth.ts` — API routes: POST (3 endpoints) (~513 tok)
- `backtest.ts` — Trigger backtest evaluation (~1208 tok)
- `error.ts` — Exports ApiErrorCategory, ParsedApiError, extractErrorPayloadText, createParsedApiError + 8 more (~3848 tok)
- `history.ts` — 获取历史分析列表 (~1089 tok)
- `index.ts` — Declares apiClient (~215 tok)
- `operationTasks.ts` — Exports operationTasksApi (~231 tok)
- `portfolio.ts` — Exports portfolioApi (~2953 tok)
- `screener.ts` — Exports screenerApi (~301 tok)
- `sentiment.ts` — Exports sentimentApi (~126 tok)
- `stocks.ts` — API routes: POST (3 endpoints) (~587 tok)
- `systemConfig.ts` — Exports SystemConfigValidationError, SystemConfigConflictError, systemConfigApi (~1984 tok)
- `utils.ts` — 将 snake_case 对象键转换为 camelCase (~105 tok)

## apps/dsa-web/src/api/__tests__/

- `error.test.ts` — Declares parsed (~285 tok)

## apps/dsa-web/src/components/StockAutocomplete/

- `index.ts` — StockAutocomplete component exports (~83 tok)
- `StockAutocomplete.tsx` — StockAutocomplete Component (~2360 tok)
- `SuggestionsList.tsx` — SuggestionsList Component (~1210 tok)

## apps/dsa-web/src/components/StockAutocomplete/__tests__/

- `StockAutocomplete.test.tsx` — StockAutocomplete component tests. (~3610 tok)

## apps/dsa-web/src/components/common/

- `ApiErrorAlert.tsx` — ApiErrorAlert (~699 tok)
- `AppPage.tsx` — AppPage (~111 tok)
- `Badge.tsx` — Badge component with multiple variants and optional glow styling. (~473 tok)
- `Button.tsx` — Custom loading text. (~1186 tok)
- `Card.tsx` — Card component with terminal-inspired variants and optional hover styling. (~544 tok)
- `Checkbox.tsx` — 定制化的大尺寸勾选框组件 (~328 tok)
- `Collapsible.tsx` — Collapsible panel with animated expand and collapse behavior. (~503 tok)
- `ConfirmDialog.tsx` — Generic confirmation dialog component. (~576 tok)
- `Drawer.tsx` — Side drawer component with terminal-inspired styling. (~976 tok)
- `EmptyState.tsx` — EmptyState (~248 tok)
- `EyeToggleIcon.tsx` — true = password visible, show eye-slash (hide). false = password hidden, show eye (show) (~476 tok)
- `index.ts` (~292 tok)
- `InlineAlert.tsx` — variantStyles (~388 tok)
- `Input.tsx` — Selects a scoped visual appearance for the input. (~1806 tok)
- `JsonViewer.tsx` — JSON 结构化展示组件 (~656 tok)
- `Loading.tsx` — Loading (~237 tok)
- `PageHeader.tsx` — PageHeader (~280 tok)
- `Pagination.tsx` — Pagination component with terminal-inspired styling. (~878 tok)
- `ParticleBackground.tsx` — PARTICLE_COLORS — renders chart — uses useEffect (~1317 tok)
- `ScoreGauge.tsx` — Sentiment score gauge with an animated glowing ring. (~2389 tok)
- `ScrollArea.tsx` — ScrollArea (~218 tok)
- `SectionCard.tsx` — SectionCard (~235 tok)
- `Select.tsx` — Select component with terminal-inspired styling. (~636 tok)
- `StatCard.tsx` — Metric label, such as "Total Return". (~414 tok)
- `StatusDot.tsx` — TONE_STYLES (~344 tok)
- `StickyActionBar.tsx` — StickyActionBar (~147 tok)
- `ToastViewport.tsx` — ToastViewport (~126 tok)
- `Toolbar.tsx` — Toolbar (~164 tok)
- `Tooltip.tsx` — Tooltip — uses useState, useCallback, useEffect (~1216 tok)

## apps/dsa-web/src/components/common/__tests__/

- `Button.test.tsx` — button (~608 tok)
- `Input.test.tsx` — input (~841 tok)
- `ScrollArea.test.tsx` — viewport (~217 tok)

## apps/dsa-web/src/components/dashboard/

- `DashboardPanelHeader.tsx` — DashboardPanelHeader (~378 tok)
- `DashboardStateBlock.tsx` — DashboardStateBlock (~470 tok)
- `index.ts` (~23 tok)

## apps/dsa-web/src/components/dashboard/__tests__/

- `DashboardStateBlock.test.tsx` — title (~491 tok)

## apps/dsa-web/src/components/history/

- `HistoryList.tsx` — 历史记录列表组件 (升级版) (~1890 tok)
- `HistoryListItem.tsx` — getOperationBadgeLabel (~1225 tok)
- `index.ts` (~28 tok)

## apps/dsa-web/src/components/history/__tests__/

- `HistoryList.test.tsx` — baseProps (~1050 tok)

## apps/dsa-web/src/components/home/

- `ActionableSignalsPanel.tsx` — formatPrice (~1243 tok)
- `MarketSentimentIndicator.tsx` — getTemperatureColor — uses useState, useEffect (~1084 tok)
- `ReportFilePanel.tsx` — formatDateLabel — uses useCallback (~871 tok)
- `ReportFileWorkspace.tsx` — formatDateLabel — uses useCallback (~1202 tok)
- `StockListBatchAnalyzeDrawer.tsx` — StockListBatchAnalyzeDrawer — renders modal (~936 tok)
- `StockListControlPanel.tsx` — stringifyCodes — uses useState (~1936 tok)

## apps/dsa-web/src/components/home/__tests__/

- `MarketSentimentIndicator.test.tsx` (~346 tok)

## apps/dsa-web/src/components/layout/

- `Shell.tsx` — Shell — renders modal — uses useState, useEffect (~791 tok)
- `ShellHeader.tsx` — TITLES (~641 tok)
- `SidebarNav.tsx` — NAV_ITEMS — renders chart — uses useState (~1532 tok)

## apps/dsa-web/src/components/layout/__tests__/

- `Shell.test.tsx` — mockLogout (~828 tok)
- `SidebarNav.test.tsx` — mockLogout (~783 tok)

## apps/dsa-web/src/components/report/

- `index.ts` (~57 tok)
- `ReportDetails.tsx` — 透明度与追溯区组件 - 终端风格 (~1626 tok)
- `ReportMarkdown.tsx` — Markdown report drawer component (~2689 tok)
- `ReportNews.tsx` — 资讯区组件 - 终端风格 (~1403 tok)
- `ReportOverview.tsx` — 报告概览区组件 - 终端风格 (~3415 tok)
- `ReportStrategy.tsx` — 策略点位区组件 - 终端风格 (~2325 tok)
- `ReportSummary.tsx` — 完整报告展示组件 (~553 tok)

## apps/dsa-web/src/components/report/__tests__/

- `ReportDetails.test.tsx` — writeTextMock (~663 tok)
- `ReportMarkdown.test.tsx` (~467 tok)
- `ReportNews.test.tsx` (~763 tok)
- `ReportOverview.test.tsx` — baseMeta (~841 tok)
- `ReportStrategy.test.tsx` (~545 tok)

## apps/dsa-web/src/components/settings/

- `AuthSettingsCard.tsx` — createNextModeLabel — renders form — uses useState, useMemo, useEffect (~2293 tok)
- `ChangePasswordCard.tsx` — ChangePasswordCard — renders form — uses useState (~1132 tok)
- `index.ts` (~104 tok)
- `IntelligentImport.tsx` — IMG_EXT — uses useState, useCallback (~4378 tok)
- `LLMChannelEditor.tsx` — PROTOCOL_OPTIONS (~15966 tok)
- `llmProviderTemplates.ts` — Exports ChannelProtocol, LLMProviderCapability, LLMProviderTemplate, LLM_PROVIDER_CAPABILITY_LABELS + 5 more (~2332 tok)
- `PriceMonitorPanel.tsx` — formatTimeLabel (~2385 tok)
- `SettingsAlert.tsx` — variantMap (~284 tok)
- `SettingsCategoryNav.tsx` — SettingsCategoryNav (~859 tok)
- `SettingsField.tsx` — normalizeSelectOptions — uses useState (~2429 tok)
- `SettingsLoading.tsx` — SettingsLoading (~147 tok)
- `SettingsSectionCard.tsx` — SettingsSectionCard (~306 tok)

## apps/dsa-web/src/components/settings/__tests__/

- `AuthSettingsCard.test.tsx` (~985 tok)
- `IntelligentImport.test.tsx` — actual (~1071 tok)
- `LLMChannelEditor.test.tsx` — input (~12947 tok)
- `llmProviderTemplates.test.ts` — Declares channelIds (~1153 tok)
- `PriceMonitorPanel.test.tsx` — controlItems (~982 tok)
- `SettingsField.test.tsx` — onChange (~676 tok)

## apps/dsa-web/src/components/tasks/

- `index.ts` (~64 tok)
- `TaskManagerDock.tsx` — TASK_TYPE_META — renders chart — uses useState, useMemo, useQuery, useEffect (~5184 tok)
- `TaskPanel.tsx` — 任务项组件属性 (~1412 tok)

## apps/dsa-web/src/components/tasks/__tests__/

- `TaskPanel.test.tsx` — baseTask (~474 tok)

## apps/dsa-web/src/components/theme/

- `ThemeProvider.tsx` — ThemeProvider (~124 tok)
- `ThemeToggle.tsx` — THEME_OPTIONS — uses useState, useEffect (~1292 tok)

## apps/dsa-web/src/components/theme/__tests__/

- `ThemeToggle.test.tsx` (~358 tok)

## apps/dsa-web/src/contexts/

- `AuthContext.tsx` — AuthContext — uses useState, useCallback, useEffect, useContext (~1336 tok)

## apps/dsa-web/src/contexts/__tests__/

- `AuthContext.test.tsx` — Probe (~1290 tok)

## apps/dsa-web/src/hooks/

- `index.ts` (~110 tok)
- `useAuth.ts` (~15 tok)
- `useAutocomplete.ts` — useAutocomplete Hook (~1518 tok)
- `useDashboardLifecycle.ts` — Exports useDashboardLifecycle (~734 tok)
- `useHomeDashboardState.ts` — Keep HomePage focused on local UI state while the store owns dashboard business state. (~958 tok)
- `useOperationTaskStream.ts` — Exports OperationSSEEventType, UseOperationTaskStreamOptions, UseOperationTaskStreamResult, useOperationTaskStream (~1358 tok)
- `useStockIndex.ts` — useStockIndex Hook (~447 tok)
- `useSystemConfig.ts` — Exports useSystemConfig (~3452 tok)
- `useTaskStream.ts` — SSE event types. (~1952 tok)

## apps/dsa-web/src/hooks/__tests__/

- `useAutocomplete.test.tsx` — useAutocomplete hook tests. (~630 tok)
- `useDashboardLifecycle.test.tsx` — createTask (~1445 tok)
- `useSystemConfig.test.tsx` — sampleConfig (~546 tok)
- `useTaskStream.test.tsx` — onTaskProgress (~789 tok)

## apps/dsa-web/src/pages/

- `BacktestPage.tsx` — BACKTEST_INPUT_CLASS — uses useEffect, useState, useCallback (~6760 tok)
- `ChatPage.tsx` — QUICK_QUESTIONS (~11534 tok)
- `HomePage.tsx` — HomePage (~7097 tok)
- `LoginPage.tsx` — LoginPage — renders form — uses useNavigate, useEffect, useSearchParams, useState (~3415 tok)
- `NotFoundPage.tsx` — NotFoundPage — uses useNavigate, useEffect (~394 tok)
- `PortfolioPage.tsx` — PIE_COLORS — renders chart — uses useEffect, useState, useCallback (~16298 tok)
- `ReportFilePage.tsx` — REPORT_FILE_LOAD_STALL_TIMEOUT_MS — uses useNavigate, useMemo, useState, useEffect (~1216 tok)
- `ScreenerPage.tsx` — STRATEGY_PRESETS (~13268 tok)
- `SettingsPage.tsx` — trimDesktopRuntimeString — uses useState, useEffect (~7864 tok)

## apps/dsa-web/src/pages/__tests__/

- `BacktestPage.test.tsx` — basePerformance (~2982 tok)
- `ChatPage.test.tsx` — createDeferred (~6984 tok)
- `HomePage.test.tsx` — navigateMock (~2588 tok)
- `LoginPage.test.tsx` — actual (~782 tok)
- `PortfolioPage.test.tsx` — makeAccounts — renders chart (~5300 tok)
- `ReportFilePage.test.tsx` — createDeferred — uses useNavigate (~2256 tok)
- `ScreenerPage.test.tsx` (~2824 tok)
- `SettingsPage.test.tsx` — mockedAnchorClick (~6547 tok)

## apps/dsa-web/src/stores/

- `agentChatStore.ts` — Exports ProgressStep, Message, StreamMeta, useAgentChatStore (~2793 tok)
- `analysisStore.ts` — Exports useAnalysisStore (~429 tok)
- `index.ts` (~40 tok)
- `stockPoolStore.ts` — Exports CustomStockList, StockListCandidate, ActionableSignalItem, buildFutuGroupListId (~10509 tok)
- `taskManagerStore.ts` — Exports useTaskManagerStore (~1024 tok)

## apps/dsa-web/src/stores/__tests__/

- `agentChatStore.test.ts` — encoder: createStreamResponse (~1611 tok)
- `stockPoolStore.test.ts` — Declares actual (~3192 tok)
- `taskManagerStore.test.ts` — Declares task (~422 tok)

## apps/dsa-web/src/types/

- `analysis.ts` — Analysis-related type definitions. (~2255 tok)
- `backtest.ts` — Backtest API type definitions (~725 tok)
- `portfolio.ts` — Exports PortfolioCostMethod, PortfolioSide, PortfolioCashDirection, PortfolioCorporateActionType + 32 more (~2232 tok)
- `screener.ts` — Exports ScreenerStrategy, ScreenerMarket, ScreenerUniverseType, ScreenerSignal + 7 more (~753 tok)
- `stockIndex.ts` — Stock Index Type Definitions (~508 tok)
- `systemConfig.ts` — Exports SystemConfigCategory, SystemConfigDataType, SystemConfigUIControl, SystemConfigOption + 21 more (~1334 tok)
- `taskManager.ts` — Exports OperationTaskType, ManagedTaskType, ManagedTaskStatus, OperationTaskAccepted + 4 more (~383 tok)

## apps/dsa-web/src/utils/

- `chatExport.ts` — Format chat messages as Markdown for export. (~463 tok)
- `chatFollowUp.ts` — Exports ChatFollowUpContext, sanitizeFollowUpStockCode, sanitizeFollowUpStockName, parseFollowUpRecordId + 3 more (~824 tok)
- `chatScroll.ts` — Exports isNearBottom (~108 tok)
- `cn.ts` — Exports cn (~49 tok)
- `constants.ts` — Exports API_BASE_URL, WebBuildInfo, normalizeBuildTimestamp, createBuildIdentifier + 2 more (~746 tok)
- `format.ts` — Returns the date N days ago as YYYY-MM-DD in Asia/Shanghai timezone. (~531 tok)
- `markdown.ts` — Convert Markdown to plain text (~163 tok)
- `normalizeQuery.ts` — Query Normalization Utility Functions (~612 tok)
- `reportLanguage.ts` — Exports normalizeReportLanguage, getReportText (~1323 tok)
- `screenerResult.ts` — Exports normalizeScreenerRunResponse (~1243 tok)
- `searchStocks.ts` — Stock Search Algorithm (~1744 tok)
- `stockIndexFields.ts` — Stock Index Field Constant Definitions (~329 tok)
- `stockIndexLoader.ts` — Stock Index Loader (~1158 tok)
- `stockMarket.ts` — Exports detectStockMarket, filterCodesByMarket, normalizeCodes, expandStockCodeVariants, expandCodeList (~788 tok)
- `stockName.ts` — Stock name truncation configuration (~358 tok)
- `systemConfigI18n.ts` — Exports getCategoryTitleZh, getCategoryDescriptionZh, getFieldTitleZh, getFieldDescriptionZh (~2196 tok)
- `uuid.ts` — Generate a UUID v4. Uses crypto.randomUUID when available (secure context: HTTPS/localhost), (~179 tok)
- `validation.ts` — Check whether the input looks like a stock code. (~522 tok)

## apps/dsa-web/src/utils/__tests__/

- `chatScroll.test.ts` (~165 tok)
- `cn.test.ts` — Declares isTrue (~301 tok)
- `markdown.stock-report.test.ts` — Stock report specific tests for markdownToPlainText (~2514 tok)
- `markdown.test.ts` — Declares input (~975 tok)
- `normalizeQuery.test.ts` — normalizeQuery Unit Tests (~2805 tok)
- `searchStocks.test.ts` — searchStocks unit tests. (~3601 tok)
- `stockIndexLoader.test.ts` — stockIndexLoader Unit Tests (~3892 tok)
- `stockName.test.ts` — Declares checks (~1283 tok)

## apps/dsa-web/tests/

- `index.theme-bootstrap.test.ts` — @vitest-environment node (~223 tok)
- `login-theme-tokens.test.ts` — @vitest-environment node (~428 tok)
- `settings_field_description_fallback.test.tsx` — html (~328 tok)
- `ui_governance.test.ts` — srcRoot: collectSourceFiles (~379 tok)

## bot/

- `__init__.py` — -*- coding: utf-8 -*- (~272 tok)
- `dispatcher.py` — -*- coding: utf-8 -*- (~7012 tok)
- `handler.py` — -*- coding: utf-8 -*- (~1893 tok)
- `models.py` — -*- coding: utf-8 -*- (~1327 tok)

## bot/commands/

- `__init__.py` — -*- coding: utf-8 -*- (~329 tok)
- `analyze.py` — -*- coding: utf-8 -*- (~878 tok)
- `ask.py` — -*- coding: utf-8 -*- (~7738 tok)
- `base.py` — -*- coding: utf-8 -*- (~772 tok)
- `batch.py` — -*- coding: utf-8 -*- (~929 tok)
- `chat.py` — -*- coding: utf-8 -*- (~995 tok)
- `help.py` — -*- coding: utf-8 -*- (~973 tok)
- `history.py` — -*- coding: utf-8 -*- (~1648 tok)
- `market.py` — -*- coding: utf-8 -*- (~1467 tok)
- `research.py` — -*- coding: utf-8 -*- (~1506 tok)
- `status.py` — -*- coding: utf-8 -*- (~2221 tok)
- `strategies.py` — -*- coding: utf-8 -*- (~1049 tok)

## bot/platforms/

- `__init__.py` — -*- coding: utf-8 -*- (~525 tok)
- `base.py` — -*- coding: utf-8 -*- (~1178 tok)
- `dingtalk_stream.py` — -*- coding: utf-8 -*- (~3028 tok)
- `dingtalk.py` — -*- coding: utf-8 -*- (~2577 tok)
- `discord.py` — -*- coding: utf-8 -*- (~3479 tok)
- `feishu_stream.py` — -*- coding: utf-8 -*- (~6414 tok)

## data/

- `stock_analysis.db-shm` (~8739 tok)

## data_provider/

- `__init__.py` — -*- coding: utf-8 -*- (~620 tok)
- `akshare_fetcher.py` — -*- coding: utf-8 -*- (~19517 tok)
- `baostock_fetcher.py` — -*- coding: utf-8 -*- (~3271 tok)
- `base.py` — -*- coding: utf-8 -*- (~28240 tok)
- `efinance_fetcher.py` — -*- coding: utf-8 -*- (~12758 tok)
- `fundamental_adapter.py` — -*- coding: utf-8 -*- (~5852 tok)
- `futu_fetcher.py` — -*- coding: utf-8 -*- (~7871 tok)
- `futu_quote_fetcher.py` — -*- coding: utf-8 -*- (~4985 tok)
- `longbridge_fetcher.py` — -*- coding: utf-8 -*- (~7319 tok)
- `pytdx_fetcher.py` — -*- coding: utf-8 -*- (~4019 tok)
- `realtime_types.py` — -*- coding: utf-8 -*- (~3956 tok)
- `tickflow_fetcher.py` — -*- coding: utf-8 -*- (~3270 tok)
- `tushare_fetcher.py` — -*- coding: utf-8 -*- (~12832 tok)
- `us_index_mapping.py` — -*- coding: utf-8 -*- (~716 tok)
- `yfinance_fetcher.py` — -*- coding: utf-8 -*- (~11185 tok)

## docker/

- `docker-compose.yml` — Docker Compose services (~466 tok)
- `Dockerfile` — Docker container definition (~458 tok)

## docs/

- `api-web-desktop-contract-checklist.md` — API / Web / Desktop 联动检查清单 (~1944 tok)
- `architecture-critique.md` — DSA 股票分析系统架构尖锐评价 (~1059 tok)
- `architecture-modernization-roadmap.md` — 前后端工业化升级路线图 (~703 tok)
- `bot-command_EN.md` — Bot Integration Guide (~2280 tok)
- `bot-command.md` — 一、整体设计 (~1756 tok)
- `CHANGELOG.md` — Change log (~23860 tok)
- `CONTRIBUTING_EN.md` — Contributing Guide (~908 tok)
- `CONTRIBUTING.md` — 贡献指南 (~478 tok)
- `data-source-fallback.md` — 数据源 fallback 与异常文案 (~1629 tok)
- `DECISIONS.md` — 决策记录 (~322 tok)
- `DEPLOY_EN.md` — Deployment Guide (~2647 tok)
- `deploy-webui-cloud.md` — 云服务器 Web 界面访问指南 (~1632 tok)
- `DEPLOY.md` — 🚀 部署指南 (~2276 tok)
- `desktop-package.md` — 桌面端打包说明 (Electron + React UI) (~1327 tok)
- `env_setup.md` — 环境设置说明 (~406 tok)
- `FAQ_EN.md` — Frequently Asked Questions (FAQ) (~3566 tok)
- `FAQ.md` — ❓ 常见问题解答 (FAQ) (~2482 tok)
- `FEATURES.md` — 股票智能分析系统 - 功能概览 (~1395 tok)
- `full-guide_EN.md` — Complete Configuration & Deployment Guide (~13000 tok)
- `full-guide.md` — 📖 完整配置与部署指南 (~10887 tok)
- `FUTU_API.md` — 富途 OpenAPI 功能文档 (~1822 tok)
- `FUTU_UPGRADE.md` — 富途 API + 分析策略升级建议 (~2832 tok)
- `image-extract-prompt.md` — Image Extract Prompt (Vision LLM) (~245 tok)
- `INDEX_EN.md` — English Documentation Index (~693 tok)
- `LLM_CONFIG_GUIDE_EN.md` — LLM Configuration Guide (~6350 tok)
- `LLM_CONFIG_GUIDE.md` — LLM (大模型) 配置指南 (~4082 tok)
- `llm-providers.md` — LLM 服务商配置速查 (~1767 tok)
- `local_runbook.md` — 本地运行手册 (~675 tok)
- `network-validation-boundaries.md` — 外部依赖与网络验证边界 (~1367 tok)
- `openclaw-skill-integration.md` — openclaw Skill 集成指南 (~1219 tok)
- `price-monitor-runbook.md` — 前端与价格监控运行说明 (~626 tok)
- `README_CHT.md` — 股票智能分析系統 (~2390 tok)
- `README_EN.md` — AI Stock Analysis System (~3636 tok)
- `report-contract.md` — 报告结构与消费方契约 (~2924 tok)
- `ROADMAP.md` — 项目路线图 (~503 tok)
- `SESSION_LOG.md` — 会话日志 (~6621 tok)
- `stock-screener.md` — 多策略选股系统 (~911 tok)
- `TASKS.md` — 任务队列 (~3167 tok)
- `TUSHARE_STOCK_LIST_GUIDE.md` — Tushare 股票列表获取工具使用说明 (~657 tok)

## docs/architecture/

- `api_spec.json` (~13055 tok)

## docs/bot/

- `dingding-bot-config.md` — 钉钉企业机器人配置 (~163 tok)
- `discord-bot-config.md` — Discord机器人配置 (~664 tok)
- `feishu-bot-config.md` — 飞书通知配置指南 (~964 tok)

## docs/docker/

- `zeabur-deployment.md` — Zeabur 部署指南 (~1517 tok)

## docs/reports/

- `.gitkeep` (~1 tok)

## docs/runbooks/

- `.gitkeep` (~1 tok)
- `release-docker-desktop-runbook.md` — 发布、Docker、桌面打包与日常任务 runbook (~2115 tok)

## logs/

- `.gitkeep` (~1 tok)
- `stock_analysis_20260205.log` (~97091 tok)
- `stock_analysis_20260206.log` (~151775 tok)
- `stock_analysis_20260207.log` (~138539 tok)
- `stock_analysis_20260209.log` (~187542 tok)
- `stock_analysis_20260210.log` (~175805 tok)
- `stock_analysis_20260211.log` (~138332 tok)
- `stock_analysis_20260212.log` (~130867 tok)
- `stock_analysis_20260224.log` (~54902 tok)
- `stock_analysis_20260225.log` (~38000 tok)
- `stock_analysis_20260226.log` (~31188 tok)
- `stock_analysis_20260302.log` (~56605 tok)
- `stock_analysis_20260303.log` (~121635 tok)
- `stock_analysis_20260304.log` (~54665 tok)
- `stock_analysis_20260305.log` (~153145 tok)
- `stock_analysis_20260306.log` (~28685 tok)
- `stock_analysis_20260310.log` (~116087 tok)
- `stock_analysis_20260311.log` (~112190 tok)
- `stock_analysis_20260312.log` (~172758 tok)
- `stock_analysis_20260313.log` (~139074 tok)
- `stock_analysis_20260316.log` (~97211 tok)
- `stock_analysis_20260317.log` (~90542 tok)
- `stock_analysis_20260318.log` (~207638 tok)
- `stock_analysis_20260319.log` (~208430 tok)
- `stock_analysis_20260320.log` (~205850 tok)
- `stock_analysis_20260321.log` (~28748 tok)
- `stock_analysis_20260324.log` (~232423 tok)
- `stock_analysis_20260325.log` (~142960 tok)
- `stock_analysis_20260326.log` (~130875 tok)
- `stock_analysis_20260327.log` (~118411 tok)
- `stock_analysis_20260328.log` (~14383 tok)
- `stock_analysis_20260330.log` (~143971 tok)
- `stock_analysis_20260331.log` (~192002 tok)
- `stock_analysis_20260402.log` — Declares cached (~126449 tok)
- `stock_analysis_20260403.log` (~33068 tok)
- `stock_analysis_20260408.log` (~230368 tok)
- `stock_analysis_20260409.log` (~109285 tok)
- `stock_analysis_20260411.log` (~39234 tok)
- `stock_analysis_20260413.log` (~144526 tok)
- `stock_analysis_20260414.log` (~224728 tok)
- `stock_analysis_20260416.log` (~227060 tok)
- `stock_analysis_20260418.log` (~41320 tok)
- `stock_analysis_20260421.log` (~22955 tok)
- `stock_analysis_20260425.log` (~187111 tok)
- `stock_analysis_20260502.log` (~163703 tok)
- `stock_analysis_debug_20260225.log` (~185528 tok)
- `stock_analysis_debug_20260226.log` (~181491 tok)

## patch/

- `__init__.py` (~0 tok)
- `eastmoney_patch.py` — AuthCache: set_patch, is_patched, generate_uuid_md5, generate_st_nvi + 4 more (~1562 tok)

## reports/

- `market_review_20260205.md` — 🎯 大盘复盘 (~198 tok)
- `market_review_20260206.md` — 🎯 大盘复盘 (~187 tok)
- `report_20260205.md` — 🎯 2026-02-05 决策仪表盘 (~1791 tok)
- `report_20260206_0032.md` — 🎯 2026-02-06 决策仪表盘 (~1797 tok)
- `report_20260206_0106.md` — 🎯 2026-02-06 决策仪表盘 (~1823 tok)
- `report_20260206_1230.md` — 🎯 2026-02-06 决策仪表盘 (~2589 tok)
- `report_20260206_1409.md` — 🎯 2026-02-06 决策仪表盘 (~2795 tok)
- `report_20260206_2028.md` — 🎯 2026-02-06 决策仪表盘 (~2895 tok)
- `report_20260206_2144.md` — 🎯 2026-02-06 决策仪表盘 (~4361 tok)
- `report_20260206_2234.md` — 🎯 2026-02-06 决策仪表盘 (~4214 tok)
- `report_20260206_2306.md` — 🎯 2026-02-06 决策仪表盘 (~4342 tok)
- `report_20260206_2345.md` — 🎯 2026-02-06 决策仪表盘 (~4027 tok)
- `report_20260206.md` — 🎯 2026-02-06 决策仪表盘 (~1828 tok)
- `report_20260207_0022.md` — 🎯 2026-02-07 决策仪表盘 (~3883 tok)
- `report_20260207_0053.md` — 🎯 2026-02-07 决策仪表盘 (~3955 tok)
- `report_20260207_0207.md` — 🎯 2026-02-07 决策仪表盘 (~4887 tok)
- `report_20260207_0215.md` — 🎯 2026-02-07 决策仪表盘 (~4751 tok)
- `report_20260207_0303.md` — 🎯 2026-02-07 决策仪表盘 (~1766 tok)
- `report_20260207_0317.md` — 🎯 2026-02-07 决策仪表盘 (~2181 tok)
- `report_20260207_0331.md` — 🎯 2026-02-07 决策仪表盘 (~2571 tok)
- `report_20260209_0929.md` — 🎯 2026-02-09 决策仪表盘 (~5555 tok)
- `report_20260209_1409.md` — 🎯 2026-02-09 决策仪表盘 (~5400 tok)
- `report_20260209_2130.md` — 🎯 2026-02-09 决策仪表盘 (~7078 tok)
- `report_20260209_2231.md` — 🎯 2026-02-09 决策仪表盘 (~7077 tok)
- `report_20260209_2250.md` — 🎯 2026-02-09 决策仪表盘 (~7088 tok)
- `report_20260209_2323.md` — 🎯 2026-02-09 决策仪表盘 (~7074 tok)
- `report_20260209_2344.md` — 🎯 2026-02-09 决策仪表盘 (~7730 tok)
- `report_20260210_0115.md` — 🎯 2026-02-10 决策仪表盘 (~7736 tok)
- `report_20260210_0236.md` — 🎯 2026-02-10 决策仪表盘 (~7666 tok)
- `report_20260210_1317.md` — 🎯 2026-02-10 决策仪表盘 (~7737 tok)
- `report_20260210_1325.md` — 🎯 2026-02-10 决策仪表盘 (~5416 tok)
- `report_20260210_1430.md` — 🎯 2026-02-10 决策仪表盘 (~5391 tok)
- `report_20260210_2251.md` — 🎯 2026-02-10 决策仪表盘 (~7696 tok)
- `report_20260210_2352.md` — 🎯 2026-02-10 决策仪表盘 (~6526 tok)
- `report_20260211_0239.md` — 🎯 2026-02-11 决策仪表盘 (~8300 tok)
- `report_20260211_0337.md` — 🎯 2026-02-11 决策仪表盘 (~8408 tok)
- `report_20260211_1007.md` — 🎯 2026-02-11 决策仪表盘 (~5438 tok)
- `report_20260211_2256.md` — 🎯 2026-02-11 决策仪表盘 (~8265 tok)
- `report_20260211_2338.md` — 🎯 2026-02-11 决策仪表盘 (~8228 tok)
- `report_20260212_0028.md` — 🎯 2026-02-12 决策仪表盘 (~6514 tok)
- `report_20260212_0055.md` — 🎯 2026-02-12 决策仪表盘 (~6674 tok)
- `report_20260212_1958.md` — 🎯 2026-02-12 决策仪表盘 (~436 tok)
- `report_20260224_2255.md` — 🎯 2026-02-24 决策仪表盘 (~6971 tok)
- `report_20260224_2346.md` — 🎯 2026-02-24 决策仪表盘 (~6939 tok)
- `report_20260225_2327.md` — 🎯 2026-02-25 决策仪表盘 (~7082 tok)
- `report_20260226_2240.md` — 🎯 2026-02-26 决策仪表盘 (~8379 tok)
- `report_20260302_2237.md` — 🎯 2026-03-02 决策仪表盘 (~8360 tok)
- `report_20260302_2348.md` — 🎯 2026-03-02 决策仪表盘 (~8539 tok)
- `report_20260303_2205.md` — 🎯 2026-03-03 决策仪表盘 (~8530 tok)
- `report_20260303_2236.md` — 🎯 2026-03-03 决策仪表盘 (~8777 tok)
- `report_20260303_2303.md` — 🎯 2026-03-03 决策仪表盘 (~8412 tok)
- `report_20260303_2348.md` — 🎯 2026-03-03 决策仪表盘 (~6144 tok)
- `report_20260304_0025.md` — 🎯 2026-03-04 决策仪表盘 (~7003 tok)
- `report_20260305_0048.md` — 🎯 2026-03-05 决策仪表盘 (~7016 tok)
- `report_20260305_0111.md` — 🎯 2026-03-05 决策仪表盘 (~7155 tok)
- `report_20260305_0217.md` — 🎯 2026-03-05 决策仪表盘 (~7133 tok)
- `report_20260305_0228.md` — 🎯 2026-03-05 决策仪表盘 (~1805 tok)
- `report_20260305_0325.md` — 🎯 2026-03-05 决策仪表盘 (~1799 tok)
- `report_20260305_2228.md` — 🎯 2026-03-05 决策仪表盘 (~1808 tok)
- `report_20260305_2240.md` — 🎯 2026-03-05 决策仪表盘 (~7966 tok)
- `report_20260306_1002.md` — 🎯 2026-03-06 决策仪表盘 (~2231 tok)
- `report_20260306_1531.md` — 🎯 2026-03-06 决策仪表盘 (~2180 tok)
- `report_20260310_0254.md` — 🎯 2026-03-10 决策仪表盘 (~7898 tok)
- `report_20260310_0954.md` — 🎯 2026-03-10 决策仪表盘 (~3485 tok)
- `report_20260310_2229.md` — 🎯 2026-03-10 决策仪表盘 (~8011 tok)
- `report_20260310_2313.md` — 🎯 2026-03-10 决策仪表盘 (~8003 tok)

## reports/notifications/

- `notifications_20260205.md` — 📤 23:30:06 推送记录 (~205 tok)
- `notifications_20260206.md` — 📤 00:05:58 推送记录 (~194 tok)

## reports/others/

- `data_source.md` — ## 数据源有效性 (~161 tok)
- `futu_assist.md` — 富途 OpenD 混合数据行情分析指导手册 (~1189 tok)

## scripts/

- `backtest_compare_v2.py` — 样本外回测对比工具 (T-022 Gate 1). (~13032 tok)
- `replay_signal_engine.py` — 离线 SignalEngine 重放脚本 (P0.5 — DSA 信号质量重构). (~3653 tok)

## src/

- `analysis_config.py` — -*- coding: utf-8 -*- (~7094 tok)
- `analyzer.py` — -*- coding: utf-8 -*- (~51889 tok)
- `storage.py` — -*- coding: utf-8 -*- (~23208 tok)

## src/services/

- `fundamental_signal_service.py` — 基本面信号服务 — P2 (DSA 信号质量重构). (~1086 tok)
- `news_signal_service.py` — 消息面信号服务 — P2 (DSA 信号质量重构). (~1559 tok)
- `override_gate.py` — LLM override 降级 gate — DSA 信号质量重构 北极星 #3. (~2229 tok)
- `position_sizer.py` — 仓位管理系统 — 凯利公式 + ATR 动态止损 (T-019). (~3636 tok)
- `signal_engine.py` — 算法信号引擎 — Scorecard 规则模型替代 LLM 交易决策. (~5980 tok)

## strategies/

- `analysis_config.yaml` — 分析器配置文件 (~2705 tok)

## tests/

- `test_backtest_compare.py` — Tests for scripts/backtest_compare_v2.py (T-022 Gate 1). (~6481 tok)
- `test_fundamental_news_signals.py` — P2 单元测试: FundamentalSignalService / NewsSignalService 及 SignalEngine 新规则. (~3002 tok)
- `test_market_profile.py` — P3 单元测试: 市场分层规则权重 (market_profile). (~1773 tok)
- `test_override_gate.py` — Northstar #3 tests: OverrideGate — LLM is demoted to explain-only when its (~2752 tok)
- `test_portfolio_risk.py` — P4 单元测试: PositionSizer correlation matrix + VaR/CVaR. (~1281 tok)
- `test_storage.py` — -*- coding: utf-8 -*- (~3978 tok)
- `test_v1_legacy_isolation.py` — Northstar #4 enforcement: v1 keyword direction-accuracy must NOT enter (~1425 tok)
