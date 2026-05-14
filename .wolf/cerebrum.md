# Cerebrum

> OpenWolf's learning memory. Updated automatically as the AI learns from interactions.
> Do not edit manually unless correcting an error.
> Last updated: 2026-05-10

## User Preferences

<!-- How the user likes things done. Code style, tools, patterns, communication. -->

## Key Learnings

<!-- Project-specific insights, patterns, and conventions discovered during development. -->

- [2026-05-15] **市场分类必须同时支持前缀和点后缀**：`scripts/backtest_compare_v2.py:_market_for` 早期只识别 `hk` / `HK` 前缀，会把 yahoo 风格 `00700.HK / 09988.HK` 误分类成 cn，进而用 A 股印花税模型计算港股 P&L，污染三市场分项。统一规则：`upper.startswith("HK") or upper.endswith(".HK")` → hk；纯字母 → us；其余 → cn。`_cost_model_for` 必须委托给 `_market_for`，禁止平行实现。
- [2026-05-15] **P0 完成判据的两层结构**：「跑出三市场分项报告」= 结构层（脚本能输出 cn/hk/us 三段分项）+ 数据层（每段都有 ≥30 Track B 样本）。当前仓库的 4064 条 AnalysisHistory 全部 `algorithm_signal=NULL`、`v2_backtest_count=0`、`comparable_samples=0`，所以**结构层达标 ≠ P0 达标**。Pipeline 无 `as_of_date` 参数，历史回填只能靠离线 replay 脚本（依赖从 StockDaily 重算 SignalContext）。
- [2026-05-15] **walk-forward 严格性的廉价校验**：在 `backtest_compare_v2.run_comparison` 的窗口循环里加 `assert train_end <= test_start` 配合 `train_start = _add_months(w_start, -train_months)`，无运行时成本，但任何半开区间逻辑回退都会即时触发，防止未来数据泄漏。
- [2026-05-15] **离线 SignalEngine replay 的固有局限**：`scripts/replay_signal_engine.py` 只能用历史 OHLCV 重算 trend_analysis，没有 sentiment / patterns / chip / chan_result 上下文，所以 SignalEngine 总分通常 < long_threshold(1.5) → 全部 cash。replay 出来的 algorithm_signal 适合做「基线纯量化系统」对照，但 **不能用来评估生产环境 SignalEngine 实际表现**——production 路径有完整上下文，得分会显著不同。结论：replay 的 Track B 数据用来 (i) 让 v2 回测脚本不再 0 样本 (ii) 衡量 LLM 决策相对 cash 基线的胜负，**不**适合作为「SignalEngine 实力评估」依据。
- [2026-05-15] **v1 关键词正确率与 v2 P&L 的真实差距**：第一份真实三市场 v2 P&L 报告 (Session 2026-05-15, 76 codes, 2026-02~05) 显示 Track A LLM 整体 PF=0.71 / max_dd=149% / 净累收 -120%，与 v1 关键词正确率给的「胜率 65%+」幻觉完全相反。GOAL.md 北极星 #4「v1 只允许 legacy 展示」是必要保险——任何把 v1 数据塞进 Kelly 输入或新策略学习路径的代码都会引入严重失真。
- [2026-05-15] **SignalEngine 规则定义冲突待修**：Replay dry-run 看到 `BOLLINGER_OVERSOLD` 和 `BOLLINGER_OVERBOUGHT` 在同一记录同时触发（见 399808、930050 sample）。规则之间没有互斥保护，导致总分被异常抵消。修复时机：P3 (市场分层规则) 阶段一起处理，P0/P1 范围之外。
- [2026-05-15] **`_safe_json_dumps(None)` 返回 `"null"` 字符串而非 NULL**：`src/storage.py:_safe_json_dumps` 是 `json.dumps(None)`，返回字符串 `"null"`。Column 是 Text + nullable，结果 SQL `IS NOT NULL` 把 83/4064 行误算成「有数据」。**修法**：不要动 `_safe_json_dumps` 全局语义（其它调用点不希望突变），而是在写入 `algorithm_signal` / `signal_override` 时做局部 None 守卫（`if getattr(result, X, None) else None`）。后续如果遇到类似 nullable column + JSON dumps 的列，先做同样的守卫。
- [2026-05-15] **P2/P3/P4 北极星的「数据依赖 vs 架构依赖」**：GOAL.md 的 P2「夏普 ≥ +0.2 提升」、P3「三市场分项报告可见差异」、P4「最大回撤显著下降」三条判据都包含数值阈值。**架构层面**（service / rules / config / replay 路径）可以独立完成且通过单测验证，**数值层面**需要真实数据源 + 充足样本量。两者分开评估：架构完成视为该阶段「ready for production」；数值北极星等数据真值接入后再判。否则会陷入「等数据→数据等架构→死循环」。可以通过 synthetic provider + differential backtest 做 sanity check，但不可作为硬判据。
- [2026-05-15] **schema-additive 的具体表现**：P2 给 SignalContext 加 `fundamental_signal`/`news_signal` 时，同步更新 __slots__、`__init__(... = None)`、所有现有调用方零改动。v2 backtest 重跑后数字完全一致 (cn=1/hk=8/us=95)，证明真的零回归。模板可复用到 P3 (market_profile) 和 P4 (Kelly inputs)。
- [2026-05-15] **P3 配置优先级链**：SignalEngine 查规则 weight/enabled 的优先级是 `config.market_profiles[market].rule_overrides[name]` → `config.rules[name]` → `SignalRule.weight`。前者 None 自动 fallback 后者。这意味着 yaml 里加 market_profile **不需要** 复制所有规则——只列要覆盖的，没列的继承顶层 signal_engine.rules.* 默认。设计简洁、零破坏性。
- [2026-05-15] **离线 replay 的字段缺口阻塞数据北极星**：replay 不能注入 sentiment/chip/fundamental/news，所以 SignalEngine 在 replay 路径只能用 trend_analysis 一组规则，最高得分通常不到 long_threshold 1.5。**这意味着除非 (a) 接入真实数据 provider 或 (b) replay 脚本注入 synthetic 数据，否则 P2/P3 weights 改动在 replay 上不可观测**。架构正确性靠 unit-test 锁，数据北极星等 production 真值。
- [2026-05-15] **P4 portfolio-level backtest 缺失**：`scripts/backtest_compare_v2.py` 是 single-name walk-forward——每条 AnalysisHistory 当独立交易模拟。**没有组合维度**：没有 portfolio weights、没有 correlation/VaR 约束应用、没有多标的同时持仓的回撤聚合。所以 P4 的 Kelly + ATR + Correlation + VaR/CVaR 现在只是工具方法，**实际效果需要写新的 portfolio-level harness 才能验证**。后续 PR 候选 (a) `scripts/backtest_portfolio_v3.py` 带权重模拟 + VaR 约束，(b) 与 forward production 数据结合。
- [2026-05-15] **数据依赖的判据可转化为 code-enforced gate**：当北极星看似要"等数据"时，先想能否变成「监控 + 触发条件」式的执行体。比如「夏普≥1」可以变成 `--enforce-northstar` 让脚本在不达标时 exit 1（power 不足时只观察记录，不阻断）。「LLM override ≥ 算法基线」可以变成 OverrideGate service：实时计算并 demote 表现差的 override。「v1 关键词只 legacy」可以变成 regression-lock test：assert engine_version='v2'。这把验证从「未来数据出来再说」前移到「now」，符合软件工程「不变量代码化」实践。

## Do-Not-Repeat

<!-- Mistakes made and corrected. Each entry prevents the same mistake recurring. -->
<!-- Format: [YYYY-MM-DD] Description of what went wrong and what to do instead. -->

## Decision Log

<!-- Significant technical decisions with rationale. Why X was chosen over Y. -->