# P1 实施计划：富途赋能 P1 批次（接续 P0）

> 分支：`feat/p0-broker-queue-decision-core`（接续，不新开分支）
> 来源：`docs/futu-empowerment-analysis.md` §4 P1 三项
> 模式：沿用 P0 已验证的 6 步接线模式（Optional 追加 / fail-soft / 算法权威 / 分市场 / 可用率监测 / TDD）
> 基线：回归套件 **59 failed**（对比确认零回归）
> 约束：`AGENTS.md` §7「交易信号工业化」全部红线

---

## 取证结论（已直接验证，附 file:line）

### 工作项② 的真相（与原计划字面不同 — 已与用户确认范围）

`CHIP_PROFIT_HIGH` 规则 `signal_engine.py:686-693`：
```python
return profit > 80 and conc > 70
```
**两个叠加 bug**：
1. **口径 bug**：`profit_ratio` / `concentration_90` 在所有路径都是 **0-1 小数**
   （`realtime_types.py:195,201`；akshare 正常路径 `akshare_fetcher.py:1505,1509`；
   US fallback `pipeline.py:842,845`）。永远到不了 80/70 → **规则在所有市场所有路径全死**。
2. **语义反转**：`concentration_90` **越小越集中**（`realtime_types.py:201,247-255`：
   `<0.08` 高度集中 / `<0.15` 较集中 / `>=0.25` 较分散）。规则描述「集中度 > 70%」
   要表达「筹码集中」，但集中应是 `concentration_90 <` 小阈值，不是 `>`。

`_build_futu_chip_fallback`（`pipeline.py:744-780`）数据源是 `FutuPosition`（个人持仓），
**语义上算不出**市场级 `profit_ratio`（市场获利盘比例）和 `concentration_90`（筹码集中度）；
只有 `avg_cost`（从 `cost_price`）可诚实推导。US fallback（`pipeline.py:783-848`）已正确
输出 0-1 数值键，是正确的对照样板。

### 工作项① 的真相

`FutuQuoteFetcher`（`data_provider/futu_quote_fetcher.py`）当前 **0 个期权/snapshot 方法**
（`get_option_chain` / `get_option_expiration_date` / `OptionDataFilter` / `get_market_snapshot`
全仓库 0 调用，仅文档提及）。需从零建期权链封装。
`MarketSentimentService`（`src/services/market_sentiment_service.py:52`）构造函数无 fetcher 入口，
当前只依赖 yfinance/akshare。`temperature` 经 `_score_to_temperature`（`:466-473`）三档映射，
被 `MARKET_RISK_ON/OFF` 规则（`signal_engine.py:284-289`，规则函数 `:666-683`）消费 —
**这两条规则已经活跃**，所以「IV 更准 → temperature 更准 → 决策核改善」路径成立。

### P0 6 步接线模式（精确模板）

| 步 | 位置 | 操作 |
|---|---|---|
| 1 | `signal_engine.py:60-92` | `__slots__` 追加槽 + `__init__` 加 `Optional=None` kwarg + 赋值 `or {}` |
| 2 | service `as_dict()` 或 pipeline fetch helper | 扁平聚合 dict，键名供规则 `.get()` 读 |
| 3 | `pipeline.py`（参考 `_fetch_broker_queue_dict` `:247-307`） | 配置门控 + service 调用 + `logger.info` + 调监测 + fail-soft except |
| 4 | `pipeline.py`（参考 `_record_broker_queue_availability` `:309-340`） | `enhanced_context["data_source_availability"][key]=payload`；`error` 标记区分 bug 异常 vs 数据缺失 |
| 5 | `pipeline.py:1374-1397` | 调 fetch helper，结果作 kwarg 传 `SignalContext(...)` |
| 6 | `signal_engine.py` 规则函数 + `analysis_config.yaml` | 纯函数读 `ctx.<slot>.get(...)`；`_build_rules` 注册；YAML global rules + cn/us/hk `rule_overrides` |

---

## 实施顺序（用户确认：每项独立 commit + 逐项对比基线 59 failed 验证零回归）

**先易后难**：② → ③ → ①。理由：② 是纯逻辑修复零新依赖（最快锁定零回归基准）；
③ 数据已在 `enhanced_context` 无需新 fetch（中等）；① 需从零建富途期权 SDK 封装（最大，单独收尾）。

---

