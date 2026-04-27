# 数据源 fallback 与异常文案

本文记录当前行情、基本面与新闻数据源的优先级、降级语义、超时边界和用户可见提示。代码实现优先于本文；若后续实现调整，应同步更新本文件。

## 范围

- 覆盖 A 股、港股、美股的日线行情、实时行情、基本面聚合、新闻搜索与报告/API 可见状态。
- 不覆盖 Futu 交易下单路径。交易相关改动仍需单独检查风控、审计、幂等、`acc_id` 使用和默认禁止真实盘；这是交易改动的审查要求，不代表当前 `FUTU_TRADE_ENV` 运行默认值，实际交易配置见 `docs/FUTU_API.md`。
- 外部依赖的离线验证、网络烟测、公共 SearXNG 实例和 rate limit 风险边界见 `docs/network-validation-boundaries.md`。

## 核心入口

| 能力 | 入口 | 主要返回 | 失败语义 |
| --- | --- | --- | --- |
| 日线行情 | `DataFetcherManager.get_daily_data()` | `(DataFrame, source_name)` | 非美股按 fetcher priority 逐个尝试；全部失败抛 `DataFetchError` |
| 实时行情 | `DataFetcherManager.get_realtime_quote()` | `UnifiedRealtimeQuote` 或 `None` | 单源失败继续切换；全部失败返回 `None` |
| 基本面聚合 | `DataFetcherManager.get_fundamental_context()` | `fundamental_context` dict | fail-open，返回 `ok/partial/failed/not_supported` 结构 |
| 新闻搜索 | `SearchService.search_stock_news()` | `SearchResponse` | 单 provider 失败继续切换；全部失败返回 `success=False` |
| 分析流程 | `StockAnalysisPipeline.analyze_stock()` | `AnalysisResult` | 实时行情、筹码、基本面失败不终止主流程；日线无可用历史才阻断 |

## 日线行情优先级

默认 fetcher 在 `DataFetcherManager._init_default_fetchers()` 中注册，并按 `priority` 升序执行：

| Fetcher | 默认优先级 | 适用说明 | 配置入口 |
| --- | ---: | --- | --- |
| `TushareFetcher` | `-1` 或 `2` | 配置并初始化 `TUSHARE_TOKEN` 后提升为最高优先级；未配置时保持备用 | `TUSHARE_TOKEN`, `TUSHARE_PRIORITY` |
| `EfinanceFetcher` | `0` | A 股默认高优先级，东财接口；库调用用线程软超时包裹 | `EFINANCE_PRIORITY`, `EFINANCE_CALL_TIMEOUT` |
| `AkshareFetcher` | `1` | A 股/港股常用免费源，含东财/新浪/腾讯等入口 | `AKSHARE_PRIORITY` |
| `FutuQuoteFetcher` | `1` | 仅 `FUTU_ENABLED=true` 且 `futu-api` 可用时注册；可提供港股历史/实时行情 | `FUTU_ENABLED`, `FUTU_QUOTE_PRIORITY` |
| `PytdxFetcher` | `2` | A 股通达信备用源 | `PYTDX_PRIORITY`, `PYTDX_HOST`, `PYTDX_PORT`, `PYTDX_SERVERS` |
| `BaostockFetcher` | `3` | A 股历史行情备用源 | `BAOSTOCK_PRIORITY` |
| `YfinanceFetcher` | `4` | 国际兜底源；美股/美股指数会被直接路由到该 fetcher | `YFINANCE_PRIORITY` |

美股股票和美股指数在 `get_daily_data()` 中走快速路径，只调用 `YfinanceFetcher`，避免落入 A 股源导致复权口径或超时问题。`YfinanceFetcher` 内部在 Yahoo/yfinance 失败时，会对美股股票尝试 Stooq 日线 CSV 兜底；Stooq 仍失败后才抛出 Yahoo 相关 `DataFetchError`。

非美股按全局 fetcher priority 顺序尝试。每个 fetcher 失败都会写入 `errors`，并记录 `[数据源失败]` 与 `[数据源切换]` 日志；全部失败时抛出包含各源摘要的 `DataFetchError`。

