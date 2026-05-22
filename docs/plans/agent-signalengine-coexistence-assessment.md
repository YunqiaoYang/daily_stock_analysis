# Agent 模式 × SignalEngine 决策核 共存方案评估

> 评估文档，不改代码。所有结论附 `file:line`。
> 背景：Agent 路径（`pipeline.py:1273` `if use_agent: return _analyze_with_agent`）提前 return，完全绕过 Step 4–7（含 Step 6.5 SignalEngine、6.6 凯利仓位、7.5 算法对齐）。目标：让两条路径都能享受 P0/P1 决策核 + 凯利仓位 + 算法权威。

---

## 0. 一句话结论

**共存技术上可行且接缝清晰，但有一个绕不开的哲学冲突必须先决策：当算法信号 = long 而 Agent 的 RiskAgent veto = 不买时，谁说了算。** 这个决策决定做哪一档方案。建议**分档落地**：先做低风险的 L1（算法信号作为「解释性约束」注入 Agent，不强制覆盖），验证后再视需要上 L2（强制对齐）。

---

## 1. 共存的三个档位（按侵入度/风险递增）

### L1 — 注入式共存（advisory，推荐起步）
分叉前计算 `algorithm_signal` + `position_sizing`，作为**上下文注入** Agent（system prompt / user message / DecisionAgent），让 Agent 在**知情**算法结论的前提下推理，但**不强制覆盖** Agent 的最终方向。`AnalysisResult.algorithm_signal` 填上（报告里可见、可审计），但**不调用** `align_result_with_algorithm`。
- **得到**：Agent 报告里出现算法信号 + 触发规则（P0/P1 可见）；凯利仓位/ATR 进 Agent 上下文；两模式报告结构对齐。
- **不破坏**：RiskAgent veto / DecisionAgent 综合仍是 Agent 的最终决策权威。
- **哲学**：算法信号是「强烈建议 + 证据」，Agent（含 RiskAgent）仍可推翻——与 Agent 模式「LLM 自主」的定位一致。

### L2 — 强制对齐共存（authoritative）
在 L1 基础上，Agent result 装配后追加 `align_result_with_algorithm(result, algo_signal, position_sizing=sizing)`（`analyzer.py:1137`），让算法方向**强制覆盖** Agent 最终方向，冲突记 `llm_override`。
- **得到**：Agent 模式也满足 AGENTS.md §7「算法权威」红线（与普通模式完全一致）。
- **风险（必须先决策）**：`align` 在 `algo_dir=="long"` 时会把 Agent 的 sell/cash **强行拉回 buy**（`analyzer.py:1186-1206`）——**会 steamroll RiskAgent 的 veto**。RiskAgent veto 走的是 `ctx.set_data("final_dashboard")`（`orchestrator.py:878` `_apply_risk_override`），与 `AnalysisResult.signal_override` 两套记录不互通。
- **前置条件**：必须先决定 veto vs 算法 long 的优先级，并把 RiskAgent veto 接进 `override_gate`（`align` 的第 4 参数，当前未用）或 `llm_override` 通道，否则出现两个「谁说了算」。

### L3 — 决策核前移重构（统一架构）
把 Step 6.5/6.6 抽成 `_compute_algorithm_signal()` / `_compute_position_sizing()` 私有方法，在分叉**前**无条件计算，两条路径共享同一份 `algorithm_signal`。L1/L2 是行为层，L3 是结构层（让代码不再有「只有普通模式跑决策核」的隐含假设）。
- **得到**：消除路径分歧的根因；未来加规则两条路径自动都生效。
- **成本**：重构面更大（4 个 fetch 上移 + 2 个方法抽取 + `enhanced_context` 依赖解耦）。

**推荐路径：L3 的结构抽取 + L1 的行为**（即「前移计算 + advisory 注入」），把 L2 的强制对齐留作显式开关（`AGENT_ALGORITHM_AUTHORITY` env，默认 off），等 veto 优先级决策后再开。

---

## 2. 集成接缝清单（取证到 file:line）

