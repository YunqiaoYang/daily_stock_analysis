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
| T-013 | Done | M5 | P3 LLM Prompt 结构优化 — 详见下方 M5 专项 | sniper_points 带 buy_point_source，输出反向论证 |
| T-014 | Todo | M5 | 前端适配市场情绪/形态/反向论证 — 详见下方 M5 专项 | 首页情绪温度计 + 报告页 buy_point_source 标签 + npm run build 通过 |
| T-015 | Superseded | M5→M6 | ~~回测对比验证~~ → 被 T-021 吸收 | 旧回测框架本身存在方法论缺陷，用有问题的框架做对比无意义；由 T-021 在新框架下重新执行 |
| T-016 | Todo | M6 | P0 重写回测框架：真实 P&L 模拟 — 详见下方 M6 专项 | 方向正确率替换为 P&L 模拟（含滑点/手续费/冲击成本），消除前视偏差，所有样本强制统计 |
| T-017 | Todo | M6 | P0 LLM 角色降级：算法决策 + LLM 解释 — 详见下方 M6 专项 | SignalEngine 产出交易信号，LLM 只做解释和报告生成；LLM override 须引用具体证据并记录追踪 |
| T-018 | Todo | M6 | P1 情绪温度计升级：分位数 + 板块差异 — 详见下方 M6 专项 | 三档离散 → 连续 z-score + 滚动分位数，新增板块级情绪（科技/金融/能源/消费） |
| T-019 | Todo | M6 | P1 仓位管理系统：凯利公式 + ATR 动态止损 — 详见下方 M6 专项 | 基于回测统计的凯利仓位计算，ATR 动态止损，组合层面单笔风险 ≤ 2% |
| T-020 | Todo | M6 | P2 资金流与微观结构数据接入 — 详见下方 M6 专项 | 新增北向资金/主力资金流数据源，板块轮动追踪，分钟级数据可选接入 |
| T-021 | Todo | M6 | P2 样本外回测对比：滚动窗口 + 显著性检验 — 详见下方 M6 专项 | 滚动窗口训练/测试，新旧逻辑严格对比，统计显著性检验，吸收原 T-015 |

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

### T-015: 回测验证 → ⚠️ Superseded，被 M6 T-021 吸收

| 属性 | 值 |
|------|-----|
| ID | T-015 |
| State | **Superseded** |
| Milestone | M5 → M6 |
| Task | ~~对改进后的分析信号进行回测验证~~ → 由 T-021 在新框架下重新执行 |
| Depends On | — |
| Est. Files | — |

**Superseded 原因：** `docs/architecture-critique.md` 指出旧回测框架（`BacktestEngine` 关键字匹配方向推断）存在三层方法论缺陷：(1) 方向正确 ≠ 赚钱——先跌 8% 触发止损再反弹 2%，系统判"方向正确"但实盘亏 8%；(2) 前视偏差——LLM 分析当天的判断已包含当天涨幅信息，但回测把分析日收盘当"起点"；(3) 幸存者偏差——insufficient_data 和 error 样本被排除在有效统计外。用有缺陷的框架做新旧对比没有意义。由 T-021 在新框架下重新执行严格的样本外对比。

## 状态约定

- `Todo`: 尚未开始。
- `Doing`: 当前正在推进。
- `Blocked`: 被外部依赖、设计确认或验证环境阻塞。
- `Done`: 已完成，且 acceptance 已满足或限制已记录。

---

## M6: 交易逻辑工业化（回测修正 + LLM 角色降级 + 仓位管理）

> **背景**：`docs/architecture-critique.md` 系统性审查揭示了 6 个核心问题：回测框架自我欺骗、LLM 主次颠倒、情绪温度计太粗糙、仓位管理缺失、数据深度不足、缺乏样本外验证。
> **目标**：修正底层交易逻辑，让系统的信号质量经得起实盘推敲。P0 任务（T-016/T-017）是阻断性修正——不改这两条，整个系统的分析结论都是不可靠的。
> **优先级**：P0 > P1 > P2。T-016 是 T-019/T-021 的前置依赖。

### 通用约束（所有 M6 子任务）

- **不改变现有 API 契约**：新增字段采用追加方式，不删除/重命名现有字段；新增配置项必须有合理默认值
- **向后兼容**：新模块不可用时（配置关闭、依赖缺失），系统降级为现有行为，不阻断分析流程
- **Fail-open 延续**：M6 的任何新组件失败不影响主分析流程完成
- **配置驱动**：所有新功能通过 `strategies/analysis_config.yaml` 控制开关，默认开启但可关闭
- **测试覆盖**：每个新模块至少覆盖 `python -m py_compile` + 离线单元测试，回测相关测试需包含至少 3 个完整交易场景（盈利/止损/震荡）
- **CHANGELOG**：每个任务完成后在 `docs/CHANGELOG.md` `[Unreleased]` 段追加一行
- **文档联动**：每个任务完成后同步更新 `docs/architecture-critique.md` 对应的 critique 条目标记为 "已处理/任务 ID"

---

### T-016: P0 — 重写回测框架：真实 P&L 模拟

| 属性 | 值 |
|------|-----|
| ID | T-016 |
| State | Todo |
| Milestone | M6 |
| Task | 重写 BacktestEngine，用真实 P&L 模拟替代关键字方向推断 |
| Depends On | — |
| Est. Files | 修改 3-4 个，新建 1-2 个 |

**要解决的问题：** 当前 `BacktestEngine` 有三层致命缺陷：(1) 用关键字匹配 LLM 文本输出推断"方向"，方向正确 ≠ 实际赚钱，先触发止损再反弹的假阳性被统计为"正确"；(2) 前视偏差——回测以分析日收盘价为起点，但 LLM 分析当天已知晓当日涨跌信息；(3) 幸存者偏差——`insufficient_data` 和 `error` 状态被排除在统计外，实际分析中数据源不稳定时的低质量分析结果从未被审计。

**实现步骤：**

