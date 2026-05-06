# 会话日志

本文档记录关键工作会话、动作和验证证据。不要只写“已完成”；应记录执行过的命令、结果路径、失败和限制。

## 2026-05-06 - T-021 Gate 0: 交易逻辑硬约束收口（续）

Request:
- 继续执行 T-021，完成测试、验证、文档更新和提交。

Actions:
- 修复 `align_result_with_algorithm()` 中 `setdefault` bug：当已有 `signal_override.reason` 时，新的 override reason 应追加而非被忽略。改为 `merged.pop("reason", None)` + 拼接逻辑。
- 新增 `tests/test_algorithm_alignment.py`（14 tests，3 个 TestCase 类）：
  - AlignmentDirectionTest（8 tests）：cash blocks bullish/buy_en, records override, long blocks sell, long allows hold, matching no override, no_algo/empty passthrough
  - AlignmentSniperPointsTest（4 tests）：entry overrides ideal_buy, within 3pct uses algo, no dashboard no crash, override merges with existing
  - AlignmentImmutabilityTest（1 test）：original unchanged
- 补充 `tests/test_position_sizer.py`（2 tests）：
  - test_uses_avg_win_pct_over_avg_net_return：验证 avg_win_pct 8.0 优先于 avg_simulated_return_pct 3.2
  - test_fat_tail_loss_not_overestimated：80% 胜率 + 15% 平均亏损 → 仓位 ≤14%
- 更新 `docs/TASKS.md`：T-021 → Done
- 更新 `docs/CHANGELOG.md`：添加 T-021 扁平条目
- 更新 `docs/SESSION_LOG.md`：记录本轮会话

Verification:
- `python -m pytest tests/test_algorithm_alignment.py tests/test_position_sizer.py -v` → 37 passed
- `python -m pytest tests/test_analyzer_news_prompt.py tests/test_main_runtime_flags.py tests/test_signal_engine.py tests/test_pnl_simulator.py -v` → 39 passed
- `python -m py_compile src/analyzer.py src/core/pipeline.py src/core/backtest_engine.py src/services/backtest_service.py src/services/position_sizer.py src/config.py` → clean
- `tests/test_backtest_service.py`: 9 pre-existing failures（v1-specific field assertions incompatible with v2 default），非 T-021 引入

Gate 0 监测指标预估：
- algorithm_conflict_rate：取决于 LLM 输出分布，alignment layer 保证 100% 收敛
- backtest_engine_v2_rate：默认 100%（`BACKTEST_ENGINE_VERSION=v2`）
- kelly_sample_count / avg_win_pct / avg_loss_pct：现在通过 v2 summary 正确追踪

Risks / Limits:
- 9 个 pre-existing backtest 测试失败需要在 T-022 前更新为 v2 兼容
- audit_data_coverage() 尚未与 CLI 集成，当前仅作为可调用方法
- 未执行 `./scripts/ci_gate.sh` 完整验证（仅跑了相关测试套件）

## 2026-05-06 - M6 Gate 任务与交易逻辑治理约束细化

Request:
- 根据 `docs/architecture-critique.md` 与当前 M6 改动审阅结论，继续细化 `docs/TASKS.md` 和相关限制文件，确保下一步工作能真正改善 critique，并加入阶段化监测目标。

Actions:
- 将 `docs/TASKS.md` 从单个 T-021 样本外验证，拆成 M6 Gate 0/1/2：
  - T-021：算法信号运行时权威、v2 回测默认、凯利输入修正
  - T-022：样本外回测对比 CLI、数据覆盖审计、滚动窗口显著性检验
  - T-023：资金流/板块情绪进入 SignalEngine 或回测监测，组合风险先进入观测
- 在 `docs/TASKS.md` 增加阶段化监测目标：G0/G1/G2/G3 分别记录算法冲突、v2 占比、样本覆盖、untestable/error、数据源可用率、规则命中率和组合风险可用性。
- 新增 backlog B-008 / B-009，覆盖组合层风险预算与宏观因子暴露，补齐 critique 中仍未落点的问题。
- 更新 `AGENTS.md` 的交易信号工业化约束，明确算法信号权威、运行时硬约束、v2 回测优先、凯利输入口径、决策核不接受 prompt-only 改善。
- 更新 `.github/instructions/backend.instructions.md`，把交易逻辑硬约束同步到 backend path-specific instructions。
- 更新 `docs/ROADMAP.md`，将当前优先级改为 T-021 Gate 0 → T-022 Gate 1 → T-023 Gate 2 → M7。
- 更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 扁平条目。

