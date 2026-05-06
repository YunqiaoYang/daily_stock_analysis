# 任务队列

本文档记录可执行任务队列。任务完成后应把关键动作和验证证据补到 `docs/SESSION_LOG.md`。

## Active Queue

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| T-021 | Done | M6 Gate 0 | 交易逻辑硬约束收口：算法信号权威 + v2 回测默认 + 凯利输入修正 | LLM 输出被代码级对齐算法信号，默认学习/仓位路径使用 v2，凯利输入来自盈利/亏损分布而非总体均值 |
| T-022 | Todo | M6 Gate 1 | 样本外回测对比：CLI + 数据覆盖审计 + 滚动窗口显著性检验 | CLI 先行，覆盖审计可解释，两个 Track 使用同一价格序列，统计功效不足时不得输出确定性胜出结论 |
| T-023 | Todo | M6 Gate 2 | 决策核输入与组合风险监测：资金流/板块情绪进入 SignalEngine，组合风险进入回测观测 | 资金流/板块情绪不只进 prompt，组合风险指标进入监测报告，阶段化指标可在会话日志中追踪 |

## Backlog

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| B-002 | Todo | M2 | 记录后台任务队列持久化语义 | 服务重启、任务失败、SSE 重连和结果补拉的行为有稳定说明 |
| B-003 | Todo | M3 | 记录 Prompt 变更审查规则 | 修改报告 Prompt 时能追踪上游输入、下游消费方和最新完整 Prompt |
| B-004 | Todo | M4 | 补充本地 artifact 清理规则 | `logs/`、`runs/`、`reports/`、数据库和构建产物的保留与清理规则明确 |
| B-005 | Todo | M7 | 接入期权与做空数据 | 隐含波动率、Put/Call Skew、Gamma Exposure、融券余额/做空比率进入分析视野，数据源失败时降级不阻断 |
| B-006 | Todo | M7 | 分市场差异化分析框架 | A 股侧重资金流+筹码+政策、美股侧重动量+机构持仓+VIX、港股考虑夹层属性，不同市场用不同的规则权重和 prompt 模板 |
| B-007 | Todo | M7 | 分钟级微观结构数据接入 | 可选接入分钟/Tick 级数据，支持量价关系微观分析、主力吸筹/出货痕迹检测，默认关闭不影响现有流程 |
| B-008 | Todo | M7 | 组合层风险预算与资金曲线回测 | 仓位、现金占用、重叠交易、相关性、VaR/CVaR、最大回撤进入组合级资金曲线，不再只统计单笔信号 |
| B-009 | Todo | M7 | 宏观因子暴露接入 | 利率、汇率、商品、指数/行业 beta 等宏观因子进入分析视野，并按市场差异决定是否参与 SignalEngine 评分 |

## 状态约定

- `Todo`: 尚未开始。
- `Doing`: 当前正在推进。
- `Blocked`: 被外部依赖、设计确认或验证环境阻塞。
- `Done`: 已完成，且 acceptance 已满足或限制已记录。
- `Superseded`: 被后续任务吸收或替代。

---

## M6 Gate 规则

M6 的目标不是继续堆指标，而是验证 `docs/architecture-critique.md` 中的核心批评是否被真实改善。后续任务按 Gate 推进：

1. **Gate 0：硬约束先落地。** 先让算法信号在代码层成为权威结果，确保 v2 P&L 回测成为默认学习依据，并修正凯利输入。
2. **Gate 1：样本外验证先 CLI。** 先做可复现 CLI、覆盖审计、滚动窗口和统计检验；API 产品化与参数 sweep 后置。
3. **Gate 2：只承认可被算法消费的信号增强。** 资金流、板块情绪、组合风险若只进 prompt，只能算解释增强；进入 SignalEngine 或回测监测后才算决策链改善。
4. **Gate 3：监测指标必须写入会话证据。** 执行 Gate 任务后，将关键指标、命令和限制补到 `docs/SESSION_LOG.md`。

### 阶段化监测目标

