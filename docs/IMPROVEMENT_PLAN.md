# DSA 改进计划 — 后 P0-P4 阶段

> 创建：2026-05-15
> 配套阅读：`docs/architecture-critique.md`、`.wolf/GOAL.md`、`.wolf/memory.md`、`.wolf/cerebrum.md`
> 关联前置工作：commit 13ebea3..6332840 (P0-P4 + T-018/T-020 端到端)

## 背景与判断依据

P0-P4 落地后 GOAL.md 五条北极星全部 code-enforced，但**真实信号质量没有改善**：

- LLM Track A 样本期净累收 -120.74%、最大回撤 149.64%、夏普 -0.06（v2 真实 P&L）
- SignalEngine Track B 在 replay 路径全部产出 cash 信号（3940/3981 条），不亏不赚但也没价值
- v1 关键词正确率 65%+ 是幻觉，已用 regression-lock 隔离

**结论**：架构已 ready，但**没有改善 SignalEngine 实际触发率和决策质量，所有 P2/P3/P4 的精巧机制都是为空气服务**。

## 总体策略

按 ROI 排序，**前 5 项是核心**，做完会从根本上改变系统的真实表现；后续项是工程债与维护性，可分批解决。

---

## 阶段 Q0：SignalEngine 规则诊断 + 权重校准（最优先）

### 目标
让 SignalEngine 在 production 路径上能产出非全 cash 的信号，且 long 信号的真实 P&L 显著优于 cash 基线。

### 完成判据
1. 至少一个市场（cn/hk/us）的 SignalEngine long 信号触发率 ≥ 5%
2. 触发 long 信号的 v2 P&L 平均胜率 ≥ 55%，profit factor ≥ 1.2
3. 所有规则的 weight 来自 v2 数据校准而不是拍脑袋的常数
4. `BOLLINGER_OVERSOLD` / `BOLLINGER_OVERBOUGHT` 同时触发的 bug 修复
5. 配置 `long_threshold` 下沉到 `market_profile.{cn,hk,us}.long_threshold`，不同市场不同阈值

### 任务拆解
- **Q0.1**：写 `scripts/signal_rule_diagnostics.py`——统计每条规则的真实 winners / losers 分布、单规则 P&L、规则两两共触发频率
- **Q0.2**：修复 BOLLINGER 互斥 bug——同一记录最多触发一条 BOLLINGER 规则（按价格位置选择）
- **Q0.3**：修复其它互斥规则对（如 KDJ_OVERSOLD vs KDJ_OVERBOUGHT、MA_BULLISH vs MA_BEARISH）
- **Q0.4**：基于 Q0.1 输出校准 weight，落到 yaml；保留前后对比表
- **Q0.5**：`long_threshold` 下沉到 market_profile，三市场各自校准
- **Q0.6**：重跑 forward live + replay 验证触发率与 P&L
- **Q0.7**：写 commit + 用 `--enforce-northstar` 跑 baseline 报告

### 风险与边界
- 不动 SignalContext 字段（schema-additive 硬约束）
- 不动 OverrideGate / Kelly 路径
- weight 校准必须基于 v2 数据，禁用 v1（北极星 #4）

---

## 阶段 Q1：Portfolio-level backtest harness

### 目标
让 P4 的 Kelly + Correlation + VaR/CVaR 工具方法有真实的调用方，能验证组合层面的最大回撤和夏普。

### 完成判据
1. 新建 `scripts/backtest_portfolio_v3.py`，输入 ranked signals + 资金分配规则，输出组合层面 sharpe / max_dd / VaR-95
2. 集成 Kelly fraction 仓位计算
3. 集成 VaR-constrained 组合权重（VaR 超阈值时降仓）
4. 支持三市场分项报告（cn/hk/us 独立组合）
5. 至少一个市场的组合最大回撤 ≤ 25%，组合夏普不低于单标的夏普

### 任务拆解
- **Q1.1**：定义 `PortfolioBacktestConfig` dataclass（资金、最大仓位、VaR 阈值、相关性约束）
- **Q1.2**：实现 `scripts/backtest_portfolio_v3.py`：日级模拟，按 signal confidence 排序，Kelly 仓位，相关性矩阵约束（避免高相关持仓堆积）
- **Q1.3**：VaR/CVaR 约束应用——当组合 VaR-95 超阈值时按比例降仓
- **Q1.4**：单元测试覆盖：合成多标的回报场景，验证仓位约束生效
- **Q1.5**：CI 加 nightly job 调用 v3 harness，结果落 `metrics/` 持久化

### 风险与边界
- 不动 PositionSizer 现有 API（追加调用方）
- 不动单标的 backtest_compare_v2 行为

---

## 阶段 Q2：基本面 / 消息面真实 provider 接入

### 目标
让 P2 的 FundamentalSignalService / NewsSignalService 在 production 不再返回空信号。