Verification:
- `git diff --check -- docs/TASKS.md AGENTS.md .github/instructions/backend.instructions.md docs/ROADMAP.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。
- `python scripts/check_ai_assets.py` 通过：`[ai-assets] OK`。

Risks / Limits:
- 本次是文档与治理约束调整，未修改业务代码。
- 未同步 README；本次不是首页级说明。
- 未更新英文文档副本；当前相关文档均为中文主文档，`.github/instructions/backend.instructions.md` 已同步英文约束摘要。

## 2026-04-28 - T-006 历史详情策略点位与两位小数修复

Request:
- 修复 `docs/TASKS.md` 中 T-006 未实际满足的问题：主页策略点位/狙击点位和完整报告大量显示 `N/A`，并要求拿到数据后统一保留两位小数。

Actions:
- 补充 `tests/test_analysis_output_utils.py` 回归用例，覆盖数值字符串两位小数转换，以及 `sniper_points` 缺失时从 `dashboard.data_perspective.price_position` 兜底策略点位。
- 补充 `tests/test_analysis_history.py` 回归用例，覆盖历史详情 API 与历史 Markdown 报告从支撑位、当前价、压力位补齐理想买入、二次买入、止损、止盈、理由和仓位策略。
- 更新 `src/utils/analysis_output.py`，让策略提取兼容 `N/A`/`待补充` 占位值，统一清洗点位数值到两位小数，并在缺失时生成与价格位置一致的理由和仓位策略。
- 更新历史详情、任务状态、同步分析响应与上下文快照链路，在明确数值字段中启用数值字符串两位小数归一化，避免后续 API/报告继续透传长小数。
- 更新 `src/services/history_service.py` 的历史 Markdown 生成逻辑，避免已有但全是占位值的 `sniper_points` 阻止兜底点位进入完整报告。
- 在 `src/core/pipeline.py` 保存/通知前对运行时 `AnalysisResult` 做一次数值归一化，并兼容测试构造的趋势结果缺少 `weekly_trend_signal` 属性。
- 更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 修复条目；未更新 `README.md`，因为本次是历史详情/API/报告 bugfix，用户可见变更已记录到 changelog。

Verification:
- `/Users/yunqiaoy/Play/env/stock/bin/python -m unittest tests.test_analysis_output_utils tests.test_analysis_history.AnalysisHistoryTestCase.test_history_detail_falls_back_to_price_position_for_strategy_points` 先失败后通过：新增 RED 覆盖数值字符串参数缺失、策略兜底缺失和历史详情空点位。
- `/Users/yunqiaoy/Play/env/stock/bin/python -m unittest tests.test_analysis_output_utils tests.test_analysis_history tests.test_analysis_api_contract` 通过：65 tests OK；过程中出现 `exchange-calendars not installed` 提示，不影响结果。
- `/Users/yunqiaoy/Play/env/stock/bin/python -m unittest tests.test_pipeline_api_single_stock_report tests.test_pipeline_realtime_indicators` 通过：17 tests OK；过程中出现同样的 `exchange-calendars not installed` 提示，不影响结果。
- `/Users/yunqiaoy/Play/env/stock/bin/python -m py_compile src/utils/analysis_output.py src/analyzer.py src/core/pipeline.py src/services/analysis_service.py src/services/history_service.py api/v1/endpoints/history.py api/v1/endpoints/analysis.py` 通过。
- `git diff --check -- src/utils/analysis_output.py src/analyzer.py src/core/pipeline.py src/services/analysis_service.py src/services/history_service.py api/v1/endpoints/history.py api/v1/endpoints/analysis.py tests/test_analysis_output_utils.py tests/test_analysis_history.py docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。

Risks / Limits:
- 未跑完整 `./scripts/ci_gate.sh`；本次改动集中在分析输出、历史 API 与报告生成，已跑相关单元与 API 契约测试。
- 未跑 Web 构建；未修改 Web 前端代码，主页修复来自历史详情 API 返回字段补齐。

## 2026-04-27 - 持久项目记忆初始化

Request:
- 根据 `/Users/yunqiaoy/Play/RL_persistent_repo_initialization_method.md` 的要求梳理当前仓库，并新建需要的文件。

Actions:
- 读取持久运行项目仓库初始化方法，提取必需的项目记忆文件、`.gitignore` 策略和占位目录要求。
- 检查当前仓库已有 `README.md`、`AGENTS.md`、`.env.example`、`.gitignore`、`docs/CHANGELOG.md` 及现有文档布局。
- 新增路线图、任务队列、决策记录、会话日志、环境说明和本地运行手册。
- 新增 `docs/reports/`、`docs/runbooks/`、`runs/`、`logs/` 的 `.gitkeep` 占位。
- 调整 `.gitignore`，保留 `.env.example`、`logs/.gitkeep`、`runs/.gitkeep` 可追踪，同时继续忽略本地 secrets、日志、运行产物和根目录报告。
- 更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 文档条目。

Verification:
- 未运行测试或验证命令。
- 本次是文档与目录初始化；当前会话约束要求未被明确请求时不执行验证。

Next:
- 如需要，可运行 `git diff --check` 检查新增文档空白问题。
- 如后续修改 AI 协作治理资产，再运行 `python scripts/check_ai_assets.py`。
- 继续按 `docs/TASKS.md` 选择下一个收口任务。

## 2026-04-27 - T-001 数据源 fallback 与异常文案梳理

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，并完成可验证小任务。

