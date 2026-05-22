# 资深交易员 Persona — 实施计划

> 状态：计划阶段，待审批。逐 milestone 实施，每个 M 完成后请你审查再进入下一个。
> 创建日期：2026-05-16

## 1. 目标（PRD）

实现一个长期记忆、不断进化的"资深交易员" persona，它能：
- 结合**当日市场分析**和**过往每笔交易对应的分析或状态**，对当前持仓和历史交易进行锐评。
- 自动从交易数据中**提取交易风格**（损失厌恶、FOMO、持仓时间、计划遵循度、集中度），并按时间快照演化。
- 拥有**跨 session 的长期记忆**，可以越用越懂你。
- 在 markdown 日报（顶部跨股总评 + 每股锐评块）、Web 报告页（Trader Review 卡片）和独立周报中发声。
- **绝不**改写 algorithm_signal，遵守 AGENTS.md §1 / M5/M6 硬规则。

## 2. 非目标

- 不做自动交易 / 下单 / 仓位调整。
- 不替换 / 改动现有 analyzer → pipeline → notification 的主分析链路。
- 不引入 docker 服务或外部数据库。
- 不在 P0 范围内接 Mem0 / Letta / LangChain memory，全部本仓实现（~300 行内）。

---

## 3. 现状摘要（来自 4 路并行调研）

**有的：**
- ORM 完备：`PortfolioAccount/Position/Trade/PositionLot/DailySnapshot`（src/storage.py:430-573）。
- Agent 框架：`BaseAgent`（src/agent/agents/base_agent.py:28）+ `AgentOrchestrator` 多 agent 编排。
- Tool 库：`get_portfolio_snapshot` 已存在（src/agent/tools/data_tools.py:678）。
- Markdown 渲染插入点清晰：notification.py:1797 报告头、:2218 每股尾、:2222 报告尾。
- LLM 路由：senseaudio.cn / deepseek-v4-pro，Schema-injected prompt 已稳定（commit a4aed80）。

**没有的（M1-M3 需新建）：**
- `PortfolioTrade` 没有 `analysis_history_id` / `analysis_query_id`，trade 和 analysis 完全脱钩。
- 没有"用户风格"指标（disposition / FOMO / 持仓时间不对称等）。
- 没有跨 session 累积的 persona memory。
- 没有"资深交易员"角色的 prompt / agent / skill。

## 4. 高阶架构

```
┌─────────────────────────────────────────────────────────────┐
│ 现有：analyzer → pipeline → AnalysisHistory + notification   │
└─────────────────────────────────────────────────────────────┘
                          │
                          │ 触发（end of pipeline / weekly cron）
                          ▼
        ┌─────────────────────────────────────────┐
        │ TraderPersonaService (新)               │
        ├─────────────────────────────────────────┤
        │ 1. 读 portfolio_trades + analysis_history│
        │    （通过 M1 加的关联字段 JOIN）         │
        │ 2. 调 TradingStyleService 拉风格指标    │
        │ 3. 调 PersonaMemory.recall（M3）        │
        │ 4. 调 SeniorTraderAgent.run（M3）       │
        │ 5. 后置校验（trade_id ref + disagree    │
        │    quota + revenge cooldown）           │
        │ 6. 落库 → persona_observations          │
        │ 7. 返回 review 文本给渲染层             │
        └─────────────────────────────────────────┘
                          │
                          ▼
        ┌────────────────────────────────────────┐
        │ Markdown / Web / 周报渲染 (M4)          │
        └────────────────────────────────────────┘
```

---

## 5. Milestone 拆解

### M1 · Trade ↔ Analysis 关联（基建）

**目标**：让"我当时是看哪份分析做的这笔交易"成为可查询的事实。

**改动**：
1. **DB schema 追加**（不删改既有字段）：
   - `PortfolioTrade` 加 2 列：
     - `analysis_history_id INTEGER NULL` (索引)
     - `analysis_query_id VARCHAR(64) NULL`（防 analysis 表 PK 重建丢失时仍可追溯）
   - `_apply_schema_upgrades` 加迁移路径（src/storage.py 已有此机制）。
