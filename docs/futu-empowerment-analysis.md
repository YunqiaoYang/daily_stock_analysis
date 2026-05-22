# 富途 OpenAPI 全功能探索 + 项目赋能分析

> 数据驱动、信息驱动的富途 OpenAPI 能力盘点与赋能路线图。
>
> 生成日期：2026-05-22 ｜ 方法：3 路并行 Opus 4.7 子代理（API 全量调研 / 决策核集成点分析 / 代码级 gap 分析）交叉验证。
>
> 本文是**分析文档**，不改动任何代码；所有结论附 `file:line` 证据或官方文档 URL。落地实现需遵循 `AGENTS.md` §7「交易信号工业化（M5/M6 专项约束）」。

---

## 0. 一句话结论

**富途 OpenAPI 在「行情历史 + 港股实时报价 + 账户/持仓/自选同步」三件事上已被项目用好；但其真正高信号密度的能力（资金流向、经纪队列、订单簿失衡、条件选股、期权 IV/Greeks、多周期 K 线）几乎全部未进入交易决策核 `SignalContext` → `SignalEngine`。**

关键反常识发现（三路子代理一致证实）：

1. **不是 API 缺数据，而是项目的封装层把数据「取了不用」或「用了非富途源」。**
2. 已有的富途方法 `get_broker_queue` / `calculate_realtime_indicators` / `get_history_base` **零调用**（dead code）。
3. `FUTU_UPGRADE.md` 里被框定为「富途赋能」的分析信号项，**要么已用 akshare/efinance 实现（不需要富途），要么是孤儿代码（逻辑在、管道没接）**。
4. 真正只有富途能提供、且项目想要、却完全没建的能力是：**Level-2 订单簿失衡、逐笔主动买卖盘、期权 IV 面**。

---

## 1. 富途 OpenAPI 全功能盘点（当前 10.x，2026-05）

> 完整方法级清单见文末「附录 A」。这里按**信号密度**给出对本项目最相关的能力矩阵。

### 1.1 行情（Quote）— 决策最相关

| 能力 | SDK 方法 | 关键返回 | 市场 | 实时性 | 权限/配额 |
|---|---|---|---|---|---|
| 资金流向 | `get_capital_flow` | in_flow / main_in_flow / super / big / mid / sml，支持 INTRADAY/DAY/WEEK/MONTH | HK/US/CN | 盘中+历史 1-2y | 免订阅，30 req/30s |
| 资金分布 | `get_capital_distribution` | 超大/大/中/小单 流入流出 | HK/US/CN | 盘中 | 免订阅 |
| 经纪队列 | `get_broker_queue`（订阅 BROKER） | bid/ask 各经纪商 id/name/pos | **仅 HK** | 实时 | **需 HK LV2**（陆股通认证用户免费） |
| 订单簿/摆盘 | `get_order_book`（订阅 ORDER_BOOK） | 各档买卖价量+订单数；HK SF 逐单明细 | HK/US/CN | 实时 | HK 全深度需 LV2 |
| 逐笔成交 | `get_rt_ticker`（订阅 TICKER） | 价/量/方向(BUY/SELL/NEUTRAL)/类型 | HK/US/CN | 实时 | 最多 1000 笔 |
| 条件选股 | `get_stock_filter` | Simple(价/量/换手/量比/市值/PE/PB) + Financial(ROE/ROA/营收增速/负债率) + **CustomIndicator(MA/RSI/MACD/KDJ/BOLL 金叉死叉)** | HK/US/CN | — | 200 条/页，可按 plate 限定 |
| 板块 | `get_plate_list` / `get_plate_stock` / `get_owner_plate` | 行业/地区/概念板块及成分、个股所属板块 | HK/US/CN | 静态 | 10 req/30s |
| 市场快照 | `get_market_snapshot` | OHLC + **基本面块(PE/PE_TTM/PB/EPS/股息率/市值)** + **期权块(IV/delta/gamma/OI)** + 窝轮块 | HK/US/CN/SG | 快照 | **一次 400 码**，30 req/30s |
| 历史 K 线 | `request_history_kline` | OHLCV+换手+复权 | HK/US/CN/SG | 延迟/EOD | KLType 含周/月/60m；7 天滚动配额 |

### 1.2 衍生品（本项目当前 0 使用）

| 能力 | 方法 | 价值 |
|---|---|---|
| 期权链 | `get_option_chain` + `get_option_expiration_date` | 结构静态；IV/Greeks/OI 走 snapshot/订阅 |
| 窝轮牛熊 | `get_warrant` | HK 专属，含 leverage/IV/delta/回收价 |