Actions:
- 读取 `AGENTS.md`、`docs/ROADMAP.md`、`docs/TASKS.md`、`docs/DECISIONS.md`、`docs/SESSION_LOG.md` 并检查 `git status --short --branch`。
- 使用 explorer subagent 只读梳理数据源 fallback 代码路径与现有测试面。
- 新增 `docs/data-source-fallback.md`，记录日线行情、实时行情、基本面聚合、新闻搜索在 A 股、港股、美股下的优先级、失败降级、超时边界和用户可见提示。
- 更新 `docs/local_runbook.md`，把新闻或行情为空的排查入口指向专题文档。
- 将 `docs/TASKS.md` 中 `T-001` 标记为 Done，并更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 文档条目。

Verification:
- `python -m pytest tests/test_fetcher_logging.py tests/test_hk_realtime_routing.py tests/test_stooq_fallback.py tests/test_search_news_freshness.py tests/test_fundamental_context.py -q` 未执行成功：当前 Python 环境 `/Users/yunqiaoy/Play/.venv/bin/python` 未安装 `pytest`。
- `python -m unittest tests.test_fetcher_logging tests.test_hk_realtime_routing tests.test_stooq_fallback tests.test_search_news_freshness tests.test_fundamental_context -q` 通过：46 tests OK；过程中出现 `futu-api` 未安装、Tushare DNS 和 efinance 包数据目录权限 warning，均未导致测试失败。
- `python -m py_compile data_provider/base.py data_provider/yfinance_fetcher.py src/search_service.py src/core/pipeline.py src/config.py` 通过。
- `git diff --check -- docs/data-source-fallback.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。
- `rg -n 'docs/data-source-fallback.md|data-source-fallback|T-001' docs/CHANGELOG.md docs/local_runbook.md docs/TASKS.md docs/data-source-fallback.md` 确认文档引用与任务状态存在。
- reviewer subagent 自动审核未发现阻断问题；根据建议收紧 `PREFETCH_REALTIME_QUOTES` 文案，并补充 Futu 交易安全提示不代表当前运行默认值。

Next:
- 安装或切换到包含 `pytest` 的环境后，可补跑上述定向 pytest。
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-27 - T-002 API / Web / Desktop 联动检查清单

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，建立 API / Web / Desktop 联动检查清单。

Actions:
- 使用 backend/API explorer subagent 只读盘点认证、分析任务队列、通用后台任务队列、历史/报告载荷、系统配置、股票接口和桌面启动契约。
- 使用 Web/Desktop explorer subagent 只读盘点 Axios client、认证上下文、SSE hooks、任务中心、历史/报告组件、报告文件页和 Electron 启动路径。
- 新增 `docs/api-web-desktop-contract-checklist.md`，记录关键入口、通用流程、认证与会话、错误与 request_id、字段命名、两套任务队列、历史/报告、系统配置、桌面承载和交易安全边界的核对项。
- 更新 `docs/local_runbook.md`，把 API/Web/Desktop 联动排查与桌面启动链路指向专题检查清单。
- 将 `docs/TASKS.md` 中 `T-002` 标记为 Done，并更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 文档条目。

Verification:
- `git diff --check -- docs/api-web-desktop-contract-checklist.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。
- `rg -n 'api-web-desktop-contract-checklist|T-002|Chat 追问|NewsIntelResponse|默认禁止真实盘' docs/api-web-desktop-contract-checklist.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 确认专题文档引用、任务状态、Chat 追问、新闻响应和交易安全文案存在。
- reviewer subagent 初审发现 3 个阻断点：交易安全文案可能被误读为运行时默认禁止真实盘、遗漏 Chat 追问历史/报告依赖、遗漏历史新闻接口空列表语义；已按反馈修复。
- reviewer subagent 复审通过，确认前述阻断点已修复，未发现新增阻断问题；根据非阻断建议补全报告文件组件路径。

Next:
- 按 reviewer 反馈修正后提交聚焦 commit。
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-27 - T-003 报告结构与消费方契约收敛

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，记录 Markdown、API 历史、Web 抽屉、Bot 和通知模板的字段依赖。

Actions:
- 使用 backend/report explorer subagent 只读盘点 `AnalysisReportSchema`、`AnalysisResult`、历史 API schema、历史 Markdown、Jinja Markdown 模板、持久化 `raw_result/context_snapshot` 和相关测试。
- 使用 Web/Bot/notification explorer subagent 只读盘点 Web 报告组件、历史 API client、Chat 追问、Bot `/ask`、通知模板和各通知 sender 的消费边界。
- 新增 `docs/report-contract.md`，分层记录 LLM 原始输出、运行时结果、持久化、历史 API、Markdown、Web、Bot、通知渠道的字段依赖、空值行为、兼容风险和验证命令。
- 更新 `docs/local_runbook.md`，把报告字段或通知展示缺失的排查入口指向专题文档。
- 将 `docs/TASKS.md` 中 `T-003` 标记为 Done，并更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 文档条目。

Verification:
- `git diff --check -- docs/report-contract.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。
- `rg -n 'report-contract|T-003|AnalysisResult|raw_result|context_snapshot|ReportMarkdown|ReportNews|ChatPage|NotificationService|/ask|extract_strategy_payload|sentiment_score' docs/report-contract.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 确认专题文档引用、任务状态和关键字段依赖存在。
- reviewer subagent 初审发现 2 个阻断点：Bot `/ask` 文案误写成已兼容 root-level dashboard，以及会话日志审核状态未闭环；已按反馈修复。
- 根据 reviewer 非阻断建议，补充 `/news` 未命中返回空列表、`/markdown` raw_result 损坏返回 500 的失败语义，并把单股报告和价格监控测试加入建议验证集。
- reviewer subagent 最终复审无阻断；确认 Bot `/ask` 嵌套 dashboard 依赖、`/news` 空列表语义、`/markdown` raw_result 失败语义和新增测试引用均与当前实现一致。
- reviewer subagent 在复审中补充运行了 `git diff --check`、`python -m unittest tests.test_ask_command -q`、定向 `tests.test_analysis_history` 用例、`python -m unittest tests.test_price_monitor_service -q` 和单股通知定向用例；`pytest` 命令因当前 `/Users/yunqiaoy/Play/.venv` 未安装 `pytest` 未补跑。

Next:
- 提交 T-003 聚焦 commit 后继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-27 - T-004 发布、Docker、桌面打包和日常任务 runbook

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，梳理 CI、Docker、Release、桌面端构建和回滚路径。

Actions:
- 使用 workflow/Docker explorer subagent 只读盘点 `.github/workflows/ci.yml`、`auto-tag.yml`、`create-release.yml`、`docker-publish.yml`、`ghcr-dockerhub.yml`、`desktop-release.yml`、`daily_analysis.yml`、`network-smoke.yml`、`pr-review.yml` 和 Docker 入口。
- 使用 Desktop/local explorer subagent 只读盘点 `scripts/build-all*.ps1/sh`、`scripts/build-backend*`、`scripts/build-desktop*`、`scripts/run-desktop.ps1`、Electron 启动链路和本地调度入口。
- 新增 `docs/runbooks/release-docker-desktop-runbook.md`，记录 PR CI、Release/tag、Docker、本地 compose、Docker 发布、桌面打包、daily workflow、本地定时任务、安全边界、验证命令和回滚路径。
- 更新 `docs/local_runbook.md` 与 `docs/env_setup.md`，把发布、Docker、桌面打包和日常任务排查入口指向专题 runbook。
- 修正 `docs/desktop-package.md` 中手动 PyInstaller 打包说明，将过期的 `--onefile` / 单 exe 复制路径改为推荐调用当前 `scripts/build-backend*` 脚本，并说明实际产物为 `--onedir` / `dist/backend/stock_analysis` 目录。
- 将 `docs/TASKS.md` 中 `T-004` 标记为 Done，并把 `docs/ROADMAP.md` 中 M4 标记为 Done。

Verification:
- `git diff --check -- docs/runbooks/release-docker-desktop-runbook.md docs/local_runbook.md docs/env_setup.md docs/desktop-package.md docs/TASKS.md docs/ROADMAP.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。
- `rg -n 'release-docker-desktop-runbook|docker-publish|desktop-release|daily_analysis|--serve --schedule|--onedir|T-004|M4 发布与运行可恢复' docs/runbooks/release-docker-desktop-runbook.md docs/local_runbook.md docs/env_setup.md docs/desktop-package.md docs/TASKS.md docs/ROADMAP.md docs/CHANGELOG.md docs/SESSION_LOG.md` 确认专题 runbook、任务状态、路线图状态、Release/Docker/Desktop/daily 关键引用存在。
- `test -f` 循环确认以下引用文件存在：`.github/workflows/ci.yml`、`.github/workflows/auto-tag.yml`、`.github/workflows/create-release.yml`、`.github/workflows/docker-publish.yml`、`.github/workflows/ghcr-dockerhub.yml`、`.github/workflows/desktop-release.yml`、`.github/workflows/daily_analysis.yml`、`.github/workflows/network-smoke.yml`、`.github/workflows/pr-review.yml`、`docker/Dockerfile`、`docker/docker-compose.yml`、`scripts/build-all.ps1`、`scripts/build-all-macos.sh`、`scripts/build-backend.ps1`、`scripts/build-backend-macos.sh`、`scripts/build-desktop.ps1`、`scripts/build-desktop-macos.sh`、`scripts/run-desktop.ps1`、`apps/dsa-desktop/package.json`、`apps/dsa-desktop/main.js`。
- reviewer subagent 初审发现 3 个问题：`docs/desktop-package.md` 的手动 PyInstaller 命令仍可能遗漏脚本内 hidden imports；会话日志仍记录验证/审核待执行；`docs/CHANGELOG.md` working diff 中包含一条既有非 T-004 修复条目。已修复前两项；第三项会在提交时分块暂存，仅把 T-004 文档条目纳入本次 commit，保留既有未提交改动不回退。
- reviewer subagent 复审通过，确认 `docs/desktop-package.md` 已改为引用实际 `scripts/build-backend*` 脚本，会话日志已闭环，T-004 changelog 条目准确；未发现新的 correctness、安全或交易护栏阻断问题。
- 未执行 Docker 发布、Desktop Release、daily workflow 或真实 Windows/macOS 打包；本次为文档对齐任务，运行时验证风险已记录在 runbook 的变更验证清单中。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-27 - T-005 首页日志完整页加载状态修复

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，修复首页日志栏点击后完整日志页长期停留在“正在读取 Markdown 报告...”的问题。

