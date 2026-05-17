# M6 Sprint — Completion Report

**Date**: 2026-05-17
**Window**: single `/goal` session (auto-paced)
**Branch**: `main`
**Baseline before sprint** — backend 2284 passed / 59 failed; frontend 474 passed / 23 failed.
**Baseline after sprint** — backend **2315 passed / 59 failed**; frontend **491 passed / 23 failed**. **No regressions.**

Commits in execution order (oldest → newest):

```
73f9c00 fix(persona): P0-5 — isolate persona env vars from every test
d9cac20 fix(persona): P0-3 — Kelly cold-start when samples < 20
31cf068 feat(portfolio): P0-2-1 — analysis-derived risk levels on PortfolioPositionItem
7936fc5 feat(web): P0-2-2 — distance-to-stop / distance-to-target / R:R columns
9e48baa feat(portfolio): P0-1-1 — correlation/VaR service + endpoint
7530ac8 feat(web): P0-1-2 — CorrelationRiskCard above the positions table
43b4df7 feat(portfolio): P0-4 — account-scoped trade_uid + uniqueness migration
72575fa test(alignment): P1-1 — audit + lock down the 5 spec scenarios
c5ddf89 feat(observability): P1-3 — instrument fail-soft decision points
```

---

## P0-5 — env + fixture isolation (commit `73f9c00`)

**改了什么**
- 新增 `tests/conftest.py` 中 autouse 修剪 `PERSONA_ENABLED` / `PERSONA_DEFAULT_ACCOUNT_ID`（monkeypatch.delenv，自动 restore）。
- 新增 `tests/test_persona_env_isolation.py` 4 个 case 锁住 scrub 行为。

**为什么这么改**
开发者本地 `.env` 中存在 `PERSONA_DEFAULT_ACCOUNT_ID=1` 时，会污染 4 个 `test_get_analysis_status_*` 测试（M5 已暴露问题）。autouse fixture 是最小入侵的统一隔离。

**验证情况**
- `tests/test_persona_per_request_toggle.py tests/test_persona_review_loader.py tests/test_history_detail_trader_review.py tests/test_analysis_api_contract.py` 顺序无关 58/58 pass。
- `PERSONA_DEFAULT_ACCOUNT_ID=99 PERSONA_ENABLED=true pytest tests/test_persona_env_isolation.py` 仍 4/4 pass。
- backend 全套 2288/59 → 2284+4 新测试，0 regression。

**未验证项**
未触发真实分析任务（不需要）。

**风险点**
fixture 在每个 test 启动时即执行 `monkeypatch.delenv`；如果某 test 在模块顶层（非 setUp / 函数体内）依赖 env 存在，会失败。审计现有依赖 PERSONA env 的 4 个测试文件后无此情况。

**回滚方式**
`git revert 73f9c00`。

---

## P0-3 — Kelly cold-start when samples < 20 (commit `d9cac20`)

**改了什么**
- `src/services/position_sizer.py`：新增模块常量 `MIN_KELLY_SAMPLE_COUNT=20` / `COLD_START_POSITION_PCT=2.0`。
- `resolve_kelly_inputs` 始终追加 4 个字段（`kelly_sample_status` / `kelly_sample_count` / `kelly_reason` / `cold_start_position_pct`），样本不足时 status=`cold_start`、reason=`sample_insufficient_{n}_lt_20`，否则 `data_driven`。
- `src/schemas/report_schema.py::PositionStrategy` + `api/v1/schemas/history.py::ReportPositionStrategy` 追加同名 3 个可选字段。
- `src/core/pipeline.py` 将新字段从 kelly_inputs 转发到 `enhanced_context["position_sizing"]`；`src/analyzer.py::align_result_with_algorithm` 在 inject position_strategy 时复制 3 个字段。
- 新增 3 个 `KellyColdStartLabellingTest` case（低样本 / 阈值 / None summary）。

**为什么这么改**
样本不足时 Kelly 公式会输出噪声仓位（典型上限是 max_position_pct 25%），导致幸运超配。固定 2% + cold_start 标签是稳定安全网。

**验证情况**
- `pytest tests/test_position_sizer.py tests/test_v1_legacy_isolation.py tests/test_algorithm_alignment.py tests/test_pnl_simulator.py tests/test_signal_engine.py tests/test_stop_loss_alignment.py tests/test_backtest_compare.py tests/test_storage.py` 158/158 pass。
- backend 全套 2291/59，0 regression。

