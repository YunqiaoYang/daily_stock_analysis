# API / Web / Desktop 联动检查清单

本文档用于评估会同时影响 FastAPI、Web UI 和 Electron 桌面端的契约改动。凡涉及认证、任务队列、历史接口、报告载荷、系统配置、股票接口或桌面打包运行链路的变更，都应先按本文档确认兼容性，再决定需要补哪些测试与文档。

## 关键入口

后端入口：

- `api/app.py`: FastAPI 应用、中间件、CORS、静态 Web 托管、`/api/health`。
- `api/v1/router.py`: `/api/v1` 路由聚合。
- `api/middlewares/auth.py`: 认证白名单、Cookie session 校验。
- `api/middlewares/request_id.py`: `X-Request-ID` 请求链路 ID。
- `api/middlewares/error_handler.py`: 统一错误响应。
- `api/v1/endpoints/auth.py`: `/auth/status`、`/settings`、`/login`、`/change-password`、`/logout`。
- `api/v1/endpoints/analysis.py` 与 `src/services/task_queue.py`: 单股/批量分析提交、分析任务列表、分析 SSE。
- `api/v1/endpoints/tasks.py` 与 `src/services/operation_task_queue.py`: 回测/选股等通用后台任务列表、详情、SSE。
- `api/v1/endpoints/history.py`、`api/v1/schemas/history.py` 与 `src/schemas/report_schema.py`: 历史列表、报告详情、新闻、Markdown、报告文件。
- `api/v1/endpoints/system_config.py` 与 `api/v1/schemas/system_config.py`: 系统配置、桌面导入导出。
- `api/v1/endpoints/stocks.py` 与 `api/v1/schemas/stocks.py`: 股票检索、行情、富途自选、图片导入。

Web 消费入口：

- `apps/dsa-web/src/api/index.ts`: Axios 单例，`withCredentials`、30s timeout、401 跳转。
- `apps/dsa-web/src/api/error.ts`: 错误载荷解析。
- `apps/dsa-web/src/api/auth.ts`、`analysis.ts`、`operationTasks.ts`、`history.ts`、`systemConfig.ts`、`stocks.ts`: API wrapper。
- `apps/dsa-web/src/types/analysis.ts`、`taskManager.ts`、`systemConfig.ts`、`stockIndex.ts`: TS 契约类型。
- `apps/dsa-web/src/contexts/AuthContext.tsx`: 登录状态与路由守卫状态源。
- `apps/dsa-web/src/hooks/useTaskStream.ts`、`useOperationTaskStream.ts`: 两套 SSE 客户端。
- `apps/dsa-web/src/stores/taskManagerStore.ts`、`stockPoolStore.ts`: 任务中心与历史/股票池状态。
- `apps/dsa-web/src/components/report/*`、`components/history/*`、`components/home/ReportFilePanel.tsx`、`components/home/ReportFileWorkspace.tsx`、`pages/ReportFilePage.tsx`: 报告详情、Markdown、新闻和报告文件消费方。
- `apps/dsa-web/src/pages/ChatPage.tsx` 与 `apps/dsa-web/src/utils/chatFollowUp.ts`: 从历史报告 record id 生成问股追问上下文。

Desktop 入口：

- `apps/dsa-desktop/main.js`: 启动后端、寻找端口、等待 `/api/health`、加载 `http://127.0.0.1:{port}/`。
- `apps/dsa-desktop/preload.js`: 暴露 `window.dsaDesktop`。
- `apps/dsa-desktop/package.json`: Electron 构建入口。
- `apps/dsa-desktop/renderer/loading.html`: 后端启动中和失败提示页。
- `docs/desktop-package.md`: 桌面端打包说明。

## 通用流程

1. 先写清楚改动面：新增/修改了哪些 endpoint、Pydantic schema、Web API wrapper、TS type、页面或桌面启动行为。
2. 判断是否存在旧客户端兼容要求：已发布 Web 静态资源、桌面包、Bot、脚本或旧 API 文档是否还会请求旧路径或旧字段。
3. 优先追加字段、保留旧字段、保留别名路由或提供过渡期；不要无迁移地改字段名、状态枚举、事件名、ID 语义或错误结构。
4. 对每个受影响路径补最小验证：后端契约测试、Web 单测/构建、桌面构建或启动 smoke。
5. 用户可见 API、页面、报告结构或桌面行为变化，需要更新 `docs/CHANGELOG.md` 和对应专题文档。

## 必查项

### 认证与会话

