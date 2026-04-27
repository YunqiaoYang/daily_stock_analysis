# 发布、Docker、桌面打包与日常任务 runbook

本文档记录发布、容器、桌面端和日常自动任务的当前入口、验证命令、产物位置和回滚方式。若本文档与实际脚本或 GitHub Actions 不一致，以可执行文件为准，并在相关改动中同步修正文档。

## 总览

| 路径 | 入口 | 主要产物 | 最小验证 |
| --- | --- | --- | --- |
| PR CI | `.github/workflows/ci.yml` | CI 结论，无上传产物 | `./scripts/ci_gate.sh`，前端改动时 `npm run lint && npm run build` |
| Release | `.github/workflows/auto-tag.yml`、`.github/workflows/create-release.yml` | Git tag、GitHub Release | tag annotation 或 changelog 段落可追踪 |
| Docker | `docker/Dockerfile`、`docker/docker-compose.yml`、`.github/workflows/docker-publish.yml` | GHCR 镜像、本地 compose 服务 | `docker build -t stock-analysis:test -f docker/Dockerfile .` |
| 多架构镜像 | `.github/workflows/ghcr-dockerhub.yml` | GHCR + DockerHub `linux/amd64,linux/arm64` 镜像 | 手动 workflow 输入明确镜像 tag |
| 桌面端 | `scripts/build-all.ps1`、`scripts/build-all-macos.sh`、`.github/workflows/desktop-release.yml` | Windows installer/zip、macOS DMG | 先构建 Web，再构建 PyInstaller 后端与 Electron |
| 日常分析 | `.github/workflows/daily_analysis.yml`、`python main.py --schedule` | `reports/`、`logs/` | 手动 workflow 或本地单次/定时命令 |
| 网络烟测 | `.github/workflows/network-smoke.yml` | `network-smoke-logs-*` artifact | `python -m pytest -m network -q`，`./test.sh quick --no-notify` |

## CI 与审查

PR 到 `main` 时，`CI` 工作流会执行：

- `ai-governance`: 运行 `python scripts/check_ai_assets.py`，阻断。
- `backend-gate`: 运行 `./scripts/ci_gate.sh syntax`、`flake8`、`deterministic`、`offline-tests`，阻断。
- `docker-build`: 构建 `stock-analysis:test` 并做关键模块导入 smoke，阻断。
- `web-gate`: 仅在 `apps/dsa-web/**` 改动时执行 `npm ci`、`npm run lint`、`npm run build`，触发时阻断。

`PR Review` 工作流使用 `pull_request_target`，包含敏感 workflow/script 修改提示、Python 静态检查、AI review、自动标签和评论。它是辅助审查入口，不替代阻断型 CI 与人工/自动 PR-style review。

`Network Smoke` 每个工作日 UTC 02:00 运行，也支持手动触发。网络测试和 `test.sh quick --no-notify` 都是 `continue-on-error`，用于观测外部依赖状态，不作为合入阻断依据。

## Release 与 tag

自动 tag 仍是 opt-in：

1. 只在 push 到 `main` 后运行。
2. `docs/**`、Markdown、`.github/**`、`local/**`、`source/**` 等路径被忽略。
3. 只有 head commit message 包含 `#patch`、`#minor` 或 `#major` 时才创建新 tag。
4. 自动 tag 使用 `WITH_V=true`，版本形如 `v3.2.12`。

手动发布必须使用 annotated tag：

```bash
git tag -a vX.Y.Z -m "Release vX.Y.Z"
git push origin vX.Y.Z
```

tag `v*.*.*` 会触发：

- `create-release.yml`: 从 annotated tag message 生成 GitHub Release；无 tag message 时回退到 changelog 提示。
- `docker-publish.yml`: 先跑 `./scripts/ci_gate.sh` 和 Docker smoke，再推送 GHCR 镜像。
- `desktop-release.yml`: 构建 Windows 和 macOS 桌面包，并把 `dist/release-assets/*` 附加到同一个 GitHub Release。

桌面 release 的正文优先从 `docs/CHANGELOG.md` 中对应 `## [X.Y.Z]` 段提取；若没有正式版本段，会回退到 changelog 链接。发版前应确认 changelog 与 annotated tag message 至少有一处包含可读发布说明。

Release 回滚：

- 代码缺陷：优先 revert 或修复后发布新的 patch tag；不要移动已发布 tag。
- 错误 tag 或 Release：仅在 maintainer 明确确认后删除远端 tag / Release。
- transient 构建失败：可用 `workflow_dispatch` 对既有 `release_tag` 重跑 Docker 或 Desktop workflow。
- 已发布资产错误但代码正确：删除错误资产后重跑对应 workflow，或上传同 tag 的修正资产。