2. **回填脚本** `scripts/backfill_trade_analysis_link.py`：
   - 对每条无关联的 trade，查 `analysis_history` 表，找 `code == trade.symbol` 且 `created_at <= trade.trade_date < created_at + 7d` 的最新一条。
   - 取 analysis_history.id + query_id 写入。命中率统计写到 `.wolf/memory.md`。
3. **新数据自动绑定**：
   - `PortfolioService.create_trade` 在写入时调 `analysis_repo.find_latest_for_code(symbol, trade_date)`，自动填上述两列。
   - Futu sync 路径（`PortfolioFutuSyncService`）同样调用。
4. **新 helper**：`AnalysisRepository.find_latest_for_code(code, ts)` 在 src/repositories/。

**测试**（TDD）：
- `test_portfolio_trade_link.py`：模拟 5 笔历史 trade + 8 条 analysis history，跑回填，断言映射精确（边界：trade 之前没分析的留 None，超 7 天的不映射，同日多条取最新）。
- `test_portfolio_service_auto_link.py`：新写 trade 时自动绑最近 analysis；如果当天没有分析也允许 None。

**风险点**：
- 7 天窗口可能误把"很久没动+这一周才分析"的旧交易也绑上 — 加一个 trade.note 字段写出"自动绑定"或"手动绑定"。
- 同一天多笔同 symbol trade 共用同一份 analysis：合法，不去重。

**回滚**：回滚 commit + drop 那两列（schema_upgrades 加 `ADD COLUMN IF NOT EXISTS` 也能让旧版本兼容运行）。

**预计代码量**：~250 行（含测试 ~400 行）。

---

### M2 · TradingStyleService（确定性风格指标）

**目标**：从 SQLite 直接算出 7 个交易风格指标，不依赖 LLM，作为 persona 的事实底座。

**改动**：
1. **新建** `src/services/trading_style_service.py`：
   - `TradingStyleService.compute_profile(account_id, since=None) → TradingStyleProfile`
   - 指标定义：
     - **disposition_ratio**: 卖出盈利 trade 数 / 卖出亏损 trade 数。配合卖出金额加权版本。
     - **holding_asymmetry**: median(hold_days_winners) / median(hold_days_losers)（小于 1 意味着"持亏久卖盈快"——损失厌恶经典反模式）。
     - **fomo_score**: 买入时前 5 日累计涨幅 > 8% 的占比。
     - **plan_adherence**: 当 trade 有 analysis 关联时，比较 trade.price 和 analysis.ideal_buy/stop_loss，计算"在算法计划±3% 内"的占比。
     - **revenge_gap_hours**: 上一笔亏损平仓 → 下一笔新开仓的小时数分布；< 24h 视为复仇交易。
     - **concentration_herfindahl**: 当前持仓的 Herfindahl 指数（sum of weight²）。
     - **sizing_dispersion**: 每笔 trade 的 (quantity × price) / 当时总资产 的变异系数。
2. **新表** `trading_style_snapshots`：
   - `id, account_id, snapshot_date, profile_json TEXT, sample_trade_count, sample_window_days, created_at`
   - 触发：每月 1 号 / 每累计 50 笔 trade / 手动调用 `/api/v1/portfolio/style/recompute`。
3. **API endpoint**：`GET /api/v1/portfolio/style/latest`、`GET /api/v1/portfolio/style/history`。

**测试**：
- 每个指标独立 unit test，给定固定 trade 集合，断言数值精确。
- 边界：交易 < 5 笔时不算（返回 None + "样本不足"标签）；亏损交易=0 时 disposition_ratio=inf 改返 `"all_winners"`。

**风险点**：
- 指标对小样本极其敏感 — 必须强制 N>=5 / N>=20 阈值，少于则返回 None 由 persona 文案兜底。

**预计代码量**：~400 行（含测试 ~600 行）。

---

### M3 · SeniorTraderAgent + PersonaMemory