- `auth/status` 响应必须保留 `authEnabled`、`loggedIn`、`passwordSet`、`passwordChangeable`、`setupState`。
- `setupState` 的已知值为 `enabled`、`password_retained`、`no_password`；新增值必须同步 Web 类型、设置页展示和测试。
- 登录、首次设置密码、修改密码、登出后状态刷新都要验证。
- `dsa_session` Cookie 的 `HttpOnly`、`SameSite=Lax`、`path=/`、过期时间和 HTTPS 下 `Secure` 判断不能随意改变。
- Axios 请求和 SSE 都依赖跨域凭证；修改 CORS、`VITE_API_URL`、反向代理或 `CORS_ALLOW_ALL` 时要验证登录态和任务流。
- 401 响应会触发 Web 跳转 `/login?redirect=...`；SSE 401 不经过 Axios interceptor，需要保留断线/重连/错误提示路径。

### 错误与 request_id

- HTTP 错误响应应保持可解析的 `error`、`message` 或 `detail`，并继续返回 `request_id` 与 `X-Request-ID`。
- `api/v1/tasks`、历史、认证、系统配置等接口的 400/401/403/404/409/429/500 都要有明确 UI 行为。
- 不要把业务错误包装成不可区分的 500；前端依赖 `duplicate_task`、`portfolio_busy`、`validation_error` 等错误码做用户提示。

### 字段命名与响应形状

- 后端响应仍以 snake_case 为主，Web 通过 `toCamelCase` 递归转换；新增字段要确认转换后的 camelCase 名称不会与已有字段冲突。
- 删除、改名或把对象改成数组/字符串会破坏 Web 类型和旧桌面包；应优先保留旧字段并新增字段。
- Optional 字段返回 `null` 前要确认组件能容错；报告组件中部分字段虽然在后端可选，但 Web 可能按必填字段渲染。
- 同步更新 Pydantic schema、Web TS type、mock 数据、页面测试和相关文档。

### 分析任务队列

- `/api/v1/analysis/analyze` 的异步响应有两种形状：单股 `TaskAccepted`，批量 `BatchTaskAcceptedResponse`。
- 单股重复提交当前返回 409，错误码为 `duplicate_task`，不要改成静默成功或普通 202。
- 分析任务状态枚举为 `pending`、`processing`、`completed`、`failed`；新增状态必须同步 Web union、徽章、筛选、统计和任务中心排序。
- `/api/v1/analysis/tasks/stream` 事件名和 payload 要与 `useTaskStream.ts` 对齐，至少覆盖 `connected`、`task_created`、`task_started`、`task_completed`、`task_failed`、`heartbeat`。
- `task_id` 仍可能作为历史 `query_id` fallback；历史详情 Web 以数据库 record id 为准，不能重新依赖可能重复的 `query_id`。

### 通用后台任务队列

- `/api/v1/tasks*` 是回测、选股等 operation queue，不要与 `/api/v1/analysis/*` 分析队列混用。
- operation task 的任务类型当前按 `backtest`、`screener` 渲染；新增类型必须同步 `types/taskManager.ts`、任务中心文案、结果补拉逻辑和页面入口。
- operation task 状态枚举同样为 `pending`、`processing`、`completed`、`failed`。
- `/api/v1/tasks/stream` 重连时会先补发持久化任务快照，并支持 `task_progress`；改动时要验证断线追平和详情补拉。
- 任务完成时如果 SSE payload 不包含完整 result，页面必须仍能通过 task id 拉详情。

### 历史、报告和 Markdown

- `/api/v1/history/report-files` 与 `/api/v1/history/report-files/{filename}` 必须定义在 `/{record_id}` 之前，避免路径被 record id 捕获。
- `/api/v1/history/detail/{id}` 是旧 Web 静态资源兼容别名，除非有明确迁移方案，否则应保留。
- 历史详情使用数据库 record id；批量分析下 `query_id` 可能重复，不应作为 Web 主键。
- `/api/v1/history/{record_id}/news` 应保持 `NewsIntelResponse` 的 `total` 与 `items` 形状；没有新闻时继续返回 200 和空 `items`，让 `ReportNews` 渲染空态而不是错误态。
- `/{record_id}/markdown` 与报告文件读取当前 Web timeout 为 120s，修改后要验证读取中、空内容、超时和失败状态。
- `AnalysisReport.meta`、`summary`、`strategy`、`details` 的新增/删除字段必须同步 `api/v1/schemas/history.py`、`src/schemas/report_schema.py`、Web `types/analysis.ts` 和 `components/report/*`。
- Chat 追问入口会通过 URL 中的 `recordId` 调用 `historyApi.getDetail(recordId)`，并依赖 `report.summary`、`report.strategy`、`report.meta.currentPrice`、`report.meta.changePct` 构造上下文；历史 ID 或报告字段变更必须覆盖这条路径。
- Markdown 渲染要覆盖 GFM 表格、代码块、链接、复制 Markdown、复制纯文本和大报告布局。
- 报告文件接口需要继续防路径穿越，并保持 filename encode/decode 兼容。