## Docker

`docker/Dockerfile` 是多阶段构建：

- Node 20 构建 `apps/dsa-web`，输出 `static/`。
- Python 3.11 slim bookworm 运行后端，安装 `wkhtmltopdf` 等系统依赖。
- 镜像内复制 `api/`、`bot/`、`data_provider/`、`patch/`、`src/`、`strategies/` 和预构建 `static/`。
- 默认命令是 `python main.py --schedule`。
- 暴露 `8000`，声明 `/app/data`、`/app/logs`、`/app/reports`。

本地构建 smoke：

```bash
docker build -t stock-analysis:test -f docker/Dockerfile .
docker run --rm stock-analysis:test python -c "from api.app import app; from data_provider import DataFetcherManager; print('ok')"
```

`docker/docker-compose.yml` 定义两个服务：

- `analyzer`: 使用镜像默认命令，适合定时分析。
- `server`: 覆盖命令为 `python main.py --serve-only --host 0.0.0.0 --port ${API_PORT:-8000}`，适合 Web/API。

常用 compose 命令：

```bash
docker-compose -f ./docker/docker-compose.yml config
docker-compose -f ./docker/docker-compose.yml up -d server
docker-compose -f ./docker/docker-compose.yml logs -f server
docker-compose -f ./docker/docker-compose.yml down
```

Compose 会加载 `../.env`，并挂载 `data/`、`logs/`、`reports/`、`.env`、`strategies/`。容器内 `WEBUI_HOST` 固定为 `0.0.0.0`，端口由 `.env` 的 `API_PORT` 或默认 `8000` 控制。

注意：当前 Dockerfile 的 `HEALTHCHECK` 最后会 fail-open 到 exit 0，不能单独作为服务就绪判断。对外发布或排障时应同时检查 `/api/health`、容器日志和报告/数据库写入情况。

Docker 发布：

- `docker-publish.yml` 由 `v*.*.*` tag 或手动 `release_tag` 触发，只推 GHCR。
- 发布前会校验 release tag 格式、annotated tag message、后端 gate 和 Docker import smoke。
- 镜像 tag 包含 release tag、short/long SHA；`latest` 仅在 metadata action 的默认分支条件满足时生成。
- `ghcr-dockerhub.yml` 是手动多架构发布入口，会同时推 GHCR 和 DockerHub，需要 `DOCKERHUB_USERNAME`、`DOCKERHUB_TOKEN` secrets。

Docker 回滚：

- 部署线上镜像时优先固定 semver tag 或 SHA tag，避免只依赖 `latest`。
- 镜像异常时切回上一已知可用 tag/digest，然后 `docker-compose ... pull && docker-compose ... up -d`。
- compose 本地构建异常时，checkout 到已知可用 tag/commit 后重建。
- 回滚前保留 `.env`、`data/` 和 `reports/`；不要删除数据库来解决镜像问题，除非已备份且确认数据损坏。

## 桌面端

桌面端构建链路是：

1. 构建 `apps/dsa-web`，产物输出到仓库根目录 `static/`。
2. 使用 PyInstaller `--onedir` 打包后端到 `dist/stock_analysis/`。
3. 复制后端目录到 `dist/backend/stock_analysis/`。
4. Electron builder 把 `dist/backend/stock_analysis` 作为 `resources/backend/stock_analysis` 打入安装包。

一键构建：

```bash
powershell -ExecutionPolicy Bypass -File scripts\build-all.ps1
bash scripts/build-all-macos.sh
```

平台约束：

- Windows 本地构建需要开启 Developer Mode，或设置 `DSA_SKIP_DEVMODE_CHECK=true`；CI 默认跳过该检查。
- macOS 可用 `DSA_MAC_ARCH=x64` 或 `DSA_MAC_ARCH=arm64` 指定目标架构。
- Release workflow 使用 Python 3.12 和 Node 20；本地脚本会在缺少 `node_modules` 时执行 `npm install`。
- `apps/dsa-desktop` 当前没有 `package-lock.json`，因此本地桌面脚本使用 `npm install` 而不是 `npm ci`。

桌面运行时：

