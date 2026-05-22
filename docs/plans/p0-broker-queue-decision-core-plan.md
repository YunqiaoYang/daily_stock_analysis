# 实施计划：P0 — 富途经纪队列接通交易决策核

> 存档日期：2026-05-22 ｜ 来源：`/plan` + code-explorer 实证取证 ｜ 基线 tag：v3.15.0
>
> 落地约束：`AGENTS.md` §7「交易信号工业化（M5/M6 专项约束）」。TDD，单一 PR，纯后端，HK-only，append-only，fail-soft。

## 需求复述

把 `FutuQuoteFetcher.get_broker_queue`（当前 **dead code，零调用**）的输出，经**键名归一化/聚合**后接进决策核 `SignalContext`，新增 `BROKER_INSTITUTIONAL_BUY` 规则进 `SignalEngine`，在 `strategies/analysis_config.yaml` 配 HK `rule_overrides` 权重，并补**数据源可用率监测**。严格遵守 M5/M6（Optional 追加、fail-soft、算法权威）。

## 取证发现的关键事实（决定方案的硬约束）

| 发现 | 影响 |
|---|---|
| `SignalContext` 用 `__slots__`（`signal_engine.py:52-54`）| 加字段**必须同步改 `__slots__` + `__init__`**，漏改会运行时 `AttributeError`（非静默） |
| **形状对不上**：fetcher 出 `bid_brokers/ask_brokers`（席位明细列表，**无成交量**），消费方 `_analyze_broker_queue` 读 `bid_qty_total/ask_qty_total`（聚合量）| 必须有**聚合层**把席位明细 → 聚合指标；否则即便接通也永远落「数据为空」NEUTRAL |
| 富途 BROKER 接口**只返席位明细，不返量** | 失衡只能用**席位数/挂单笔数**口径，不是成交量口径——需在 PR 描述里明确口径 |
| `capital_flow` 在 `pipeline.py:1188` fetch，**晚于** SignalContext 构造（`:1063`）| broker_queue fetch **必须上移到 `:1063` 之前** |
| BROKER 仅 **HK-LV2** 实时，US 延迟，**CN 不支持** | 必须分市场：HK 启用、US 降权+标注、CN 直接返回不可用（不抛） |
| `DataFetcherManager` **无 `get_broker_queue` 直通方法** | 需新增，仿 `base.py:1211-1222` 的 FutuQuoteFetcher 查找模式 |
| `fundamental_signal/news_signal` 已定义但 pipeline 未填充→规则休眠 | **这是要避免重蹈的覆辙**——必须确认 broker_queue 真的传进构造点 |
| `test_fundamental_news_signals.py` 是「新 Service→新 Context 字段→新规则」的**完整端到端先例** | 照搬其结构 |

## 关键 file:line 锚点（取证确认仍准确）

- `SignalContext`：`src/services/signal_engine.py:46-77`（`__slots__` 52-54，`__init__` 56-77）
- `_build_rules`：`src/services/signal_engine.py:223-301`
- 规则模板 `_rule_chip_high_profit`：`signal_engine.py:646-653`（读 ctx dict）
- 规则权重优先级：`_is_rule_enabled`(405-414) / `_get_rule_weight`(416-425) / `_market_override`(390-403)
- `SignalContext(...)` 构造点：`src/core/pipeline.py:1063-1071`
- capital_flow fetch（prompt-only，需参照）：`pipeline.py:1185-1200`
- fetcher 返回结构：`data_provider/futu_quote_fetcher.py:499-536`（出 `code/bid_brokers/ask_brokers`）
- 消费方失衡数学：`src/stock_analyzer.py:1167-1215`（期望 `bid_qty_total/ask_qty_total`，±0.3 阈值在 1197/1201）
- `BrokerQueueStatus` 枚举：`src/stock_analyzer.py:110-116`
- DataFetcherManager FutuQuote 查找模式：`data_provider/base.py:1211-1222`（`name=="FutuQuoteFetcher"` + `_call_fetcher_method`）
- 降级模板 `CapitalFlow` dataclass：`src/services/capital_flow_service.py:19-43`（frozen，Optional，source_notes，is_available）
- 配置加载：`src/analysis_config.py:572-634`（load_signal_engine_config）
- YAML signal_engine 段：`strategies/analysis_config.yaml:182-367`（rules 199-248，market_profile 265-367）
- 市场判定：`src/market_context.py:16-43`（`detect_market` → cn/hk/us）
- 测试先例：`tests/test_fundamental_news_signals.py`、`tests/test_signal_engine.py`（_ctx helper 64-72，规则单测 206-229）、`tests/test_market_profile.py`