1. **新建 `src/core/pnl_simulator.py`**
   - `TradeSimulator` 类：独立的交易模拟器，接收信号 + 日线序列，输出完整 P&L 路径
   - 核心方法 `simulate(signal: TradeSignal, bars: List[DailyBar], cost_model: CostModel) -> SimulatedTrade`：
     - **入场规则**：信号产生日的**次日开盘价**入场（消除前视偏差）——`entry_price = bars[1].open`
     - **止损检查**：每个 bar 按 `low` 价检查是否触发止损，一旦触发立即在该价位平仓，记录 `exit_reason = "stop_loss"`
     - **止盈检查**：每个 bar 按 `high` 价检查是否触发止盈，逻辑同上
     - **时间到期**：eval_window_days 结束后未触发止损/止盈，以最后 bar 的 `close` 价平仓
     - **信号缺失处理**：当 signal 为 None（LLM 未产出有效信号）时，该样本计入 `untestable` 类别，**不排除在统计外**
   - `CostModel` dataclass：
     ```python
     @dataclass(frozen=True)
     class CostModel:
         commission_rate: float     # 佣金费率（每边）
         stamp_duty_rate: float     # 印花税（仅卖出）
         slippage_bps: float        # 滑点（基点）
         min_commission: float = 5.0  # 最低佣金（A 股常见 5 元）
     ```
   - `TradeSignal` dataclass：
     ```python
     @dataclass(frozen=True)
     class TradeSignal:
         direction: str             # "long" / "short" / "cash"
         entry_price: Optional[float]
         stop_loss: Optional[float]
         take_profit: Optional[float]
         position_pct: Optional[float]  # 建议仓位比例
         signal_source: str         # "algorithm" / "llm" / "hybrid"，用于分组统计
         confidence: Optional[float]
     ```
   - `SimulatedTrade` dataclass：
     ```python
     @dataclass(frozen=True)
     class SimulatedTrade:
         # 入场
         entry_date: date
         entry_price: float
         # 出场
         exit_date: date
         exit_price: float
         exit_reason: str           # "stop_loss" / "take_profit" / "time_exit"
         # 路径
         max_adverse_excursion: float  # 最大不利偏移（持仓期间最低价 vs 入场价）
         max_favorable_excursion: float  # 最大有利偏移
         path_low: float            # 持仓期间最低价
         path_high: float           # 持仓期间最高价
         holding_days: int
         # 收益
         gross_return_pct: float    # 不含费用的收益率
         net_return_pct: float      # 扣除佣金+印花税+滑点后的净收益率
         total_cost_pct: float      # 总费用占比
     ```
   - A 股成本模型默认值：`commission_rate=0.00025`, `stamp_duty_rate=0.0005`（仅卖出）, `slippage_bps=5.0`
   - 美股成本模型：`commission_rate=0.0`（零佣金券商）, `stamp_duty_rate=0.0`, `slippage_bps=2.0`

2. **重写 `src/core/backtest_engine.py` 中的 `BacktestEngine`**
   - **删除** `_BULLISH_KEYWORDS`, `_BEARISH_KEYWORDS`, `_HOLD_KEYWORDS`, `_WAIT_KEYWORDS`, `_NEGATION_PATTERNS` 及所有文本匹配逻辑
   - **删除** `infer_direction_expected()` 方法——方向推断已被真实的 P&L 模拟取代
   - 新增 `evaluate_single_v2(signal: TradeSignal, forward_bars: List[DailyBar], cost_model: CostModel, config: EvaluationConfig) -> dict`：
     - 调用 `TradeSimulator.simulate()` 执行路径级模拟
     - 返回结果包含完整的 `SimulatedTrade` 字段 + `eval_status`
   - `compute_summary_v2(results: List[BacktestResult]) -> dict`：
     - 新增指标：
       - `total_trades`: 总交易次数（含 untestable）
       - `untestable_count`: 信号缺失/数据不足的样本数
       - `profitable_count`: 净收益 > 0 的交易数
       - `unprofitable_count`: 净收益 ≤ 0 的交易数
       - `avg_net_return_pct`: 平均净收益率（含费用）
       - `total_net_return_pct`: 累计净收益率
       - `profit_factor`: 总盈利 / 总亏损（绝对值比）
       - `expectancy`: 胜率 × 平均盈利 − 败率 × 平均亏损
       - `max_drawdown_pct`: 按时间顺序累计收益的最大回撤
       - `sharpe_ratio`: 年化夏普比率（基于日收益率序列，无风险利率默认 2%）
       - `win_rate_pct`: 盈利交易 / 总已完成交易
       - **废弃** `direction_accuracy_pct`、`direction_correct`——这些指标在新的 P&L 框架下无意义
     - `advice_breakdown` 保留，但按 `signal_source`（algorithm/llm/hybrid）分组
   - 旧版 `evaluate_single()` / `compute_summary()` 保留但标记为 deprecated，参数加 `engine_version="v1"` 转发到新版

3. **修改 `src/services/backtest_service.py`**
   - `run_backtest()` 中 `engine_version` 新增 `"v2"` 选项，默认改为 `"v2"`
   - 调用 `BacktestEngine.evaluate_single_v2()` 时构建 `TradeSignal`（从 `operation_advice` + `stop_loss` + `take_profit` 解析）；对 v1 历史数据仍用旧版（兼容已有 DB 记录）
   - `_build_summary_model()` 新增 v2 指标字段：`profit_factor`, `expectancy`, `max_drawdown_pct`, `sharpe_ratio`, `total_net_return_pct`, `untestable_count`
   - `get_global_summary()` / `get_stock_summary()` 的 `_normalize_learning_summary()` 改用 `profit_factor` 和 `expectancy` 替代 `direction_accuracy` 作为 Agent 记忆加权依据

4. **修改 `src/storage.py`**
   - `BacktestResult` ORM 模型新增字段：
     - `net_return_pct: Optional[float]`
     - `total_cost_pct: Optional[float]`
     - `entry_price: Optional[float]`
     - `exit_price: Optional[float]`
     - `exit_reason: Optional[str]`
     - `holding_days: Optional[int]`
     - `max_adverse_excursion: Optional[float]`
     - `max_favorable_excursion: Optional[float]`
     - `signal_source: Optional[str]`
     - `direction_correct` 和 `direction_expected` **保留但标记 deprecated**（v1 兼容，新记录为 NULL）
   - `BacktestSummary` ORM 模型新增字段：
     - `profit_factor: Optional[float]`
     - `expectancy: Optional[float]`
     - `max_drawdown_pct: Optional[float]`
     - `sharpe_ratio: Optional[float]`
     - `total_net_return_pct: Optional[float]`
     - `untestable_count: Optional[int]`
   - 新增 `BacktestSummary.engine_version` 索引以支持 v1/v2 共存查询

5. **更新 `api/v1/schemas/backtest.py` 和 `api/v1/endpoints/backtest.py`**
   - `BacktestResultResponse` schema 追加新字段
   - `BacktestSummaryResponse` schema 追加新指标
   - API 响应中 `direction_accuracy` 保留但新增 `deprecated: true` 标注，同时返回 `profit_factor` / `expectancy`