### 1.3 基本面/研究（10.x 新增，偏美股，本项目 0 使用）

`get_financials_*`（财报）、`get_research_analyst_consensus`（分析师评级/目标价）、`get_corporate_actions_*`（分红回购拆股）、`get_shareholders_*`/`get_insider_*`（机构/内部人持仓）、`get_top_ten_buy_sell_brokers`（HK 十大经纪）、`get_daily_short_volume` / `get_short_interest`（沽空/做空数据）。

### 1.4 必须知道的硬约束（影响可行性，务必先读）

- **A 股实时行情**：富途 LV1 仅对**中国大陆实名认证用户**免费；全球/机构部署**拿不到 A 股实时行情**。→ 项目 A 股实时仍应以 akshare/efinance 为主，富途 A 股价值在历史 K 线与回填。
- **经纪队列仅 HK + 仅 LV2**：BMP/LV1 拿不到。
- **美股 L1 延迟 15 分钟**（无实时权限时）：项目已有「混合数据模式」应对（历史基准 + 外部实时价拼接）。
- **筹码分布、两融余额：富途无原生接口**。筹码须客户端用历史 K 线+成交量重建（项目已用 tushare/akshare 实现），两融可用沽空数据近似。
- **期权 IV/Greeks 不在期权链里**，要对合约 code 做 snapshot/订阅。
- **历史 K 线配额是最尖锐限制**：7 天滚动、按账户资产分级，多标的批量回填易耗尽（`get_history_kl_quota` 查询）。

---

## 2. 项目现状：富途到底用在哪（代码级证据）

### 2.1 已接通、有价值（保持）

| 方法 | 用途 | 证据 |
|---|---|---|
| `FutuDataFetcher.get_positions` | portfolio 同步 + `--serve` 持仓上下文 | `main.py:566`、`portfolio_futu_sync_service.py:421` |
| `FutuDataFetcher.get_account_info` | portfolio 同步 | `portfolio_futu_sync_service.py:425` |
| `FutuDataFetcher.get_history_deals` | 成交回填（deal_id 幂等） | `portfolio_futu_sync_service.py:331` |
| `FutuDataFetcher.get_orders` | 分析上下文 | `main.py:567` |
| `FutuDataFetcher.get_watchlist[_groups]` | 自选股名单来源 | `futu_stock_list_service.py:142,169` |
| `FutuQuoteFetcher.get_daily_data`→`request_history_kline` | 历史 K 线（喂全部指标） | `base.py:997,1030` |
| `FutuQuoteFetcher.get_realtime_quote` | HK 实时（manager 优先），A 股 fallback | `base.py:1214` |

### 2.2 取了不用 / 孤儿代码（浪费）

| 项 | 状态 | 证据 |
|---|---|---|
| `FutuQuoteFetcher.get_broker_queue` | **零调用**；且返回 `bid_brokers/ask_brokers`，而消费方 `_analyze_broker_queue` 期望 `bid_qty_total/ask_qty_total`——**形状都对不上，从未接通** | def 仅在 `futu_quote_fetcher.py:499`；pipeline 调 `analyze(history_df, code)` 不传 `broker_queue_data`（`pipeline.py:826,832`）→ 永远「数据不可用」（`stock_analyzer.py:1185`） |
| `FutuQuoteFetcher.calculate_realtime_indicators` + `get_history_base` | **整个 futu_assist.md「混合合成」特性零调用** | grep 仅得 def；实际 US 动量走 `USMomentumAnalyzer`，与此无关 |
| `_analyze_weekly_confirm`（周线确认） | **孤儿**：逻辑+配置 `enable_weekly_confirm` 在，但无人 fetch/传 `weekly_df` | `stock_analyzer.py:1219`；无 `K_WEEK`/`resample` 匹配 → 永远「周线数据不可用」 |
| `_analyze_sector_correlation`（相对强弱） | **孤儿**：pipeline 不传 `sector_data` | `stock_analyzer.py:1267,1284` |
| `format_positions_for_analysis` / `get_position_codes` / `subscribe_order_updates` | 仅测试脚本调用或零调用 | `scripts/test_futu_api.py` |

### 2.3 「以为是富途赋能、其实非富途已实现」（不需要富途）

KDJ / Bollinger / OBV / ATR 自适应阈值 / 配置化权重 **全部已用标准日 OHLCV 实现**（`src/stock_analyzer.py`）；资金流、板块情绪、市场情绪（VIX/Put-Call）**已用 akshare/yfinance 实现**（`capital_flow_service.py`、`sector_sentiment_service.py`、`market_sentiment_service.py`）。这些**不应**再标为富途待办。

