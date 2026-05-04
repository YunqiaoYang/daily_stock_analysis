# 报告结构与消费方契约

本文档记录分析报告从 LLM 原始输出到历史 API、Markdown、Web、Bot 和通知渠道的主要字段依赖。代码实现优先于本文；后续修改报告结构、Prompt、历史接口、Markdown 模板或通知展示时，应同步更新本文和 `docs/CHANGELOG.md`。

## 范围

- 覆盖 `AnalysisResult`、LLM 原始 `dashboard`、历史 API `AnalysisReport`、Markdown 报告、Web 报告组件、Bot 问答结果和通知模板。
- 不把 LLM 原始 `dashboard` 等同于 Web API 稳定契约。Web 稳定契约是 `api/v1/schemas/history.py` 暴露的 `meta/summary/strategy/details`。
- 不覆盖交易下单路径。报告字段如果影响真实盘或持仓同步判断，仍需按 `docs/api-web-desktop-contract-checklist.md` 的交易安全边界单独审核。

## 分层契约

| 层级 | 入口 | 稳定性 | 主要消费者 |
| --- | --- | --- | --- |
| LLM 原始输出 | `src/schemas/report_schema.py`、`src/analyzer.py` Prompt | 宽松解析，允许额外字段 | 分析器、持久化 raw_result、通知 fallback |
| 运行时结果 | `src/analyzer.py::AnalysisResult` | Python 内部对象 | pipeline、通知、历史保存、Bot ask |
| 持久化记录 | `src/storage.py::save_analysis_history()` | DB 字段 + `raw_result` + 可选 `context_snapshot` | 历史 API、Markdown 重建、价格监控 |
| 历史 API | `api/v1/schemas/history.py` | Web 主要稳定契约 | Web 首页/历史/报告抽屉/Chat 追问 |
| Markdown | `src/notification.py`、`src/services/history_service.py`、`templates/report_*.j2` | 用户可见格式契约 | 本地报告文件、Web Markdown 抽屉、通知渠道 |
| 通知渠道 | `src/notification_sender/*` | 最终 Markdown/text/image bytes | Telegram、企业微信、飞书、邮件等 |

## 原始报告字段

LLM 输出的主 schema 是 `AnalysisReportSchema`。关键字段组如下：

- 标量决策：`stock_name`、`sentiment_score`、`trend_prediction`、`operation_advice`、`decision_type`、`confidence_level`。
- `dashboard.core_conclusion`: `one_sentence`、`signal_type`、`time_sensitivity`、`position_advice.no_position`、`position_advice.has_position`。
- `dashboard.data_perspective.trend_status`: `ma_alignment`、`is_bullish`、`trend_score`。
- `dashboard.data_perspective.price_position`: A/HK 使用 `ma5/ma10/ma20/bias_ma5/bias_status`；美股可使用 `ema8/ema21/sma50/bias_ema8/bias_ema21/vwap/price_vs_vwap`；两类都应保留 `current_price`、`support_level`、`resistance_level`。
- `dashboard.data_perspective.volume_analysis`: `volume_ratio`、`volume_status`、`turnover_rate`、`volume_meaning`。
- `dashboard.data_perspective.chip_structure`: `profit_ratio`、`avg_cost`、`concentration`、`chip_health`。
- `dashboard.data_perspective.enhanced_indicators`: KDJ、Bollinger、ATR、broker queue、weekly、sector、MACD/RSI 等增强指标。
- `dashboard.data_perspective.chan_theory`: 缠论中枢、背驰、买卖点等结构化结果。
- `dashboard.intelligence`: `latest_news`、`risk_alerts`、`positive_catalysts`、`earnings_outlook`、`sentiment_summary`。`news_items` 是运行时注入字段，依赖 `extra="allow"` 保留。
- `dashboard.battle_plan.sniper_points`: A/HK 兼容 `ideal_buy`、`secondary_buy`、`stop_loss`、`take_profit`；美股可额外使用 `breakout_buy`、`pullback_buy`，并保留兼容字段。
- `dashboard.battle_plan.position_strategy`: `suggested_position`、`entry_plan`、`risk_control`。
- `dashboard.battle_plan.decision_reason`: 综合技术面、消息面和风险后的整体决策理由。
- `dashboard.battle_plan.decision_process`: 面向用户展示的决策过程列表，应至少说明技术面依据、新闻/情绪依据、风险约束和最终点位计划；该字段禁止承载模型内部推理原文。
- `dashboard.battle_plan.action_checklist`: 可执行检查项列表。
- 传统叙事字段：`analysis_summary`、`key_points`、`risk_warning`、`buy_reason`、`trend_analysis`、`technical_analysis`、`fundamental_analysis`、`news_summary` 等。