| Gate | 监测目标 | 最低记录项 | Go / No-Go 口径 |
| --- | --- | --- | --- |
| G0 硬约束 | LLM 与算法冲突率、v2 回测占比、凯利样本覆盖 | `algorithm_conflict_count`、`backtest_engine_v2_rate`、`kelly_sample_count`、`kelly_avg_win_pct/avg_loss_pct` | 冲突必须被覆盖或记录为 override；新增学习/仓位路径不得默认使用 v1；凯利不得使用总体均值代替平均盈利 |
| G1 样本外 | 可比样本覆盖率、untestable/error 比例、窗口数量、统计功效 | `comparable_samples`、`completed_rate_pct`、`untestable_rate_pct`、`error_rate_pct`、`window_count`、`p_value`、`power_status` | 样本不足时只能输出 `insufficient_power`；不得声称 Track B 显著优于 Track A |
| G2 决策核 | 资金流/板块情绪进入算法规则的命中率与缺失率 | `capital_flow_available_rate`、`sector_sentiment_available_rate`、`rule_hit_breakdown`、`fallback_rate` | 只注入 prompt 不算达成；必须有 SignalEngine 输入、规则权重或回测监测字段 |
| G3 运行观测 | 按周或按批次记录真实运行质量 | 样本数、信号来源分布、override 表现、数据源失败分布、收益/回撤摘要 | 连续两次观测未达样本或可用性要求时，优先修数据与验证，不继续扩功能 |

---

## T-021: Gate 0 — 交易逻辑硬约束收口

| 属性 | 值 |
|------|-----|
| ID | T-021 |
| State | Done |
| Milestone | M6 |
| Task | 在 T-022 样本外验证前，先修正当前 M6 改动里的硬约束缺口 |
| Depends On | T-016（P&L 回测）, T-017（SignalEngine）, T-019（PositionSizer） |
| Est. Files | 修改 4-8 个，补充 3-5 个测试 |

**要解决的问题：** 当前改动方向正确，但仍存在三类会让 critique 继续成立的缺口：

- LLM 约束主要写在 prompt 中，解析和输出阶段还没有强制与 `algorithm_signal` 对齐。
- `BACKTEST_ENGINE_VERSION` 默认仍可能是 `v1`，学习/仓位路径会继续读取方向正确率类指标。
- 凯利输入不能使用总体平均收益代替平均盈利，也不能在缺少平均亏损时给出看似精确的仓位。

**非目标：**

- 不新增 `/backtest/compare` API。
- 不做参数 `--sweep`。
- 不引入期权、分钟级或宏观数据。

**实现步骤：**

1. **算法信号运行时权威**
   - 在 LLM JSON 解析后增加代码级对齐层：
     - `algorithm_signal.direction == "long"` 时，`operation_advice` / `decision_type` / `trend_prediction` / `sniper_points` 必须与算法方向兼容。
     - `algorithm_signal.direction == "cash"` 时，LLM 不得输出买入/加仓类主建议；如输出冲突，保留 `llm_override` 证据并将主结果收敛到算法方向。
     - `sniper_points.ideal_buy`、`stop_loss`、`take_profit`、`position_strategy.suggested_position` 优先使用算法/PositionSizer 值。
   - 新增测试：构造 LLM 返回与算法相反的 JSON，验证最终 `AnalysisResult` 不被 LLM 推翻。

2. **v2 回测默认与学习口径**
   - 默认学习、仓位输入和新回测路径使用 `engine_version="v2"`。
   - 若保留 v1，仅作为显式 legacy 查询/兼容展示；不得作为新策略学习或凯利默认输入。
   - 同步 `.env.example`、配置文档和测试，明确旧结果不会被静默混入 v2 统计。

3. **凯利输入修正**
   - `compute_summary_v2()` 输出 `avg_win_pct`、`avg_loss_pct`、`profit_factor`、`completed_count`、`untestable_count` 等字段。
   - `PositionSizer.resolve_kelly_inputs()` 只使用平均盈利/平均亏损；样本不足时按冷启动配置平滑，不得把 `avg_net_return_pct` 当作 `avg_win_pct`。
   - 新增肥尾亏损用例，验证高胜率但平均亏损过大时仓位不会被系统性高估。

4. **T-022 前置审计钩子**
   - 为样本外对比准备可复用的数据覆盖审计函数或脚本入口，至少能输出：
     - 历史分析记录数
     - 可解析 LLM 信号数
     - 可重建算法信号数
     - 可用价格序列数
     - v1/v2 结果混用风险

**Acceptance：**

- LLM 反向输出不能覆盖 `algorithm_signal` 的方向、入场、止损、仓位。
- 默认新回测/学习路径使用 v2；v1 只能显式 legacy 查询或兼容展示。
- 凯利输入来自 `avg_win_pct` / `avg_loss_pct`，并有样本不足与肥尾亏损测试。
- `docs/SESSION_LOG.md` 记录 G0 监测指标：冲突处理、v2 占比、凯利样本覆盖。
- `docs/CHANGELOG.md` 更新 `[Unreleased]` 扁平条目。

**建议验证：**