---

## 3. 决策核集成点（让数据从「prompt 解释」升级为「决策」）

> AGENTS.md §7 红线：**「若声明资金流、板块情绪……改善了交易决策，必须进入 `SignalContext`、SignalEngine 规则、回测监测字段或组合风险模型；只注入 prompt 只能算解释增强。」**
>
> 当前 `capital_flow` / `sector_rotation` / `sector_sentiment` 都只挂在 `enhanced_context`（prompt-only，`pipeline.py:1024-1039,1185-1200`），**尚不算决策改进**。

### SignalContext 当前形状（`signal_engine.py:46-77`，`__slots__`）

`code / market / trend_analysis / patterns / market_sentiment / chip_data / chan_result / fundamental_signal(P2,未传) / news_signal(P2,未传)`。
构造点：`pipeline.py:1063-1071`（只传前 5 个；`fundamental_signal`/`news_signal` 槽位在 live path 实际为 None，相关规则休眠）。

### 标准落地配方（每条新数据都照此 4 步，满足 M5/M6）

1. `SignalContext.__slots__`(`52-54`)+`__init__`(`56-77`) 加 `Optional[...] = None` 槽位（**字段追加不删改**）。
2. `pipeline.py:1063-1071` 构造点传入（注意：`capital_flow` 当前在 `:1188` 才 fetch，**晚于** SignalContext 构造——需把 fetch 上移到 `:1063` 之前）。
3. `signal_engine.py:_build_rules`(`:220`) 加**纯函数规则**（产出算法信号，经 `align_result_with_algorithm`(`analyzer.py:1137`) 守门）。
4. `strategies/analysis_config.yaml` `signal_engine.rules` 注册权重 + 分市场 `rule_overrides`。

### 集成点矩阵

| 富途数据 | 目标服务 | 插入点 | 新增规则/字段 | 市场 |
|---|---|---|---|---|
| **经纪队列**（封装已在，零调用） | SignalEngine | 新 `broker_queue` 槽；在 `pipeline.py:863-879` 附近 fetch 并归一化键名后传入 `:1063` | `BROKER_INSTITUTIONAL_BUY`（复用 `stock_analyzer.py:1196-1215` 失衡数学 >0.3） | **HK**（LV2 实时），US（延迟但持续） |
| **资金流向**（已 fetch，prompt-only） | SignalEngine | 把 `:1188` 的 fetch 上移；加 `capital_flow` 槽 | `CAPITAL_INFLOW_STRONG`/`CAPITAL_OUTFLOW`（category `volume/flow`） | CN 主力（akshare），HK 连接流；US 仅量代理 |
| **板块强弱** | SectorSentimentService→SignalContext | `sector_sentiment_service.py` 加富途 plate 源；加 `sector_sentiment` 槽 | `SECTOR_LEADING`/`SECTOR_ROTATING_OUT`（sentiment） | HK/US（富途 plate 强），CN |
| **筹码分布修正** | 已接通规则 | `_build_futu_chip_fallback`(`pipeline.py:449-485`) 仅出展示 dict，缺数值键 → 修为输出 `profit_ratio`+`concentration_90` | 激活既有 `CHIP_PROFIT_HIGH`(`signal_engine.py:646`) | CN 原生；HK/US 代理 |
| **多周期周线** | PatternDetector/trend | `request_history_kline(KLType.K_WEEK)` 或本地 resample；接通孤儿 `_analyze_weekly_confirm` | `WEEKLY_TREND_CONFIRM`（trend） | 全市场 |
| **期权 IV/Put-Call** | MarketSentimentService | 替换不可靠的 yfinance `^PCE`(`market_sentiment_service.py:331`)，富途期权链供真 IV | 改善既有 `temperature`→`MARKET_RISK_ON/OFF` | US（富途期权），HK（HSI 期权） |
| **条件选股** | stock_screener_service（选股池上游） | 加富途 filter provider | 候选宇宙，非 SignalEngine 规则 | 全 |
| **账户净值** | PositionSizer + 组合风险 | `get_account_info` 真实净值替换 `pipeline.py:1124-1132` 的 `100000.0` 默认 | Kelly `capital` 输入（**口径不变**：仍用 avg-win/loss/win-rate） | HK/US |

---

## 4. 数据驱动的优先级排序（信号密度 ÷ 实施成本）