## 工作项②：修 CHIP_PROFIT_HIGH 口径+语义 bug，富途 fallback 补 avg_cost

**用户确认范围**：修阈值 bug（激活 A股正常路径+US fallback 既有数值键）+ 富途 fallback 只诚实补 avg_cost。

### TDD 步骤
1. **RED**：在 `tests/` 写测试：
   - 给 `chip_data={'profit_ratio':0.85,'concentration_90':0.10}`（高获利+紧集中），
     断言 `_rule_chip_high_profit` 返回 `True`（当前返回 False → RED）。
   - 给 `concentration_90=0.30`（分散），断言 `False`。
   - 给 `profit_ratio=0.50`，断言 `False`。
   - 富途 fallback：mock `FutuPosition`，断言输出 dict 含 `avg_cost`（float）+ `source` 标记，
     且 `profit_ratio`/`concentration_90` 为 `None`（不伪造）。
2. **GREEN**：
   - `signal_engine.py:693` 改为 `return profit > 0.80 and conc != 0 and conc < 0.15`
     （口径 0-1；语义：集中度小=集中；`conc != 0` 防 fallback/缺失的 0 误判为「极致集中」）。
     精确阈值对齐 `get_chip_status` 既有档位（`realtime_types.py:248` 的 `<0.15` 较集中）。
   - `pipeline.py:_build_futu_chip_fallback` 返回 dict 追加：
     `'avg_cost': cost_price`（float，>0 时）、`'source': 'futu_position_fallback'`、
     `'profit_ratio': None`、`'concentration_90': None`（诚实留空，规则不会误触）。
3. **验证**：跑 `_rule_chip_high_profit` 相关测试 + 回归套件，对比 59 failed。

### 触碰文件
- `src/services/signal_engine.py`（`:693` 一行核心修复 + 规则 docstring 更新口径说明）
- `src/core/pipeline.py`（`_build_futu_chip_fallback` 追加 3-4 个键）
- `tests/`（新增/扩充 CHIP_PROFIT_HIGH 口径+语义 + 富途 fallback avg_cost 测试）

### 风险与守护
- **算法权威**：仅修规则触发口径，不改 LLM 行为；规则产出经 `align_result_with_algorithm` 守门。
- **字段追加不删改**：fallback dict 只追加键，保留既有 4 个 display 键。
- **回归点**：`fill_chip_structure_if_needed`（`pipeline.py:1569`）消费 fallback dict，
  确认追加键不破坏展示层；CN `CHIP_PROFIT_HIGH` 权重 0.6（`yaml:291-293`）激活后，
  CN 个股 long_score 会变化 → 这是**预期的决策改善**，不是回归，但需在交付说明标注。

---

## 工作项③：板块强弱进决策核（SECTOR_LEADING 规则）

**关键取证**：`sector_sentiment` 已在 SignalContext 构造点（`pipeline.py:1387`）**之前**
fetch 完毕并挂在 `enhanced_context['sector_sentiment']`（`pipeline.py:1333-1341`），
**无需上移 fetch**，只需加槽 + 构造时取值传入 + 规则。

`SectorSentiment`（`sector_sentiment_service.py:24-33`）字段：
`strength_z`（核心量化）、`heat`（"leading"/"lagging"/"rotating_out"/"neutral"）、
`breadth_ratio`、`volume_ratio_vs_20d`。

### TDD 步骤（沿用 6 步接线）
1. **RED**：写测试，给 `sector_sentiment={'heat':'leading','strength_z':1.5}`，
   断言 `SECTOR_LEADING` 规则 `True`；`heat='rotating_out'` 断言 `SECTOR_ROTATING_OUT` `True`。