运行时 `AnalysisResult` 还会携带 `code`、`name`、`report_language`、`current_price`、`change_pct`、`market_snapshot`、`model_used`、`query_id`。`AnalysisResult.to_dict()` 会递归保留并四舍五入 `dashboard`、`market_snapshot`、`current_price`、`change_pct` 中的浮点数。

## 规范化与持久化

- `src/analyzer.py` 会宽松解析 LLM JSON：schema 校验失败会记录 warning，但仍尝试构造 `AnalysisResult`。
- `src/analyzer.py::_normalize_llm_payload()` 与 Agent `src/agent/orchestrator.py::_normalize_dashboard_payload()` 会合并 `decision_dashboard`，提升嵌套的 `intelligence`、`battle_plan`，补齐 summary/advice，并把结构化叙事字段转换为可展示文本。
- pipeline 在 LLM 之后继续补齐 `news_items`、chip structure、price position、volume analysis、enhanced indicators 和 chan theory。
- `src/utils/analysis_output.py::extract_strategy_payload()` 是点位字段、理由字段、决策过程、仓位策略和检查清单的公共提取器；修改点位或作战计划格式时必须确认 API、Markdown、通知都能继续提取。
- `src/storage.py::save_analysis_history()` 保存标量历史列、完整 `raw_result`、可选 `context_snapshot`，并把点位解析为数值列供历史列表/价格监控使用。
- `context_snapshot` 由 pipeline 构造，包含 `enhanced_context`、`news_content`、`realtime_quote_raw`、`chip_distribution_raw`。关闭 snapshot 保存时，历史 API 的部分详情字段会缺失。

## 历史 API 契约

`GET /api/v1/history` 返回列表摘要：

- `id`: 数据库主键，Web 选择、删除、新闻、Markdown、Chat 追问都依赖它。
- `query_id`: 分析任务关联 ID，批量分析时可能重复，不能作为 Web 主键。
- `stock_code`、`stock_name`、`report_type`、`sentiment_score`、`operation_advice`、`created_at`。

`GET /api/v1/history/{record_id}` 和兼容别名 `/api/v1/history/detail/{record_id}` 返回：

- `meta`: `id`、`query_id`、`stock_code`、`stock_name`、`report_type`、`report_language`、`created_at`、`current_price`、`change_pct`、`model_used`。
- `summary`: `analysis_summary`、`operation_advice`、`trend_prediction`、`sentiment_score`、`sentiment_label`。
- `strategy`: `ideal_buy`、`secondary_buy`、`stop_loss`、`take_profit` 及对应 reason 字段、`decision_reason`、`decision_process`、`position_strategy.suggested_position/entry_plan/risk_control`、`action_checklist`。
- `details`: `news_content`、`raw_result`、`context_snapshot`、`financial_report`、`dividend_metrics`、`belong_boards`、`sector_rankings`。

历史 API 只把 `dashboard` 暴露在 `details.raw_result` 中；若新增 dashboard 子字段希望 Web 稳定展示，应同步提升到 typed API 字段或明确由 Web 解析 raw JSON。

`GET /api/v1/history/{record_id}/news` 返回 `NewsIntelResponse`：`total` 与 `items[].title/snippet/url`。无新闻或 record/query_id 未命中时继续返回 200 和空 `items`。

`GET /api/v1/history/{record_id}/markdown` 返回 `MarkdownReportResponse`：只包含 `content`。Web 当前按 120s timeout 读取完整 Markdown；若历史记录存在但 `raw_result` 为空或损坏，会返回 500 并由 Web 抽屉显示读取失败/超时状态。

## Markdown 生成契约

Markdown 有多条生成路径，不应只改其中一条：

- 聚合日报：`NotificationService.generate_dashboard_report()`。开启 `REPORT_RENDERER_ENABLED` 时优先渲染 `templates/report_markdown.j2`，失败后回落 Python formatter。
- 企业微信精简版：`NotificationService.generate_wechat_dashboard()`，可使用 `templates/report_wechat.j2`。
- 简报：`NotificationService.generate_brief_report()`，可使用 `templates/report_brief.j2`。
- 单股通知：`NotificationService.generate_single_stock_report()`，不走 Jinja renderer。
- 历史 Markdown：`HistoryService.get_markdown_report()` 从 `raw_result` 重建 `AnalysisResult` 后手写渲染，不走 `templates/report_markdown.j2`。