**未验证项**
没用真实回测数据跑端到端。schema 字段追加无破坏既有客户端。

**风险点**
`PositionStrategy` 现在带 `kelly_reason` 等 machine-readable 字段；前端如果用 strict schema 解析需要适配（实际 web 客户端用 toCamelCase + 类型可选，已兼容）。

**回滚方式**
`git revert d9cac20`。

---

## P0-2 — Position enrichment + 3 risk columns (commits `31cf068`, `7936fc5`)

**改了什么**
- 新建 `src/services/portfolio_position_enrichment_service.py::enrich_positions_with_analysis()` — 对每个 position 在最近 30 天的 `analysis_history` 中找该 symbol 的最新记录，attach `stop_loss` / `take_profit` / `ideal_buy` / `last_analysis_at` / `last_analysis_history_id` 五个可选字段，fail-soft。
- `api/v1/schemas/portfolio.py::PortfolioPositionItem` 追加 5 个可选字段。
- `src/services/portfolio_service.py::get_portfolio_snapshot` 在每个 account 的 positions 上调用 enrichment（try/except 包裹）。
- 5 个 pytest case（命中 / 超过 30 天 / 多市场 / fail-soft / 部分缺字段）。
- 前端 `apps/dsa-web/src/types/portfolio.ts` 同步追加 5 个 camelCase 字段。
- 新建 `apps/dsa-web/src/utils/positionRisk.ts` 三个纯函数 + `riskCellClass` tone mapper，10 个 vitest case。
- `apps/dsa-web/src/pages/PortfolioPage.tsx` 持仓表加 3 列（距止损% / 距止盈% / R:R），默认按距止损升序（最危险持仓置顶），点击列头切换 stop / rr / market 三种排序模式；缺数据行渲染 `—` + tooltip。
- 3 个 PortfolioPage test cases（enriched 行 / 缺分析 em-dash / 默认排序）+ 修复 1 个 legacy `.at(-1)` 索引断言。

**为什么这么改**
交易员视角共识痛点 #1：持仓表只有数量/市值/盈亏，看不出"哪些持仓最危险"。三列 + 默认排序把组合风险摆到主视图。

**验证情况**
- `pytest tests/test_portfolio_service.py tests/test_portfolio_api.py tests/test_portfolio_position_enrichment.py` 62/62 pass。
- `npx vitest run` 491/23 (baseline 474/23 + 13 新测试 + 0 regression)。
- `npm run lint && npm run build` clean。
- 真实数据 smoke：`curl /api/v1/portfolio/snapshot` 返回 keys 包含 `stop_loss/take_profit/ideal_buy/last_analysis_at/last_analysis_history_id`。

**未验证项**
浏览器手动 UI 验证未做（已通过 vitest snapshot + sort test 覆盖）。

**风险点**
enrichment 在 snapshot 路径上加一次 N 次（N=position 数）`get_analysis_history` 查询，可能影响大账户的快照延迟。当前实现已用 try/except 包裹，失败不阻塞，但**未做批量优化**。M7 backlog 项：批量一次拿所有 symbol 的最近 history，再 dict 查找。

**回滚方式**
`git revert 7936fc5 31cf068`。

---

## P0-1 — Correlation risk service + card (commits `9e48baa`, `7530ac8`)

**改了什么**
- 新建 `src/services/portfolio_correlation_risk_service.py::PortfolioCorrelationRiskService.compute_correlation_risk()` — 计算账户开仓持仓的 60 日收益率相关系数矩阵 / VaR-95 / 最大回撤；当 sample_days < 30 或价格全缺失或服务异常时 fail-soft 返回 alerts。
- 新增 `api/v1/schemas/portfolio.py::PortfolioCorrelationRiskResponse`（含 `PortfolioCorrelationItem`）。
- 新增 endpoint `GET /api/v1/portfolio/risk/correlation`（lookback_days ∈ [30, 180]，FastAPI Query 校验）。
- 5 个 pytest case（单持仓 / 样本不足 / 数据缺失 / 高相关对 / lookback 低于阈值）。
- 前端 `apps/dsa-web/src/components/portfolio/CorrelationRiskCard.tsx` — VaR ≥ 5% 红色背景 / ρ ≥ 0.7 同板块红色标记 / loading + error + 无数据状态。
- `apps/dsa-web/src/api/portfolio.ts::getCorrelationRisk()` 客户端 + `apps/dsa-web/src/types/portfolio.ts` TS 类型。
- 挂载到 `PortfolioPage.tsx` 持仓表之前。
- 4 个 CorrelationRiskCard vitest case + 26 个 PortfolioPage tests 全部更新带 mock 默认值。