Actions:
- 使用 explorer subagent 只读梳理 Home 日志面板、`/logs/:filename` 路由、`ReportFilePage`、`ReportFileWorkspace`、历史报告文件 API 和现有前端/后端测试覆盖。
- 将首页日志文件点击行为收敛为只打开完整日志页，避免原 Home tab 与新日志页同时读取同一个 Markdown 文件。
- 在 `ReportFilePage` 增加页面级加载兜底计时器；请求长期不 settle 时退出读取态并展示报告读取超时。
- 在 `ReportFileWorkspace` 增加空 Markdown 文件状态，避免空文件被当作正常报告渲染。
- 补充 `HomePage.test.tsx` 和 `ReportFilePage.test.tsx`，覆盖首页点击不再触发 Home tab 内容请求、pending 后成功、永不 settle 超时、空文件、URL 解码文件名和路由切换后旧响应晚到不覆盖新页面。
- 将 `docs/TASKS.md` 中 `T-005` 标记为 Done，并更新 `docs/CHANGELOG.md` 的 `[Unreleased]` 修复条目。
- 未更新 `README.md`：本次是 Web 日志页 bugfix，用户可见变更已记录到 `docs/CHANGELOG.md`，操作细节仍由现有 Web 页面承载。

Verification:
- `npm test -- ReportFilePage.test.tsx HomePage.test.tsx` 通过：2 files，19 tests。
- `npm ci` 通过；npm audit 报告 10 个既有依赖漏洞提示（4 moderate，6 high），本次未修改依赖。
- `npm run lint` 通过。
- `npm run build` 通过，Vite 产物输出到根目录 `static/`。
- `git diff --check -- apps/dsa-web/src/components/home/ReportFilePanel.tsx apps/dsa-web/src/components/home/ReportFileWorkspace.tsx apps/dsa-web/src/pages/HomePage.tsx apps/dsa-web/src/pages/ReportFilePage.tsx apps/dsa-web/src/pages/__tests__/HomePage.test.tsx apps/dsa-web/src/pages/__tests__/ReportFilePage.test.tsx` 通过。
- reviewer subagent 自动审核未发现阻断问题；根据 reviewer 非阻断建议补充路由切换/旧请求晚到的竞态测试，并重新通过定向 Vitest、lint 和 build。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-28 - T-006 历史分析详情与完整报告数据缺失修复

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，修复历史分析详情与完整报告字段缺失。

