# 项目路线图

本文档记录仓库的长期方向、阶段目标和合入门槛。更细的操作队列放在 `docs/TASKS.md`，已发生的会话和验证证据放在 `docs/SESSION_LOG.md`。

## North Star

构建一个可长期运行、可审计、可恢复上下文的股票智能分析系统，覆盖 A 股、港股、美股，稳定完成数据抓取、技术分析、新闻检索、LLM 分析、报告生成和多渠道通知。

## 当前阶段

项目已经不是初始化原型，而是包含后端服务、Web 工作台、桌面端、CI、Docker、通知渠道、选股、回测、任务队列和报告历史的成熟工程。当前路线图优先级是稳定性、兼容性、可观测性和文档记忆，而不是大规模重构。

## Milestones

| Milestone | State | Goal | Exit Gate |
| --- | --- | --- | --- |
| M0 持久项目记忆 | Done | 补齐路线图、任务、决策、会话日志、环境说明和本地 runbook | 新增记忆文档可支撑后续 Codex 会话冷启动 |
| M1 数据源与分析链路稳态 | Doing | 强化 A/HK/US 行情、新闻、基本面和 fallback 的 fail-open 语义 | 单一数据源失败不拖垮主流程，报告中来源和降级原因可追踪 |
| M2 API / Web / Desktop 契约收口 | Doing | 保持接口、Schema、认证、任务状态和报告载荷在多客户端间兼容 | 新字段默认兼容，破坏性变更有迁移说明和验证证据 |
| M3 报告与通知可靠性 | Planned | 稳定 Markdown/API/Web/Bot/邮件/IM 渠道输出，减少占位和误导性结论 | 报告结构、Prompt、通知模板和历史消费方保持一致 |
| M4 发布与运行可恢复 | Planned | 收敛 Docker、GitHub Actions、桌面打包、调度任务和回滚说明 | 发布路径有明确触发条件、产物位置、验证命令和回滚方式 |

## Gates

- 配置变更必须保持“不配置也可运行，配置后增强能力”的默认语义。
- 数据源、新闻源、通知渠道和 LLM 调用默认 fail-open，除非需求明确要求 fail-fast。
- API、Schema、认证、任务队列和报告载荷变更必须评估 Web 与 Desktop 兼容性。
- 用户可见能力、CLI/API 行为、部署方式、通知方式或报告结构变化必须同步更新文档与 `docs/CHANGELOG.md`。
- 新增配置项必须同步更新 `.env.example` 和相关文档。
- 非当前任务直接需要的重构、抽象和基础设施迁移默认不做。

## Execution Rhythm

每次工作会话优先按以下顺序推进：

1. 读取 `AGENTS.md`、`docs/ROADMAP.md`、`docs/TASKS.md` 和当前任务相关文件。
2. 从 `docs/TASKS.md` 选择一个明确任务，确认 acceptance。
3. 做最小必要改动，避免跨边界顺手重构。
4. 如执行了验证命令，将命令和结果写入 `docs/SESSION_LOG.md`。
5. 如改变用户可见行为或文档契约，同步更新 `docs/CHANGELOG.md`。