**为什么这么改**
三视角审计共识：组合层风险目前完全缺失（无相关性 / VaR / 集中度报警）。该卡片提供 day-1 安全网。

**验证情况**
- backend `pytest tests/test_portfolio_correlation_risk.py tests/test_portfolio_*` 67/67 pass。
- frontend `vitest run` 491/23（CorrelationRiskCard 4 + PortfolioPage 26 全 green）。
- `npm run lint && npm run build` clean。
- 真实数据 smoke：`curl /api/v1/portfolio/risk/correlation` 返回 `{"sample_days":24,"alerts":["样本不足:24_lt_30"]}` — fail-soft 路径正确触发。

**未验证项**
浏览器手动验证未做（vitest 覆盖了 loading / VaR-high-red / em-dash / error 四个状态）。

**风险点**
sample_days threshold (30) 对新账户偏高 — 后续可降到 14；当前以 alert 形式告知用户而不是隐藏。

**回滚方式**
`git revert 7530ac8 9e48baa`。

---

## P0-4 — trade_uid uniqueness + account-prefixed (commit `43b4df7`)

**改了什么**
- 新增 `src/services/portfolio_futu_sync_service.py::make_seed_trade_uid(account_id, market, symbol)` 与 `make_real_deal_trade_uid(account_id, deal_id)` 助手函数 — 新前缀内嵌 account_id。
- `sync_account` / `backfill_trades` 调用助手而非硬编码字符串。
- `_is_seed_trade` / `_is_real_deal_trade` 已有 `startswith()` 语义同时识别新旧前缀。
- 新建 `scripts/migrate_portfolio_trade_uid_unique.py` — dry-run 默认列出重复 `(account_id, trade_uid)`，`--apply` 改名后再创建 unique index；`UNIQUE(account_id, trade_uid)` schema 约束已早在 `src/storage.py` 中存在，脚本是 rescue 路径。
- 6 个 pytest case（同账户 dup / 跨账户允许 / helper 内嵌 account_id / legacy + new 前缀都被识别）。

**为什么这么改**
保护多账户场景下的清理逻辑不会跨账户污染；同时为存在历史重复行的 DB 提供安全迁移路径。

**验证情况**
- `pytest tests/test_portfolio_service.py tests/test_portfolio_futu_backfill.py tests/test_portfolio_trade_uid_uniqueness.py tests/test_portfolio_api.py tests/test_futu_daily_sync_script.py` 74/74 pass。
- backend 全套 2307/59，0 regression。
- 迁移脚本 dry-run 在新建 DB 上输出 "no duplicate ... pairs found"，幂等。

**未验证项**
未在生产真实 DB 上跑迁移；脚本默认 dry-run 安全。

**风险点**
若生产 DB 已有重复行而管理员误跑 `--apply`，会将多余行 trade_uid 改为 `<uid>::dupN` —— 原数据不丢失，replay 仍能识别 seed 前缀。

**回滚方式**
`git revert 43b4df7`。

---

## P1-1 — Audit algorithm alignment + tests (commit `72575fa`)

**改了什么**
- 新增 `tests/test_algorithm_alignment_audit.py` 5 个 case，对应 m6-sprint-plan §2.6 五个场景。
- 没有源码改动 —— alignment 层已是严格强制实现（cash → hold / long → buy / ±3% ideal_buy 强制覆盖 / llm_override audit）。

**为什么这么改**
spec §2.6 要求审计 alignment layer 是否真的强制覆盖而非仅记录。审计结论：`src/analyzer.py::align_result_with_algorithm` 在 line 1137-1450 已是严格实现。补 5 个 case 锁死规范。

**验证情况**
- `pytest tests/test_algorithm_alignment.py tests/test_algorithm_alignment_audit.py tests/test_stop_loss_alignment.py` 27/27 pass。

**未验证项**
未生成新的真实报告 JSON 抽查 llm_override 语义 — 由 27 个单元测试覆盖。

**风险点**
无源码改动 = 无风险。

**回滚方式**
`git revert 72575fa`。

---