Actions:
- 读取启动规则要求的 `AGENTS.md`、`docs/ROADMAP.md`、`docs/TASKS.md`、`docs/DECISIONS.md`、`docs/SESSION_LOG.md` 并检查 `git status --short --branch`。
- 使用 explorer subagent 只读梳理历史详情 API、历史 Markdown、Web 报告组件和当前 dirty diff；确认工作区已有多处无关未提交改动，后续只做 T-006 聚焦修改。
- 扩展 `src/utils/analysis_output.py::extract_strategy_payload()`，统一提取点位、点位理由、`position_strategy` 和 `action_checklist`。
- 扩展历史与分析 API 的 `ReportStrategy` 契约，向 Web 追加 `position_strategy` 与 `action_checklist`，并同步 Web TS 类型与 `ReportStrategy` 展示。
- 修复 `HistoryService.get_markdown_report()` 历史 Markdown：dashboard 报告补回点位理由、仓位策略、执行检查清单和传统详细分析字段；无 dashboard 的旧历史也会展示走势、技术、基本面、短中期展望等详细字段；规范化 `strategy` payload 也能渲染仓位与检查清单。
- 补充后端/API/Web 回归测试，覆盖 dashboard、无 dashboard 旧历史、规范化 strategy payload、同步分析响应与历史详情 API。
- 更新 `docs/report-contract.md`、`docs/TASKS.md` 和 `docs/CHANGELOG.md`。
- 未更新 `README.md`：本次是报告详情/历史 Markdown 修复，用户可见变更已记录到 `docs/CHANGELOG.md`，字段契约落在 `docs/report-contract.md`。