```bash
python -m pytest tests/test_backtest_service.py tests/test_position_sizer.py tests/test_analyzer_news_prompt.py tests/test_main_runtime_flags.py
python -m py_compile src/analyzer.py src/core/pipeline.py src/core/backtest_engine.py src/services/backtest_service.py src/services/position_sizer.py src/config.py
```

---

## T-022: Gate 1 — 样本外回测对比：CLI + 数据覆盖审计 + 滚动窗口

| 属性 | 值 |
|------|-----|
| ID | T-022 |
| State | Todo |
| Milestone | M6 |
| Task | 在硬约束修正后的 v2 回测框架下执行严格样本外对比，吸收原 T-015/T-021 样本外验证目标 |
| Depends On | T-021（硬约束与 v2 默认已落地） |
| Est. Files | 新建 1-2 个，修改 1-3 个 |

**要解决的问题：** 原 T-015 计划用有缺陷的回测框架做新旧对比，结果不可信。T-022 必须先回答“历史数据是否足以公平比较”，再回答“新 SignalEngine 是否优于旧 LLM 决策”。

**实施顺序：先 CLI 和审计，后 API；先验证，后产品化。**

**实现步骤：**

1. **新建 `scripts/backtest_compare_v2.py`**
   - 命令行工具：
     ```bash
     python scripts/backtest_compare_v2.py \
       --start 2024-01-01 --end 2025-06-30 \
       --train-months 6 --test-months 3 \
       --stocks 600519,000858,hk00700,AAPL,NVDA \
       --runs 5
     ```
   - `--audit-only`：只输出数据覆盖，不执行显著性结论。
   - **滚动窗口方法学（Walk-Forward Analysis）**：
     - 训练窗口：6 个月的历史分析数据
     - 测试窗口：紧接着的 3 个月
     - 窗口滑动：每次滑动 3 个月（测试窗口变为下一轮训练窗口的一部分）
     - 共 N 轮，每轮独立统计
   - **双轨对比**：
     - Track A（旧逻辑）：SignalEngine 关闭 + 旧 prompt（LLM 决策模式），用新 P&L 引擎回测
     - Track B（新逻辑）：SignalEngine 开启 + 新 prompt（算法决策 + LLM 解释）
     - 对比指标：净收益率、胜率、profit factor、expectancy、夏普比率、最大回撤
   - **仅对比历史分析记录**：不需要重新跑 LLM（成本高 + 不可复现），使用已存储在 DB 中的历史分析记录
     - Track A 信号从历史 `raw_result` 中的 `operation_advice` 提取（LLM 决策）
     - Track B 信号用 `SignalEngine.generate_signal()` 在相同日期的技术数据上重新计算（算法决策）
     - 两者使用**完全相同的价格序列**做回测（T-016 的 `TradeSimulator`）
     - 如果历史记录已持久化 `algorithm_signal`，优先使用当时持久化信号；若用当前 SignalEngine 重算，报告必须标注 `rule_replay`，避免把规则漂移伪装成历史表现。
   - 输出格式：
     ```
     ========================================
     样本外回测对比报告
     回测区间：2024-01-01 ~ 2025-06-30
     训练窗口：6 个月 | 测试窗口：3 个月
     总轮次：5 | 标的数：5
     ========================================
     
     Track A (LLM 决策模式)           Track B (SignalEngine 算法模式)
     ─────────────────────            ─────────────────────
     净累计收益：   +12.3%             净累计收益：   +18.7%
     胜率：         58.2%              胜率：         62.1%
     Profit Factor: 1.42               Profit Factor: 1.68
     Expectancy:    +0.85%             Expectancy:    +1.23%
     夏普比率：     0.92               夏普比率：     1.31
     最大回撤：     −15.4%             最大回撤：     −11.2%
     平均单笔费用： 0.09%              平均单笔费用： 0.08%
     
     统计显著性：Welch's t-test p-value = 0.032 (*)
     结论：Track B (SignalEngine) 在 95% 置信水平上显著优于 Track A
     
     分信号来源统计：
     - algorithm 信号：胜率 68%, PF 1.85, 占比 72%
     - llm 信号：胜率 42%, PF 0.78, 占比 8%
     - hybrid 信号：胜率 55%, PF 1.20, 占比 20%
     - llm_override：被 override 的 algorithm 信号胜率 38%, PF 0.61
       → LLM override 倾向降低信号质量，建议收紧 override 权限
     ```

2. **数据覆盖审计**
   - 输出并写入 JSON：
     - `total_analysis_records`
     - `llm_signal_records`
     - `algorithm_signal_records`
     - `rule_replay_records`
     - `price_series_available_records`
     - `track_a_completed`
     - `track_b_completed`
     - `untestable_rate_pct`
     - `error_rate_pct`
   - 若任一 Track 完成样本 < 30 或滚动窗口 < 3，报告结论必须标注 `insufficient_power`。