2. **GREEN**（按 6 步）：
   - **Step 1**：`signal_engine.py:60-71` `__slots__` 追加 `"sector_sentiment"`；
     `__init__` 加 `sector_sentiment: Optional[Dict]=None` + `self.sector_sentiment = sector_sentiment or {}`。
   - **Step 2**：pipeline fetch helper 内把目标股所属板块的 `SectorSentiment` 提取为扁平 dict
     `{'heat':..., 'strength_z':...}`（service 侧加 `as_signal_dict` 辅助 或 pipeline 侧提取）。
     注意：`get_sector_sentiment` 返回 `dict[str, SectorSentiment]`（四大板块），需选目标股板块；
     若无法映射个股→板块，取该市场最强板块或留空（fail-soft）。**此映射逻辑需取证个股板块归属来源**。
   - **Step 3**：`pipeline.py` 新增 `_build_sector_sentiment_dict(code, enhanced_context)`
     （从 `enhanced_context['sector_sentiment']` 提取，不重新 fetch）。
   - **Step 4**：`pipeline.py` 新增 `_record_sector_sentiment_availability(enhanced_context, ..., error=)`。
   - **Step 5**：`pipeline.py:1387` SignalContext 构造加 `sector_sentiment=sector_sentiment_dict`。
   - **Step 6**：`signal_engine.py` 加 `_rule_sector_leading`（读 `heat=='leading'` 或 `strength_z>1.0`，
     看多正权重，category `sentiment`）+ `_rule_sector_rotating_out`（`heat=='rotating_out'`，
     看空负权重）；`_build_rules` 注册；`analysis_config.yaml` global rules + 分市场 overrides
     （HK/US sector ETF/plate 数据准 → 权威；CN akshare 资金流映射近似 → 适度降权）。
3. **验证**：规则单测 + 回归套件，对比 59 failed。

### 触碰文件
- `src/services/signal_engine.py`（加槽 + 2 条规则 + 注册）
- `src/core/pipeline.py`（fetch helper + 监测方法 + 构造传参 + 个股→板块映射）
- `src/services/sector_sentiment_service.py`（可选：`as_signal_dict` 辅助方法）
- `strategies/analysis_config.yaml`（`SECTOR_LEADING`/`SECTOR_ROTATING_OUT` 权重 + 分市场覆盖）
- `tests/`（规则测试 + fetch helper 测试 + 监测块测试）

### 风险与守护
- **未决取证点**：个股 → 所属板块的映射来源（决定 fetch helper 选哪个 `SectorSentiment`）。
  实施前先 grep `get_owner_plate` / 个股板块字段，若无可靠映射则降级为「市场最强板块」或留空 fail-soft。
- **降级不阻断**：`sector_sentiment` 缺失/空 → 规则安全返回 False；可用率进 `data_source_availability.sector_sentiment`。
- **算法权威**：新规则产出算法信号经 `align_result_with_algorithm` 守门。

---

## 工作项①：期权 IV/Put-Call 接入 MarketSentimentService（US+HK 真 IV）

**用户确认范围**：完整实现 US+HK 真 IV，经 runtime_factory 注入 fetcher_manager 复用 OpenD 连接。

### 步骤
1. **新建富途期权 SDK 封装**（`data_provider/futu_quote_fetcher.py`）：
   - 取证 0：先用 Context7 / py-futu-api 官方文档确认 `get_option_chain` + `OptionDataFilter`
     + snapshot 取 IV 的精确签名（`docs/futu-empowerment-analysis.md:59` 提示 IV 不在期权链里，
     要对合约 code 做 snapshot/订阅）。
   - 新增 `get_index_option_iv(index_code, market)`：拉期权链 → 选 ATM 合约 → snapshot 取 IV。
     US：标的指数期权（如 SPX/VIX 体系）；HK：HSI 期权。fail-soft 复用 `_ensure_connected` 模板
     （`futu_quote_fetcher.py:116-132`，失败 `logger.error` + 返回 None）。
2. **MarketSentimentService 接入富途 IV**（`src/services/market_sentiment_service.py`）：
   - 构造函数加 `fetcher_manager`（或 `futu_fetcher`）可选参数（`Optional=None`）。
   - `_fetch_us_put_call_ratio`（`:332-342`）：富途 IV 优先，`^PCE` 降级 fallback。
   - `_fetch_hk_sentiment`（`:378-413`）：新增 HK IV 路径（当前无 put_call）。
   - `source_notes` 追加 `"futu:US_IV"` / `"futu:HK_IV"`；fail-soft 降级回 yfinance/akshare。
3. **依赖注入**（`src/core/runtime_factory.py` + `src/analysis_config.py`）：
   - `build_market_sentiment_service` 传入 `fetcher_manager`（复用 broker_queue 同款 OpenD 连接）。
   - `MarketSentimentConfig` 加 `futu_iv_enabled: bool=False`（`analysis_config.yaml` `market_sentiment` 段开关）。