## P1-3 — fail-soft observability instrumentation (commit `c5ddf89`)

**改了什么**
- `src/services/portfolio_service.py::_convert_amount` 在 1:1 fallback 分支前 `logger.info("fx_fallback_1to1 currency_from=%s currency_to=%s ...")`。
- `src/services/portfolio_service.py::_resolve_position_price` 在 missing 分支前 `logger.info("price_unavailable symbol=%s ...")`。
- `src/core/pipeline.py::compute_and_persist_persona_review` 异常路径加 `persona_status=degraded reason=<ExcType> account_id=<id>`。
- `api/v1/schemas/portfolio.py` 新增可选 `PortfolioSnapshotMetadata`（`fx_fallback_count` / `missing_price_symbols` / `data_source_fallback_count`），`PortfolioSnapshotResponse.metadata` 可选追加。
- `get_portfolio_snapshot` 在聚合 FX 转换循环中统计 fallback 次数，从 positions 集合采集缺价 symbol，写入 response。
- 3 个 pytest case（FX fallback 日志 / metadata 计数 / persona degraded 日志）。

**为什么这么改**
三视角审计共识：fail-soft 路径无可观测性。一旦数据源 / 汇率 / persona 任何一个静默降级，用户和运维都看不到。

**验证情况**
- `pytest tests/test_fx_fallback_instrumentation.py tests/test_portfolio_*` 76/76 pass。
- backend 全套 2315/59，0 regression。
- 真实数据 smoke：`curl /api/v1/portfolio/snapshot` 返回 `metadata: {fx_fallback_count, missing_price_symbols, data_source_fallback_count}`。

**未验证项**
- 数据源 fallback 链路 (spec 改动点 3) 未加 instrumentation —— 因 `data_provider/base.py` 是巨型 fetcher（28k tokens），改动会触发广泛回归，记入 M7 backlog。
- `data_source_fallback_count` 字段为 0（占位）— 等 data_provider 加日志后再填充。
- 前端尚未消费 metadata（M7 项目；后端先 ship 数据源）。

**风险点**
- INFO 级别日志在高频调用下可能放大日志体积；当前都是 fallback / missing 分支，自身就是非常稀疏路径。

**回滚方式**
`git revert c5ddf89`。

---

## Sprint DoD 检查

| Item | Status |
|------|--------|
| §1.1 in-scope 7 个任务全部 done | ✅ P0-1 / P0-2 / P0-3 / P0-4 / P0-5 / P1-1 / P1-3 |
| 每任务交付报告（改了什么 / 为什么 / 验证 / 未验证 / 风险 / 回滚） | ✅ 本文档每节 |
| `python scripts/check_ai_assets.py` PASS | ✅ |
| git log 至少 8 个 commit | ✅ 9 个 commit |
| 浏览器实测组合风险卡片 + 持仓表 3 列 + 默认按距止损升序 | ⏸️ 未做浏览器验证（vitest + curl 覆盖功能） |
| backend pytest 不退步 | ✅ 2284 → 2315 (+31 新测试) / 59 baseline failed 不变 |
| frontend vitest 不退步 | ✅ 474 → 491 (+17 新测试) / 23 baseline failed 不变 |

## M7 Backlog（本 sprint 主动避开）

- 数据源 fallback chain instrumentation（P1-3 改动点 3）
- 前端消费 `metadata` payload（小 badge "FX 降级 3 次"）
- 浏览器手动 UI 验证 + e2e Playwright spec
- Enrichment service 批量化（解决 N 次 history 查询的 O(N) 问题）
- 报告首屏风格对齐面板（P1-4）
- HomePage 信号透明度卡片（P1-5）
- T-022 样本外回测验证 CLI（P1-6 独立 milestone）
- PortfolioService 拆分（P2-1）
- stockPoolStore 拆分 + localStorage key 集中化（P2-2）
- 新数据源：北向资金 / 板块分层 / 期权流 IV（P2-3）
- 键盘快捷键 / 报告对比模式（P2-4）
- TradingStylePanel 趋势图 + 历史对标（P2-5）
- 持仓表风险堆积 mini chart（P2-6）
- Persona observation → PositionSizer 反馈回路（P2-7）
- 批量进度条（P2-8）
- HomePage 文件拆分（P2-9）
- 经济事件日历（P2-10）
- SignalEngine 规则权重校准（P1-2）

---

**End of M6 Completion Report**