## 实时行情优先级

实时行情总开关是 `ENABLE_REALTIME_QUOTE`。关闭后 `get_realtime_quote()` 直接返回 `None`，分析流程会记录“实时行情获取失败或已禁用，将使用历史数据进行分析”。

### A 股

默认实时优先级由 `REALTIME_SOURCE_PRIORITY` 决定；未显式配置时默认：

```text
tencent,akshare_sina,efinance,akshare_em
```

若配置了 `TUSHARE_TOKEN` 且未显式设置 `REALTIME_SOURCE_PRIORITY`，`src.config.Config._resolve_realtime_source_priority()` 会自动变为：

```text
tushare,tencent,akshare_sina,efinance,akshare_em
```

当前支持项：

- `tencent`: 腾讯财经，单股查询，量比/换手率/PE/PB 覆盖较好。
- `akshare_sina`: 新浪财经，单股查询，稳定但字段较少。
- `efinance`: 东财 efinance，全量接口，字段较全但更易限流。
- `akshare_em`: AkShare 东财全量接口，字段较全但更易限流。
- `tushare`: Tushare Pro，需积分/权限。

第一个返回 `has_basic_data()` 的源成为主结果；若量比、换手率、PE/PB、市值、振幅等补充字段缺失，会最多再尝试一个后续源补字段。所有源失败时返回 `None`，并记录 `[实时行情] <code> 所有数据源均失败，降级处理: ...`。

`PREFETCH_REALTIME_QUOTES` 只影响批量预取：当股票数不少于 5，且前两个实时源中包含 `efinance/akshare_em/tushare` 这些会触发预取路径的源时才执行；其中 `efinance/akshare_em` 可借首股请求填充全量缓存，`tushare` 仅预热首股。可设为 `false` 禁用，避免东财类全市场拉取。

### 港股

港股实时行情不走 A 股 `REALTIME_SOURCE_PRIORITY`：

1. 若注册了 `FutuQuoteFetcher`，先尝试 Futu OpenD。
2. Futu 失败或未注册时，只调用一次 `AkshareFetcher.get_realtime_quote(source="hk")`。
3. 失败后返回 `None`，并记录“港股 <code> 无可用数据源”。

该设计避免港股代码被反复送入 A 股东财/新浪/腾讯链路。

### 美股

美股股票和美股指数实时行情只走 `YfinanceFetcher`：

- 美股指数先通过 `us_index_mapping` 转换到 Yahoo Finance 符号。
- 美股股票优先 `ticker.fast_info`，失败后尝试 `ticker.history(period="2d")`。
- 美股股票在 yfinance 实时链路为空或失败时，会尝试 Stooq 免密钥行情兜底。
- Stooq 能提供最新交易日价格、成交量和基于可用元数据估算的成交额、量比、换手率；PE/PB 等估值字段仍可能为空。

## 基本面聚合

基本面聚合由 `ENABLE_FUNDAMENTAL_PIPELINE` 控制，默认启用，但应视为辅助上下文，不应阻断技术面/新闻主链路。

- A 股：聚合 `valuation/growth/earnings/institution/capital_flow/dragon_tiger/boards`。
- ETF：能取到估值则返回 `partial`，不支持的块标记 `not_supported`。
- 港股/美股：整体返回 `not_supported`，原因是 `market not supported`。
- 异常：调用方捕获后使用 `build_failed_fundamental_context()` 返回 `failed` 结构。

超时是 best-effort 软超时：

- `FUNDAMENTAL_STAGE_TIMEOUT_SECONDS`: 基本面阶段总预算，默认 `1.5` 秒。
- `FUNDAMENTAL_FETCH_TIMEOUT_SECONDS`: 单能力源预算，默认 `0.8` 秒。
- `FUNDAMENTAL_RETRY_MAX`: 重试次数，默认 `1`。
- `FUNDAMENTAL_CACHE_TTL_SECONDS`: 短缓存 TTL，默认 `120` 秒。