| 优先级 | 项 | 信号密度 | 成本 | 理由 | 仅富途? |
|---|---|---|---|---|---|
| **P0** | 经纪队列 → 决策接通 | 高(HK 主力盘口) | **极低** | fetch + 分析逻辑都在，只缺管道 + 键名归一 | ✅HK 是 |
| **P0** | 资金流 fetch 上移 → 进 SignalContext | 高 | 低 | 已 fetch，只差「从 prompt 搬进核」 | ❌(akshare) |
| **P0** | 周线确认接通（本地 resample） | 高(趋势过滤) | 低 | 孤儿逻辑+配置已在，resample 不需富途 | ❌ |
| **P1** | 筹码 fallback 输出数值键 | 中 | 极低 | 一处 dict 补字段即激活既有规则 | 部分 |
| **P1** | 板块强弱进核 + 富途 plate 源 | 中 | 中 | 富途 plate 覆盖好；CN 仍 akshare | 部分 |
| **P1** | 期权 IV/Put-Call（US/HK） | 高(波动率体制) | 中 | 富途期权链补真 IV；CLAUDE.md 已点名 VIX/Put-Call | ✅ |
| **P2** | Level-2 订单簿失衡 | 高(日内择时) | **高** | 全新 SDK 调用+分析器；日频系统边际收益待验证 | ✅ |
| **P2** | 条件选股 provider | 中(选股池) | 中 | 服务端筛选省客户端扫描 | 部分 |
| **P3** | 逐笔真 VWAP | 低(日频) | 高 | 现有 20 日估算够用 | ✅ |
| **P3** | 富途 plate 替代 akshare | 低 | 中 | 与现有 sector 服务冗余 | — |

**最高杠杆（P0）= 接通已有孤儿/已 fetch 的数据进决策核，几乎零新代码，且无需新数据源。** 这是数据驱动得出的反直觉结论：先收割沉没成本，再谈新建 Level-2。

---

## 5. 市场差异化（A/HK/US，遵循 §7「市场差异」）

- **A 股（政策市，重资金流+筹码）**：富途**无 A 股实时**（全球部署）→ 资金流/筹码继续 akshare/tushare；富途 A 股仅历史回填。规则权重应**重资金流**（`analysis_config.yaml:78` 已有注释）。
- **港股（夹层市场）**：富途**最强**——LV2 经纪队列、全深度订单簿、连接资金流。P0 经纪队列是 HK 独家高信号。
- **美股（机构市，重动量+VIX+Put/Call）**：富途期权链补真 IV/Put-Call；L1 延迟用既有混合模式；动量已由 `USMomentumAnalyzer` 覆盖。

---

## 6. 必守的工程约束（落地前 checklist）

- **降级不阻断**：所有富途调用 try/except fail-soft，OpenD 宕机不得中断主流程（参照 `capital_flow_service.py:96-98` 模型）。
- **字段追加不删改**：新 `SignalContext` 槽位/Schema 字段一律 `Optional=None`。
- **算法权威**：新规则产出算法信号，经 `align_result_with_algorithm` 守门；LLM 只能 `llm_override`，买点偏离 >±3% 必须写 override。
- **凯利口径**：账户净值只改 `capital`，不动 avg-win/loss/win-rate；样本不足用冷启动平滑。
- **阶段化监测**：新规则需记录可用率/命中率（参照 `source_notes` 模式 `capital_flow_service.py:39`）；样本不足不得宣称显著改善。监测块（`data_source_availability.*`）携带 `error` 标记区分「代码 bug 异常」(`error=True`) 与「数据缺失/未授权」(`error=False`)，异常路径走 `logger.error(..., exc_info=True)` 带栈日志。
- **配置入口**：非敏感开关进 `analysis_config.yaml`（需新增缺失的 `pattern_detection` / `extended_indicators` 段，§7 已点名）；`.env` 仅放 OpenD host/port/key。
- **prompt 变更审查**：若动 `SYSTEM_PROMPT`，PR 附前后 diff。

### 已知偏置与口径限制（落地后需持续校准）