4. **TDD**：mock `FutuQuoteFetcher` IV 路径，覆盖 US+HK fail-soft 降级到 `^PCE`/akshare 的分支；
   断言 IV 改善后 `temperature` 分类（含 `MARKET_RISK_ON/OFF` 触发）。
5. **验证**：单测 + 回归套件，对比 59 failed。

### 触碰文件
- `data_provider/futu_quote_fetcher.py`（新增期权 IV 方法）
- `src/services/market_sentiment_service.py`（接入富途 IV + fail-soft 降级）
- `src/core/runtime_factory.py`（注入 fetcher_manager）
- `src/analysis_config.py`（`MarketSentimentConfig.futu_iv_enabled`）
- `strategies/analysis_config.yaml`（`market_sentiment.futu_iv_enabled` + 可能重校 US/HK MARKET_RISK 权重）
- `tests/`（富途 IV 路径单测 + 降级分支）

### 富途期权 API 取证（已查 Context7，2026-05-22）
- `get_option_chain(code, start, end, option_type=OptionType.ALL, option_cond_type=OptionCondType.ALL)`
  返回 DataFrame：`code/name/option_type/strike_price/strike_time/stock_owner/lot_size`。
  **IV/Greeks 不在期权链里**，要对合约 `code` 做 `get_market_snapshot([opt_code])`。
- `get_option_expiration_date(code)` → `strike_time/option_expiry_date_distance`（选近月）。
- `get_market_snapshot(code_list)`：60 req/30s；期权合约 code 的 snapshot 带期权块（含 IV）—
  **精确 IV 字段名 docs 未列全，实施时打印实际 DataFrame columns 确认**（snapshot 对期权
  会带 option_implied_volatility / option_delta 等列）。
- **权限（关键，影响可行性）**：
  - HK 期权：非大陆客户 **免费 LV1**（snapshot IV 够用，**不需要 LV2**，与经纪队列不同）。
  - US 期权：HK/US 股票总资产 > $3000 则 **免费 LV1**；否则需购 OPRA。实施前确认账户达标
    （账户配额 300，见 [[reference-futu-entitlement]]，需另外确认 $3000 资产门槛）。
  - ATM 合约选取：用标的现价匹配 `strike_price` 最接近的近月 call/put。

### 风险与守护
- **最大不确定性**：富途期权 IV snapshot 的精确字段名（实施时打印 DataFrame columns 确认）。
- **配额**：snapshot 30 req/30s、期权链 10 req/30s（`docs/futu-empowerment-analysis.md:193`）→
  IV 查询要缓存（复用 `MarketSentimentService` 既有 `cache_ttl`）。
- **降级不阻断**：OpenD 宕机 / 无 LV2 / 期权数据缺失 → 全部 fail-soft 回 yfinance `^PCE`/akshare 波指，
  主流程不中断；可用率进 `source_notes`。
- **prompt 影响**：`temperature` 改善会影响 prompt 注入与 `MARKET_RISK_ON/OFF` 信号 →
  若不动 `SYSTEM_PROMPT` 文本本身则无需附 prompt diff（仅数据源变化），交付说明标注。

---

## 全局守护（三项通用，AGENTS.md §7）

- **字段追加不删改**：所有新 SignalContext 槽 / Schema 字段 `Optional=None`。
- **算法权威**：新规则产出算法信号经 `align_result_with_algorithm`（`analyzer.py:1137`）守门；
  LLM 仅 `llm_override`。
- **降级不阻断**：所有富途/外部调用 try/except fail-soft，OpenD 宕机不中断主流程。
- **可用率监测**：新数据源进 `data_source_availability.*`，带 `error` 标记区分 bug 异常
  （`error=True`，走 `logger.error(..., exc_info=True)`）vs 数据缺失/未授权（`error=False`）。
- **配置入口**：非敏感开关进 `analysis_config.yaml` 对应段；`.env` 仅 OpenD host/port/key。
- **逐项验证**：每项独立 commit 前跑回归套件，对比基线 **59 failed** 确认零回归（CN
  `CHIP_PROFIT_HIGH` 激活导致的 CN 个股 score 变化是预期决策改善，需在交付说明区分标注）。

## 交付结构（每项 commit + 最终汇总）
改了什么 / 为什么 / 验证情况 / 未验证项 / 风险点 / 回滚方式（单项 revert 即可）。
同步更新 `docs/CHANGELOG.md` `[Unreleased]` 扁平格式 + 相关 `docs/*.md`。
