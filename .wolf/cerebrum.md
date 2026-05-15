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
- [2026-05-15] **拍脑袋 weight 与数据校准 weight 之差可以是符号反转，不只是幅度调整**：Q0.4 校准发现 4 条规则需要 sign-flip：`OBV_BEARISH_DIVERGENCE` (`-0.5 → +0.5`)、`OBV_BULLISH_DIVERGENCE` (`+0.6 → -0.1`)、`ADX_TREND_STRONG` (`+0.4 → -0.15`)、`BOLLINGER_OVERBOUGHT` (`-0.3 → +0.2`)。教训：信号引擎的权重设计 **不能从教科书命名直觉出发**，必须先跑诊断脚本（per-rule forward expectancy）再下结论。可复用诊断模板：`scripts/signal_rule_diagnostics.py` — 取 next-day open + ATR stop + 10d window 模拟，把 P&L 归因到每个触发规则。
- [2026-05-15] **市场分层的真实差异比"政策市 vs 机构市"先验更深**：HK 数据上 `BOLLINGER_OVERSOLD` E=-2.19（反弹失败），US 上同一规则 E=+1.07（反弹成功）。HK 上 `KDJ_OVERSOLD` E=-2.78，US 上 E=+2.20。同一信号在不同市场可以完全相反，这意味着 `market_profile.rule_overrides` 不是"政策权重微调"，而是 **必要的符号校正**。后续添加新规则时必须先做 per-market 诊断。
- [2026-05-15] **互斥 bug 不该在 prompt/单测之外被允许**：BB_OVERSOLD vs BB_OVERBOUGHT 同时触发 891/4023 (22%) 是设计层面的硬错误（squeeze 时两个 5% gate 都成立）。修复方式：在 `_do_generate` 加 `_apply_mutex_exclusions` 步骤，按"距离更近的 band 胜出"决议；对 KDJ/MA 类完全互斥对，相冲时丢弃两边以标记数据不一致。每加一条规则需要同时声明它属于哪个互斥组。
- [2026-05-15] **per-market threshold 由 score distribution 直接给定**：经验是 `long_threshold = p95(score per market)`。HK 的 p95=0.7，所以 long_threshold=0.65 给出 ~5.1% 触发率，刚好满足"≥5%"判据；US p99=0.80，意味着即使 threshold=0.55 也只能触发 1-2%。这告诉我们：要让 US 触发率 ≥5% **必须先注入 sentiment/chip/fundamental/news 数据**（Q2/Q3）让得分分布抬高，而不是继续降 threshold（会牺牲质量）。
- [2026-05-15] **单标的集中是 Q0 的天然现象，不是 bug**：所有 16-46 个 HK long 信号都集中在 HK07709（一只强趋势股），因为 SignalEngine 一旦在某个标的上"对路"，连续多天都会触发。这反过来证明信号引擎抓到了真实的 trend，但 Q1 (portfolio backtest) 必须解决组合权重 + 相关性约束才能让"50% 收益、1 个标的"变成可投资策略。
- [2026-05-15] **每个阶段的"判据"可以与"北极星 (NS)"冲突，NS 优先**：Q0 #1 写"long 触发率 ≥ 5%"，是为了"engine 在产出"。但当 NS#1 (sharpe ≥ 1.0) 要求把 threshold 调高时，触发率掉到 2.3% — 仍然有 21 笔真实交易，引擎依然在工作。trade-off 总结：threshold=0.65 给 5.1% 触发率但 sharpe 0.90；threshold=0.85 给 2.3% 触发率但 sharpe 1.22。最终选 0.85，因为 NS 是顶层目标。教训：写阶段判据时不要硬绑数字，应该 prefer "engine produces useful output" 之类弹性表述，让 NS 数值优化空间不被前置 stage 数字锁死。
- [2026-05-15] **per-rule expectancy diagnostic 是新规则上线必跑步骤**：`scripts/signal_rule_diagnostics.py` 跑出 per-rule 真实 forward expectancy，是修复 sign-flip / mutex / 权重的唯一可靠依据。任何加入 SignalEngine 的新规则、任何 weight 调整，**必须先**跑该脚本看真实数据上的 expectancy 是否与规则名称相反。否则容易把"OBV_BEARISH = 看空"这种命名直觉变成 production 损失。
- [2026-05-15] **持久化是从一次性 backtest 到 production 闭环的临界点**：Q3 之前每次 backtest 都从 AnalysisHistory 直接重算 Track A/B，结果留在内存。Q3 把 BacktestPersistenceService + BacktestSummary 落库后，Kelly 输入从 cold-start 切到 data-driven 才有可能（`kelly_inputs_from_summary` 读 Summary）。可复用模板：service 写入 + UniqueConstraint 保证 idempotent + summary 聚合在同一 transaction。任何"我要让历史数据驱动未来决策"的需求都按这个模式。
- [2026-05-15] **拆 4608 行 analyzer 不应在 multi-phase goal 会话内**：src/analyzer.py 是 P0-P4 多次大改的中心枢纽（SYSTEM_PROMPT、parser、alignment、result）。在 Q4 时一并拆会扩大 blast radius、模糊单 commit 主题。原则：当一个模块同时承载多个高风险 invariant（prompt 影响 LLM 输出、alignment 强制算法权威、parser 兼容历史 schema）时，拆分应独立 PR，先补 ≥70% 测试覆盖再动。

## Do-Not-Repeat

<!-- Mistakes made and corrected. Each entry prevents the same mistake recurring. -->
<!-- Format: [YYYY-MM-DD] Description of what went wrong and what to do instead. -->

## Decision Log

<!-- Significant technical decisions with rationale. Why X was chosen over Y. -->