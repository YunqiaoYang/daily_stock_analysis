# 决策记录

本文档记录可追溯的仓库级决策。新增条目应包含日期、决策、原因和影响。

## 2026-04-27 - D-0001 - 采用仓库内持久项目记忆

Decision:
使用 `docs/ROADMAP.md`、`docs/TASKS.md`、`docs/DECISIONS.md`、`docs/SESSION_LOG.md`、`docs/env_setup.md` 和 `docs/local_runbook.md` 作为长期会话记忆。

Reason:
项目已经包含后端、API、Web、桌面端、CI、Docker、通知和报告链路，单靠聊天上下文无法稳定承载路线图、任务状态、决策和验证证据。

Implications:
后续跨会话工作应先读取这些文档，并在完成关键任务或验证后更新 `docs/SESSION_LOG.md`。路线图和任务队列不替代 issue 或 PR，但提供 repo-local 的冷启动上下文。

## 2026-04-27 - D-0002 - `AGENTS.md` 仍是 AI 协作规则唯一真源

Decision:
新增项目记忆文档只记录方向、任务、决策、环境和运行手册，不新增第二套 AI 协作规则。

Reason:
仓库已有明确规则：`AGENTS.md` 是唯一真源，`CLAUDE.md`、Copilot 指令和 skill 文档都应服从它。

Implications:
如果未来修改 AI 协作治理资产，应按 `AGENTS.md` 执行对应检查。项目记忆文档中的流程描述不得与 `AGENTS.md` 冲突。

## 2026-04-27 - D-0003 - 不新增平行配置和依赖目录

Decision:
本次不创建 `config/` 或 `requirements/` 目录，也不迁移现有依赖入口。

Reason:
当前仓库已经有 `.env.example`、`requirements.txt`、`pyproject.toml`、`apps/dsa-web/`、`apps/dsa-desktop/` 和现有脚本。强行新增平行目录会增加维护分叉。

Implications:
环境说明应引用现有入口。只有当后续任务明确需要拆分配置模板或依赖集时，再设计迁移方案并同步文档。

## 2026-04-27 - D-0004 - 生成物目录默认忽略，只追踪占位文件

Decision:
`logs/`、`runs/` 和根目录 `reports/` 继续作为本地产物目录处理；`docs/reports/` 和 `docs/runbooks/` 用于可入库的人工整理材料。

Reason:
长期项目会产生日志、报告、运行结果和临时产物。默认忽略生成物可以减少误提交，同时 `.gitkeep` 保留必要目录结构。

Implications:
需要入库的报告摘要、复盘材料或操作手册应放在 `docs/reports/` 或 `docs/runbooks/`，不要放入根目录生成物目录。