6. **新增测试文件 `tests/test_pnl_simulator.py`**
   - 测试场景 1：盈利交易——入场后一路上涨，时间到期平仓，验证 net_return = gross_return − 费用
   - 测试场景 2：止损触发——入场后先跌触发止损，验证 exit_reason = "stop_loss"，net_return 为负
   - 测试场景 3：震荡后盈利——先跌近止损位但未触发，后反弹触发止盈，验证 max_adverse_excursion 正确
   - 测试场景 4：费用计算——A 股买入 10000 元 + 卖出 10500 元，验证佣金和印花税计算精度到 0.01 元
   - 测试场景 5：信号缺失——TradeSignal 为 None，验证计入 untestable 而非跳过

**Acceptance：**
- `TradeSimulator.simulate()` 对走完 10 天窗口未触发止损/止盈的模拟，`exit_price` = 第 10 天的 close 价
- A 股开仓 10 万元模拟：买入佣金 = 25 元，卖出佣金 = 25 元 + 印花税 50 元，总费用 100 元 = 0.1%
- 对一支 2024 年历史数据中先跌 8% 再反弹 2% 的股票：旧引擎判"方向正确"，新引擎输出 net_return ≈ −8%（触发止损），且 `exit_reason = "stop_loss"`
- 所有测试场景通过 `pytest -m "not network"`
- Agent 记忆系统改用 `profit_factor` 和 `expectancy` 加权后，`backtest_service.py` 的 `get_global_summary()` 返回包含新字段

---

### T-017: P0 — LLM 角色降级：量化信号引擎 + LLM 解释器

| 属性 | 值 |
|------|-----|
| ID | T-017 |
| State | Todo |
| Milestone | M6 |
| Task | 拆分为 SignalEngine（算法决策）和 ReportInterpreter（LLM 解释），LLM 从决策者降级为解说员 |
| Depends On | T-010, T-011, T-012（需要情绪、形态、指标数据作为信号输入） |
| Est. Files | 新建 2-3 个，修改 2-3 个 |

**要解决的问题：** 当前 LLM 从 20+ 个技术指标中"综合判断"买点——但 LLM 是一个概率语言模型，不擅长精确数值计算。它看到 `MA5=43.2, MA10=42.1` 和 `MA5=143.2, MA10=142.1` 时，数学上是完全一样的金叉，但 LLM 可能因价格绝对值锚定给出截然不同的结论。LLM 的"谨慎"是语言概念，不是数学概念。sniper_points 的"算法优先 ±3% 微调"远不够——LLM 仍负责最终综合决策。

**核心设计原则：算法产出信号，LLM 解释信号。** LLM 可以 override 算法信号，但必须引用 specific, verifiable 的数据证据（如"财报显示营收下降 20%，算法未考虑"），且每次 override 被记录并在回测中追踪准确率。

**实现步骤：**

1. **新建 `src/services/signal_engine.py`**
   - `SignalEngine` 类：纯规则引擎，不调用 LLM
   - `generate_signal(code: str, context: SignalContext) -> TradeSignal`：
     - 输入：`SignalContext` 包含所有算法输出——技术指标（MA/ADX/OBV/Ichimoku/KDJ/Bollinger）、形态检测结果（PatternDetector）、情绪温度（MarketSentiment）、筹码分布、缠论结果
     - 输出：`TradeSignal`（复用 T-016 定义的 dataclass）
   - 信号生成规则（规则驱动，可配置权重）：
     ```python
     @dataclass
     class SignalRule:
         name: str                  # 规则名称
         category: str              # "trend" / "momentum" / "pattern" / "sentiment" / "volume"
         condition: Callable[[SignalContext], bool]
         signal_weight: float       # −1.0（强烈看空）到 +1.0（强烈看多）
         evidence: str              # 人类可读的证据描述
     ```
   - **多空综合评分**（Scorecard 模式）：
     - 遍历所有活跃规则，累加 `signal_weight`
     - `total_score > +1.5` → direction = "long"
     - `total_score < −1.5` → direction = "cash"（当前不做空）
     - `−1.5 ≤ total_score ≤ +1.5` → direction = "cash"
     - `confidence` 基于 `abs(total_score)` 的 sigmoid 映射
   - 预设规则集（初始 12-15 条，可扩展）：
     - `MA_BULLISH_ALIGNMENT`: MA5 > MA10 > MA20 → weight +0.5, 否则 −0.3
     - `ADX_TREND_STRONG`: ADX > 25 且 +DI > -DI → weight +0.4
     - `ADX_CHOPPY`: ADX < 20 → 所有趋势信号权重折半
     - `OBV_BULLISH_DIVERGENCE`: 价格新低 OBV 未新低 → weight +0.6
     - `OBV_BEARISH_DIVERGENCE`: 价格新高 OBV 未新高 → weight −0.5
     - `PATTERN_BREAKOUT`: PatternDetector 检测到形态且 volume_confirmed → weight +0.8
     - `BOLLINGER_OVERSOLD`: 价格触及下轨且带宽 > 中位 → weight +0.3
     - `BOLLINGER_OVERBOUGHT`: 价格触及上轨且带宽 > 中位 → weight −0.3
     - `MARKET_RISK_ON`: MarketSentiment.temperature == "risk_on" → weight +0.3
     - `MARKET_RISK_OFF`: MarketSentiment.temperature == "risk_off" → weight −0.4
     - `CHIP_PROFIT_HIGH`: 获利比例 > 80% 且集中度 > 70% → weight +0.4
     - `KDJ_OVERSOLD`: K < 20 且 J < 0 → weight +0.3
     - `KDJ_OVERBOUGHT`: K > 80 且 J > 100 → weight −0.3
     - `ICHIMOKU_ABOVE_CLOUD`: 价格在云上方 → weight +0.3（仅美股）
   - `stop_loss` 计算：基于 ATR(14) × 2.0（详见 T-019），不在此任务范围内但预留接口
   - `take_profit` 计算：基于最近阻力位或 ATR × 3.0
   - `entry_price` 计算：基于 PatternDetector 的 `pivot_price` 或 Bollinger 中轨
   - 规则权重存储在 `strategies/analysis_config.yaml` 中，可调参