| # | 位置 | L1 | L2 | L3 | 做什么 |
|---|---|:--:|:--:|:--:|---|
| 1 | `pipeline.py:1368-1378`（market_sentiment fetch, Step 4.6） | | | ✓ | 上移到 `:1273` 分叉前 |
| 2 | `pipeline.py:1422-1430`（sector_sentiment fetch, Step 6） | | | ✓ | 上移到分叉前，挂临时 dict（`enhanced_context` 尚未构造） |
| 3 | `pipeline.py:1436-1523`（Step 6.5 SignalEngine 块） | | | ✓ | 抽 `_compute_algorithm_signal(...) → (algo_signal, broker_queue_dict, capital_flow_dict)`，上移分叉前 |
| 4 | `pipeline.py:1525-1614`（Step 6.6 仓位） | | | ✓ | 抽 `_compute_position_sizing(...) → sizing`；`current_price` 改从 `realtime_quote` 直取，解耦 `enhanced_context` |
| 5 | `pipeline.py:1273-1287`（分叉 return） | ✓ | ✓ | ✓ | return 前先算 algo_signal+sizing，作新参数传入 `_analyze_with_agent` |
| 6 | `pipeline.py:2136`（`_analyze_with_agent` 签名） | ✓ | ✓ | | 加 `algorithm_signal=None, position_sizing=None` 参数 |
| 7 | `pipeline.py:2160-2186`（`initial_context` 构建） | ✓ | ✓ | | 注入 `initial_context["algorithm_signal"/"position_sizing"]` |
| 8 | `executor.py:_build_user_message`（`:1005-1028`） | ✓ | ✓ | | 注入白名单加 `algorithm_signal`，序列化到 user message「算法信号（权威约束）」块 |
| 9 | `orchestrator.py:_build_context`（`:1212-1242`） | ✓ | ✓ | | 字段迁移列表加 `algorithm_signal`/`position_sizing`，进 `AgentContext` |
| 10 | `decision_agent.py`（system prompt） | ✓ | ✓ | | 注入算法信号约束，对称普通模式 `analyzer.py:_format_algorithm_signal_section`(`:3034`) |
| 11 | `pipeline.py:2222`（Agent result 装配后） | 填字段 | +align | | L1: `result.algorithm_signal = algo_signal`；L2: 再 `align_result_with_algorithm(...)` |

---

## 3. 风险与权衡

### R1（阻断性，必须先决策）：RiskAgent veto vs 算法 long
`align`（`analyzer.py:1186-1206`）算法 long 时强覆盖 sell→buy。RiskAgent 的存在价值就是能否决买入。**L2 会架空 RiskAgent。**
- 选项 A：算法 long 优先（L2 直接做）——放弃 RiskAgent 否决权。
- 选项 B：RiskAgent veto 优先——把 veto 接进 `align` 的 `override_gate`，veto 时不强拉 buy，记为有证据的 `llm_override`。**更符合「LLM 可提证据异议」的红线，推荐**。
- 选项 C：只做 L1，不强制对齐，veto 自然保留——**最低风险，推荐起步**。

### R2：capital_flow 重复 fetch
分叉前 `_fetch_capital_flow_dict`（`pipeline.py:423`，走 `capital_flow_service`）与 Agent 工具 `get_capital_flow`（`data_tools.py:800`，走 `manager.get_capital_flow_context`，**不同实例、不同字段格式、无缓存**）会双取（`data_tools.py:840` 注册）。broker_queue 无此问题（Agent 工具未注册）。
- 缓解：两者本就是不同口径（服务层 vs 数据源层），可接受；或给 capital_flow 加一层短 TTL 缓存。低优先。

### R3：性能
4 个 fetch 上移**只在 Agent 模式新增开销**（普通模式本就跑）。HK `get_order_book`（OpenD 本地）~10-50ms；A 股 `get_capital_flow`（Futu API）~100-500ms；US/未授权市场 ≈ 0。全部已有 fail-soft。可接受。

### R4：Agent 自主性 vs 算法约束的哲学张力
Agent 模式卖点是「LLM 自主多轮推理 + 技能 + 风险否决」。强加算法权威（L2）削弱这个卖点。L1（advisory）保留 Agent 自主性同时让它知情算法结论——**张力最小**。

---

## 4. 建议落地顺序（增量、每步独立可验证）

1. **Step A（L3 结构）**：抽 `_compute_algorithm_signal` / `_compute_position_sizing`，普通模式改调这两个方法（行为不变，纯重构）。回归零变化验证。
2. **Step B（L1 注入）**：分叉前算好，传入 Agent，注入 context + DecisionAgent prompt，Agent result 填 `algorithm_signal` 字段（不 align）。E2E 验证 Agent 报告出现算法信号 + 触发规则。
3. **Step C（决策 R1）**：与用户确认 veto 优先级。若选 B（veto 优先），把 RiskAgent veto 接 `align` 的 `override_gate`。
4. **Step D（L2 可选）**：加 `AGENT_ALGORITHM_AUTHORITY` 开关（默认 off），on 时 Agent 也过 align。

每步遵循 P0/P1 已验证模式：append-only、fail-soft、TDD、对比基线 59 failed 零回归。

---

## 5. 不做共存的替代方案（也列出，供对比）
- **改默认 `AGENT_MODE=false`**：零代码改动，让本地与生产（GitHub Actions/docker 本就是普通模式）一致，决策核立即生效。代价：放弃 Agent 的技能/多轮/风险否决。适合「决策核优先、暂不要 Agent 灵活性」。
- **保持现状 + 文档化**：明确「Agent 模式 = 探索性深推理，普通模式 = 算法权威生产」，由用户按场景切换。零成本，但两套能力永远割裂。