**目标**：让 LLM 资深交易员可以读到（M1 的）trade-analysis 配对 + （M2 的）风格指标 + 自己的长期记忆，输出可信赖的 review。

**改动**：

#### 3.1 PersonaMemory 三层架构

```
src/agent/persona_memory/
├── __init__.py
├── core.py          # core memory: markdown 文件 (memories/persona/core.md)
├── archival.py      # archival memory: SQLite + sqlite-vec
└── ledger.py        # ledger: PortfolioTrade + AnalysisHistory JOIN
```

- **core**：`data/memories/persona/core.md`（git-ignored，但用户可手动改）。结构：
  ```
  ## 风格快照
  - 损失厌恶倾向：中等（disposition_ratio 1.8，2026-05 起观察）
  - 偏好行业：半导体 + 储能
  - 计划遵循度：72%（高于平均）

  ## 已知偏好
  - 不喜欢追涨杀跌
  - 接受单笔最大 6% 风险

  ## 长期目标
  - ...
  ```
  ≤ 1000 token，每次 agent run 全量注入 system prompt。
- **archival**：新表 `persona_observations`：
  - `id, account_id, observation_text, embedding BLOB, observed_at, source_trade_id NULL, source_query_id NULL, confidence, tags JSON, created_at`
  - 用 `sqlite-vec` 扩展做向量近邻；不引入新依赖（pip install sqlite-vec ≈ 50KB）。
  - 每次 agent run 末尾，从生成的 review 里抽取 3-5 条"事实级 observation"写入。
- **ledger**：纯 SQL JOIN，永远精确查，永远不向量化。

#### 3.2 SeniorTraderAgent

- **新文件**：`src/agent/agents/senior_trader_agent.py`，继承 `BaseAgent`。
- **新工具**（注册到 ToolRegistry）：
  - `get_trading_style_profile(account_id)` → 调 M2 service。
  - `get_recent_trades_with_analysis(account_id, limit=10)` → 调 ledger JOIN。
  - `recall_persona_memory(query_text, k=5)` → archival 向量检索。
  - `get_portfolio_snapshot` → 复用已有 tool。
- **system prompt**（核心约束写硬，不靠 LLM 自觉）：
  ```
  你是一位有 15 年 A 股 / 美股经验的资深交易员，正在与一位你长期辅导的散户用户对话。

  硬性规则：
  1. 评论某笔交易时必须引用其 trade_id；后置校验会验证。
  2. 每份总评必须包含至少一个明确的"我不同意你..."项；缺失则被拒绝。
  3. 如果用户最近 revenge_gap_hours < 24h，你必须切到冷静期文案，禁止鼓励加仓。
  4. 你**只是评论**，永远不能改写 algorithm_signal。如果你想强烈反对，写在 dissent 字段，由用户决定是否参考。

  以下是用户的长期风格快照（永远以此为准）：
  {CORE_MEMORY_MARKDOWN}

  以下是本次相关的工具结果：
  ...
  ```
- **输出 JSON 结构**：
  ```json
  {
    "verdict_one_line": "...",
    "current_portfolio_review": "...",
    "per_stock_reviews": [
      {"code": "MU", "review": "...", "agreement_level": "agree/neutral/dissent"}
    ],
    "recent_trades_review": [
      {"trade_id": 4321, "comment": "...", "label": "good/bad/neutral"}
    ],
    "style_summary_this_period": "...",
    "advice": "...",
    "dissent": "...",   // 必填，缺失会被拒绝
    "cool_down_mode": false,
    "new_observations": [
      {"text": "用户对储能板块偏好持续", "tags": ["sector", "preference"], "confidence": 0.8}
    ]
  }
  ```
- **进化机制**：
  - run 结束后：把 `new_observations` 写入 `persona_observations`。
  - 每周触发一次 / 累计 20 条新 observation：调 LLM 把 archival 中 confidence > 0.6 的观察 + 现 core.md → 重新蒸馏 core.md。Git 友好的 plain markdown，每次蒸馏自动生成 diff 让用户可审。

