# 任务队列

本文档记录可执行任务队列。任务完成后应把关键动作和验证证据补到 `docs/SESSION_LOG.md`。

## Active Queue

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| T-000 | Done | M0 | 初始化持久项目记忆文档 | `docs/ROADMAP.md`、`docs/TASKS.md`、`docs/DECISIONS.md`、`docs/SESSION_LOG.md`、`docs/env_setup.md`、`docs/local_runbook.md` 存在并贴合当前仓库 |
| T-001 | Done | M1 | 梳理数据源 fallback 与异常文案 | A/HK/US 主要数据源优先级、失败降级、超时和用户可见提示已记录到 `docs/data-source-fallback.md` |
| T-002 | Done | M2 | 建立 API / Web / Desktop 联动检查清单 | 涉及认证、任务队列、报告载荷和历史接口的改动能按清单评估兼容性 |
| T-003 | Done | M3 | 收敛报告结构与通知消费方契约 | Markdown、API 历史、Web 抽屉、Bot 和通知模板的字段依赖被记录 |
| T-004 | Done | M4 | 梳理发布、Docker、桌面打包和日常任务 runbook | CI、Docker、Release、桌面端构建和回滚路径有对应说明 |
| T-005 | Done | M2 | 修复首页日志栏点击后完整日志页长期停留在“正在读取 Markdown 报告...” | 点击任一日志文件后能进入完整日志页并稳定展示 Markdown 内容；读取中、空文件、读取失败分别有明确状态 |
| T-006 | Done | M3 | 修复历史分析详情与完整报告数据缺失 | 历史分析右侧详情栏展示完整策略点位信息；点击“显示完整报告”后，除当前价、支撑位、压力位外，买入/止损/止盈/仓位/理由/具体分析等报告字段不再缺失 |
| T-007 | Done | M2 | 优化首页日志文件、股票列表、可立刻操作三栏展示高度 | 三个栏目改为可折叠或固定高度内部滚动，不再因列表过长撑开首页；首页首屏能继续露出个股或报告具体内容 |

## Backlog

| ID | State | Milestone | Task | Acceptance |
| --- | --- | --- | --- | --- |
| B-001 | Done | M1 | 盘点外部依赖的网络验证边界 | 网络测试、离线测试、公共实例禁用策略和 rate limit 风险有区分 |
| B-002 | Todo | M2 | 记录后台任务队列持久化语义 | 服务重启、任务失败、SSE 重连和结果补拉的行为有稳定说明 |
| B-003 | Todo | M3 | 记录 Prompt 变更审查规则 | 修改报告 Prompt 时能追踪上游输入、下游消费方和最新完整 Prompt |
| B-004 | Todo | M4 | 补充本地 artifact 清理规则 | `logs/`、`runs/`、`reports/`、数据库和构建产物的保留与清理规则明确 |
| T-010 | Done | M5 | P0 市场情绪温度计 — 详见下方 M5 专项 | 分析 prompt 包含结构化市场情绪背景，数据源失败时降级不阻断 |
| T-011 | Done | M5 | P1 经典形态识别 & 精确买点计算 — 详见下方 M5 专项 | 算法检测 pivot_price + 买入区间，LLM 在约束下微调 |
| T-012 | Done | M5 | P2 技术指标补齐 ADX/OBV/Ichimoku — 详见下方 M5 专项 | 新指标注入 prompt，非 trending 时不给出趋势跟随建议 |
| T-013 | Todo | M5 | P3 LLM Prompt 结构优化 — 详见下方 M5 专项 | sniper_points 带 buy_point_source，输出反向论证 |
| T-014 | Todo | M5 | 前端适配市场情绪/形态/反向论证 — 详见下方 M5 专项 | 首页情绪温度计 + 报告页 buy_point_source 标签 + npm run build 通过 |
| T-015 | Todo | M5 | 回测对比验证 — 详见下方 M5 专项 | 新旧逻辑对比数据，量化改进效果 |

## M5: 分析信号增强（买点捕捉 & 市场情绪）

