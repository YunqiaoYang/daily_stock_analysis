# 多策略选股系统

本文档同时承担两件事：

1. 记录本次新增选股系统前做过的外部调研结论
2. 说明当前项目里的实现范围、接口和后续扩展计划

## 调研结论

这次没有照着单一产品去“抄一个选股公式”，而是先看了几类主流选股器的共性，结论很一致：成熟产品几乎都不是只靠一个因子，而是把选股拆成 `市场范围 + 预设策略 + 多维过滤/评分 + 事件/新闻验证`。

### 1. 主流产品的共同结构

- `Finviz`：官方帮助页明确把 Screener 定义为“在大量股票数据中按筛选条件返回结果”，并强调“基本面 + 技术面一体化”；同时内置 `Top Gainers / New High / Most Active / Unusual Volume / Overbought / Earnings / Major News` 等事件型信号。
  - 来源：https://finviz.com/help/screener.ashx
- `TradingView`：官方文档说明其 Stock Screener 支持多市场、多保存方案，并把筛选条件拆成 `Security info / Market data / Technicals / Financials / Dividends / Valuation / Growth / Margins & Ratios` 等大类。
  - 来源：https://www.tradingview.com/support/solutions/43000718866-tradingview-stock-screener-trade-smarter-not-harder/
- `Futu`：帮助文档说明选股器覆盖港股、美股、日股、沪深等多个市场，支持“预设策略 + 自定义策略”，并可按 `行情 / 估值 / 技术 / 分析师评级` 等维度组合过滤；技术面解读还会给出指标情绪与历史回测。
  - 来源：https://www.futuhk.com/hans/manual/topic11_137
  - 来源：https://support.futunn.com/topic588
- `东方财富`：官方选股器页面是典型的“条件选股”范式，强调基于条件组合筛选结果；东方财富功能说明则把能力拆到 `特色选股 / 资金关注 / 热门专题 / 形态趋势 / 价值关注` 这类面向策略的入口。
  - 来源：https://data.eastmoney.com/xuangu/
  - 来源：https://caifuhao.eastmoney.com/news/20210201135821960532520

### 2. 长线与短线通常不是同一套因子

- `Charles Schwab` 的说明比较典型：基本面更适合中长期候选筛选，技术面更适合短线和择时；更合理的方式是“先用基本面挑股票，再用技术面决定买点/卖点”。
  - 来源：https://www.schwab.com/learn/story/how-to-pick-stocks-using-fundamental-and-technical-analysis
- `Morningstar` 的低估值体系也说明了另一种主流路线：低估值并不是单看 PE，而是看 `当前价格 vs 公允价值估计 + 不确定性`。
  - 来源：https://www.morningstar.com/help-center/morningstars-approach-to-investing/morningstars-stock-ratings
- `Zacks` 的 Style Scores 则体现了“风格化打分”路线：把 Value / Growth / Momentum / VGM 做成互补评分，而不是硬编码成单一公式。
  - 来源：https://www.zacks.com/style-scores-education/

### 3. 对本项目的落地启发

结合本项目已有能力，选股系统最适合做成四层：

1. `股票池层`：先决定从哪里筛股票
2. `量化因子层`：按市场和策略计算数据分
3. `新闻/事件层`：只给前排候选补新闻，做催化与风险修正
4. `输出层`：统一返回排序、理由、风险和新闻证据

这样既能支持短线/长线/热点/低估值多种逻辑，也能复用项目现有的行情、技术分析、基本面聚合和新闻搜索能力。

## 当前实现

### 支持的市场

- `cn`
- `hk`
- `us`
- `all`

### 支持的股票池来源

- `custom`：直接传股票代码
- `watchlist`：优先读取富途自选股/分组，失败时按现有回退逻辑退到 `STOCK_LIST`
- `stock_list`：读取后端配置的 `STOCK_LIST`
- `local_history`：读取本地数据库里已有较完整历史行情的股票

### 支持的策略

- `ultra_short`：超短线，偏 1-5 日量价爆发、近端突破、短事件催化
- `short_term`：短线，偏趋势延续、量能确认、靠近均线/前高
- `long_term`：长线，偏长期趋势、估值、盈利质量、股息
- `hot_theme`：近期热点，偏涨幅、量能、资金、板块/龙虎榜、新闻密度
- `popular`：热门股，偏成交活跃、振幅、关注度和新闻覆盖
- `undervalued`：低估值，偏 PE/PB/股息/ROE/增长与趋势下限

### 数据分与新闻分

当前实现采用两段式：

1. 先用行情、历史 K 线、技术分析、可用基本面做 `data_score`
2. 再只对前排候选补新闻，得到 `news_score`

最终 `total_score` 会按策略类型动态混合：

- 超短线/热点/热门：新闻权重更高
- 长线/低估值：数据权重更高

这样做是为了控制成本与时延，避免对整个股票池都做重新闻检索。

### 市场支持差异

当前项目里：

- A 股：技术面、估值、增长、财报、股息、资金流、龙虎榜、板块榜单支持最完整
- 港股 / 美股：以历史价格、实时估值字段、技术结构和新闻支持为主

这意味着：

- `long_term` / `undervalued` 在 A 股上信息最完整
- 港股 / 美股也能跑，但基本面因子会按现有数据能力做降级

这是当前项目数据现实决定的，不是策略本身的限制。

## API

### 运行选股

`POST /api/v1/screener/run`

示例：

```json
{
  "strategy": "hot_theme",
  "market": "cn",
  "universe_type": "custom",
  "codes": ["600519", "300750", "002594"],
  "candidate_limit": 30,
  "result_limit": 10,
  "include_news": true,
  "news_top_k": 8,
  "news_per_stock": 3
}
```

响应会返回：

- 股票代码、名称、市场、信号和排序
- `data_score / news_score / total_score`
- 关键因子快照
- 选中理由与风险点
- 新闻证据列表
- 本次股票池解析结果

## 实现位置

- 服务层：`src/services/stock_screener_service.py`
- API Schema：`api/v1/schemas/screener.py`
- API 路由：`api/v1/endpoints/screener.py`

## 设计取舍

这版刻意没有做以下事情：

- 没有引入新的定时任务或后台扫描器
- 没有额外新增 `.env` 配置项
- 没有做全市场离线因子库
- 没有直接加 Web 页面

原因很简单：先把后端能力和接口稳定下来，保证能在现有项目里复用，再决定是否继续扩展成 UI、报告模板或定时榜单。

## 后续计划

下一阶段建议按下面顺序扩展：

1. 增加 `GET /api/v1/screener/options`，让前端直接拉可选策略和说明
2. 把 `local_history` 以外的“全市场股票池”接到本地索引或可配置 CSV/快照
3. 为热点策略补 `social sentiment` 与主题词聚类
4. 为长线/低估值策略补更强的跨市场基本面支持
5. 给 Web 工作台增加选股面板、筛选历史和收藏结果