Markdown 消费字段包括：

- 汇总行：`operation_advice`、`sentiment_score`、`trend_prediction`、`decision_type`。
- 标的信息：`code`、`name`、`report_language`、`market_snapshot`。
- 情报区：`dashboard.intelligence.*`，尤其 `news_items` 的 `published_date/source/title/snippet/url`。
- 核心结论：`dashboard.core_conclusion.one_sentence`、`time_sensitivity`、`position_advice`。
- 数据透视：trend、price、volume、chip、enhanced indicators、chan theory。
- 作战计划：sniper points、position strategy、action checklist、point reasons、decision process。
- 长仓止损触发方向统一按 `current_price <= stop_loss` 判断；`current_price >= stop_loss` 只表示价格仍在止损位上方，不应显示“触发止损”。
- 传统 fallback：`buy_reason`、`risk_warning`、`ma_analysis`、`volume_analysis`、`news_summary`。

已知风险：

- `templates/report_markdown.j2` 会把 `current_price` 与 sniper point 直接比较；如果 sniper point 是字符串或区间，Jinja 可能渲染失败并触发 fallback。改点位格式时必须覆盖 Jinja 和 Python 两条路径。
- Jinja 聚合模板和 Python fallback 对美股 `breakout_buy/pullback_buy`、增强指标、历史对比的展示不完全一致。
- 历史 Markdown 当前不是聚合模板的完整等价物，部分 enhanced indicators、chan theory 和历史对比仍可能不展示；dashboard 存在时应继续展示点位理由、仓位、检查清单和传统详细分析字段。

## Web 消费方

Web 通过 `apps/dsa-web/src/api/history.ts` 深度执行 snake_case 到 camelCase 转换。注意：`rawResult` 和 `contextSnapshot` 内部字段也会被转换，追溯区展示的不是后端原始 snake_case JSON。

主要依赖：

- `HistoryList`: 依赖 `HistoryItem.id` 作为选择、删除和后续详情 ID；`queryId` 仅展示/追踪。
- `ReportSummary`: 兼容同步分析 `AnalysisResult.report` 和历史 `AnalysisReport`；`meta.id` 是新闻、Markdown、追问入口的 record id。
- `ReportOverview`: 依赖 `meta.stockName/stockCode/currentPrice/changePct/createdAt`、`summary.analysisSummary/operationAdvice/trendPrediction/sentimentScore`、`details.belongBoards/sectorRankings`。
- `ReportStrategy`: 依赖 `strategy.idealBuy/secondaryBuy/stopLoss/takeProfit`、reason 字段、`decisionProcess`、`positionStrategy` 和 `actionChecklist`；`strategy` 缺失时隐藏，空对象会显示空点位卡。
- `ReportNews`: 需要 `recordId` 和 `NewsIntelResponse.items[]`；无 `recordId` 隐藏，无新闻显示空态。
- `ReportDetails`: 展示 `rawResult`、`contextSnapshot`，即使只有 `recordId` 也会展示追溯卡。
- `ReportMarkdown`: 调用 `/markdown`，期待 `{ content }`；timeout 显示报告加载超时文案，支持复制 Markdown 和纯文本。
- `ReportFilePanel/ReportFileWorkspace/ReportFilePage`: 消费 `report-files` 列表和文件内容，用于直接浏览 `reports/*.md`。
- `ChatPage`/`chatFollowUp`: 通过 URL `recordId` 拉取 `historyApi.getDetail(recordId)`，并把 `report.summary`、`report.strategy`、`report.meta.currentPrice`、`report.meta.changePct` 作为追问上下文。

兼容注意：

- 后端 `HistoryItem.id` 和 `ReportMeta.id` 虽然 schema 上是 Optional，但 Web 主流程把它当作历史 record id 使用；历史持久记录应保证存在。
- 后端 `ReportSummary.sentiment_score` 可选，但 Web `sentimentScore` 类型是必填，`ScoreGauge` 也按 number 使用；返回 `null` 需要同步 Web 容错或先在后端归一化。
- 删除、改名 `strategy` 点位、reason 字段、仓位策略或检查清单会影响 Web 报告、Markdown、单股通知和价格监控。

## Bot 与通知消费方

Bot：