> **背景**：当前系统 MA/EMA 排列 + LLM 主观判断的买点经常滞后，且缺乏结构化的市场情绪量化指标。
> 目标：在 LLM 拿到数据之前，先通过算法计算精确买点、量化市场情绪温度，让 LLM 在充分信息的约束下做决策。
> 优先级：P0 > P1 > P2 > P3，P0 可独立交付，P1 依赖 P0 的市场背景段落位置。

### 通用约束（所有 M5 子任务）

- **不改变现有 API 契约**：新增字段采用追加方式，不删除/重命名现有字段
- **向后兼容**：新指标/新服务不可用时（数据源失败、配置未开启），系统降级为现有行为，不阻断分析流程
- **数据源失败不扩散**：情绪数据源失败 → prompt 中 market_background 标注 "数据不可用"；形态检测失败 → 不输出形态字段
- **配置驱动**：新增功能通过 `analysis_config.yaml` 或 `.env` 控制开关，默认开启但可关闭
- **测试覆盖**：每个新模块至少覆盖 `python -m py_compile` + 离线单元测试，网络相关测试标记 `@pytest.mark.network`
- **CHANGELOG**：每个任务完成后在 `docs/CHANGELOG.md` `[Unreleased]` 段追加一行

### T-010: P0 — 市场情绪温度计

| 属性 | 值 |
|------|-----|
| ID | T-010 |
| State | Done |
| Milestone | M5 |
| Task | 新增 MarketSentimentService，在 LLM 分析前注入市场情绪背景 |
| Depends On | — |
| Est. Files | 新建 2-3 个，修改 2-3 个 |

**要解决的问题：** LLM 在不知道市场整体是 risk-on 还是 risk-off 的情况下做个股分析，容易在应该买入时保守、在风险高时激进。

**实现步骤：**

1. **新建 `src/services/market_sentiment_service.py`**
   - `MarketSentimentService` 类，构造函数读取配置
   - 核心方法 `get_sentiment(market: str) -> MarketSentiment`
   - `MarketSentiment` dataclass 字段：
     ```python
     @dataclass
     class MarketSentiment:
         market: str                    # "cn" / "hk" / "us"
         temperature: str               # "risk_on" / "neutral" / "risk_off"
         fear_greed_score: float | None # 0-100, 0=极度恐惧 100=极度贪婪
         breadth_health: str | None     # "expanding" / "contracting" / "neutral"
         regime: str | None             # "trending_up" / "ranging" / "correction" / "crash"
         advance_decline_ratio: float | None
         new_high_new_low_ratio: float | None
         vix_or_equivalent: float | None
         put_call_ratio: float | None
         source_notes: list[str]         # 数据来源说明，用于 LLM 透明度
     ```
   - A股数据源：akshare `stock_market_fund_flow` 获取涨跌家数，akshare `stock_sse_summary` 获取新高新低
   - 美股数据源：yfinance 获取 VIX，yfinance `^AD-NYSE` 或替代方案获取涨跌数据
   - 港股数据源：akshare 获取恒生市场广度
   - 温度计算逻辑：
     - `fear_greed_score`：综合涨跌比 + 新高新低比 + VIX偏离度 + 成交量偏离度，加权计算
     - `temperature`：score > 60 → risk_on, < 40 → risk_off, else neutral
     - `breadth_health`：比较 5日 和 20日 A/D 线方向
     - `regime`：基于 VIX/波指 + 指数距 MA60 偏离度
   - 单数据源失败不拖垮整体，`source_notes` 记录哪些数据可用
   - 支持 `market_sentiment_cache_ttl` 配置（默认 300s），避免频繁调用数据源

2. **注册到 `src/core/runtime_factory.py`**
   - 新增 `build_market_sentiment_service()` 工厂函数
   - 在 `StockAnalysisPipeline.__init__()` 中初始化（仅当配置开启）

3. **集成到 `src/analyzer.py` `_format_prompt()`**
   - 在 LLM user prompt 的最前面（股票基本信息之前）插入 `market_background` 段落：
     ```
     ## 市场背景（今日大盘情绪）
     - 情绪温度：{temperature}（{fear_greed_score}/100）
     - 市场广度：{breadth_health}
     - 市场状态：{regime}
     - VIX/波指：{vix_or_equivalent}
     - 数据来源：{source_notes}
     ```
   - 对应英文版同样注入（US 市场用英文）
   - 当 sentiment 不可用时降级为 "数据不可用，请基于个股技术面独立判断"

