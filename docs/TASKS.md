# 任务队列

本文档记录可执行任务队列。任务完成后应把关键动作和验证证据补到 `docs/SESSION_LOG.md`。

## Active Queue

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| T-000 | Done | M0 | 初始化持久项目记忆文档 | `docs/ROADMAP.md`、`docs/TASKS.md`、`docs/DECISIONS.md`、`docs/SESSION_LOG.md`、`docs/env_setup.md`、`docs/local_runbook.md` 存在并贴合当前仓库 |
| T-001 | Done | M1 | 梳理数据源 fallback 与异常文案 | A/HK/US 主要数据源优先级、失败降级、超时和用户可见提示已记录到 `docs/data-source-fallback.md` |
| T-002 | Done | M2 | 建立 API / Web / Desktop 联动检查清单 | 涉及认证、任务队列、报告载荷和历史接口的改动能按清单评估兼容性 |
| T-003 | Done | M3 | 收敛报告结构与通知消费方契约 | Markdown、API 历史、Web 抽屉、Bot 和通知模板的字段依赖被记录 |
| T-004 | Todo | M4 | 梳理发布、Docker、桌面打包和日常任务 runbook | CI、Docker、Release、桌面端构建和回滚路径有对应说明 |
| T-005 | Todo | M2 | 修复首页日志栏点击后完整日志页长期停留在“正在读取 Markdown 报告...” | 点击任一日志文件后能进入完整日志页并稳定展示 Markdown 内容；读取中、空文件、读取失败分别有明确状态 |
| T-006 | Todo | M3 | 修复历史分析详情与完整报告数据缺失 | 历史分析右侧详情栏展示完整策略点位信息；点击“显示完整报告”后，除当前价、支撑位、压力位外，买入/止损/止盈/仓位/理由/具体分析等报告字段不再缺失 |
| T-007 | Todo | M2 | 优化首页日志文件、股票列表、可立刻操作三栏展示高度 | 三个栏目改为可折叠或固定高度内部滚动，不再因列表过长撑开首页；首页首屏能继续露出个股或报告具体内容 |

## Backlog

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| B-001 | Todo | M1 | 盘点外部依赖的网络验证边界 | 网络测试、离线测试、公共实例禁用策略和 rate limit 风险有区分 |
| B-002 | Todo | M2 | 记录后台任务队列持久化语义 | 服务重启、任务失败、SSE 重连和结果补拉的行为有稳定说明 |
| B-003 | Todo | M3 | 记录 Prompt 变更审查规则 | 修改报告 Prompt 时能追踪上游输入、下游消费方和最新完整 Prompt |
| B-004 | Todo | M4 | 补充本地 artifact 清理规则 | `logs/`、`runs/`、`reports/`、数据库和构建产物的保留与清理规则明确 |

## 状态约定

- `Todo`: 尚未开始。
- `Doing`: 当前正在推进。
- `Blocked`: 被外部依赖、设计确认或验证环境阻塞。
- `Done`: 已完成，且 acceptance 已满足或限制已记录。