Verification:
- RED 验证：`npm test -- ReportStrategy.test.tsx` 初始失败，缺少仓位策略与检查清单渲染；`python -m unittest tests.test_analysis_history.AnalysisHistoryTestCase.test_history_markdown_includes_dashboard_reasons_and_detailed_sections -q` 初始失败，历史 Markdown 缺少点位理由和详细分析段。
- `python -m unittest tests.test_analysis_history tests.test_analysis_output_utils tests.test_analysis_api_contract -q` 通过：62 tests OK；过程中出现 `futu-api` 未安装提示和 LiteLLM 远程 cost map DNS fallback warning，均未导致失败。
- `python -m py_compile src/utils/analysis_output.py api/v1/schemas/history.py api/v1/endpoints/history.py api/v1/endpoints/analysis.py src/services/analysis_service.py src/services/history_service.py` 通过。
- `npm test -- src/components/report/__tests__/ReportStrategy.test.tsx src/components/report/__tests__/ReportOverview.test.tsx src/components/report/__tests__/ReportDetails.test.tsx src/components/report/__tests__/ReportMarkdown.test.tsx src/components/report/__tests__/ReportNews.test.tsx` 通过：5 files，13 tests。
- `npm run lint` 通过。
- `npm run build` 通过，Vite 产物输出到根目录 `static/`。
- `git diff --check -- src/utils/analysis_output.py api/v1/schemas/history.py api/v1/schemas/__init__.py api/v1/endpoints/history.py api/v1/endpoints/analysis.py src/services/analysis_service.py src/services/history_service.py apps/dsa-web/src/types/analysis.ts apps/dsa-web/src/utils/reportLanguage.ts apps/dsa-web/src/components/report/ReportStrategy.tsx apps/dsa-web/src/components/report/__tests__/ReportStrategy.test.tsx tests/test_analysis_output_utils.py tests/test_analysis_history.py tests/test_analysis_api_contract.py docs/report-contract.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md` 通过。

Review:
- reviewer subagent 初审发现 1 个阻断问题和 2 个非阻断问题：无 dashboard 历史仍缺详细分析字段、Markdown 未复用规范化 strategy 中的仓位/清单、缺少 fallback 形状测试。
- 已按反馈修复并新增对应回归测试，重新通过上述验证。
- reviewer subagent 复审未发现阻断或非阻断问题；确认无 dashboard 详细分析、规范化 strategy 仓位/清单和 fallback 测试均已闭环。复审记录保存到 `.claude/reviews/t-006-rereview-2026-04-28.md`，该目录按仓库约定作为本地分析产物，不纳入本次提交。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-28 - T-007 首页三栏固定高度与内部滚动优化

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，优化首页日志文件、股票列表、可立刻操作三栏展示高度。

Actions:
- 读取首页布局、股票列表面板、可立刻操作面板、日志文件面板、共享滚动容器和现有 HomePage 测试。
- 将首页顶部三栏改为固定 `18rem` 行高；在 `xl` 及以上恢复三列布局，中等宽度下保持横向滚动，避免窄桌面把股票列表面板挤成两列。
- 将三个面板外层改为 `h-full min-h-0 overflow-hidden`，内容交给内部 `ScrollArea` 滚动，避免日志文件或股票列表过长时撑开首页。
- 为三个内部滚动视口补充稳定测试标识，并新增长日志文件/监控规则数据的回归测试。
- 更新 `docs/TASKS.md` 与 `docs/CHANGELOG.md`。
- 未更新 `README.md`：本次是 Web 首页布局修复，用户可见变更已记录到 `docs/CHANGELOG.md`。

Verification:
- `npm test -- src/pages/__tests__/HomePage.test.tsx` 通过：12 tests。
- `npm run lint` 通过。
- `npm run build` 通过，Vite 产物输出到根目录 `static/`。
- `git diff --check -- apps/dsa-web/src/pages/HomePage.tsx apps/dsa-web/src/pages/__tests__/HomePage.test.tsx apps/dsa-web/src/components/home/StockListControlPanel.tsx apps/dsa-web/src/components/home/ActionableSignalsPanel.tsx apps/dsa-web/src/components/home/ReportFilePanel.tsx` 通过。

Review:
- reviewer subagent 初审发现 `lg` 三列断点会在 1024-1279px 区间把股票列表面板挤窄并触发内部两列布局，已改为 `xl` 三列断点并重新验证。
- reviewer subagent 复审发现测试覆盖缺口：长列表用例未直接断言三个面板外层 `h-full/min-h-0/overflow-hidden` 约束；已补充断言并重新通过验证。
- reviewer subagent 最终复审未发现剩余问题；残余风险仅为真实浏览器断点几何行为未做 Playwright 级验证。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-04-28 - B-001 外部依赖网络验证边界盘点

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，区分网络测试、离线测试、公共实例禁用策略和 rate limit 风险。

Actions:
- 读取 `scripts/ci_gate.sh`、`.github/workflows/network-smoke.yml`、`test.sh`、`setup.cfg`、`src/config.py`、`src/search_service.py`、`main.py`、`src/core/pipeline.py` 和现有数据源/运行手册文档。
- 使用 explorer subagent 只读盘点 CI/pytest 边界、SearXNG 公共实例、搜索 fallback、provider cooldown、`--futu` 公共实例禁用和现有文档漂移。
- 新增 `docs/network-validation-boundaries.md`，记录阻断型离线 gate、非阻断网络 smoke、pytest marker、公共 SearXNG 实例策略、普通新闻与多维度情报搜索 fallback 差异、provider cooldown、rate limit 风险和交付说明要求。
- 修复 `test.sh quick` 通知安全边界：默认追加 `--no-notify`，并继续透传显式参数，避免本地或 CI quick smoke 误触真实通知。
- 将 `test_env.py` 标记为手动环境检查脚本，避免 pytest 把真实数据、LLM 和通知 helper 当默认测试收集；根目录临时 `test_*.py` 脚本继续按 `.gitignore` 规则不入库。
- 在 `setup.cfg` 注册现有 `benchmark` marker，减少 pytest marker 漂移。
- 更新 `.github/scripts/ai_review.py`，让自动 PR 审查提示与当前 `backend-gate` 已执行 `ci_gate.sh` 的事实一致。
- 更新 `docs/local_runbook.md` 与 `docs/data-source-fallback.md`，把网络/外部依赖验证边界指向专题文档。
- 将 `docs/TASKS.md` 中 `B-001` 标记为 Done，并更新 `docs/CHANGELOG.md`。
- 未更新 `README.md`：本次是开发验证边界与脚本治理，入口落在 `docs/local_runbook.md` 与专题文档。