4. **修改 system prompt（`SYSTEM_PROMPT` / `COMPACT_SYSTEM_PROMPT`）**
   - 在分析框架的最前面增加一条：**市场环境适配**
     - risk_on → "市场做多情绪积极，可适当提高操作建议的激进程度，放宽买点容忍度"
     - risk_off → "市场避险情绪浓厚，收紧操作建议，提高买点置信度要求，强调止损纪律"
     - correction → "市场处于修正期，关注支撑位反弹机会，不建议追高"
   - sniper_points 输出要求增加：**买点必须关联具体的支撑依据**（技术位/均线/前低），不允许仅凭感觉

5. **配置文件更新**
   - `strategies/analysis_config.yaml`：新增 `market_sentiment` 配置段，包含开关和权重
   - `.env.example`：新增 `MARKET_SENTIMENT_ENABLED=true`（如需要独立 API key 则追加）

**Acceptance：**
- A股（上证/深证）、美股（NASDAQ/NYSE）运行时 prompt 中包含结构化的市场情绪背景
- 港股至少输出 market 标识（数据源有限时可降级）
- 模拟一次数据源全部失败：prompt 中标注 "市场情绪数据不可用"，主流程不中断
- `market_sentiment_service.py` 通过 `python -m py_compile` + 离线单元测试

---

### T-011: P1 — 经典形态识别 & 精确买点计算

| 属性 | 值 |
|------|-----|
| ID | T-011 |
| State | Done |
| Milestone | M5 |
| Task | 新增形态识别算法，在算法层面计算 pivot price 和买入区间 |
| Depends On | T-010（需要 market_background 的 prompt 位置已建立） |
| Est. Files | 新建 2-3 个，修改 3-4 个 |

**要解决的问题：** 当前 sniper_points（理想买点、次级买点、止损位、止盈位）完全靠 LLM 主观判断，没有算法计算精确 pivot price，导致买点模糊不可执行。

**实现步骤：**

1. **新建 `src/services/pattern_detector.py`**
   - `PatternDetector` 类
   - 核心方法：
     - `detect(df: pd.DataFrame) -> list[Pattern]`：综合检测入口
     - `_detect_cup_with_handle(df) -> CupWithHandle | None`：
       - 识别左壁高点 → 杯底回调（15%-30%）→ 右壁回到前高附近 → 杯柄（缩量横盘/微跌 5-10 天，幅度 < 12%）
       - 返回 pivot_price（左壁高点 + 0.10）、buy_zone [pivot, pivot*1.05]、stop_loss（杯柄低点或 pivot*0.925）、base_stage
     - `_detect_double_bottom(df) -> DoubleBottom | None`：
       - 识别 W 形底部，第二个底不低于第一个底 3% 以上，中轴反弹 > 10%
       - 返回 pivot_price（中轴高点 + 0.10）、buy_zone、stop_loss（第二个底下方 3%）
     - `_detect_flat_base(df) -> FlatBase | None`：
       - 识别窄幅横盘 ≥ 5 天，价格波动 < 15%，成交量萎缩
       - 返回 pivot_price（盘整区间高点 + 0.10）、buy_zone、stop_loss
     - `_confirm_breakout_volume(df, pivot_price) -> bool`：
       - 今日收盘 > pivot_price 且成交量 > 50日均量的 1.5 倍
     - 所有检测基于日线 DataFrame，需至少 120 个交易日数据
     - `Pattern` dataclass 字段：
       ```python
       @dataclass
       class Pattern:
           pattern_type: str       # "cup_with_handle" / "double_bottom" / "flat_base"
           pivot_price: float      # 精确突破买点
           buy_zone_low: float     # pivot
           buy_zone_high: float    # pivot * 1.05
           stop_loss: float        # 算法止损位
           base_stage: int         # 第几阶段基底（1-3，1 最佳）
           volume_confirmed: bool  # 今日是否量价配合突破
           confidence: float       # 0-1 形态置信度
           description: str        # 形态描述文本
       ```