2. **修改 `src/analyzer.py` —— LLM prompt 角色重构**
   - `SYSTEM_PROMPT` 重构：
     - **删除** sniper_points 的"算法优先 ±3%"约束（不再需要，因为算法直接出信号）
     - **删除** 反向论证段（移到 SignalEngine 的规则冲突日志中）
     - **删除** sniper_points 输出要求（算法出点位，LLM 不解点位）
     - **新增** LLM 的新角色定义：
       ```
       ## 你的角色：交易信号解说员
       你不是一个交易决策者。交易信号（方向、入场区间、止损位、仓位）由量化引擎
       SignalEngine 基于规则计算，已经列在下面的「算法信号」段中。
       
       你的任务是：
       1. 用自然语言解释算法信号的技术面逻辑——为什么这些指标组合产出了这个信号
       2. 结合新闻和基本面信息，补充算法无法覆盖的情境（财报、政策、行业动态）
       3. 识别算法可能忽略的风险（如即将到来的财报日、FDA 审批、政策变动）
       4. 如果你认为算法信号在特定情境下不合适，你可以提出 OVERRIDE，但必须：
          a. 引用至少一条具体的、可验证的数据作为依据
          b. 说明为什么这条数据被当前算法规则遗漏
          c. 你的 override 会被记录并在回测中追踪准确率
       
       ## OVERRIDE 协议（硬约束）
       - override 不是建议，是请求。最终执行以算法信号为准，override 作为辅助参考
       - 格式：`OVERRIDE: [类型] [理由] [证据]`
       - 类型：`direction`(信号方向) / `entry`(入场点位) / `risk`(风险等级)
       - 示例：`OVERRIDE: risk 降低仓位至 2% [理由] 明晚发布财报，历史波动 ±8% [证据] 过去 4 季度财报日波动率均值 7.8%`
       ```
   - `_format_prompt()` 重构分段逻辑：
     1. **算法信号**（新增，放在最前面）：
        ```
        ## 算法信号（SignalEngine 输出）
        - 方向：{direction}（置信度 {confidence}）
        - 入场区间：{entry_price} ± {entry_tolerance}%
        - 止损：{stop_loss}（ATR 动态止损）
        - 止盈参考：{take_profit}
        - 有效规则（共 {active_rules} 条）：{rule_summaries}
        - 规则冲突：{rule_conflicts}（如有）
        ```
     2. 市场背景（T-010 注入）
     3. 板块/行业位置
     4. 个股基本面 + 持仓
     5. 技术指标详情（MA/ADX/OBV/Ichimoku/KDJ/Bollinger/筹码）
     6. 形态识别结果
     7. 新闻与情绪
   - `SYSTEM_PROMPT` 输出 JSON schema 调整：
     - `operation_advice` 保留但语义变为 LLM 对算法信号的解读和建议
     - `sniper_points` 内部点位由算法预填充，LLM 仅补充 `buy_point_source = "algorithm"` 和自然语言理由
     - `dashboard.battle_plan.signal_source` 新增字段，固定为 `"algorithm"`
     - `dashboard.battle_plan.llm_override` 新增可选字段，存储 override 内容
     - `dashboard.battle_plan.algorithm_rules` 新增字段，列出触发的规则名称和权重

3. **修改 `src/core/pipeline.py` `analyze_stock()`**
   - 在 LLM 分析之前新增 `SignalEngine.generate_signal()` 调用
   - 构建 `SignalContext`：汇总 StockTrendAnalyzer + PatternDetector + MarketSentimentService + ChanTheoryAnalyzer 的输出
   - 将 `TradeSignal` 传入 analyzer 的 prompt 构建
   - 当 SignalEngine 产出 direction = "cash" 时，pipeline 仍然继续 LLM 分析（生成报告），但在 context 中标注"算法建议观望"
   - `_emit_progress()` 中增加信号生成的进度阶段

4. **Override 追踪机制**
   - 在 `AnalysisResult` dataclass 新增字段：
     ```python
     signal_override: Optional[dict] = None  # {"type": "direction", "reason": "...", "evidence": "..."}
     algorithm_signal: Optional[dict] = None  # TradeSignal 序列化
     ```
   - `src/storage.py` 中 `save_analysis_history()` 将 `algorithm_signal` 和 `signal_override` 存入 `context_snapshot`
   - T-016 回测框架的 `signal_source` 统计维度增加 `"algorithm_with_override"` 分组——被 override 过的信号单独统计，追踪 LLM overlay 是提升还是降低了准确率

5. **更新 `src/analysis_config.py` 和 `strategies/analysis_config.yaml`**
   - 新增 `signal_engine` 配置段：
     ```yaml
     signal_engine:
       enabled: true
       min_confidence_for_long: 0.55
       rules:
         MA_BULLISH_ALIGNMENT:
           weight: 0.5
           enabled: true
         ADX_TREND_STRONG:
           weight: 0.4
           enabled: true
         OBV_BULLISH_DIVERGENCE:
           weight: 0.6
           enabled: true
         PATTERN_BREAKOUT:
           weight: 0.8
           enabled: true
         # ... 其余规则
     ```
   - 规则权重可通过 API 动态调整（为将来的超参优化留接口）
   - `.env.example`：新增 `SIGNAL_ENGINE_ENABLED=true`

6. **测试文件**
   - `tests/test_signal_engine.py`：
     - 测试多头信号：构建 MA 多头排列 + ADX > 25 + OBV 底背离 + Pattern 突破的 context，预期 direction = "long", confidence > 0.7
     - 测试观望信号：构建 ADX < 20 + KDJ 中性 + 无形态的 context，预期 direction = "cash", confidence < 0.55
     - 测试风险规避：risk_off 市场 + 所有技术指标中性，预期 direction = "cash"
     - 测试规则冲突处理：ADX 强趋势（+0.4）+ Bollinger 超买（−0.3）+ OBV 顶背离（−0.5），预期 total_score 偏负
     - 测试配置驱动：修改 YAML 中某规则的 weight 为 0，验证该规则不影响最终信号

**Acceptance：**
- 对 A 股 600519（贵州茅台，典型趋势股）和美股 AAPL 各跑一次分析，prompt 中"算法信号"段出现在市场背景之前
- SignalEngine 产出的 `direction` 与 LLM `operation_advice` 在 80%+ 的案例中方向一致（LLM 不推翻算法方向除非有充分理由）
- LLM 输出的 `dashboard.battle_plan.signal_source` = "algorithm"
- 模拟 LLM override：在 prompt 中注入"明晚 FDA 审批"新闻，验证 LLM 正确输出 OVERRIDE 协议格式
- `signal_engine.py` 通过 `python -m py_compile` + 离线单元测试（5 个场景）
- 关闭 `signal_engine.enabled` 时系统完全回退到现有 LLM 决策模式