3. **统计检验模块**
   - `scripts/backtest_compare_v2.py` 内嵌轻量统计检验：
     - **Welch's t-test**：比较 Track A vs Track B 的每轮净收益率是否有显著差异
     - **Binomial test**：比较两轨的盈利/亏损分类是否显著不同
     - **Bootstrap CI**：对 profit factor 计算 95% bootstrap 置信区间（N=1000），避免单一异常值误导
   - 输出 `p_value`, `significant` (bool), `confidence_level` (90%/95%/99%), `power_status`
   - `p_value` 非 NaN 不等于“有结论”；样本不足时只能给观测性结论。

4. **信号来源归因分析**
   - `scripts/backtest_compare_v2.py` 增加 `signal_source` 维度分组统计
   - 输出每种 signal_source 的独立表现
   - **如果 `llm_override` 组表现系统性地差于 `algorithm` 组**，输出警告建议收紧 override 机制
   - 如果当前存储模型无法一等公民区分 `llm_override`，先输出 `override_tracking_missing`，不得伪造归因。

5. **测试文件**
   - `tests/test_backtest_compare.py`：
     - 用 mock 数据测试滚动窗口切分逻辑（验证训练/测试窗口无重叠）
     - 测试覆盖审计：验证样本不足时输出 `insufficient_power`
     - 测试统计检验函数：给定两组已知差异的收益率序列，验证 p-value 合理
     - 测试 signal_source 分组统计：验证每组样本数之和等于总样本数

6. **后置产品化（Gate 1 通过后再做）**
   - 修改 `src/services/backtest_service.py`
   - 新增 `run_comparison_backtest()` 方法：
     - 接受 `start_date`, `end_date`, `train_months`, `test_months`, `codes`
     - 内部调用 `scripts/backtest_compare_v2.py` 的逻辑
   - 新增 API 端点 `POST /api/v1/backtest/compare` 暴露对比功能

7. **超参敏感性分析（可选，默认关闭；Gate 1 通过后再做）**
   - `--sweep` 参数：对 SignalEngine 的关键规则权重做 grid search
   - 每个参数组合跑一轮简化回测（仅 2 轮窗口）
   - 输出 top 5 参数组合的 profit factor
   - 不做自动调参（避免过拟合），仅供人工参考

**Acceptance：**
- 滚动窗口的测试窗口之间无数据重叠（确保样本独立性）
- 对至少 5 只股票、2 轮窗口跑一次 smoke 对比，两个 Track 都产出统计；若样本不足，明确标注 `insufficient_power`
- 要声明 Track B 显著优于 Track A，至少需要：每轨 completed 样本 >= 30、窗口数 >= 3、`completed_rate_pct` >= 60、`error_rate_pct` 可解释
- Welch's t-test 输出合理的 p-value（不硬性要求 p<0.05，但必须数值合理非 NaN）
- Track B 的 `net_return` 扣除了 T-016 定义的完整交易费用
- `signal_source` 分组统计中 algorithm + llm + hybrid 的样本数之和等于总样本数
- 如果 `llm_override` 表现差于 `algorithm`，输出中明确标注警告
- `--sweep` 和 API 端点不是 Gate 1 首次通过的前置条件；若实现，必须在报告中标注过拟合风险

**建议验证：**

```bash
python -m pytest tests/test_backtest_compare.py tests/test_backtest_service.py tests/test_pnl_simulator.py tests/test_signal_engine.py
python scripts/backtest_compare_v2.py --audit-only --stocks 600519,AAPL --start 2024-01-01 --end 2025-06-30
```

---

## T-023: Gate 2 — 决策核输入与组合风险监测

| 属性 | 值 |
|------|-----|
| ID | T-023 |
| State | Todo |
| Milestone | M6 |
| Task | 将当前只进 prompt 的资金流/板块情绪纳入 SignalEngine 或回测监测，并补组合风险观测 |
| Depends On | T-021（硬约束）, T-022（样本外验证 CLI 可运行） |
| Est. Files | 修改 4-8 个，补充 3-5 个测试 |

**要解决的问题：** 当前 `capital_flow`、`sector_sentiment` 和部分连续情绪指标主要用于 LLM 解释，不参与算法信号。若不进入 `SignalContext`、规则权重或回测监测，只能算报告素材，不能算决策质量改善。

**实现步骤：**