### 完成判据
1. `AkshareFundamentalProvider` 拉 PE / PB / ROE / 毛利率 / EPS surprise，FundamentalSignal.is_available = True
2. `YFinanceFundamentalProvider` 美股版本
3. valuation_zscore 基于 ≥ 1 年滚动历史计算（不是当日值）
4. provider 失败 fallback：akshare→tushare→yfinance 降级链
5. 至少 50% 的 production 分析记录拿到非空 FundamentalSignal
6. News provider 用 placeholder（占位 None 输出），不阻塞主流程；真实接入留给 Q3

### 任务拆解
- **Q2.1**：定义 FundamentalProvider Protocol（fetch 方法签名 + 异常契约）
- **Q2.2**：实现 `AkshareFundamentalProvider`：拉 A 股财务指标，缓存 24h
- **Q2.3**：实现 `YFinanceFundamentalProvider`：拉美股 + 港股财务指标
- **Q2.4**：valuation_zscore 计算——需要历史 PE 分布，加 `data/fundamental_history.db` 持久化
- **Q2.5**：pipeline 接入 FundamentalSignalService 注入 SignalContext
- **Q2.6**：集成测试 + production smoke test：跑一天分析，验证字段填充率
- **Q2.7**：写 News provider 接口骨架（不实现真实数据源），为 Q3 铺路

### 风险与边界
- provider 失败必须 fail-open，主分析流程不阻断
- 财报数据有滞后（季报最多滞后 60 天），revision_momentum 字段如果数据不足必须返回 None

---

## 阶段 Q3：Production 数据持久化与 Kelly 数据闭环

### 目标
让 v2 BacktestResult 表真正积累数据，让 Kelly inputs 从 cold-start defaults 切换到真实历史数据。

### 完成判据
1. 每日定时任务跑 forward replay，algorithm_signal 持续积累
2. 每日定时任务跑 v2 backtest 并写 `BacktestResult` 表（当前 backtest_compare_v2 只输出报告，不持久化）
3. Kelly inputs 在样本 ≥ min_samples 后能从真实数据计算，不再 cold-start
4. 加 `scripts/metrics_dashboard.py` 显示 algorithm_signal 数量、v2 backtest 完成率、override 频率、provider 可用率的趋势图

### 任务拆解
- **Q3.1**：抽取 backtest_compare_v2 的 evaluate 逻辑到 `src/services/backtest_persistence_service.py`，能写 BacktestResult / BacktestSummary
- **Q3.2**：写 `scripts/daily_backtest_persistence.py`，CI nightly job 调用
- **Q3.3**：metrics_dashboard.py 输出 4 个核心指标趋势：algo_signal 数、long 触发率、Kelly inputs 切换率、provider 成功率
- **Q3.4**：写一个简单的 staleness check——超过 N 天没新 algorithm_signal 数据触发告警

### 风险与边界
- 不动现有 BacktestService API
- nightly job 失败不阻断 PR / 主流程

---

## 阶段 Q4：工程债清理

### 目标
让代码库可持续维护，新人能 onboard。

### 完成判据
1. `src/analyzer.py` 拆分为 ≤ 5 个 ≤ 800 行的子模块
2. 配置入口审计脚本完成，无「读但未定义」/「定义但未读」漂移
3. notification.py 每个 channel 独立 try/except，channel 失败率纳入 metrics
4. CI 加 `--enforce-northstar` 调用作为 nightly soft-gate

### 任务拆解
- **Q4.1**：先扩 analyzer 模块的单元测试覆盖（覆盖率 ≥ 70%）
- **Q4.2**：拆分 `src/analyzer.py` → `src/analyzer/{prompts,parser,alignment,result}.py`，保留 backward import shim
- **Q4.3**：写 `scripts/config_audit.py`，列出配置漂移
- **Q4.4**：审计 + 修 `src/notification.py` 的 per-channel 隔离
- **Q4.5**：CI nightly job 加 `--enforce-northstar`，exit 非零时开 issue

### 风险与边界
- analyzer 拆分前必须先有测试，否则容易引入回归
- backward import shim 保留至少 1 个版本周期

---

## 阶段 Q5：实盘对接评估（探索性，可选）

非默认范围。等 Q0-Q4 完成且至少一个市场实现 GOAL.md 北极星 #1 数值目标后，再讨论是否对接券商 API。涉及完全不同的安全/合规复杂度（资金权限、自动下单、风险熔断），需要单独立项与对应的运维流程。

---

## 执行硬约束

继承 CLAUDE.md 第 7 节 M5/M6 约束（保留 .wolf/GOAL.md 的全部硬约束）：

- 字段追加不删改
- v2 回测优先
- fail-open 不阻断主流程
- Prompt 改动附完整 diff
- `git commit` 前必须问用户确认
- 每个最小可验证改动后必须跑 `scripts/backtest_compare_v2.py`，结果写入 `.wolf/memory.md`
- 可复用规律写入 `.wolf/cerebrum.md`

## 完成总判据

按 Q0 → Q1 → Q2 → Q3 → Q4 顺序，每个阶段完成判据满足前禁止进入下一阶段。Q5 是可选探索性阶段。

完成总条件 = Q0-Q4 五个阶段的完成判据全部满足 + GOAL.md 五条北极星里的 #1（数值目标）在至少一个市场达成（sharpe ≥ 1.0, max_dd ≤ 25%）。