2. **A股适配：`_detect_chip_concentration_pattern(df, chip_data) -> Pattern | None`**
   - 利用现有筹码分布数据，检测 "筹码集中突破" 形态：
   - 条件：获利比例 > 80%、筹码集中度 > 70%、价格站上筹码峰上沿
   - 这比简单的杯柄形态更适合 A 股市场特征

3. **新建 `src/schemas/pattern_schema.py`**
   - `PatternSchema` Pydantic model 用于数据验证

4. **集成到 `src/core/pipeline.py` `analyze_stock()`**
   - 在技术分析之后、LLM 分析之前调用 `PatternDetector.detect()`
   - 将检测结果传入分析 context

5. **集成到 `src/analyzer.py` `_format_prompt()`**
   - 在技术数据段（MA/趋势之后）插入形态数据：
     ```
     ## 形态识别
     - 检测到形态：{pattern_type}
     - 突破买点：{pivot_price}（买入区间 {buy_zone_low} - {buy_zone_high}）
     - 算法止损：{stop_loss}
     - 成交量确认：{volume_confirmed}
     - 置信度：{confidence}
     ```
   - 当未检测到形态时标注 "当前未检测到经典形态"

6. **修改 system prompt sniper_points 约束**
   - sniper_points 的 `ideal_buy` 如果在算法检测到的突破买点附近（±3%），必须优先采纳算法买点
   - 如果 LLM 的买点偏离算法 pivot 超过 3%，必须给出具体技术理由
   - 增加一个 `buy_point_source` 字段：`"algorithm"` / `"llm"` / `"hybrid"`

7. **更新报告模板 `templates/report_markdown.j2`**
   - sniper_points 区域增加形态识别信息展示
   - 如果来自算法，展示形态类型和置信度标签

8. **更新 `src/schemas/report_schema.py`**
   - `PricePosition` 或 `SniperPoints` schema 追加 `pattern_type`、`pivot_price`、`volume_confirmed`、`buy_point_source` 字段

**Acceptance：**
- 对历史上有明显杯柄形态的股票（如 2020 年 TSLA、2023 年 NVDA 某段）跑检测，能正确识别并输出 pivot_price
- 形态检测失败时不影响主流程，prompt 标注 "未检测到经典形态"
- `pattern_detector.py` 通过 `python -m py_compile` + 离线单元测试（用模拟 K 线数据构造杯柄/W底/平底形态）
- 输出的 sniper_points 中 `buy_point_source` 字段正确区分 algorithm/llm/hybrid

---

### T-012: P2 — 技术指标补齐（ADX / OBV / Ichimoku）

| 属性 | 值 |
|------|-----|
| ID | T-012 |
| State | Done |
| Milestone | M5 |
| Task | 在 StockTrendAnalyzer 和 USStockMomentumAnalyzer 中追加 ADX、OBV、Ichimoku 指标 |
| Depends On | —（可独立并行） |
| Est. Files | 修改 2-3 个，新建 0-1 个 |

**要解决的问题：** 当前没有趋势强度指标（ADX），导致在震荡市中做趋势跟随；没有量价背离指标（OBV），错过顶底背离信号；没有综合性的 Ichimoku 云图。

**实现步骤：**

1. **新建 `src/indicators/` 包（可选，或直接在 `stock_analyzer.py` 中追加）**
   - `src/indicators/__init__.py`
   - `src/indicators/adx.py`：`calc_adx(high, low, close, period=14) -> dict` 返回 ADX/+DI/-DI
   - `src/indicators/obv.py`：`calc_obv(close, volume) -> pd.Series` + `detect_divergence(price, obv) -> dict` 返回背离类型（顶背离/底背离）和信号
   - `src/indicators/ichimoku.py`：`calc_ichimoku(high, low, close) -> dict` 返回 tenkan/kijun/senkou_a/senkou_b/chikou
   - 或直接在 `stock_analyzer.py` 对应类中追加私有方法（更简洁，符合现有风格）

   建议：直接在现有 analyzer 中追加方法，不新建包，减少文件碎片。指标计算逻辑独立成函数即可。

