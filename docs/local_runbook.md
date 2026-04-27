# 本地运行手册

本文档记录日常开发、分析、服务启动、验证和产物处理命令。更细的专题行为优先参考对应 `docs/*.md`。

## 单次分析

```bash
python main.py --stocks 600519,hk00700,AAPL
python main.py --dry-run
python main.py --debug
```

## 大盘复盘

```bash
python main.py --market-review
```

## 定时任务与服务模式

```bash
python main.py --schedule
python main.py --serve
python main.py --serve-only
uvicorn server:app --reload --host 0.0.0.0 --port 8000
```

使用 `--serve` 或 `--serve-only` 时，需要关注后台 FastAPI、Bot Stream、任务队列和价格监控线程的退出行为。

## 后端验证

```bash
./scripts/ci_gate.sh
python -m pytest -m "not network"
python -m py_compile <changed_python_files>
```

若改动 API、任务编排、报告生成、通知发送、数据源 fallback、认证或调度，应在交付说明中写清覆盖路径和未覆盖风险。

外部依赖、网络 smoke、公共 SearXNG 实例和 rate limit 风险的验证边界见 `docs/network-validation-boundaries.md`；PR 阻断验证默认不依赖公网或第三方服务。

## Web 验证

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build
```

涉及 API 联调、路由、状态管理、Markdown/图表渲染或认证状态时，应按 `docs/api-web-desktop-contract-checklist.md` 说明后端、Web 与桌面端联动面。

## 桌面端验证

```bash
cd apps/dsa-web
npm ci
npm run build

cd ../dsa-desktop
npm install
npm run build
```

如平台限制导致无法完整验证，需要说明 Web 构建产物、Electron 构建和 Release 工作流的未覆盖风险。

改动 `/api/health`、静态资源托管、`main.py --serve-only`、系统配置导入导出或桌面专属环境变量时，也应对照 `docs/api-web-desktop-contract-checklist.md` 确认桌面启动链路。

完整桌面打包、Release 产物、Docker 发布和回滚路径按 `docs/runbooks/release-docker-desktop-runbook.md` 执行；桌面端用户安装与配置备份细节见 `docs/desktop-package.md`。

## Docker / Release / 日常任务

```bash
docker build -t stock-analysis:test -f docker/Dockerfile .
docker-compose -f ./docker/docker-compose.yml config
docker-compose -f ./docker/docker-compose.yml up -d server
python main.py --schedule --no-run-immediately
python main.py --serve --schedule
```

发布、Docker 镜像、桌面安装包或 GitHub daily workflow 改动时，应按 `docs/runbooks/release-docker-desktop-runbook.md` 核对触发条件、产物路径、验证命令和回滚方式。

## 文档与治理

文档改动不强制代码测试，但需要确认命令、配置项、文件名和工作流名称与仓库一致。

修改 AI 协作治理资产时运行：

```bash
python scripts/check_ai_assets.py
```

## 产物与目录

- `logs/`: 本地日志，默认忽略，仅保留 `.gitkeep`。
- `runs/`: 临时运行产物，默认忽略，仅保留 `.gitkeep`。
- `reports/`: 根目录生成报告，默认忽略。
- `docs/reports/`: 可入库的人工整理报告。
- `docs/runbooks/`: 可入库的专题操作手册。

## 常见排查方向

- LLM 调用失败: 先核对 `.env` 和 `docs/LLM_CONFIG_GUIDE.md`。
- 新闻或行情为空: 先判断是否为网络、限流、交易日或单一数据源失败，再按 `docs/data-source-fallback.md` 确认 fallback 是否生效；验证归类按 `docs/network-validation-boundaries.md` 区分离线 gate 与网络观测项。
- Web 页面看不到报告: 检查后端是否生成报告文件，以及历史接口和报告文件接口是否返回预期数据。
- 报告字段或通知展示缺失: 按 `docs/report-contract.md` 核对 LLM 原始报告、历史 API、Markdown、Web、Bot 和通知消费方契约。
- API / Web / Desktop 联动异常: 按 `docs/api-web-desktop-contract-checklist.md` 核对认证、SSE、历史、报告、系统配置和桌面启动契约。
- 发布 / Docker / 桌面打包 / daily workflow 异常: 按 `docs/runbooks/release-docker-desktop-runbook.md` 核对触发条件、产物路径、运行时环境变量、平台特定脚本和回滚路径。
- 通知失败: 优先确认单一渠道失败是否被隔离，避免拖垮主分析流程。