1. **SignalContext 扩展**
   - 将 `capital_flow`、`sector_sentiment`、连续情绪分位数作为可选输入接入 `SignalContext`。
   - 数据缺失时保持 fail-open，规则不触发但记录 `fallback_rate`。

2. **规则与配置**
   - 在 `strategies/analysis_config.yaml` 中增加可开关规则，例如：
     - `CAPITAL_FLOW_INFLOW`
     - `CAPITAL_FLOW_OUTFLOW`
     - `SECTOR_LEADING_CONFIRMATION`
     - `SECTOR_ROTATING_OUT_RISK`
     - `SENTIMENT_PERCENTILE_EXTREME`
   - 权重按市场可覆盖，避免 A/HK/US 共用同一套无差异阈值。

3. **组合风险观测**
   - 先做监测，不急于自动调整仓位：
     - 同板块集中度
     - 持仓相关性可用性
     - 仓位建议与当前持仓冲突
     - 重叠交易/现金占用风险（如数据不足，输出 `not_available`）
   - 回测报告中明确区分“单笔信号统计”和“组合资金曲线未完成”。

4. **阶段监测输出**
   - 在样本外对比报告中新增：
     - `capital_flow_available_rate`
     - `sector_sentiment_available_rate`
     - `new_rule_hit_rate`
     - `rule_delta_vs_baseline`
     - `portfolio_risk_observation_available`

**Acceptance：**

- 资金流/板块情绪至少有一组规则进入 SignalEngine，并可通过配置关闭。
- prompt 中宣称会影响交易判断的数据，必须能在算法输入、规则触发或监测报告中找到对应证据。
- 组合风险至少进入观测输出；若尚未用于仓位调整，报告必须明确写出限制。
- 新规则数据源失败不阻断主流程，且失败率进入监测输出。
- 若样本外对比显示新规则无改善或覆盖率过低，优先保留为 disabled 或观测项，不默认提高权重。

---

## 架构 Critique 残余差距

以下问题在 `docs/architecture-critique.md` 中被指出。当前 M6 改动已经改善工程形态，但仍需通过 Gate 0/1/2 证明其不是 prompt 层或指标展示层的表面改善。

### 运行时权威未完全代码化（Critique 第三条）

Prompt 已要求 LLM 做解说员，但只写 prompt 不够。必须在解析、持久化、报告和回测链路中用代码保证：
- `algorithm_signal` 是主交易方向、入场、止损、仓位的权威来源
- LLM 只能补充解释或提交 `llm_override`
- 冲突输出要被收敛、标注并纳入后续回测归因
- 对应 T-021

### 指标体系的根本矛盾（Critique 第四条）

所有技术指标（ADX/OBV/Ichimoku/形态识别）都是**滞后指标**——杯柄形态需要 7-15 周才能确认，ADX 确立趋势时趋势已经走了一大段。这是经典技术分析的天花板，不是工程问题。可能的突破方向：
- **期权市场定价信息**：隐含波动率、Put/Call Skew、Gamma Exposure 是领先指标，反映市场对未来波动的定价
- **做空数据**：融券余额变化、做空比率反映市场分歧
- **机构持仓变化**：13F 季度报告、基金持仓变动反映聪明钱方向
- 以上对应 Backlog B-005

### 资金流/板块情绪仍偏解释层（Critique 第四/五/六条）

当前资金流、板块情绪、连续情绪分位数如果只注入 prompt，只能改善报告解释，不等于改善算法决策。需要进入 `SignalContext`、SignalEngine 规则或样本外监测，才能声称改善信号质量。对应 T-023。

### 分市场差异化（Critique 第四条）

A 股（政策市，高度博弈）、美股（机构主导，趋势性强）、港股（夹层市场）共用同一套 15 条规则的 SignalEngine。虽然 T-017 中有部分差异化（A 股用 MA、美股用 EMA+Ichimoku、港股不做空），但规则权重、信号阈值、prompt 模板结构基本相同。对应 Backlog B-006。

### 数据深度（Critique 第六条）

10+ 数据源的覆盖广度值得认可，但都在同一维度（日线 OHLCV）。缺少分钟级/Tick 级数据的微观结构分析能力。对应 Backlog B-007。

### 组合层风险管理不足（Critique 第七条）

凯利仓位和 ATR 止损只解决单票层面。组合层还缺少资金曲线、现金占用、重叠交易、相关性、VaR/CVaR 和最大回撤预算。T-023 先做观测，完整组合级模型对应 Backlog B-008。

### 宏观因子暴露缺口（Critique 第四/六条）

当前技术指标、资金流和情绪仍未覆盖利率、汇率、商品、指数/行业 beta 等系统性风险来源。对应 Backlog B-009。
