# 环境设置说明

本文档记录可复现的本地环境入口。具体密钥和部署参数以 `.env.example` 和专题文档为准。

## 基础要求

- Python: `3.10+`。
- Node.js / npm: 用于 `apps/dsa-web/` 和 `apps/dsa-desktop/`。
- Docker: 可选，用于容器化部署验证。
- 外部服务密钥: LLM、行情、新闻搜索、通知渠道等均通过环境变量配置。

## Python 后端

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

`.env` 只用于本地配置，禁止提交。新增配置项时必须同步更新 `.env.example` 和相关文档。

## 常用启动命令

```bash
python main.py
python main.py --debug
python main.py --dry-run
python main.py --stocks 600519,hk00700,AAPL
python main.py --market-review
python main.py --schedule
python main.py --serve
python main.py --serve-only
uvicorn server:app --reload --host 0.0.0.0 --port 8000
```

## Web 工作台

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build
```

## 桌面端

```bash
cd apps/dsa-desktop
npm install
npm run build
```

完整桌面端一键打包、Release 产物和回滚路径见 `docs/desktop-package.md` 与 `docs/runbooks/release-docker-desktop-runbook.md`。

## Docker / Release

Docker 可选用于容器化部署验证；发布、镜像推送、桌面安装包和 GitHub daily workflow 的触发条件与回滚路径见 `docs/runbooks/release-docker-desktop-runbook.md`。

## 推荐验证命令

后端改动优先使用：

```bash
./scripts/ci_gate.sh
python -m pytest -m "not network"
python -m py_compile <changed_python_files>
```

前端改动优先使用：

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build
```

桌面端改动优先先构建 Web，再构建桌面端。

## 版本与锁定策略

- Python 依赖入口当前为 `requirements.txt`，并配合 `pyproject.toml` 中的工具配置。
- Web / Desktop 依赖以各自应用目录内的 npm 配置为准。
- 不新增平行依赖入口，除非后续任务明确要求拆分运行依赖、开发依赖或平台依赖。

## Secrets 与本地产物

- `.env`、`.env.*`、本地数据库、日志、运行结果和根目录报告默认不应提交。
- `logs/`、`runs/` 和根目录 `reports/` 用于本地生成物。
- `docs/reports/` 和 `docs/runbooks/` 用于可入库的人工整理材料。