`fundamental_context` 会带 `coverage`、`source_chain` 和 `errors`。分析流程会 best-effort 写入 `save_fundamental_snapshot()`，写入失败只记 debug 日志，不影响报告生成。

## 新闻搜索

搜索服务的配置型 provider 顺序为：

```text
Bocha -> Tavily -> Brave -> SerpAPI -> MiniMax -> SearXNG -> MCPWebSearch
```

美股普通新闻查询会先尝试免密钥 RSS 兜底源：

```text
YahooFinanceRSS -> GoogleNewsRSS -> BingNewsRSS
```

若 RSS 成功并通过时效/相关性过滤，就直接返回；否则继续尝试配置型 provider。新闻窗口由 `NEWS_STRATEGY_PROFILE` 与 `NEWS_MAX_AGE_DAYS` 共同决定，实际窗口为两者代表天数的最小值。

普通股票新闻搜索中，provider 失败、配额耗尽、鉴权失败会记录 error，并可能进入冷却；搜索成功但过滤后为空会继续尝试下一 provider。所有 provider 都失败时返回：

```text
success=False, provider="None", error_message="所有搜索引擎都不可用或搜索失败"
```

搜索成功但全部结果被过滤时返回 `success=True, provider="Filtered", results=[]`，表示搜索链路可用但近期有效新闻为空。

多维度情报搜索 `SearchService.search_comprehensive_intel()` 是按维度轮转 provider 的预算型搜索；某个维度失败时不保证继续尝试同维度的下一个 provider。搜索验证和故障归因时应区分普通新闻搜索的逐 provider fallback 与多维度情报搜索的预算轮转行为。

## 用户可见提示

| 场景 | 用户/API/报告可见行为 | 主要日志或字段 |
| --- | --- | --- |
| 日线全部失败且无近期本地历史 | 分析任务失败，错误包含 `获取/保存数据失败: ...` | `[数据源终止]`, `DataFetchError` |
| 日线刷新失败但数据库有 7 天内不少于 20 条历史 | 继续分析，使用本地历史数据 | `使用近期本地历史数据继续分析` |
| 实时行情失败或禁用 | 报告继续生成；实时字段可能为空或用历史价补齐 | `实时行情获取失败或已禁用` |
| 股票实时 API 未找到行情 | `/api/v1/stocks/{stock_code}/quote` 返回 404 | `message=未找到股票 ... 的行情数据` |
| Agent 工具取不到实时行情 | 工具返回 `error` 与 `note`，提示继续用历史数据 | `No realtime quote available...` |
| 基本面不支持或失败 | 报告/历史结构里保留 `fundamental_context.coverage/errors/source_chain` | `not_supported/partial/failed` |
| 新闻源失败 | 报告不因单源失败中断；无新闻时按数据面为主 | `SearchResponse.error_message`, provider 日志 |

报告 Prompt 明确要求：字段为 `N/A` 或缺失时写“数据缺失，无法判断”，禁止编造。

## 维护检查清单

修改数据源或 fallback 行为时至少检查：

- 是否新增了配置项；如有，必须同步 `.env.example` 和相关文档。
- 单一数据源失败是否仍 fail-open；日线主数据除外，除非有本地历史兜底。
- A/HK/US 是否仍按各自路由，尤其不要让港股实时行情落入 A 股 source priority。
- 美股是否仍避免 AkShare A 股链路，Yahoo/yfinance 与 Stooq 的字段口径是否写清。
- `source_chain/coverage/errors` 是否保留结构化信息，避免只剩日志。
- 用户可见错误是否稳定、可定位，且不泄露密钥、token、完整请求头。
- 新增或调整真实外部请求测试时，是否按 `docs/network-validation-boundaries.md` 标记为非阻断网络 smoke，而不是混入默认离线 gate。

## 相关验证命令

```bash
python -m pytest tests/test_fetcher_logging.py tests/test_hk_realtime_routing.py tests/test_stooq_fallback.py tests/test_search_news_freshness.py tests/test_fundamental_context.py
python -m py_compile data_provider/base.py data_provider/yfinance_fetcher.py src/search_service.py src/core/pipeline.py src/config.py
git diff --check
```