- Electron 拉起后端为 `main.py --serve-only --host 127.0.0.1 --port <8000-8100>`。
- 桌面端会等待 `/api/health`，启动探测超时为 60 秒。
- 桌面进程注入 `DSA_DESKTOP_MODE=true`，并关闭 schedule、WebUI 自动启用、Bot Stream 等后台入口。
- Windows 便携模式下 `.env`、`data/`、`logs/desktop.log` 位于 exe 同级目录。
- macOS 打包态下 `.env`、`data/`、`logs/` 通常位于 `.app` 包内部；升级 DMG 前应先在桌面设置页导出 `.env`。

Release 产物：

- `daily-stock-analysis-windows-installer-<tag>.exe`
- `daily-stock-analysis-windows-noinstall-<tag>.zip`
- `daily-stock-analysis-macos-x64-<tag>.dmg`
- `daily-stock-analysis-macos-arm64-<tag>.dmg`

桌面回滚：

- 保留上一版本 installer、zip、DMG 和对应 tag。
- 代码缺陷使用新 patch tag 发布；不要移动已发布 tag。
- 本地构建污染时清理 `dist/backend/`、`dist/stock_analysis/`、`build/stock_analysis/`、`apps/dsa-desktop/dist/` 后重建。
- macOS 升级前导出 `.env`；回滚到旧 `.app` 后再导入配置。

## 日常分析任务

GitHub Actions 日常任务：

- 工作流：`.github/workflows/daily_analysis.yml`。
- cron：`0 10 * * 1-5`，即北京时间工作日 18:00。
- 手动输入：
  - `mode=full`: 股票 + 大盘。
  - `mode=market-only`: 仅大盘复盘。
  - `mode=stocks-only`: 仅股票分析。
  - `force_run=true`: 跳过交易日检查，只用于一次性补跑。
- 并发组为 `stock-analysis`，`cancel-in-progress=false`，同一时间不会取消已有分析。
- 超时为 30 分钟。
- `reports/` 和 `logs/` 会上传为 `analysis-reports-${{ github.run_number }}`，保留 30 天。

本地日常模式：

```bash
python main.py --schedule
python main.py --schedule --no-run-immediately
python main.py --serve --schedule
python main.py --price-monitor-only
```

`python main.py --serve-only --schedule` 不会执行调度；`--serve-only` 进入纯 Web/API 模式后会等待退出。需要同时提供 Web/API 与内置定时任务时，使用 `python main.py --serve --schedule`。

日常任务回滚：

- GitHub Actions 异常：先禁用 workflow 或调整 schedule，再 revert/修复。
- 单次错误补跑：使用手动 workflow，谨慎设置 `force_run=true`。
- 本地定时异常：停止进程，设置 `SCHEDULE_ENABLED=false` 或改用 `--no-run-immediately`。
- 通知渠道异常：先移除或修正对应 webhook/token secret，保留其他渠道继续 fail-open。

## 安全边界

- secrets 只进入 `.env`、GitHub Secrets/Variables 或本地未追踪配置，禁止提交到仓库。
- 发布、Docker 和 daily workflow 不应写死交易账号、密钥、模型名或环境差异逻辑。
- 涉及 Futu 或真实交易能力的改动必须额外确认：默认禁止真实盘误触发，不使用 `acc_index` 代替 `acc_id`，订单路径必须考虑风控、审计和幂等。
- `workflow_dispatch` 输入只用于已存在 tag 或明确镜像 tag，不应在 workflow 中自动移动 tag。

## 变更验证清单

文档-only 修改：

```bash
git diff --check -- docs/runbooks/release-docker-desktop-runbook.md docs/local_runbook.md docs/env_setup.md docs/desktop-package.md docs/TASKS.md docs/ROADMAP.md docs/CHANGELOG.md docs/SESSION_LOG.md
rg -n 'release-docker-desktop-runbook|docker-publish|desktop-release|daily_analysis|--serve --schedule' docs/runbooks/release-docker-desktop-runbook.md docs/local_runbook.md docs/env_setup.md docs/desktop-package.md docs/TASKS.md docs/ROADMAP.md docs/CHANGELOG.md docs/SESSION_LOG.md
```

改 workflow、Dockerfile 或脚本时，优先补跑最接近改动面的命令：

```bash
python scripts/check_ai_assets.py
./scripts/ci_gate.sh
docker build -t stock-analysis:test -f docker/Dockerfile .
docker run --rm stock-analysis:test python -c "from api.app import app; print('ok')"
```

改 Web / Desktop 打包链路时：

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build

cd ../dsa-desktop
npm install
npm run build
```

平台包验证按目标平台执行：

```bash
powershell -ExecutionPolicy Bypass -File scripts\build-all.ps1
DSA_MAC_ARCH=arm64 bash scripts/build-all-macos.sh
```