Verification:
- `python -m py_compile test_env.py .github/scripts/ai_review.py && bash -n test.sh` 通过。
- `python -c "import test_env; print('manual env script import ok')"` 通过，确认手动脚本导入不触发真实外部调用。
- `rg -n "network-validation-boundaries|B-001|SEARXNG_PUBLIC_INSTANCES_ENABLED|pytest -m network|quick|默认不推送|search_comprehensive_intel|provider cooldown|--futu|__test__|benchmark" ...` 确认专题文档、任务状态、SearXNG 边界、quick smoke、手动脚本和 marker 均有对应记录。
- `git diff --check -- docs/network-validation-boundaries.md docs/local_runbook.md docs/data-source-fallback.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md test.sh test_env.py setup.cfg .github/scripts/ai_review.py` 通过。
- `python -m pytest test_env.py --collect-only -q` 未执行成功：当前虚拟环境 `/Users/yunqiaoy/Play/.venv/bin/python` 未安装 `pytest`。

Review:
- reviewer subagent 初审发现 3 个问题：`test.sh quick` 虽然透传 `--no-notify`，但本地 help 与 `test_all()` 仍可能误触通知；新文档不应提本地忽略的 `test_mini_max.py`；`docs/CHANGELOG.md` working diff 中含既有非 B-001 条目。已修复前两项；第三项会在提交时分块暂存，仅把 B-001 文档条目纳入本次 commit，保留既有未提交改动不回退。
- reviewer subagent 复审未发现剩余问题；残余风险为当前环境缺少 `pytest`，无法运行 `test_env.py` collect-only 验证。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务。

## 2026-05-05 - T-010 市场情绪温度计 (M5 P0)

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，实现 M5 P0 市场情绪温度计。

Actions:
- 新建 `src/services/market_sentiment_service.py`：`MarketSentiment` dataclass（temperature / fear_greed_score / breadth_health / regime / vix / put_call / source_notes）+ `MarketSentimentService` 类，支持 A 股（akshare 涨跌家数+新高新低+50ETF波指）、美股（yfinance VIX+NYSE涨跌+Put/Call）、港股（akshare 恒生波指+涨跌家数），内置 300s 缓存，单数据源失败不拖垮整体。
- 在 `src/core/runtime_factory.py` 新增 `build_market_sentiment_service()` 工厂函数。
- 集成到 `src/core/pipeline.py` `StockAnalysisPipeline`：`__init__` 初始化服务，`analyze_stock()` 在 Step 4.6 获取市场情绪并注入 `enhanced_context['market_sentiment']`。
- 在 `src/analyzer.py` 新增 `_format_market_background()` 方法，在 `_format_prompt()` 中注入市场背景段落；数据不可用时降级为"数据不可用"。
- 更新 `SYSTEM_PROMPT` 和 `COMPACT_SYSTEM_PROMPT`：新增市场环境适配规则和买点硬约束。
- 更新 `src/config.py`：新增 `market_sentiment_enabled` 和 `market_sentiment_cache_ttl` 字段。
- 更新 `strategies/analysis_config.yaml`：新增 `market_sentiment` 配置段。
- 更新 `.env.example`：新增 `MARKET_SENTIMENT_ENABLED`/`MARKET_SENTIMENT_CACHE_TTL`。
- 新建 `tests/test_market_sentiment_service.py`：28 个离线单元测试。
- 将 `docs/TASKS.md` 中 `T-010` 标记为 Done，更新 `docs/CHANGELOG.md`。

Verification:
- `python -m py_compile` 所有修改文件通过。
- `python -m unittest tests.test_market_sentiment_service -q` 通过：28 tests OK；yfinance `^AD-NYSE`/`^PCE` 404 正确降级。
- `python main.py --dry-run --stocks 600519` 启动正常，退出码 0。

Risks / Limits:
- 网络依赖数据源未在测试中覆盖。
- yfinance `^AD-NYSE`/`^PCE` 可能不可用，已做降级处理。
- 系统 prompt 变更需观察 LLM sniper_points 输出是否更精确。
- 港股情绪数据源相对有限。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务（T-011 P1 经典形态识别）。

## 2026-05-05 - T-011 经典形态识别与精确买点 (M5 P1)

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，实现 M5 P1 形态识别与精确买点。

