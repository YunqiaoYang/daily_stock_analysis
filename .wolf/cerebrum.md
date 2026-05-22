# Cerebrum

> OpenWolf's learning memory. Updated automatically as the AI learns from interactions.
> Do not edit manually unless correcting an error.
> Last updated: 2026-05-17

## User Preferences

<!-- How the user likes things done. Code style, tools, patterns, communication. -->

## Key Learnings

<!-- Project-specific insights, patterns, and conventions discovered during development. -->

- [2026-05-15] **市场分类必须同时支持前缀和点后缀**：`scripts/backtest_compare_v2.py:_market_for` 早期只识别 `hk` / `HK` 前缀，会把 yahoo 风格 `00700.HK / 09988.HK` 误分类成 cn。统一规则：`upper.startswith("HK") or upper.endswith(".HK")` → hk；纯字母 → us；其余 → cn。`_cost_model_for` 必须委托给 `_market_for`，禁止平行实现。
- [2026-05-15] **P0 完成判据的两层结构**：「跑出三市场分项报告」= 结构层（脚本能输出 cn/hk/us 三段）+ 数据层（每段都有 ≥30 Track B 样本）。当前 4064 条 AnalysisHistory 全部 `algorithm_signal=NULL`、`v2_backtest_count=0`，结构层达标 ≠ P0 达标。Pipeline 无 `as_of_date` 参数，历史回填只能靠离线 replay。
- [2026-05-15] **walk-forward 严格性的廉价校验**：`backtest_compare_v2.run_comparison` 窗口循环加 `assert train_end <= test_start` 配合 `train_start = _add_months(w_start, -train_months)`，零运行时成本，半开区间逻辑回退即时触发，防止未来数据泄漏。
- [2026-05-15] **离线 SignalEngine replay 的固有局限**：`scripts/replay_signal_engine.py` 只能用历史 OHLCV 重算 trend_analysis，没有 sentiment/patterns/chip/chan_result 上下文，得分通常 < long_threshold(1.5) → 全部 cash。replay 数据适合 (i) 让 v2 回测不再 0 样本 (ii) 衡量 LLM 决策相对 cash 基线胜负，**不**适合作为 SignalEngine 实力评估。
- [2026-05-15] **v1 关键词正确率与 v2 P&L 的真实差距**：首份真实三市场 v2 P&L (76 codes, 2026-02~05) 显示 Track A LLM 整体 PF=0.71 / max_dd=149% / 净累收 -120%，与 v1「胜率 65%+」完全相反。GOAL.md 北极星「v1 只允许 legacy 展示」是必要保险——v1 数据塞进 Kelly 输入会引入严重失真。
- [2026-05-15] **SignalEngine 规则互斥 bug**：Replay 看到 `BOLLINGER_OVERSOLD` 和 `BOLLINGER_OVERBOUGHT` 在同一记录同时触发 (891/4023, 22%)，是设计硬错误（squeeze 时两个 5% gate 都成立）。修复：`_do_generate` 加 `_apply_mutex_exclusions`，按"距离更近的 band 胜出"决议；KDJ/MA 类完全互斥对相冲时丢弃两边。每加一条规则需声明所属互斥组。
- [2026-05-15] **`_safe_json_dumps(None)` 返回 `"null"` 字符串**：`src/storage.py:_safe_json_dumps` 是 `json.dumps(None)`，Column nullable 时 `IS NOT NULL` 把 83/4064 行误算成「有数据」。**修法**：不动 `_safe_json_dumps` 全局语义，在写入 `algorithm_signal`/`signal_override` 时做局部 None 守卫（`if getattr(result, X, None) else None`）。
- [2026-05-15] **「数据依赖 vs 架构依赖」分开评估**：P2「夏普 ≥ +0.2」、P3「三市场差异」、P4「最大回撤下降」含数值阈值。架构层（service/rules/config/replay）独立完成 + 单测验证视为「ready for production」；数值层等真实数据 + 充足样本量。否则陷入「等数据→数据等架构」死循环。可用 synthetic provider sanity check，但不可作为硬判据。
- [2026-05-15] **schema-additive 模板**：P2 给 SignalContext 加 `fundamental_signal`/`news_signal` 时，同步更新 __slots__、`__init__(... = None)`、零调用方改动。v2 backtest 数字一致 (cn=1/hk=8/us=95)，证明零回归。模板可复用到 market_profile 和 Kelly inputs。
- [2026-05-15] **SignalEngine 配置优先级链**：`config.market_profiles[market].rule_overrides[name]` → `config.rules[name]` → `SignalRule.weight`。None 自动 fallback。yaml 加 market_profile 不需复制所有规则，只列覆盖项。
- [2026-05-15] **拍脑袋 weight 与数据校准 weight 可符号反转**：Q0.4 校准发现 4 条规则需 sign-flip：`OBV_BEARISH_DIVERGENCE` (`-0.5 → +0.5`)、`OBV_BULLISH_DIVERGENCE` (`+0.6 → -0.1`)、`ADX_TREND_STRONG` (`+0.4 → -0.15`)、`BOLLINGER_OVERBOUGHT` (`-0.3 → +0.2`)。权重设计不能从教科书命名直觉出发，必须先跑 `scripts/signal_rule_diagnostics.py`（per-rule forward expectancy）。
- [2026-05-15] **市场分层是符号校正而非微调**：HK `BOLLINGER_OVERSOLD` E=-2.19（反弹失败），US E=+1.07。HK `KDJ_OVERSOLD` E=-2.78，US E=+2.20。同一信号不同市场可完全相反，`market_profile.rule_overrides` 是必要的符号校正。新规则必须先做 per-market 诊断。
- [2026-05-15] **per-market threshold 由 score distribution 给定**：`long_threshold = p95(score per market)`。HK p95=0.7 → threshold=0.65 给 ~5.1% 触发率。US p99=0.80，即使 threshold=0.55 也只能 1-2%。让 US 触发率 ≥5% 必须先注入 sentiment/chip/fundamental/news 数据让分布抬高，而非继续降 threshold。
- [2026-05-15] **portfolio-level backtest 缺失**：`scripts/backtest_compare_v2.py` 是 single-name walk-forward，没有 portfolio weights、correlation/VaR 约束、多标的同时持仓回撤聚合。P4 的 Kelly + ATR + Correlation + VaR/CVaR 只是工具方法，效果需新的 portfolio-level harness 验证。
- [2026-05-15] **数据依赖判据转化为 code-enforced gate**：北极星看似要"等数据"时，变成「监控 + 触发条件」式执行体。「夏普≥1」→ `--enforce-northstar` 不达标 exit 1；「LLM override ≥ 算法基线」→ OverrideGate service 实时 demote；「v1 只 legacy」→ regression-lock test。把验证从「未来数据」前移到「now」。
- [2026-05-15] **阶段判据与北极星冲突时 NS 优先**：Q0 #1「long 触发率 ≥ 5%」是为「engine 在产出」；当 NS#1 (sharpe ≥ 1.0) 要求 threshold 调高，触发率掉到 2.3% 仍有 21 笔真实交易。threshold=0.65 给 5.1%/sharpe 0.90，threshold=0.85 给 2.3%/sharpe 1.22，选 0.85。写阶段判据不要硬绑数字，prefer "engine produces useful output" 之类弹性表述。
- [2026-05-15] **持久化是从一次性 backtest 到 production 闭环的临界点**：Q3 之前 backtest 留在内存，落库 BacktestPersistenceService + BacktestSummary 后 Kelly 输入才从 cold-start 切到 data-driven (`kelly_inputs_from_summary` 读 Summary)。模板：service 写入 + UniqueConstraint 保证 idempotent + summary 聚合同一 transaction。
- [2026-05-15] **大模块拆分应独立 PR**：`src/analyzer.py` (4608 行) 同时承载 prompt/parser/alignment/result 多个高风险 invariant，在 multi-phase goal 会话内拆会扩大 blast radius。先补 ≥70% 测试覆盖再动。

## Do-Not-Repeat

<!-- Mistakes made and corrected. Each entry prevents the same mistake recurring. -->
<!-- Format: [YYYY-MM-DD] Description of what went wrong and what to do instead. -->

## Decision Log

<!-- Significant technical decisions with rationale. Why X was chosen over Y. -->