- **经纪队列失衡是「席位数 proxy」而非成交量**：富途 BROKER 接口仅返席位明细不返成交量，`BrokerQueueService` 的 `imbalance` 按席位/挂单笔数计。`_SEAT_IMBALANCE_INSTITUTIONAL_THRESHOLD=0.3` 是**保守经验值、非成交量校准**，与 `stock_analyzer` 的成交量失衡阈值口径**不同**，待实盘席位数据回测后再校准。薄盘保护：买卖席位合计 < `_MIN_SEATS_FOR_SIGNAL=8` 时强制 `NEUTRAL`、`imbalance=None`，避免单席位边际（如 4 vs 2=0.33）误触机构买入。
- **`CAPITAL_OUTFLOW` 看空刹车的降级偏置（H3）**：该规则是看空刹车，`capital_flow` 数据缺失时不 fire（`get(...)` 返 None ≠ "outflow"）——这是系统**唯一「降级方向不保守」**的点：资金流数据没了反而更易过 long 阈值。刻意**不**在缺数据时强制看空（避免引入假看空），仅记录此偏置；可用率由 `data_source_availability.capital_flow`（结合 `error` 标记）监测，待覆盖率统计后评估是否需要补偿。

---

## 7. 建议的最小可验证起步（不含承诺，仅建议）

按数据驱动排序，**第一刀切「P0 经纪队列接通」**：fetch 已在、分析数学已在、只缺管道 + 键名归一 + 一条 `BROKER_INSTITUTIONAL_BUY` 规则 + HK `rule_overrides` 权重 + 可用率监测。单一 PR、HK-only、fail-soft、append-only，最符合「稳定性优先、最小改动」。其余按 §4 优先级逐项推进，每项独立 PR + 阶段指标。

---

## 附录 A：富途 OpenAPI 完整方法清单

<details><summary>展开（行情/衍生品/交易/基本面/推送 全量）</summary>

**行情实时（需订阅）**：`get_stock_quote`(QUOTE) / `get_order_book`(ORDER_BOOK) / `get_rt_ticker`(TICKER) / `get_broker_queue`(BROKER,仅HK-LV2) / `get_rt_data`(RT_DATA分时) / `get_cur_kline`(K_*) / `query_subscription`。推送 handler：`StockQuoteHandlerBase`/`OrderBookHandlerBase`/`TickerHandlerBase`/`CurKlineHandlerBase`/`RTDataHandlerBase`/`BrokerHandlerBase`。

**行情请求（免订阅）**：`get_market_snapshot`(400码/次,含基本面+期权块) / `request_history_kline` / `get_history_kl_quota` / `get_capital_flow` / `get_capital_distribution` / `get_rehab`(复权因子) / `get_market_state` / `get_global_state` / `request_trading_days` / `get_stock_basicinfo` / `get_ipo_list`。

**选股/板块/自选**：`get_stock_filter`(Simple/Financial/CustomIndicator) / `get_plate_list` / `get_plate_stock` / `get_owner_plate` / `get_user_security_group` / `get_user_security` / `modify_user_security` / `set_price_reminder` / `get_price_reminder`(+`PriceReminderHandlerBase`)。

**衍生品**：`get_option_expiration_date` / `get_option_chain`(+`OptionDataFilter`) / `get_warrant`(HK) / `get_future_info` / `get_referencestock_list`。

**基本面/研究（偏 US）**：`get_financials_statements` / `get_financials_revenue_breakdown` / `get_financials_earnings_price_move` / `get_research_analyst_consensus` / `get_research_rating_summary` / `get_valuation_detail` / `get_corporate_actions_dividends|buybacks|stock_splits` / `get_shareholders_overview|holding_changes|institutional` / `get_insider_holder_list|trade_list` / `get_company_profile|executives` / `get_top_ten_buy_sell_brokers`(HK) / `get_daily_short_volume` / `get_short_interest`。

**交易**：`get_acc_list` / `unlock_trade` / `accinfo_query` / `position_list_query` / `acctradinginfo_query`(可买卖量) / `get_margin_ratio` / `order_fee_query` / `place_order` / `modify_order` / `cancel_all_order` / `order_list_query` / `deal_list_query` / `history_order_list_query` / `history_deal_list_query`。推送：`TradeOrderHandlerBase`/`TradeDealHandlerBase`。

**配额**：订阅 = (股票×SubType) 对总数，按资产 100/300/1000/2000 分级；请求限速：历史 K 线首页 60/30s、快照/资金流/资金分布/交易日 30/30s、期权链/板块/IPO/自选 10/30s。

</details>

## 附录 B：官方文档来源

- https://openapi.futunn.com/futu-api-doc/  （行情/交易/权限 总览）
- 核心页：get-market-snapshot / get-capital-flow / get-capital-distribution / get-order-book / get-broker / get-ticker / get-stock-filter / get-plate-list / get-option-chain / get-warrant / request-history-kline / get-rehab / authority(权限分级)
- SDK：https://github.com/FutunnOpen/py-futu-api