## 实施阶段（TDD：每阶段先写测试 RED → 实现 GREEN）

### Phase 1 — 聚合层 + 服务（fail-soft，frozen dataclass）
新建 `src/services/broker_queue_service.py`，仿 `CapitalFlow`：
- `@dataclass(frozen=True) BrokerQueueSignal`：`code/market` + `bid_qty_total/ask_qty_total/imbalance`（Optional）+ `source_notes: list[str]` + `is_available` property。
- 把 fetcher 的 `bid_brokers/ask_brokers` 明细**聚合**成 `bid_qty_total/ask_qty_total`（口径：席位 `pos`/挂单笔数）→ 解决形状不匹配。
- 分市场门控：HK 调用；US 调用+标注延迟；**CN 直接返回空 + source_note，不抛**。
- 配置开关 `enabled`，OpenD 不可用/未授权时 fail-soft 返回空。
- TDD：`tests/test_broker_queue_service.py` — 聚合正确性、HK 可用、US 降级标注、CN 跳过、OpenD 异常 fail-soft。

### Phase 2 — DataFetcherManager 直通方法
`data_provider/base.py` 新增 `get_broker_queue(stock_code)`，复用 `_get_fetchers_snapshot()` 找 `name=="FutuQuoteFetcher"` + `_call_fetcher_method`（仿 `base.py:1211-1222`）。
- TDD：mock fetcher，验证找到/找不到 FutuQuoteFetcher 两种路径。

### Phase 3 — SignalContext 字段 + SignalEngine 规则
- `signal_engine.py`：`__slots__`(52-54) 加 `"broker_queue"` + `__init__`(56-77) 加 `broker_queue: Optional[Dict]=None` + `self.broker_queue = broker_queue or {}`（**两处同步**）。
- `_build_rules`(223-301) volume 段加 `BROKER_INSTITUTIONAL_BUY`（category `volume`）；新纯函数 `_rule_broker_institutional_buy(ta, ctx)` 仿 `_rule_chip_high_profit`(646-653)，读 `ctx.broker_queue`，复用 **±0.3** 失衡阈值。
- TDD：扩 `tests/test_signal_engine.py` 的 `_ctx` helper(64-72) 加 `broker_queue` 参数；加规则单测（仿 206-229），断言失衡>0.3 时 fire。

### Phase 4 — Pipeline 接线（关键：进核，非 prompt-only）
`src/core/pipeline.py`：在 `:1063` **之前** fetch broker_queue（门控+try/except，仿 1185-1200），构造点 1063-1071 加 `broker_queue=<fetched>`。
- TDD：pipeline 集成测试验证 broker_queue 确实传进 SignalContext（防止重蹈 fundamental_signal 休眠覆辙）。

### Phase 5 — 配置 + 可用率监测
- `analysis_config.yaml`：`signal_engine.rules`(199-248) 加 `BROKER_INSTITUTIONAL_BUY` 默认权重；`market_profile.hk.rule_overrides`(327-367) HK 标定；US 降权；CN 不配/disabled。
- 可用率：broker_queue 的 `source_notes`/availability 挂进监测上下文（补 §7「数据源可用率进监测」当前空白）。
- TDD：`tests/test_market_profile.py` 加 HK fire / US 降级 / CN 不支持。

### Phase 6 — 验证 + 文档
`./scripts/ci_gate.sh` + `pytest -m "not network"` + 文档更新（`docs/FUTU_API.md` 标记经纪队列已接通 + `docs/CHANGELOG.md` `[Unreleased]` 加 `- [新功能] ...`）。

## 风险

| 级别 | 风险 | 缓解 |
|---|---|---|
| **HIGH** | 富途 BROKER 不返成交量，失衡口径是席位/笔数而非量——信号意义可能被误读 | PR 描述明确口径；规则权重保守起步，靠回测验证 |
| **HIGH** | 无法本地实测（需 OpenD + HK-LV2 授权）| 全程 mock 测试；fail-soft 保证 OpenD 缺失不破坏主流程；标注「未经实盘 OpenD 验证」 |
| MED | `__slots__` 漏改一处→运行时报错 | 测试覆盖 SignalContext 构造 |
| MED | broker_queue 像 fundamental_signal 一样接了构造但实际 None | Phase 4 集成测试专门验证 |
| LOW | YAML 权重与代码默认不一致 | 遵循现有 YAML-override 优先级 |

**复杂度：MEDIUM**（聚合层 + 4 处接线 + 分市场配置 + 全 mock 测试）。纯后端，append-only，HK-only，fail-soft，零回归风险。

## 交付结构（完成时填写）
- 改了什么 / 为什么 / 验证情况 / 未验证项 / 风险点 / 回滚方式