---

### T-018: P1 — 情绪温度计升级：分位数 + 板块差异

| 属性 | 值 |
|------|-----|
| ID | T-018 |
| State | Todo |
| Milestone | M6 |
| Task | 升级 MarketSentimentService，三档离散 → 连续 z-score + 滚动分位数 + 板块级情绪 |
| Depends On | T-010（需要已有的 MarketSentimentService 作为基础） |
| Est. Files | 修改 1-2 个，新建 1 个 |

**要解决的问题：** 当前情绪温度计只有 risk_on / risk_off / neutral 三档，丢失了连续情绪空间中 80% 的信息。VIX=18 在全年 VIX 12-16 区间时其实很高，但三档分类感受不到这种相对变化。同一大盘温度下不同板块表现完全不同（2022 纳指 −33% 但能源 +59%），给所有板块喂同一个 market_background 会系统性误导特定板块的分析。

**实现步骤：**

1. **新建 `src/services/sector_sentiment_service.py`**
   - `SectorSentimentService` 类
   - 核心方法 `get_sector_sentiment(market: str) -> dict[str, SectorSentiment]`：
     - 返回 `{"technology": SectorSentiment, "finance": SectorSentiment, "energy": SectorSentiment, "consumer": SectorSentiment}`
     - `SectorSentiment` dataclass：
       ```python
       @dataclass
       class SectorSentiment:
           sector: str
           strength_z: float           # 板块强度 z-score（相对大盘的超额收益标准化）
           breadth_ratio: float        # 板块内涨跌家数比
           volume_ratio_vs_20d: float  # 板块成交量 vs 20日均量
           leading_stocks: list[str]   # 板块内领涨股代码
           heat: str                   # "leading" / "lagging" / "neutral" / "rotating_out"
       ```
   - A 股数据源：akshare `stock_sector_fund_flow` 获取板块资金流向，`stock_board_concept_hist` 获取板块指数
   - 美股数据源：yfinance 获取 XLF/XLK/XLE/XLP 等 sector ETF 的行情
   - 港股数据源：akshare 获取恒生行业分类指数
   - `heat` 判定逻辑：
     - `strength_z > 1.0` 且 `breadth_ratio > 1.2` → "leading"
     - `strength_z < −1.0` → "lagging"
     - `strength_z` 连续 5 日下降且 volume_ratio > 1.5 → "rotating_out"
     - 其余 → "neutral"
   - 单板块数据源失败不影响其他板块

2. **升级 `src/services/market_sentiment_service.py`**
   - `MarketSentiment` dataclass 新增字段：
     ```python
     fear_greed_percentile_1y: Optional[float] = None   # 1 年滚动分位数 (0-100)
     fear_greed_percentile_3y: Optional[float] = None   # 3 年滚动分位数
     fear_greed_z: Optional[float] = None               # 当日 z-score
     temperature: str                                    # 保留三档分类作为便捷标签
     temperature_score: Optional[float] = None           # 新增：连续温度值 0-100
     ```
   - **保留** `temperature` 的 risk_on / risk_off / neutral 三档作为**便捷标签**（向后兼容），但新增 `temperature_score` 连续值
   - `_fetch_cn_sentiment()` 新增逻辑：
     - 获取 1 年历史涨跌数据，计算 `fear_greed_score` 的滚动均值和标准差
     - 当日 z-score = (当日 score − 1年滚动均值) / 1年滚动标准差
     - 1 年分位数 = (当日 score 在 1 年分布中的百分位)
     - 同理计算 3 年分位数
   - **加权公式可配置化**：`fear_greed_score` 的各因子权重从硬编码改为从 `analysis_config.yaml` 读取，默认权重不变
   - `_fetch_hk_sentiment()` 和 `_fetch_us_sentiment()` 同样加 z-score 和分位数

3. **修改 `src/analyzer.py` `_format_prompt()` 市场背景段落**
   - 当前输出：
     ```
     ## 市场背景
     - 情绪温度：risk_on（65/100）
     - 市场广度：expanding
     ```
   - 升级后输出：
     ```
     ## 市场背景（今日大盘情绪）
     - 情绪温度：risk_on（连续评分 68/100，z-score +0.8，1年分位数 72%）
       解读：当前市场情绪处于过去一年中的偏乐观区间，但尚未达到极端贪婪水平
     - 市场广度：expanding（涨跌比 1.42）
     - 市场状态：trending_up（指数距 MA60 +4.2%，1年分位数 65%）
     - VIX/波指：18.2（1年分位数 58%，处于历史中位）
     - 板块热度：
       - 🔥 科技：leading（z +1.8，领涨股 AAPL MSFT）
       - ✅ 金融：neutral（z +0.2）
       - ❄️ 能源：lagging（z −1.3，资金流出）
       - ✅ 消费：neutral（z −0.1）
     - 数据来源：{source_notes}
     ```
   - 当某板块 sentiment 不可用时降级为 "- 板块 数据不可用"
   - 当整个 sentiment 不可用时降级为现有 "数据不可用" 行为

4. **新增 API 端点 `api/v1/endpoints/sentiment.py`**（为 T-014 前端适配提供数据）
   - `GET /api/v1/sentiment?market=cn`：返回当前市场情绪完整数据
   - `GET /api/v1/sentiment/sectors?market=cn`：返回板块情绪数据
   - Schema 在 `api/v1/schemas/` 下新增 `sentiment.py`

5. **修改 `strategies/analysis_config.yaml`**
   - `market_sentiment` 段新增：
     ```yaml
     market_sentiment:
       enabled: true
       cache_ttl: 300
       sector_sentiment_enabled: true     # 板块情绪开关
       percentile_window_1y: 252          # 1年分位数窗口（交易日）
       percentile_window_3y: 756          # 3年分位数窗口
       fear_greed_weights:                # 可配置权重
         advance_decline: 0.30
         new_high_new_low: 0.25
         vix_deviation: 0.25
         volume_deviation: 0.20
     ```

6. **测试文件**
   - `tests/test_sector_sentiment_service.py`：用 mock 数据测试板块分类逻辑
   - 更新 `tests/test_market_sentiment_service.py`：验证新增的 z-score 和分位数字段输出正确