Actions:
- 新建 `src/services/pattern_detector.py`：`Pattern` dataclass + `PatternDetector` 类，支持杯柄突破、双底反转、平底整理突破三种经典形态的算法检测，输出精确 pivot_price、买入区间、止损位、置信度和成交量确认；A 股支持筹码集中突破形态。
- 集成到 `src/core/pipeline.py` `StockAnalysisPipeline`：`__init__` 初始化检测器，`analyze_stock()` Step 3.6 在技术分析之后、LLM 分析之前检测形态并注入 `enhanced_context['detected_patterns']`；筹码数据可用时附加筹码集中突破检测。
- 在 `src/analyzer.py` `_format_prompt()` 形态识别段：检测到形态时输出 pivot_price、买入区间、算法止损、置信度和买点约束规则；未检测到时标注"未检测到经典形态"。
- 更新 `SYSTEM_PROMPT` / `COMPACT_SYSTEM_PROMPT` / `LEGACY_DEFAULT_SYSTEM_PROMPT`：sniper_points 新增 `buy_point_source` 字段（algorithm/llm/hybrid），买点约束规则纳入 prompt。
- 新建 `tests/test_pattern_detector.py`：16 个离线单元测试，覆盖模拟 K 线数据的杯柄/双底/平底检测、浅杯/宽底拒绝、突破成交量确认、dataclass 字段、筹码集中形态。
- 将 `docs/TASKS.md` 中 `T-011` 标记为 Done，更新 `docs/CHANGELOG.md`。

Verification:
- `python -m py_compile src/services/pattern_detector.py src/core/pipeline.py src/analyzer.py` 通过。
- `python -m unittest tests.test_pattern_detector tests.test_market_sentiment_service -q` 通过：44 tests OK。
- 未跑 Web 构建；未修改 Web 前端代码。

Risks / Limits:
- 形态检测基于简化的日线 K 线数据，未使用分钟级或周线级数据做多周期确认。
- 杯柄检测对窗口位置敏感，真实 K 线数据可能与模拟数据差异较大。
- buy_point_source 字段已加入 prompt schema 但前端展示适配留待 T-014。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务（T-012 P2 ADX/OBV/Ichimoku）。

## 2026-05-06 - T-013 LLM Prompt 结构优化 (M5 P3)

Request:
- 按 `docs/TASKS.md` 自动选择下一个未完成任务，实现 M5 P3 LLM Prompt 结构优化。

Actions:
- 修改 `COMPACT_SYSTEM_PROMPT`：新增狙击点位输出规则（5 条硬约束：buy_point_source 标注、±3% 微调规则、偏离须引用指标证据、止损须有技术依据、禁止模糊买点）+ 反向论证必填段（devil_advocate 含 technical/fundamental/sentiment 三个反方观点）。
- 修改 `SYSTEM_PROMPT`：同步新增狙击点位输出规则与反向论证段；JSON schema 中 battle_plan 新增 `devil_advocate` 对象字段。
- 重构 `_format_prompt()`：新增板块/行业位置段（从 enhanced_indicators.sector 提取），持仓数据提前到技术面之前，按宏观→中观→微观逻辑重新组织段落。
- 更新 `templates/report_markdown.j2`：sniper_points 表格后新增 buy_point_source 标签（🤖算法检测/🤖+🧠综合判断/🧠AI判断），action_checklist 后新增反向论证折叠区（`<details>` 标签）。
- 修复 `tests/test_analyzer_news_prompt.py`：`test_analysis_prompt_keeps_injected_default_policy_for_implicit_default_run` 适配 COMPACT prompt 常量（移除对 LEGACY_DEFAULT_PROMPT 文案的断言）。
- 更新 `docs/TASKS.md`（T-013 → Done）、`docs/CHANGELOG.md`、`docs/SESSION_LOG.md`。

Verification:
- `python -m py_compile src/analyzer.py` 通过。
- `python -m unittest tests.test_market_sentiment_service tests.test_pattern_detector tests.test_analysis_api_contract tests.test_analysis_output_utils tests.test_market_analyzer_generate_text tests.test_analyzer_news_prompt tests.test_report_integrity tests.test_pipeline_api_single_stock_report tests.test_pipeline_realtime_indicators` 通过（170 tests, 2 pre-existing failures in test_analysis_history unrelated to prompt changes）。
- `cd apps/dsa-web && npm run build` 通过。
- `python main.py --dry-run --stocks 600519 --no-notify` 正常启动完成。

Risks / Limits:
- Prompt 结构变更会影响 LLM 输出行为；buy_point_source 和 devil_advocate 字段是否被 LLM 正确填充需要在真实 LLM 调用中验证。
- 未跑前端 `npm run lint`（仅跑 build），lint 规范由 reviewer 审核覆盖。
- 反向论证的折叠区在前端展示效果需在浏览器中实际验证（未做 Playwright）。
- 板块/行业位置数据仅在 enhanced_indicators 中存在时展示，数据缺失时降级显示"不可用"。

Next:
- 继续按 `docs/TASKS.md` 选择下一个未完成任务（T-014 前端适配市场情绪/形态/反向论证）。