2. **A股/港股 `StockTrendAnalyzer` 追加：**
   - `_analyze_adx()`（在 `_analyze_p1_indicators()` 附近）：
     - ADX < 20 → 震荡市，趋势策略谨慎
     - ADX 20-25 → 趋势可能形成
     - ADX > 25 → 趋势明确，+DI > -DI 多头，反之空头
     - 输出 `adx_value`, `adx_regime`, `di_plus`, `di_minus`
   - `_analyze_obv()`：
     - 计算 OBV 线
     - 检测 OBV 与价格的背离（价格新高 OBV 未新高 → 顶背离，价格新低 OBV 未新低 → 底背离）
     - 输出 `obv_divergence`（"bullish" / "bearish" / "none"）+ 描述

3. **美股 `USStockMomentumAnalyzer` 追加：**
   - `_analyze_adx()`：同上，阈值可能微调
   - `_analyze_obv()`：同上
   - `_analyze_ichimoku()`：
     - tenkan > kijun：短期看多
     - 价格在云上方（senkou_a/b）：中长期看多
     - chikou 在价格上方：动能确认
     - 云厚度和方向判断趋势强度
     - 输出 `ichimoku_signal`（"bullish" / "bearish" / "neutral"）+ 支撑/阻力位

4. **将新指标注入分析 context**
   - `pipeline.py` 中 `analyze_stock()`：将新指标结果加入 `technical_indicators` 或独立字段
   - `analyzer.py` `_format_prompt()`：在技术指标段追加 ADX/OBV/Ichimoku
   - 日文指标名保留英文缩写（业界通用），必要时注释中文

5. **更新 `AnalysisConfig` 和 YAML 配置**
   - `analysis_config.yaml`：新增 adx_period, obv_divergence_lookback, ichimoku_params
   - `src/analysis_config.py`：`IndicatorParams` 追加对应字段

**Acceptance：**
- A股运行分析时 prompt 中包含 ADX regime 和 OBV divergence
- 美股运行分析时 prompt 中包含 ADX + OBV + Ichimoku signal
- 非 trending 市场（ADX < 20）时 LLM 操作建议不给出激进的趋势跟随建议
- 所有新指标通过 `python -m py_compile` + 离线单元测试（验证计算正确性）

---

### T-013: P3 — LLM Prompt 结构优化

| 属性 | 值 |
|------|-----|
| ID | T-013 |
| State | Todo |
| Milestone | M5 |
| Task | 重构 LLM system prompt 和 user prompt 结构，增加反身性检查、证据约束和市场环境适配 |
| Depends On | T-010, T-011（需要情绪温度和形态数据已在 prompt 中） |
| Est. Files | 修改 1-2 个 |

**要解决的问题：** LLM 输出 sniper_points 时自由度过大，缺乏自我质疑机制，容易陷入确认偏误。

**实现步骤：**

1. **修改 `src/analyzer.py` `SYSTEM_PROMPT` / `COMPACT_SYSTEM_PROMPT`**
   - 分析框架最前面插入 **市场环境适配** 段落（与 T-010 联动）
   - sniper_points 输出要求增加：
     ```
     ## 狙击点位输出规则（硬约束）
     1. buy_point_source 必须标注来源：algorithm / llm / hybrid
     2. 如果 algorithm 提供了 pivot_price，你可以在 ±3% 范围内微调但必须说明理由
     3. 如果偏离 algorithm pivot 超过 3%，你必须：
        - 引用至少一个具体的技术指标作为依据
        - 说明为什么算法检测到的形态可能失效
     4. 每个买点必须配套止损位，止损位必须有具体技术依据（前低/均线/ATR）
     5. 不允许仅凭"感觉"或"综合判断"给出模糊的买点区间
     ```
   - 增加 **反向论证** 段：
     ```
     ## 反向论证（必填）
     在给出操作建议前，你必须回答：如果我判断错了，最可能的三个原因是什么？
     - 技术面反方观点：
     - 基本面反方观点：
     - 情绪面反方观点：
     ```