**Acceptance：**
- A 股（600519）运行分析时 prompt 包含板块情绪数据（至少科技/金融/消费/能源四个板块的 heat 状态）
- `fear_greed_percentile_1y` 和 `fear_greed_z` 在数据可用时非空
- 关闭 `sector_sentiment_enabled` 时 prompt 恢复为无板块数据的市场背景段
- 板块数据全部失败时 prompt 显示 "- 板块 数据不可用"，主流程不中断
- 新 API endpoint 返回有效 JSON

---

### T-019: P1 — 仓位管理系统：凯利公式 + ATR 动态止损

| 属性 | 值 |
|------|-----|
| ID | T-019 |
| State | Todo |
| Milestone | M6 |
| Task | 用凯利公式和 ATR 动态止损替代 LLM 主观仓位判断和固定点位止损 |
| Depends On | T-016（需要回测统计的 win_rate 和 avg_win/avg_loss 作为凯利输入） |
| Est. Files | 新建 1-2 个，修改 3-4 个 |

**要解决的问题：** 当前 `position_strategy.suggested_position` 是 LLM 拍脑袋给的，"建议仓位 30%" 没有任何数学依据。止损也是固定点位（"杯柄低点下方 3%"），但不同股票的波动率截然不同——茅台 3% 的波动可能需要两周，而一只小盘股 3% 可能是一上午的事。固定点位止损在小盘高波动股上会被频繁触发，在大盘低波动股上则过于宽松。

此外，当前完全没有组合层面的风险控制——如果同一天 SignalEngine 对 5 只同板块股票发出买入信号，按每只 30% 仓位 = 150% 仓位，实际根本无法执行。

**实现步骤：**

1. **新建 `src/services/position_sizer.py`**
   - `PositionSizer` 类
   - 核心方法：
     ```python
     def calculate_kelly_position(
         self,
         win_rate: float,
         avg_win_pct: float,
         avg_loss_pct: float,
         max_risk_per_trade_pct: float = 2.0,  # 单笔最大风险占组合百分比
         kelly_fraction: float = 0.5,           # 凯利分数（半凯利，保守）
     ) -> PositionSizing:
         """
         凯利公式：f* = (p * W - (1-p) * L) / (W * L)
         其中 p = win_rate, W = avg_win_pct, L = abs(avg_loss_pct)
         最终仓位 = kelly_fraction * f*，上限受 max_risk_per_trade_pct / L 约束
         """
     ```
   - `PositionSizing` dataclass：
     ```python
     @dataclass(frozen=True)
     class PositionSizing:
         kelly_fraction: float         # 使用的凯利分数（默认 0.5）
         raw_kelly_pct: float          # 原始凯利公式结果
         position_pct: float           # 最终建议仓位（已应用分数和上限）
         risk_per_trade_pct: float     # 本笔交易风险占组合 %
         max_shares: int               # 最大股数（基于仓位和当前价）
         inputs: dict                  # 记录输入参数（win_rate, avg_win, avg_loss），可审计
     ```
   - `calculate_atr_stop_loss(df: pd.DataFrame, atr_period: int = 14, atr_multiplier: float = 2.0) -> float`：
     - `ATR = SMA(max(high-low, abs(high-prev_close), abs(low-prev_close)), 14)`
     - `stop_loss = current_close − ATR × atr_multiplier`
     - 结果与最近的 swing low 比较，取更低的作为最终止损（防止 ATR 止损设在关键支撑之上）
     - 返回 `stop_loss_price`, `atr_value`, `atr_multiplier`, `swing_low`
   - `calculate_atr_take_profit(df: pd.DataFrame, atr_multiplier: float = 3.0) -> float`：
     - `take_profit = current_close + ATR × atr_multiplier`
     - 与最近阻力位比较，取更低的
   - `check_portfolio_correlation(stock_code: str, existing_positions: List[str], correlation_threshold: float = 0.7) -> CorrCheck`：
     - 如果持仓中已有同板块股票，发出 `correlation_warning`
     - 如果已持有 >= 3 只同板块股票，发出 `overconcentration_warning` 并建议降低仓位

2. **集成到 `src/services/signal_engine.py`**（T-017 的 SignalEngine）
   - `generate_signal()` 中调用 `PositionSizer.calculate_kelly_position()`
   - 凯利的输入参数来源：
     - 初始默认值：`win_rate=0.50`, `avg_win_pct=3.0`, `avg_loss_pct=2.0`
     - **当 T-016 回测有足够数据后**：从 `BacktestService.get_stock_summary(code)` 读取该股票的历史 `win_rate_pct` 和 `avg_simulated_return_pct` / `avg_loss_pct`
     - 平滑机制：当回测样本 < 20 时，使用 50% 默认 + 50% 回测数据的加权混合
   - `stop_loss` 改用 `calculate_atr_stop_loss()` 替代 PatternDetector 的固定止损
   - `take_profit` 改用 `calculate_atr_take_profit()` 替代固定止盈

3. **修改 `src/core/pipeline.py` `analyze_stock()`**
   - 在构建分析 context 时，将 `PositionSizing` 结果注入
   - `AnalysisResult` 或 context dict 新增字段：
     - `atr_stop_loss`: ATR 动态止损价位
     - `atr_value`: 当前 ATR 值
     - `position_sizing`: PositionSizing 序列化
   - 传递给 `_format_prompt()`，在"算法信号"段展示：
     ```
     - 仓位建议：{position_pct}%（凯利半仓，基于该股历史胜率 {win_rate}%）
     - ATR 动态止损：{stop_loss}（ATR(14)={atr_value}，2倍ATR）
     - 单笔风险：组合的 {risk_per_trade_pct}%
     ```

4. **修改 `src/analyzer.py` `SYSTEM_PROMPT`**
   - 移除 LLM 自行判断仓位的指令
   - `position_strategy.suggested_position` 由算法预填充，LLM 只能解释不能修改
   - 新增仓位相关 LLM 指令：
     ```
     ## 仓位讨论
     - 仓位比例由凯利公式计算，你不需要也不应该修改这个数字
     - 你可以在报告中解释："基于该股过去 {n} 次分析的回测数据（胜率 {p}%，
       平均盈利 {w}%，平均亏损 {l}%），凯利公式建议仓位 {pos}%"
     - 如果组合存在同板块集中风险，你可以提醒用户但不应自行调整仓位
     ```