### 系统配置、股票接口与桌面能力

- 系统配置的 `category`、`data_type`、`ui_control` 是 schema/TS 双端约束；新增值必须同步后端 schema、Web 类型、表单控件、验证和文档。
- `config_version` 是乐观锁语义，不能绕过冲突检测；敏感值仍要遵守 `mask_token` 保留语义。
- `.env` 语义或新增配置项必须同步 `.env.example` 和相关文档。
- `/api/v1/system/config/export`、`/import` 只应在桌面模式下可用；Web 显示逻辑依赖 `window.dsaDesktop`，后端依赖 `DSA_DESKTOP_MODE=true`。
- 股票图片导入的 legacy `codes: string[]` 要保留，`items[].code` 才允许表达解析失败。
- 行情接口的 404/422/数据为空语义要与首页、自动补全和股票池状态匹配。

### Desktop 承载

- Electron 不加载本地 Web HTML，而是等待后端 `/api/health` 返回 200 后加载 FastAPI 托管页面。
- 桌面启动依赖动态端口 `8000-8100`、`127.0.0.1`、`ENV_FILE`、`DATABASE_PATH`、`LOG_DIR`、`DSA_DESKTOP_MODE=true`。
- 改 `/api/health`、静态资源路径、`main.py --serve-only` 参数或启动日志时，要验证 `apps/dsa-desktop/main.js` 的开发态和打包态路径。
- Web 构建产物需要先进入后端静态资源，再打桌面包；桌面 Release 不是普通 PR 默认 gate，相关改动要单独说明验证缺口。
- 外链打开、加载失败页、后端进程退出和 `.env` 导入/导出只在桌面端显示的逻辑都要回归。

### 交易相关安全边界

- PR 审查和自动审核按“默认禁止真实盘路径”作为安全基线；这不是当前运行时默认值的保证，任何下单、同步、账户切换或持仓写回改动都要明确 paper/simulate/real 的环境边界。
- 不提交密钥、cookie、token、账户号或本地 `.env`。
- 不使用 `acc_index` 作为稳定账户身份；账户持久化、审计和展示应以可追踪的 `acc_id` 或后端明确的账户标识为准。
- 订单路径必须考虑风控、审计、幂等、失败重试和重复提交防护。
- 单一外部交易接口失败不能静默污染本地持仓或行情镜像。

## 验证建议

后端契约改动优先执行：

```bash
./scripts/ci_gate.sh
python -m pytest -m "not network"
python -m py_compile <changed_python_files>
```

Web 联动改动默认执行：

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build
```

涉及认证、历史、任务中心或报告渲染时，优先补跑或新增对应测试：

- `tests/test_auth.py`
- `tests/test_auth_api.py`
- `tests/test_auth_status_setup_state.py`
- `tests/test_analysis_api_contract.py`
- `tests/test_analysis_history.py`
- `tests/test_tasks_api.py`
- `tests/test_operation_task_queue_persistence.py`
- `tests/test_system_config_api.py`
- `tests/test_stocks_api.py`
- `apps/dsa-web/src/contexts/__tests__/AuthContext.test.tsx`
- `apps/dsa-web/src/hooks/__tests__/useTaskStream.test.tsx`
- `apps/dsa-web/src/stores/__tests__/taskManagerStore.test.ts`
- `apps/dsa-web/src/components/report/__tests__/*`
- `apps/dsa-web/src/pages/__tests__/HomePage.test.tsx`
- `apps/dsa-web/src/pages/__tests__/BacktestPage.test.tsx`
- `apps/dsa-web/src/pages/__tests__/ScreenerPage.test.tsx`

桌面联动改动在可用平台上执行：

```bash
cd apps/dsa-web
npm ci
npm run build

cd ../dsa-desktop
npm install
npm run build
```

macOS 打包链路可补：

```bash
bash scripts/build-desktop-macos.sh
```

如果平台或依赖限制导致无法完整验证，交付说明必须写清未覆盖的是 Web 构建产物、Electron 构建、后端启动 smoke、Release 工作流，还是外部依赖联调。