2. **修改 `_format_prompt()` user prompt 结构**
   - 重新组织段落顺序，遵循 "宏观 → 中观 → 微观" 逻辑：
     1. 市场背景（market_background，T-010 注入）
     2. 板块/行业位置
     3. 个股基本面 + 持仓
     4. 技术指标（趋势 → 动量 → 成交量 → 形态 → 筹码）
     5. 新闻与情绪
   - 每个段落前标注信息置信度（"数据来自实时行情" / "数据来自估算" / "数据不可用"）

3. **可选：新增 `_build_devils_advocate_prompt()` 辅助方法**
   - 如果 `analysis_config.yaml` 中 `devils_advocate: true`（默认 false），
     分两次调用 LLM：第一次正常分析，第二次作为反方质疑，最终综合两次输出

4. **更新 `templates/report_markdown.j2`**
   - 增加 "反向论证" 展示区域（可折叠或缩进展示）
   - sniper_points 展示 buy_point_source 标签

**Acceptance：**
- LLM 输出的 sniper_points 包含 `buy_point_source` 字段
- LLM 输出包含反向论证内容
- prompt 结构变化后现有分析流程正常运行
- dry-run 模式可验证 prompt 结构完整性

---

### T-014: 前端适配

| 属性 | 值 |
|------|-----|
| ID | T-014 |
| State | Todo |
| Milestone | M5 |
| Task | Web 前端适配：展示市场情绪温度计、形态识别结果、反向论证 |
| Depends On | T-010, T-011, T-013 |
| Est. Files | 修改 3-5 个前端文件 |

**实现步骤：**

1. **首页 Dashboard 增加市场情绪指示器**
   - 文件：`apps/dsa-web/src/pages/HomePage.tsx` 或相关组件
   - 展示：情绪温度计（绿/黄/红）+ 恐惧贪婪指数数值 + 市场广度方向箭头
   - 调用 API 获取最新市场情绪数据

2. **报告详情页（ReportOverview）增加形态识别展示**
   - 文件：`apps/dsa-web/src/components/report/ReportOverview.tsx`
   - 在 sniper_points 区域展示 `buy_point_source` 标签（"算法检测"/"AI判断"/"综合"）
   - 展示形态类型图标和 pivot_price

3. **报告详情页增加反向论证区域**
   - 在操作建议下方展示反方观点（折叠，默认收起）
   - 帮助用户理性决策

4. **API 层补充**
   - `api/v1/endpoints/analysis.py` 或新建 `api/v1/endpoints/sentiment.py`：提供市场情绪查询接口
   - 确保新增字段在 API 响应中正确序列化

**Acceptance：**
- Web 首页可见市场情绪指标（绿/黄/红）
- 报告详情页狙击点标注来源
- `npm run build` 通过

---

### T-015: 回测验证

| 属性 | 值 |
|------|-----|
| ID | T-015 |
| State | Todo |
| Milestone | M5 |
| Task | 对改进后的分析信号进行回测验证，对比改进前后的准确率 |
| Depends On | T-010, T-011, T-012 |
| Est. Files | 修改 1-2 个 |

**实现步骤：**

1. **回测对比脚本**
   - `scripts/backtest_compare.py`：对同一批历史日期
     - 使用旧逻辑（关闭 sentiment/pattern/new_indicators）跑一次
     - 使用新逻辑跑一次
     - 对比 sentiment_score 准确率、sniper_points 命中率、操作建议方向正确率

2. **BacktestRepository 扩展**
   - 新增 `buy_point_source` 字段到 backtest 评估维度
   - 统计 algorithm vs llm vs hybrid 买点的命中率差异

**Acceptance：**
- 有对比数据证明新信号对准确率的影响
- 若某些新信号反而降低准确率，标注为实验性或关闭默认

## 状态约定

- `Todo`: 尚未开始。
- `Doing`: 当前正在推进。
- `Blocked`: 被外部依赖、设计确认或验证环境阻塞。
- `Done`: 已完成，且 acceptance 已满足或限制已记录。