- `/analyze` 和 `/batch` 主要提交后台任务，最终结果依赖通知服务推送，不直接消费 Web `AnalysisReport`。
- `/ask` 会消费 agent 结果中的 `dashboard` dict，格式化 `stock_name`、`decision_type`、`sentiment_score`、`trend_prediction`、`operation_advice`、`analysis_summary`、`risk_warning`，并从当前实现使用的 `dashboard.dashboard.battle_plan.sniper_points`、`dashboard.dashboard.intelligence.risk_alerts` 提取多股对比信息。
- 因此 dashboard 结构清理时，不能只保留 root-level `dashboard.battle_plan` 或 `dashboard.intelligence`；必须同步修改 `/ask` 读取逻辑，或保留当前嵌套形态，避免 Bot 多股问答丢点位和风险标记。

通知：

- `NotificationService` 直接消费 `AnalysisResult`，字段包括 `code/name/sentiment_score/trend_prediction/operation_advice/decision_type/report_language/model_used/market_snapshot`。
- 完整通知依赖 `dashboard.intelligence`、`dashboard.core_conclusion`、`dashboard.data_perspective`、`dashboard.battle_plan`。
- 通知缺 dashboard 时会回退到传统字段；缺 position advice 时会生成默认建议；缺指标时使用 `N/A`。
- 单个通知渠道失败不应拖垮整个 fanout；`send()` 以任一已配置渠道或上下文渠道成功为成功。
- 各 sender 只消费最终 Markdown/text/image：企业微信做字节切片，飞书转换 lark-md，Telegram 遇到 Markdown parse error 会回退纯文本，邮件/AstrBot 会转 HTML，Pushover 转纯文本。
- `MARKDOWN_TO_IMAGE_CHANNELS` 相关路径失败时应回退文本发送，不能因为图片渲染失败丢报告。

## 修改检查清单

修改报告结构、Prompt、Markdown 或消费方时至少检查：

- 是否改变了 `AnalysisResult.to_dict()`、`raw_result`、`context_snapshot` 或历史标量列的语义。
- 是否新增/删除/改名了 `dashboard.core_conclusion`、`data_perspective`、`intelligence`、`battle_plan` 字段。
- 是否仍保留 A/HK 点位 `ideal_buy/secondary_buy/stop_loss/take_profit` 与美股 `breakout_buy/pullback_buy` 的兼容关系。
- `extract_strategy_payload()` 是否仍能提取点位、reason 字段、决策过程、仓位策略和检查清单。
- 历史 API `meta/summary/strategy/details`、Web TS type 和组件是否同步。
- `ReportSummary`、`ReportMarkdown`、`ReportNews`、`ReportDetails`、`ChatPage` 追问路径是否覆盖。
- Jinja 模板、Python fallback、单股通知、历史 Markdown 是否都能渲染同一字段。
- Bot `/ask` 是否仍能从当前嵌套的 agent dashboard 里提取结论、点位和风险。
- 通知渠道是否仍能在单渠道失败、Markdown parse error 或图片生成失败时降级。
- 价格监控是否仍能从最近历史分析中解析 `ideal_buy/stop_loss/take_profit`，避免报告字段调整后监控规则消失。
- 涉及用户可见报告结构时，更新 `docs/CHANGELOG.md`；如果改 Prompt，按 `AGENTS.md` 要求在 PR 描述附最新完整 prompt。

## 相关验证命令

后端报告/API：

```bash
python -m pytest -q tests/test_report_schema.py tests/test_analysis_output_utils.py tests/test_analysis_history.py tests/test_analysis_api_contract.py tests/test_report_renderer.py tests/test_report_integrity.py tests/test_pipeline_api_single_stock_report.py tests/test_price_monitor_service.py
```

通知与 Bot：

```bash
python -m pytest -q tests/test_notification.py tests/test_notification_sender.py tests/test_pipeline_notification_image_routing.py tests/test_ask_command.py tests/test_bot_dispatcher_async.py tests/test_feishu_stream.py
```

Web 报告：

```bash
cd apps/dsa-web
npm run test -- src/components/report/__tests__/ReportOverview.test.tsx src/components/report/__tests__/ReportStrategy.test.tsx src/components/report/__tests__/ReportDetails.test.tsx src/components/report/__tests__/ReportMarkdown.test.tsx src/components/report/__tests__/ReportNews.test.tsx src/components/history/__tests__/HistoryList.test.tsx src/pages/__tests__/HomePage.test.tsx src/pages/__tests__/ChatPage.test.tsx
```

最小文档检查：

```bash
git diff --check -- docs/report-contract.md docs/local_runbook.md docs/TASKS.md docs/CHANGELOG.md docs/SESSION_LOG.md
```