5. **更新 `src/schemas/report_schema.py`**
   - `PositionStrategy` schema 新增字段：
     - `atr_value: Optional[float]`
     - `atr_stop_loss: Optional[float]`
     - `atr_multiplier: Optional[float] = 2.0`
     - `kelly_position_pct: Optional[float]`
     - `kelly_fraction: Optional[float] = 0.5`
     - `risk_per_trade_pct: Optional[float]`
   - 旧字段 `suggested_position` 保留但语义从 "LLM 建议" 变为 "凯利计算结果"

6. **测试文件**
   - `tests/test_position_sizer.py`：
     - 测试凯利公式：已知 win_rate=0.60, avg_win=5%, avg_loss=3%，手工计算预期仓位并验证
     - 测试凯利极端情况：win_rate=0.90 时仓位受限在 max_risk 约束内
     - 测试 ATR 计算：用模拟 14 天 OHLC 数据验证 ATR 值和 stop_loss 位置
     - 测试组合相关性检查：模拟已有 3 只科技股持仓，验证新科技股触发 overconcentration_warning
     - 测试冷启动：无回测数据时使用默认值且 position_pct 不超过 25%

**Acceptance：**
- `PositionSizer.calculate_kelly_position(win_rate=0.60, avg_win_pct=5, avg_loss_pct=3, max_risk_per_trade_pct=2.0, kelly_fraction=0.5)` 输出合理的仓位百分比（手工验证公式）
- ATR 止损在 14 天历史波动率高的股票上（如 TSLA）明显宽于低波动股票（如 JNJ）
- 凯利半仓默认最大仓位不超过 25%（即使回测数据极好）
- 同板块已有 3 只持仓时新信号触发 overconcentration_warning
- 关闭 `position_sizing.enabled` 时回退到 LLM 自行判断仓位

---

### T-020: P2 — 资金流与微观结构数据接入

| 属性 | 值 |
|------|-----|
| ID | T-020 |
| State | Todo |
| Milestone | M6 |
| Task | 新增北向资金/主力资金流/板块轮动数据源，补充数据深度 |
| Depends On | —（可独立并行） |
| Est. Files | 新建 2-3 个，修改 2-3 个 |

**要解决的问题：** 当前数据源覆盖了 10+ 个 provider 但全在同一维度（日线 OHLCV），缺少资金流追踪能力。A 股高度依赖主力资金行为（北向资金、龙虎榜），这些信息当前完全不在分析视野内。技术指标可以告诉你"发生了什么"，资金流可以告诉你"谁在推动"，二者互补。

**实现步骤：**

1. **新建 `src/services/capital_flow_service.py`**
   - `CapitalFlowService` 类
   - 核心方法 `get_capital_flow(code: str, market: str, days: int = 5) -> CapitalFlow`：
     - 返回 `CapitalFlow` dataclass：
       ```python
       @dataclass
       class CapitalFlow:
           code: str
           market: str
           # 北向资金（仅 A 股 + 港股通标的）
           north_bound_flow_5d: Optional[float]      # 5 日北向净流入（亿元），正=流入
           north_bound_holding_pct: Optional[float]   # 北向持仓占比
           north_bound_holding_change_5d: Optional[float]  # 5 日持仓变化（%）
           # 主力资金（仅 A 股）
           main_force_net_flow_5d: Optional[float]    # 5 日主力净流入（万元）
           main_force_direction: Optional[str]        # "inflow" / "outflow" / "balanced"
           # 大单/超大单追踪
           large_order_ratio_5d: Optional[float]      # 大单成交占比
           # 板块资金（所有市场）
           sector_rotation_signal: Optional[str]      # "in" / "out" / "neutral"
           sector_fund_flow_rank: Optional[int]       # 板块资金流入排名
           # 数据来源
           source_notes: list[str]
       ```
   - A 股数据源：
     - akshare `stock_hsgt_individual_detail_em` → 北向资金个股明细
     - akshare `stock_individual_fund_flow` → 个股资金流向
     - akshare `stock_sector_fund_flow_rank` → 板块资金排名
   - 美股数据源：
     - yfinance 获取 sector ETF 资金流（通过 volume anomaly 近似）
     - 可选：Polygon.io `stocks/financials` 获取机构持仓变化
   - 港股数据源：akshare `stock_hsgt_individual_em` 获取港股通资金
   - 单数据源失败不拖垮整体，`source_notes` 记录可用数据

2. **板块轮动追踪**
   - `_compute_sector_rotation(market: str, lookback_days: int = 20) -> dict`：
     - 比较 5 日和 20 日各板块资金流入排名
     - 识别 "资金流入加速" 板块（5日排名 > 20日排名 5 位以上）
     - 识别 "资金流出加速" 板块（5日排名 < 20日排名 5 位以上）
     - 返回 `rotation_map: dict[str, str]` = `{"technology": "accelerating_in", "finance": "accelerating_out", ...}`

3. **集成到分析 pipeline**
   - `src/core/pipeline.py`：在 `analyze_stock()` 的技术分析后、LLM 分析前调用 `CapitalFlowService.get_capital_flow()`
   - `src/analyzer.py` `_format_prompt()`：在"技术指标"段后新增资金流段落：
     ```
     ## 资金面
     - 北向资金：近5日净流入 {north_bound_flow_5d} 亿元，持仓占比 {holding_pct}%（变化 {change}%）
     - 主力资金：近5日 {direction}，净额 {net_flow} 万元
     - 大单成交占比：{large_order_ratio}%
     - 所属板块资金：{sector_rotation_signal}，行业排名 {rank}/{total}
     - 数据来源：{source_notes}
     ```
   - 当 capital_flow 不可用时降级为 "资金面数据不可用"

4. **注册到 runtime_factory**
   - `src/core/runtime_factory.py`：新增 `build_capital_flow_service()`
   - `StockAnalysisPipeline.__init__()` 中初始化

5. **修改 `strategies/analysis_config.yaml`**
   - 新增 `capital_flow` 配置段：
     ```yaml
     capital_flow:
       enabled: true
       cache_ttl: 120            # 资金流数据变化快，缓存较短
       north_bound_lookback: 5   # 北向资金回看天数
       main_force_lookback: 5    # 主力资金回看天数
       sector_rotation: true     # 是否启用板块轮动分析
     ```

6. **测试文件**
   - `tests/test_capital_flow_service.py`：用 mock akshare 数据测试各市场资金流数据解析正确性
   - 测试数据全部失败时的降级行为