#### 3.3 后置校验器（src/services/trader_review_validator.py）

- 解析 LLM 输出 JSON。
- 对 `per_stock_reviews[].code` 校验：必须出现在 `portfolio_positions` 或 `recent_trades` 里。
- 对 `recent_trades_review[].trade_id` 校验：必须真存在于 `portfolio_trades`。
- 校验 `dissent` 非空且非占位（复用 `is_llm_failure_value`）。
- 校验 `cool_down_mode` 与 revenge_gap_hours 一致。
- 任一失败 → 写日志 + 把违规字段置 None；不直接整段 fail loud（避免影响用户体验），而是降级展示。

**测试**：
- `test_persona_memory_core.py`：core.md 读 / 写 / 蒸馏。
- `test_persona_memory_archival.py`：observation 写入 + 向量检索。
- `test_trader_review_validator.py`：注入 fake review，验证 hallucinated trade_id 被拦。
- `test_senior_trader_agent_e2e.py`：mock LLM 返回，验证 prompt 注入和 tool 调用顺序。

**风险点**：
- sqlite-vec 是 C 扩展，跨平台编译可能在 GitHub Actions 上挂。先在 macOS 本地验证，CI 出错再退一步用纯 Python cosine（性能下降但样本量 < 1000 没差）。
- core.md 蒸馏循环可能"漂移"。加 git diff 提示 + 用户可手动 revert。

**预计代码量**：~800 行（含测试 ~1500 行）。

---

### M4 · 渲染 + 防滥用闸门

**目标**：把 SeniorTraderAgent 的输出展现在你选的 4 个面上（markdown 顶/底/per-stock + Web 卡片 + 独立周报）。

**改动**：

#### 4.1 Markdown 日报 — 跨股总评（顶部）

- 在 `notification.py:1797` 后插入 `## 👨‍💼 资深交易员总评` 块。
- 内容来自 `result.persona_review.current_portfolio_review`、`style_summary_this_period`、`advice`、`dissent`、`cool_down_mode` 提示。
- 触发：`generate_dashboard_report` 前先调用 `TraderPersonaService.run_aggregate(results)`，把输出挂到一个新的 `aggregate_persona` 上下文里。

#### 4.2 Markdown 日报 — 每股锐评（per-stock）

- 在 `notification.py:2218` 后、`---` 分隔符前插入 `### 👨‍💼 资深交易员锐评`。
- 内容来自 `aggregate_persona.per_stock_reviews[code]`（同一次 agent run 同时输出，不重复调 LLM）。
- 包含 `agreement_level` 标签（agree/neutral/dissent），dissent 时整段染色。

#### 4.3 Web Trader Review 卡片

- 新建 `apps/dsa-web/src/components/report/TraderReviewCard.tsx`。
- 数据：`AnalysisReport` 类型追加可选字段 `traderReview: TraderReviewSection | undefined`。
- 在 `ReportSummary.tsx` 的 `ReportStrategy` 后插入。
- API：`api/v1/endpoints/analysis.py` 的报告 detail endpoint 同时返回 persona 字段。

#### 4.4 独立周报

- 新脚本 `scripts/weekly_trader_review.py` + GitHub Actions cron（每周日 09:00 Asia/Shanghai）：
  - 拉过去 7 天的 trades + analyses + 当前持仓。
  - 调 SeniorTraderAgent（weekly mode：更深、更长，token budget 32K）。
  - 输出独立 markdown 报告到 `reports/weekly_trader_review_YYYYMMDD.md`。
  - 通过 notification.send 推送（独立标题"📊 资深交易员周报"）。
  - 可手动触发：`python scripts/weekly_trader_review.py --account 1`。

#### 4.5 三条代码级闸门

- **algorithm_signal 不可 override**：persona 输出经过 `align_result_with_algorithm` 风格的检查；如果 LLM 偷偷改了 `dashboard.algorithm_signal`，覆盖回原值并写 dissent。
- **disagreement quota**：post-LLM 校验 `dissent` 字段非空，否则触发一次"补充 dissent"重调（或直接拒绝出片）。
- **revenge-trade cool-down**：M2 算出 `revenge_gap_hours`，如果 < 24h 强制 system prompt 注入 cool-down 指令，且渲染层加红色横幅。

