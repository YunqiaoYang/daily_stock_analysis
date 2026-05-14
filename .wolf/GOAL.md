# DSA 长期目标：信号质量重构

> 配套阅读：`docs/architecture-critique.md`、`CLAUDE.md` 第 7 节 M5/M6 硬约束
> 创建日期：2026-05-15

## 北极星（必须全部满足才算达成）

1. P&L v2 回测在 A 股 / 港股 / 美股**三个市场独立统计**，每个市场样本外年化夏普 ≥ 1.0、最大回撤 ≤ 25%
2. 样本切分使用时间序列前向验证（walk-forward），训练/测试不重叠，**不得使用未来数据**
3. LLM override 后的 P&L ≥ 纯算法基线 P&L（同一回测口径下），否则降级为只能解释、不能 override
4. v1 关键词方向正确率**只允许作为 legacy 展示**，不得进入凯利输入或新策略学习路径
5. 基本面/消息面信号通过 `SignalContext` 字段进入 `SignalEngine`，**不得仅注入 prompt**

## 阶段顺序（不可跳过、不可并行）

### P0 修复回测方法论（最优先，没有这个其他都白做）
- 消除前视偏差：回测窗口起点 = 分析发出时刻，不是分析日历日
- 消除幸存者偏差：`insufficient_data` / `error` 必须进入分母
- 完整 P&L 模拟：滑点 + 手续费 + 冲击成本
- 三市场独立统计，禁止混合
- **完成判据**：`scripts/backtest_compare_v2.py` 跑出三市场分项报告，结果可复现

### P1 LLM 降级为解说员
- `SignalEngine` 输出 = 主交易结论
- LLM 偏离算法买点 > ±3% 必须写入 `llm_override` 字段并附可查证理由
- `_parse_llm_output` 加运行时一致性校验
- **完成判据**：单元测试覆盖 LLM-vs-算法冲突场景，冲突时算法胜出可被验证

### P2 基本面 / 消息面进决策核
- 新增 `FundamentalSignalService`：valuation_zscore / earnings_surprise / revision_momentum / quality_score
- 新增 `NewsSignalService`：event_polarity / event_recency / catalyst_type（结构化输出，非原文）
- 字段追加进 `SignalContext`，不删改现有字段（CLAUDE.md "字段追加不删改"）
- **完成判据**：P0 回测脚本能消费这些新字段，且至少一个市场样本外夏普因此提升 ≥ 0.2

### P3 市场分层规则
- A 股：资金流 + 政策面 + 情绪面权重高
- 美股：盈利预期 + 动量 + VIX 权重高
- 港股：加权混合
- `strategies/analysis_config.yaml` 增加 `market_profile` 段
- **完成判据**：三市场分别命中各自规则集，回测分项报告可见差异

### P4 组合层风险
- 凯利仓位（平均盈利 / 平均亏损 / 胜率 / 样本数；样本不足走冷启动平滑）
- ATR 动态止损替代固定 3%
- 相关性矩阵 + VaR/CVaR 组合约束
- **完成判据**：回测加入仓位约束后，最大回撤显著下降且夏普不降

## 每轮迭代的硬约束（违反即回滚）

- 当前阶段未达成完成判据前，**不得进入下一阶段**
- 每个最小改动后必须跑 v2 回测，结果写入 `.wolf/memory.md`
- 发现的可复用规律写入 `.wolf/cerebrum.md`
- 不顺手重构、不顺手优化无关代码（CLAUDE.md 硬规则）
- Schema 字段只追加不删改（CLAUDE.md M5/M6 约束）
- 通知/数据源失败不阻断主流程（fail-open）
- Prompt 改动必须附 diff 与代码级校验（CLAUDE.md 第 7 节）
- `git commit` 前先问用户，commit message 英文、无 Co-Authored-By