**Acceptance：**
- A 股标的运行时 prompt 包含北向资金和主力资金数据
- 港股标的运行时 prompt 包含港股通资金数据
- 美股标的运行时 prompt 含板块资金轮动信号
- 选择一个板块轮动明显的时期（如 2024 年 10 月 A 股券商暴涨），验证 sector_rotation_signal 输出合理
- 资金流数据全部失败时 prompt 标注 "资金面数据不可用"，主流程不中断
- `capital_flow_service.py` 通过 `python -m py_compile` + 离线单元测试

---

### T-021: P2 — 样本外回测对比：滚动窗口 + 显著性检验

| 属性 | 值 |
|------|-----|
| ID | T-021 |
| State | Todo |
| Milestone | M6 |
| Task | 在新回测框架下执行严格的样本外对比，吸收原 T-015 |
| Depends On | T-016（需要新的 P&L 回测引擎）, T-017（需要 SignalEngine 产出标准化信号） |
| Est. Files | 新建 1 个，修改 1-2 个 |

**要解决的问题：** 原 T-015 计划用有缺陷的回测框架做新旧对比——这就像用一把刻度不准的尺子去量两个物体的长度差异，结果不可信。架构 critique 明确指出这是"自己骗自己"。需要在修正后的回测框架（T-016）下，用严格的样本外方法学重新执行对比。

**实现步骤：**

1. **新建 `scripts/backtest_compare_v2.py`**
   - 命令行工具：
     ```bash
     python scripts/backtest_compare_v2.py \
       --start 2024-01-01 --end 2025-06-30 \
       --train-months 6 --test-months 3 \
       --stocks 600519,000858,hk00700,AAPL,NVDA \
       --runs 5
     ```
   - **滚动窗口方法学（Walk-Forward Analysis）**：
     - 训练窗口：6 个月的历史分析数据
     - 测试窗口：紧接着的 3 个月
     - 窗口滑动：每次滑动 3 个月（测试窗口变为下一轮训练窗口的一部分）
     - 共 N 轮，每轮独立统计
   - **双轨对比**：
     - Track A（旧逻辑）：SignalEngine 关闭 + 旧 prompt（LLM 决策模式），用新 P&L 引擎回测
     - Track B（新逻辑）：SignalEngine 开启 + 新 prompt（算法决策 + LLM 解释）
     - 对比指标：净收益率、胜率、profit factor、expectancy、夏普比率、最大回撤
   - **仅对比历史分析记录**：不需要重新跑 LLM（成本高 + 不可复现），使用已存储在 DB 中的历史分析记录
     - Track A 信号从历史 `raw_result` 中的 `operation_advice` 提取（LLM 决策）
     - Track B 信号用 `SignalEngine.generate_signal()` 在相同日期的技术数据上重新计算（算法决策）
     - 两者使用**完全相同的价格序列**做回测（T-016 的 `TradeSimulator`）
   - 输出格式：
     ```
     ========================================
     样本外回测对比报告
     回测区间：2024-01-01 ~ 2025-06-30
     训练窗口：6 个月 | 测试窗口：3 个月
     总轮次：5 | 标的数：5
     ========================================
     
     Track A (LLM 决策模式)           Track B (SignalEngine 算法模式)
     ─────────────────────            ─────────────────────
     净累计收益：   +12.3%             净累计收益：   +18.7%
     胜率：         58.2%              胜率：         62.1%
     Profit Factor: 1.42               Profit Factor: 1.68
     Expectancy:    +0.85%             Expectancy:    +1.23%
     夏普比率：     0.92               夏普比率：     1.31
     最大回撤：     −15.4%             最大回撤：     −11.2%
     平均单笔费用： 0.09%              平均单笔费用： 0.08%
     
     统计显著性：Welch's t-test p-value = 0.032 (*)
     结论：Track B (SignalEngine) 在 95% 置信水平上显著优于 Track A
     
     分信号来源统计：
     - algorithm 信号：胜率 68%, PF 1.85, 占比 72%
     - llm 信号：胜率 42%, PF 0.78, 占比 8%
     - hybrid 信号：胜率 55%, PF 1.20, 占比 20%
     - llm_override：被 override 的 algorithm 信号胜率 38%, PF 0.61
       → LLM override 倾向降低信号质量，建议收紧 override 权限
     ```

2. **修改 `src/services/backtest_service.py`**
   - 新增 `run_comparison_backtest()` 方法：
     - 接受 `start_date`, `end_date`, `train_months`, `test_months`, `codes`
     - 内部调用 `scripts/backtest_compare_v2.py` 的逻辑
   - 新增 API 端点 `POST /api/v1/backtest/compare` 暴露对比功能

3. **统计检验模块**
   - `scripts/backtest_compare_v2.py` 内嵌轻量统计检验：
     - **Welch's t-test**：比较 Track A vs Track B 的每轮净收益率是否有显著差异
     - **Binomial test**：比较两轨的胜率差异是否显著（在方向分类上）
     - **Bootstrap CI**：对 profit factor 计算 95% bootstrap 置信区间（N=1000），避免单一异常值误导
   - 输出 `p_value`, `significant` (bool), `confidence_level` (90%/95%/99%)

4. **信号来源归因分析**
   - `scripts/backtest_compare_v2.py` 增加 `signal_source` 维度分组统计
   - 输出每种 signal_source 的独立表现（如上面的示例）
   - **如果 `llm_override` 组表现系统性地差于 `algorithm` 组**，输出警告建议收紧 override 机制

5. **超参敏感性分析（可选，默认关闭）**
   - `--sweep` 参数：对 SignalEngine 的关键规则权重做 grid search
   - 每个参数组合跑一轮简化回测（仅 2 轮窗口）
   - 输出 top 5 参数组合的 profit factor
   - 不做自动调参（避免过拟合），仅供人工参考

6. **测试文件**
   - `tests/test_backtest_compare.py`：
     - 用 mock 数据测试滚动窗口切分逻辑（验证训练/测试窗口无重叠）
     - 测试统计检验函数：给定两组已知差异的收益率序列，验证 p-value 正确
     - 测试 signal_source 分组统计：验证每组样本数之和等于总样本数

**Acceptance：**
- 滚动窗口的测试窗口之间无数据重叠（确保样本独立性）
- 对至少 5 只股票、2 轮窗口跑一次完整对比，两个 Track 都产出有效统计
- Welch's t-test 输出合理的 p-value（不硬性要求 p<0.05，但必须数值合理非 NaN）
- Track B 的 `net_return` 扣除了 T-016 定义的完整交易费用
- `signal_source` 分组统计中 algorithm + llm + hybrid 的样本数之和等于总样本数
- 如果 `llm_override` 表现差于 `algorithm`，输出中明确标注警告

---