**测试**：
- `test_trader_review_render.py`：注入 fake `aggregate_persona`，验证 markdown 顶部 + per-stock + 独立周报模板。
- 前端 vitest：`TraderReviewCard.test.tsx`：dissent / cool-down 状态渲染。
- E2E：跑 `python main.py --stocks SNDK,MU,MRAM --no-notify`，断言报告里有"资深交易员"三段。
- `test_validator_blocks_hallucinated_trade.py`：注入引用不存在的 trade_id 的 review，验证被拒。

**风险点**：
- persona 增加报告长度 ~1500-2500 字 + LLM 调用一次（约 +30s/日报）。给一个 `PERSONA_ENABLED=true` env 开关，初期默认 false，对照 A/B。
- 跨股 review 一次 token 消耗大（持仓 + 风格 + 最近 10 笔 trade + memory），budget 估算：prompt 12K + output 8K = 20K total。deepseek-v4-pro 100K window 够用。
- 渲染失败必须 fail soft：persona 出错不能阻断日报生成，捕获异常后写"persona unavailable"提示。

**预计代码量**：~600 行（含测试 ~1000 行）。

---

## 6. 关键依赖

| 模块 | 依赖 | 风险 |
| --- | --- | --- |
| sqlite-vec | pip install sqlite-vec | 跨平台 C 扩展；GitHub Actions 上需先验证 |
| 现有 LiteLLM Router | 沿用 senseaudio.cn / deepseek-v4-pro | 长 prompt（20K tokens）可能慢，需调高 timeout |
| 现有 Schema Block | 复用 dashboard schema 经验 | 把"必填字段 + 字段名约束"模板转移到 persona prompt |

## 7. 测试矩阵（每个 M 必须满足）

| Milestone | unit test | 集成测试 | 真实数据 smoke |
| --- | --- | --- | --- |
| M1 | trade-link helper | 回填脚本对真实 portfolio_trades 跑通 | 看映射率统计 |
| M2 | 7 个指标每个独立 | 真实账户算一次 profile，落库 + 取出 | API endpoint smoke |
| M3 | memory 3 层 + validator | mock LLM 跑 agent | 真账户跑一次 |
| M4 | 渲染 4 面 + 闸门 | main.py 全链路 | 真账户跑日报 |

## 8. 回滚策略

- 全链路有 `PERSONA_ENABLED` env 开关（默认 false）。一键关闭。
- 每个 milestone 独立 commit + revert-safe。
- M1 schema 改动只追加列，回滚后不影响数据。
- core.md / persona_observations 表独立，删除不影响主链路。

## 9. 预计工作量

| Milestone | 代码量（含测试） | 工期 |
| --- | --- | --- |
| M1 | ~400 行 | 0.5 天 |
| M2 | ~600 行 | 1 天 |
| M3 | ~1500 行 | 2 天 |
| M4 | ~1000 行 | 1 天 |
| **总计** | **~3500 行** | **4.5 天** |

## 10. 待你确认的开放项

按当前回复，方案默认按这些走 — 如果你想调整，告诉我：

- **M1 自动绑定时间窗**：默认 7 天。是否要改成 14 天？
- **M2 风格指标快照频率**：默认 50 笔交易触发一次 + 每月 1 号。够吗？
- **M3 core memory 蒸馏频率**：默认 20 条新 observation 触发。够吗？
- **M4 周报推送时间**：默认每周日 09:00 Asia/Shanghai。
- **M3 sqlite-vec**：如果你不想引入 C 扩展，可以用纯 Python cosine（~10ms vs ~0.5ms，样本量小没差别）。

---

## 11. 下一步

待你审批此计划。审批后我从 **M1** 开始实施，完成后向你交付 commit SHA + 测试结果 + 风险 + 回滚，再请你审批进入 M2。

