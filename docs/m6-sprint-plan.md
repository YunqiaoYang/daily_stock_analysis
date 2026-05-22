# M6 Sprint 建议文档 — 让系统真正可被实盘交易员信任

**生成日期**: 2026-05-17
**适用窗口**: 新开 Claude Code 窗口 + `/goal` 模式不间断运行
**前置基线**: M5-persist 完成（commits `408ce6e` → `6e59272`）
**Sprint 周期**: 6 个开发日
**核心目标**: 把系统从「看起来很全但经不起推敲」推到「实盘交易员可信任使用」

---

## 0. 上下文（新窗口必读）

### 0.1 当前系统状态（M5 末）

- **后端 baseline**: pytest -m "not network" → **2284 passed / 59 failed**（baseline failures 全部既有）
- **前端 baseline**: vitest run → **474 passed / 23 failed**
- **已交付 milestone**:
  - M1-FX: `last_price_base` 字段，PortfolioPage 持仓 table 显示 baseCurrency 折算价
  - M2-sync: `PortfolioFutuSyncService.backfill_trades`，real-deal 优先 seed
  - M3-persona: HomePage 资深交易员锐评 per-request toggle
  - M4-persist: notify 默认 false + localStorage 持久化
  - M5-persist: activeStockListId + selectedBatchCodes 持久化
- **未交付的高优先级**: 见 §1 三视角审计共识

### 0.2 三视角独立审计结论（已存档为参考）

三个 subagent 在三处独立达成共识——这就是真痛点：

| 共识痛点 | 交易员视角 | UX 视角 | 技术债视角 |
|---|---|---|---|
| **组合层风险缺失** | 致命缺口 #4 (相关性/VaR/最大回撤无控制) | 决策可视化盲区 B | PortfolioService 缺相关性服务 |
| **持仓表缺关键决策列** | 可用性硬伤 #1 (TradingStyle 形同虚设) | 顶级优先级 #1+#4 (距止损/距止盈/R:R) | (前端状态散乱) |
| **fail-soft 无可观测性** | 致命缺口 #2 (SignalEngine 全 cash 无人知) | 信号透明度缺失 | 可观测性盲区 #1-4 |

### 0.3 硬约束（不能破坏）

以下来自 `AGENTS.md` §7 M5/M6 硬规则，所有 M6 任务必须遵守：

1. **算法信号权威** — LLM 不得静默推翻 algorithm_signal 方向/入场/止损/止盈
2. **v2 回测优先** — 新的学习/仓位路径只能用 v2 P&L，v1 关键词正确率隔离为 legacy
3. **fail-soft 不阻断** — 数据源/persona/FX 缺失时主分析流程继续
4. **字段追加不删改** — 所有新增 Schema 字段都是 Optional，禁止删除或重命名现有字段
5. **不写死密钥、账号、路径、模型名、端口或环境差异逻辑**
6. **未经明确确认不执行** `git commit` / `git tag` / `git push`
7. commit message 使用英文，**不添加** `Co-Authored-By`

---

## 1. M6 Sprint 范围（6 天）

### 1.1 in scope（P0 + 选 2 项 P1）

| # | 项目 | 价值 | 工作量 |
|---|---|---|---|
| **P0-1** | 组合风险卡片 + VaR/相关性约束 | 阻止下单事故 | 中 (2-3d) |
| **P0-2** | 持仓表加 3 列：距止损% / 距止盈% / R:R + 默认按距止损升序 | day-1 安全网 | 中 (1-2d) |
| **P0-3** | Kelly 样本不足强制降级（<20 笔 → 固定保守仓位） | 防止幸运超配 | 小 (<1d) |
| **P0-4** | `trade_uid (account_id, trade_uid)` UNIQUE 约束 + seed/real_deal 账户前缀隔离 | 数据完整性护栏 | 中 (1-2d) |
| **P0-5** | 环境变量文档完善 + 测试 fixture 隔离 | 修上次 PERSONA_DEFAULT_ACCOUNT_ID 污染问题 | 小 (<1d) |
| **P1-1** | 代码级 LLM-算法对齐校验（强制覆盖 sniper_points 而非只 prompt 约束） | 让"算法权威"落实到 runtime | 小 (<1d) |
| **P1-3** | fail-soft 可观测性（FX/persona/数据源/价格缺失各加 logger.info + metadata） | 让静默降级停止 | 小 (0.5d) |

### 1.2 out of scope（M7 再说）

- SignalEngine 规则权重校准 (P1-2 大改动)
- 报告首屏风格对齐面板 (P1-4)
- 信号透明度卡片 (P1-5)
- 样本外回测 T-022 (P1-6 大工程)
- PortfolioService 拆分 (P2-1)
- stockPoolStore 拆分 (P2-2)
- 新数据源（北向资金/期权流） (P2-3)
- 键盘快捷键 / 报告对比 (P2-4)
- TradingStylePanel 趋势图 (P2-5)
- Persona 反馈回路 (P2-7)
- 批量进度条 (P2-8)
- 经济事件日历 (P2-10)

---

## 2. 任务详细规格

### 2.1 P0-1 — 组合风险卡片 + VaR/相关性约束

#### 目标

PortfolioPage 顶部新增一张「组合风险预警」卡片，让交易员一眼看见：
- 当前 VaR-95（基于过去 60 个交易日收益率）
- 历史最大回撤（60d）
- 持仓相关性最高的 3 对（按板块或日级收益率相关系数）
- 若 VaR 超阈值或集中度超阈值，给出可执行的"降仓建议"

#### 后端

**新增** `src/services/portfolio_risk_service.py`（或在 portfolio_service.py 加方法，决定取决于行数 — 若 portfolio_service.py 已 >1700 行，强烈建议新建文件）

接口契约（与现有 `PortfolioRiskService` 不冲突，新建命名 `PortfolioCorrelationRiskService` 或在现有上加方法）：

```python
def compute_correlation_risk(
    *,
    account_id: int,
    as_of: Optional[date] = None,
    lookback_days: int = 60,
) -> Dict[str, Any]:
    """Return dict with:
    - var_95_pct: float  # VaR-95 (positive number, % loss)
    - max_drawdown_pct: float  # 历史 N 日最大回撤
    - top_correlations: List[{symbol_a, symbol_b, correlation, same_sector: bool}]
    - alerts: List[str]  # 人可读的告警
    - fx_stale: bool
    - sample_days: int  # 实际有数据的天数 (不足 lookback_days 时降级)
    """
```

实现要点：
- 用 `portfolio_quote_cache` 或 `daily_data` 取最近 60d 收盘
- 持仓数量从 `_build_positions()` 的现有逻辑拿（**复用，不重写**）
- 相关性用 `numpy.corrcoef`（已有依赖）
- 样本不足（<30 天）时返回 `{"sample_days": N, "var_95_pct": None, ...}` 并加 alert "样本不足"
- 计算失败 fail-soft：返回 `{"alerts": ["compute_failed", reason], var_95_pct=None, ...}`

**新增** schema `api/v1/schemas/portfolio.py`:

```python
class PortfolioCorrelationItem(BaseModel):
    symbol_a: str
    symbol_b: str
    correlation: float
    same_sector: bool = False

class PortfolioCorrelationRiskResponse(BaseModel):
    as_of: str
    account_id: Optional[int] = None
    sample_days: int
    var_95_pct: Optional[float] = None
    max_drawdown_pct: Optional[float] = None
    top_correlations: List[PortfolioCorrelationItem] = Field(default_factory=list)
    alerts: List[str] = Field(default_factory=list)
    fx_stale: bool = False
```

**新增** endpoint `api/v1/endpoints/portfolio.py`:

```python
@router.get(
    "/risk/correlation",
    response_model=PortfolioCorrelationRiskResponse,
    summary="组合相关性 + VaR 风险快照",
)
def get_correlation_risk(
    account_id: Optional[int] = Query(None),
    as_of: Optional[date] = Query(None),
    lookback_days: int = Query(60, ge=30, le=180),
) -> PortfolioCorrelationRiskResponse:
    ...
```

#### 前端

**新组件** `apps/dsa-web/src/components/portfolio/CorrelationRiskCard.tsx`:

UI 结构（mock）：
```
┌─ 💥 组合风险预警 ──────────────────────────┐
│  VaR-95: 5.2%（高，阈值 5%）                │
│  最大回撤 (60d): 8.1%                       │
│                                              │
│  高相关持仓:                                 │
│    • NVDA + AMD: ρ=0.87 (同板块 ⚠️)         │
│    • MU + MRAM:  ρ=0.73                     │
│                                              │
│  ⚠️ 建议: 降仓 AMD 以降低芯片集中度          │
│                                              │
│  样本: 60 天 · FX: 实时                      │
└──────────────────────────────────────────────┘
```

阈值（先 hard-code 在前端常量，避免后端环境变量泛滥）：
- VaR-95 阈值: 5%（超过红色背景）
- 相关性显著阈值: 0.7（同板块）/ 0.6（跨板块）
- 显示前 3 对，按相关系数降序

挂载位置：`PortfolioPage.tsx` 在持仓 table 之前、TradingStylePanel 之后。

错误状态：
- 加载中：骨架 loading
- 接口失败：紧凑 InlineAlert variant="warning"，不阻塞页面其他渲染

#### 测试

后端：
- `tests/test_portfolio_correlation_risk.py`（新文件，参考 `tests/test_portfolio_service.py` fixture 模式）
- 至少 5 个 case：
  1. 单持仓（相关性列表为空，无 alert）
  2. 多持仓 + 同板块（生成同板块 alert）
  3. 样本不足（30 天以下，sample_days 返回实际值，VaR None，alert "样本不足"）
  4. FX 折算后的收益率序列对齐（USD 持仓也应进入相关性计算）
  5. 价格数据完全缺失（fail-soft，返回 alerts=["data_missing"]）

前端：
- `apps/dsa-web/src/components/portfolio/__tests__/CorrelationRiskCard.test.tsx`
- 至少 3 case：高 VaR 红色、低相关性无警告、loading/error 不崩

#### 验收

- backend pytest 不退步（baseline + 新测试全 GREEN）
- frontend vitest 不退步
- 实数据 smoke: `curl /api/v1/portfolio/risk/correlation?account_id=1` 返回非空结果且不报错
- 浏览器看 PortfolioPage 顶部出现卡片

---

### 2.2 P0-2 — 持仓表加 3 列 + 默认按距止损升序

#### 目标

让交易员一眼看见"哪些持仓最危险"。

#### 数据契约（前端纯计算，**后端不动**）

每行持仓需要 3 个新字段（前端从已有数据派生）：

| 字段 | 公式 | 颜色规则 |
|---|---|---|
| `distanceToStopPct` | (currentPrice - stopLoss) / currentPrice × 100 | < 3% 红 / 3-7% 橙 / >7% 灰 |
| `distanceToTargetPct` | (takeProfit - currentPrice) / currentPrice × 100 | > 30% 绿 / 10-30% 中性 / <10% 灰 |
| `riskRewardRatio` | (takeProfit - currentPrice) / (currentPrice - stopLoss) | <1.5 黄 / 1.5-2.5 中性 / ≥2.5 绿 |

**关键问题**：现有 `PortfolioPositionItem` schema 没有 `stopLoss` / `takeProfit` 字段。这两个值需要从**最近一次该 symbol 的分析报告**（`analysis_history`）拉。

**实现路径**:
- 选项 A（推荐）：新建 `PortfolioPositionEnrichmentService`，根据 (account_id, symbol) 找最近 N 天的 `analysis_history` 取 `ideal_buy` / `stop_loss` / `take_profit`，作为 PortfolioPositionItem 的可选追加字段（**字段追加不删改**）
- 选项 B：前端单独调 `/api/v1/history?stock_code=X&limit=1` per row（N+1，弃用）

→ 选 A。在 `api/v1/schemas/portfolio.py` 给 `PortfolioPositionItem` 加：

```python
# Latest analysis-derived risk levels for this position (optional).
# Populated by enrichment lookup against analysis_history; null when no
# matching report exists or the lookup fails.
stop_loss: Optional[float] = None
take_profit: Optional[float] = None
ideal_buy: Optional[float] = None
last_analysis_at: Optional[str] = None
last_analysis_history_id: Optional[int] = None
```

**新增** `src/services/portfolio_position_enrichment_service.py`:

```python
def enrich_positions_with_analysis(
    *,
    db_manager: DatabaseManager,
    account_id: int,
    positions: List[Dict[str, Any]],
    max_age_days: int = 30,
) -> List[Dict[str, Any]]:
    """For each position, find the most recent analysis_history row for
    the same normalized stock code within max_age_days. Attach
    stop_loss/take_profit/ideal_buy if present in raw_result.
    Fail-soft: position missing analysis stays unchanged.
    """
```

**改动** `src/services/portfolio_service.py::get_portfolio_snapshot()`:
在 _build_positions 之后调用 enrichment service。改动**只追加字段**，不修改既有逻辑。

#### 前端

**改动** `apps/dsa-web/src/types/portfolio.ts`:
```typescript
export interface PortfolioPositionItem {
  // ... existing fields
  stopLoss?: number | null;
  takeProfit?: number | null;
  idealBuy?: number | null;
  lastAnalysisAt?: string | null;
  lastAnalysisHistoryId?: number | null;
}
```

**新增工具** `apps/dsa-web/src/utils/positionRisk.ts`:

```typescript
export function computeDistanceToStop(row): number | null { ... }
export function computeDistanceToTarget(row): number | null { ... }
export function computeRiskReward(row): number | null { ... }
export function riskCellClass(distancePct: number | null, mode: 'stop' | 'target' | 'rr'): string { ... }
```

**改动** `apps/dsa-web/src/pages/PortfolioPage.tsx` 持仓 table:
- 新增 3 列在「未实现盈亏」右侧
- 默认排序：`distanceToStopPct` 升序（最危险的在最上）
- 缺数据时显示 `—` 且 hover tooltip "暂无最近分析"
- 可点击列头切换 3 个排序模式（按距止损 / 按 R:R / 按市值）

#### 测试

后端：
- `tests/test_portfolio_position_enrichment.py`：5 个 case（命中分析、超过 30 天不命中、多市场归一化、enrichment 失败 fail-soft、字段为 None 跳过）

前端：
- `apps/dsa-web/src/utils/__tests__/positionRisk.test.ts`：纯函数 7 个 case（含 0 价格、null、边界）
- `apps/dsa-web/src/pages/__tests__/PortfolioPage.test.tsx` 加 3 个 case：3 列渲染、缺数据显示 `—`、排序切换

#### 验收

- 真实账户 #1（Futu-us）打开 PortfolioPage，能看到至少 1 行有距止损% 数字（前提：该 symbol 30 天内有过分析）
- 没分析的行显示 `—` 而不是 0 或 NaN
- pytest/vitest 不退步

---

### 2.3 P0-3 — Kelly 样本不足强制降级

#### 目标

`PositionSizer` 当 sample_count < 20 时**不再用 Kelly**，改用保守固定仓位 + 标注 "cold_start"。

#### 改动

**改动** `src/services/position_sizer.py`:

```python
MIN_KELLY_SAMPLE_COUNT = 20  # module-level constant
COLD_START_POSITION_PCT = 0.02  # 2% conservative default

def resolve_kelly_inputs(...):
    # 现有逻辑
    if sample_count < MIN_KELLY_SAMPLE_COUNT:
        return KellyInputs(
            kelly_position_pct=COLD_START_POSITION_PCT,
            kelly_sample_status="cold_start",
            kelly_sample_count=sample_count,
            kelly_reason=f"sample_insufficient_{sample_count}_lt_{MIN_KELLY_SAMPLE_COUNT}",
        )
    # 否则正常 Kelly 计算
```

新增 schema 字段（**字段追加不删改**）：
```python
class PositionStrategy(BaseModel):
    # ... existing
    kelly_sample_status: Optional[Literal["cold_start", "data_driven", "insufficient"]] = None
    kelly_sample_count: Optional[int] = None
    kelly_reason: Optional[str] = None
```

**前端可选**：在 ReportStrategy 显示 kelly_sample_status badge（"冷启动" 黄色 / "数据驱动" 绿色）。M6 优先级：先改后端不破坏，前端 badge 可放到 P2-5 一起做。

#### 测试

- `tests/test_position_sizer.py` 加 3 case：
  1. sample_count=5 → cold_start + 2%
  2. sample_count=20 → 进入 Kelly 路径
  3. sample_count=None → cold_start 兜底

#### 验收

- pytest 不退步
- 抽查报告 JSON，position_strategy 出现 `kelly_sample_status` 字段

---

### 2.4 P0-4 — trade_uid 数据完整性约束

#### 目标

防止并发 backfill 写重复 trade_uid 导致 FIFO 重放不一致。
防止账户 A 的 seed 清理逻辑误删账户 B 的 seed。

#### 改动

**Migration** `src/storage.py`:

在 `PortfolioTrade.__table_args__` 加：
```python
UniqueConstraint('account_id', 'trade_uid', name='uix_portfolio_trade_account_uid'),
```

注意：现有可能已有重复行，迁移前需 dry-run 检查。

**写一个 migration script** `scripts/migrate_portfolio_trade_uid_unique.py`:
- dry-run 模式：扫描 portfolio_trades 找重复 (account_id, trade_uid)，输出 list
- apply 模式：先重命名重复行的 trade_uid，再创建 unique index
- 必须可重入

**改动** `src/services/portfolio_futu_sync_service.py`:

trade_uid 前缀加 account_id 隔离：
```python
# Before:
FUTU_SYNC_TRADE_UID_PREFIX = "futu_sync_seed:trade"
# After:
def make_seed_trade_uid(account_id: int, market: str, symbol: str) -> str:
    return f"futu_sync_seed:{account_id}:trade:{market}:{symbol}"

def make_real_deal_trade_uid(account_id: int, deal_id: str) -> str:
    return f"futu_real:{account_id}:deal:{deal_id}"
```

**兼容旧数据**：`_is_seed_trade` 改为同时识别新旧前缀（用 startswith 多匹配），让 migration 一次性。

**改动** `_clear_existing_seed_events`: 加 `AND account_id = ?` 条件（其实已经有，但 audit 一次确保没漏）。

#### 测试

- `tests/test_portfolio_trade_uid_uniqueness.py`:
  1. 同账户同 trade_uid 第二次插入 → 抛 IntegrityError
  2. 不同账户同 trade_uid → 允许
  3. 旧前缀（无 account_id）的 trade 仍被 _is_seed_trade 识别（兼容性）

#### 验收

- migration script dry-run 在生产 DB 安全（找出重复就先 rename）
- pytest 全套不退步
- 手动跑 backfill 两次（并发模拟）不再产生重复行

---

### 2.5 P0-5 — 环境变量文档 + 测试 fixture 隔离

#### 目标

修复 M5 暴露的问题：开发者 `.env` 里加了 `PERSONA_DEFAULT_ACCOUNT_ID=1` 后污染了 4 个 analysis_api_contract 测试。
确保所有用到 env 的测试用 pytest fixture 隔离。

#### 改动

**新增** `tests/conftest.py`（如已存在则扩展）:

```python
@pytest.fixture(autouse=True)
def _isolate_persona_env(monkeypatch):
    """Drop persona env vars from each test so a developer-local .env
    cannot leak PERSONA_DEFAULT_ACCOUNT_ID into mocked code paths.
    Individual tests opt back in by calling monkeypatch.setenv(...)."""
    for key in ("PERSONA_ENABLED", "PERSONA_DEFAULT_ACCOUNT_ID"):
        monkeypatch.delenv(key, raising=False)
    yield
```

注意：autouse=True 会作用于所有 test。如果某些 test 依赖 env 存在，要在该 test 内显式 monkeypatch.setenv。

**改写** `tests/test_persona_per_request_toggle.py::AnalysisServiceTogglePropagationTestCase`:
不用 `os.environ` 直接操作，改用 monkeypatch（如果是 unittest.TestCase 不支持 monkeypatch，则保留现有手动 setUp/tearDown 但补一行 pop）。

**改动** `.env.example`:
检查 PERSONA_ENABLED / PERSONA_DEFAULT_ACCOUNT_ID 章节是否完整（M5 已经加过，audit 一次确认）。

#### 测试

- 跑全套 pytest，确认 baseline failures 数量 ≤ 59（不退步）
- 特别确认 `test_analysis_api_contract.py::test_get_analysis_status_*` 4 个测试**与**`test_persona_per_request_toggle.py` **任意顺序**都 PASS

#### 验收

- pytest 全套不退步
- 故意在 `.env` 加 PERSONA_DEFAULT_ACCOUNT_ID=999 也不影响测试

---

### 2.6 P1-1 — LLM-算法对齐 runtime 强制覆盖

#### 目标

`AGENTS.md` §7 写「算法信号权威」「LLM 不得静默推翻算法方向/入场/止损」「LLM 偏离算法买点超过 ±3% 时必须写入 llm_override」。
当前可能只通过 prompt 约束（"请遵守"），没有 runtime 校验。

#### 调研先做

1. 找 `src/analyzer.py` 中 LLM 输出解析的最后一步（`parse_response` 或类似）
2. 找 `src/core/pipeline.py` 中 `AnalysisResult` 构建的最后一步
3. 找 `_align_result_with_algorithm` 或类似函数（T-021 应该已加），audit 它的实际行为：是只**记录** override 还是**强制覆盖**主结果？

#### 改动（取决于调研）

如果发现 alignment layer 已经存在但只记录 → 加强为强制覆盖（保留 llm_override 给用户审计）

如果不存在 → 新增 `src/services/algorithm_alignment.py`:

```python
def enforce_algorithm_alignment(
    *,
    result: AnalysisResult,
    algorithm_signal: TradeSignal,
    pivot_tolerance_pct: float = 3.0,
) -> AnalysisResult:
    """Mutate result so:
    - direction matches algorithm_signal.direction (LLM dissent → llm_override)
    - ideal_buy stays within ±pivot_tolerance_pct of algorithm pivot
      (otherwise reset to algorithm pivot and record llm_override)
    - stop_loss / take_profit follow algorithm if LLM diverged > 5%

    Returns mutated result + populates result.llm_override list.
    """
```

调用点：`src/core/pipeline.py::process_single_stock()` 在 AnalysisResult 落库前。

#### 测试

- `tests/test_algorithm_alignment.py`（如不存在则新建）:
  1. LLM direction=long, algorithm=long → 不动
  2. LLM direction=long, algorithm=short → 强制改为 short + llm_override
  3. LLM ideal_buy 偏离算法 pivot ±5% → 重置为 pivot + llm_override
  4. LLM 落在 ±2% 内 → 保留 LLM 值
  5. algorithm_signal=cash → 不强制覆盖（LLM 自由发挥）

#### 验收

- pytest 全套不退步
- 抽查 5 份近期报告 JSON，每份 llm_override 字段语义合理

---

### 2.7 P1-3 — fail-soft 可观测性 instrumentation

#### 目标

5 个静默降级点不再静默。

#### 改动点 1: FX 1:1 fallback

`src/services/portfolio_service.py::_convert_amount()`:

```python
# 在 fallback_1_to_1 分支前
if from_norm != to_norm:
    logger.info(
        "fx_fallback_1to1 account_implicit currency_from=%s currency_to=%s as_of=%s",
        from_norm, to_norm, as_of_date,
    )
return float(amount), True, "fallback_1_to_1"
```

#### 改动点 2: Persona compute 失败

`src/core/pipeline.py::compute_and_persist_persona_review()`:

确保 exception path 有 logger.info 记录 `persona_status=degraded reason=...`（已经有 warning，但建议加结构化字段）。

#### 改动点 3: 数据源 fallback

`data_provider/base.py` 或具体 fetcher 中 fallback 链：
当主数据源失败、用 N 号 fallback 成功时 → logger.info("data_source_fallback symbol=X primary=tushare actual=akshare reason=...")

#### 改动点 4: 价格不可用

`src/services/portfolio_service.py::_resolve_position_price()`:
返回 `is_available=False` 时 logger.info("price_unavailable symbol=%s as_of=%s reason=%s")

#### 改动点 5: snapshot metadata

`PortfolioSnapshotResponse` 加可选字段：
```python
class PortfolioSnapshotMetadata(BaseModel):
    fx_fallback_count: int = 0
    missing_price_symbols: List[str] = Field(default_factory=list)
    data_source_fallback_count: int = 0

class PortfolioSnapshotResponse(BaseModel):
    # existing
    metadata: Optional[PortfolioSnapshotMetadata] = None  # ← 追加
```

`_build_positions()` 计数后写入 metadata。前端可在 PortfolioPage 顶部用小 badge 展示 "FX 降级 3 次"（M6 优先级：先 ship 后端 metadata，前端 badge M7 再做）。

#### 测试

- `tests/test_fx_fallback_instrumentation.py`: mock 缺失汇率，断言 logger.info 被调用 + metadata.fx_fallback_count > 0
- `tests/test_persona_degradation_log.py`: mock persona 抛错，断言 warning 记录结构化字段

#### 验收

- pytest 不退步
- 跑一次真实 snapshot，看 metadata 字段是否在响应里出现
- grep logs/ 看是否有 `fx_fallback_1to1` 字符串

---

## 3. Sprint 时间表（6 天）

```
Day 1: P0-5 (env + fixture isolation)   小  1d
       P0-3 (Kelly cold-start)           小  0.5d ← 同日并行
       ↑ 都是低风险小改，先把质量护栏立起来

Day 2: P0-2 part1 (后端 enrichment service + schema)
       ↑ 大改，但纯追加，0 风险

Day 3: P0-2 part2 (前端 3 列 + 默认排序)
       ↑ UI 改动，需要起 backend + frontend 验证

Day 4: P0-1 part1 (后端 correlation/VaR service + endpoint)
       ↑ 计算密集，但纯追加

Day 5: P0-1 part2 (前端 CorrelationRiskCard + 集成)
       P1-3 (fail-soft instrumentation)  小  0.5d ← 同日并行
       ↑ UI + 散点 instrumentation 一起做

Day 6: P0-4 (trade_uid migration + uniqueness)  中 1d
       P1-1 (algorithm alignment)        小 0.5d ← 同日并行
       全套 regression + commit gates
       生成 M6 验收报告
       ↑ 数据层风险 + LLM 对齐都是收尾性质，但需要全套验证
```

**缓冲**：每天预留 30% 时间应对调研发现的隐藏问题（如 P1-1 的 alignment layer 可能已存在但需要重写）。

---

## 4. /goal 模式 prompt 模板

在新窗口打开后，直接粘贴以下 prompt 启动 /goal：

```
/goal 不间断完成 daily_stock_analysis 项目 M6 sprint。

# 项目根目录
/Users/yunqiaoy/Play/daily_stock_analysis

# 上下文先读（强制）
1. docs/m6-sprint-plan.md ← 这是主任务规格
2. CLAUDE.md (→ AGENTS.md 软链)
3. .wolf/anatomy.md
4. .wolf/memory.md 最后 200 行
5. .wolf/buglog.json 最后 10 条
6. git log --oneline -15 看最近交付

# 任务范围（来自 m6-sprint-plan.md §1.1）
按顺序完成 P0-5 → P0-3 → P0-2 → P0-1 → P0-4 → P1-1 → P1-3。
每个任务有详细规格在 m6-sprint-plan.md §2。

# 工作流（强制）
对每个任务：
1. 读 §2.X 详细规格
2. 调研：grep + Read 现有相关代码，识别冲突
3. TDD-first：先写 RED 测试，确认失败
4. 实现：minimal change，遵守"字段追加不删改"
5. 验证：
   - backend: /Users/yunqiaoy/Play/env/stock/bin/python -m pytest -m "not network" --ignore=test_mini_max.py --ignore=test_report.py --ignore=tests/test_discord_platform.py -q
     baseline 2284 passed / 59 failed 不退步
   - frontend: cd apps/dsa-web && npx vitest run + npm run lint + npm run build
     baseline 474 passed / 23 failed 不退步
6. 真实数据 smoke（涉及 portfolio 数据时）:
   /Users/yunqiaoy/Play/env/stock/bin/python main.py --webui-only --host 127.0.0.1 --port 8000 &
   curl 验证新 endpoint 返回正确
7. AI 治理: python scripts/check_ai_assets.py
8. 按逻辑分组 commit（参考 m6-sprint-plan.md §6 commit 模板）
9. 完成后 TaskUpdate completed，进入下一个任务

# 硬约束（违反必须立即停止）
- 不执行 git push / git tag
- commit message 英文，不加 Co-Authored-By
- 不修改 .env（gitignored，由用户手动改）
- 不改 P1-A~P1-D / P2 trader_review / TradingStylePanel / ReportFilePanel 既有逻辑
- 字段追加不删改：所有新 schema 字段都是 Optional 默认值
- 任何回归（passed 下降 或 failed 上升）必须立即停止排查
- 任何"暂时跳过测试"的诱惑必须拒绝；测试失败先修测试或修代码
- M6 完成前不接受用户主动加 scope（"顺手再加 X" 都拒绝，记到 M7 backlog）

# 中断与续跑
若被中断（context limit、用户打断）：
1. 在 docs/m6-progress.md 写入：当前任务、已完成 step、下一步、未解决问题
2. 下次启动从 docs/m6-progress.md 续

# 交付报告
每完成一个任务，在终端输出：
- 任务编号 + 改了什么 / 为什么 / 验证情况 / 未验证项 / 风险点 / 回滚方式
- commit SHA 列表

Sprint 完成后生成 docs/m6-completion-report.md 汇总。

开始：先读 docs/m6-sprint-plan.md，确认理解规格，然后开始 P0-5。
```

---

## 5. 自动化护栏（防 `/goal` 模式跑飞）

### 5.1 每个 commit 前必跑

```bash
# Backend
/Users/yunqiaoy/Play/env/stock/bin/python -m pytest -m "not network" \
  --ignore=test_mini_max.py --ignore=test_report.py \
  --ignore=tests/test_discord_platform.py -q --no-header | tail -3

# 期望: "N failed, M passed" 中 N <= 59 且 M >= baseline+本次新增

# Frontend
cd apps/dsa-web && npx vitest run 2>&1 | tail -3
# 期望: failed <= 23, passed >= baseline+本次新增

cd apps/dsa-web && npm run lint    # 期望 exit 0
cd apps/dsa-web && npm run build   # 期望 exit 0
```

### 5.2 每天结束跑

```bash
python scripts/check_ai_assets.py   # 期望: [ai-assets] OK
```

### 5.3 baseline 退步时的应对

如果出现 baseline 退步（passed 下降 或 failed 上升）：

1. **立即停止当前任务**
2. `git diff HEAD~1 -- <疑似文件>` 找改动
3. 单独跑失败的测试看 traceback
4. 如果是真 bug → 修代码
5. 如果是测试不合理 → 修测试（但需要在 commit message 说明 why）
6. 不接受 `@pytest.mark.skip` 临时跳过（这是技术债的开始）

### 5.4 stuck 时的应对

如果调研发现 §2 规格与现状冲突（例如 P1-1 发现 alignment layer 已有完美实现）：

1. 不要硬上方案，写 `docs/m6-progress.md` 描述发现
2. 调整规格：把 P1-1 改为"验证 + 补测试"而非"重写"
3. 继续 sprint，但在最终报告里标注「规格 vs 现状偏差」

---

## 6. Commit message 模板

按 §1 §2 的任务编号 prefix。每个任务可以拆 1-5 个 commits（按逻辑而非按文件）。

```
feat(portfolio): P0-1-1 — correlation/VaR service + endpoint

Adds PortfolioCorrelationRiskService computing 60-day correlation
matrix, VaR-95, and max drawdown for the account's open positions.
New endpoint GET /api/v1/portfolio/risk/correlation returns the
summary; fail-soft when sample days < 30. Adds 5 pytest cases.

---

feat(web): P0-1-2 — CorrelationRiskCard above the positions table

Renders the new /risk/correlation summary at the top of
PortfolioPage. Hard-coded thresholds: VaR-95 5%, ρ 0.7 within sector
/ 0.6 cross-sector. Loading/error states fail-soft. 3 vitest cases.

---

feat(portfolio): P0-2-1 — analysis-derived risk levels on PortfolioPositionItem

Optional stop_loss / take_profit / ideal_buy / last_analysis_at /
last_analysis_history_id fields populated by a new enrichment service
that joins each position with the most recent analysis_history row
(within 30 days, same normalized symbol). Strictly additive — legacy
clients see nulls. 5 pytest cases.

---

feat(web): P0-2-2 — distance-to-stop / distance-to-target / R:R columns

Three derived columns in the positions table, default sort by
distance-to-stop ascending (most-at-risk first). Header click cycles
between the three sort modes. Missing analysis → "—" with tooltip.
7 unit-test cases on the pure helpers + 3 page-level cases.

---

fix(persona): P0-5 — isolate persona env vars from every test

tests/conftest.py auto-pops PERSONA_ENABLED and
PERSONA_DEFAULT_ACCOUNT_ID before each test so a developer-local
.env can no longer leak into mocked code paths. The four
test_get_analysis_status_* regressions seen on 2026-05-17 no longer
reproduce regardless of test order.

---

fix(persona): P0-3 — Kelly cold-start when samples < 20

PositionSizer.resolve_kelly_inputs now returns a conservative 2%
fixed allocation labelled "cold_start" when fewer than 20 closed
trades are available. The schema gains kelly_sample_status /
kelly_sample_count / kelly_reason as additive optional fields so
report consumers can show the status badge.

---

feat(portfolio): P0-4-1 — account-scoped trade_uid prefix

Seed and real-deal trade_uid prefixes now embed the account_id
("futu_sync_seed:1:trade:..." / "futu_real:1:deal:...") so a
multi-account environment can no longer cross-pollute clean-up.
_is_seed_trade still recognises the legacy prefix shape so existing
rows keep working until the migration runs.

---

feat(portfolio): P0-4-2 — UNIQUE(account_id, trade_uid) constraint + migration

scripts/migrate_portfolio_trade_uid_unique.py finds any existing
duplicate (account_id, trade_uid) pairs (none expected in the
default seed_managed account, but the helper is dry-run-by-default
and idempotent for safety) and renames the dupes before adding the
DB constraint. portfolio_repo.add_trade_in_session now catches the
IntegrityError and surfaces it as PortfolioConflictError so callers
get a deterministic 409.

---

fix(alignment): P1-1 — runtime enforcement of algorithm-signal authority

enforce_algorithm_alignment runs after the analyzer returns and
before the AnalysisResult lands in storage. When the LLM direction
disagrees with algorithm_signal, or ideal_buy diverges from the
pivot by more than 3%, the offending field is rewritten to the
algorithm value and the original LLM choice is recorded under
llm_override for audit. AGENTS.md §7 ‘algorithm signal authority’
is now backed by code, not prompt.

---

feat(observability): P1-3 — instrument fail-soft decision points

Five silent-degradation paths (FX 1:1 fallback, persona compute
failure, data-source fallback chain, position price unavailable,
snapshot quality counters) now emit structured logger.info lines
and surface counters via the new
PortfolioSnapshotResponse.metadata payload. No behaviour change for
existing callers; the metadata field is optional.
```

---

## 7. 完成判定标准（DoD）

### 7.1 单个任务 DoD

每个 P0/P1 任务必须满足：

- [ ] §2.X 规格中"目标"和"改动"都已落地
- [ ] 测试 RED → GREEN 流程走过（至少有一个一开始 fail 的测试）
- [ ] pytest baseline 不退步
- [ ] vitest baseline 不退步（涉及前端时）
- [ ] lint + build 通过（涉及前端时）
- [ ] 真实数据 smoke 通过（涉及 portfolio / endpoint 时）
- [ ] commit message 遵循 §6 模板
- [ ] AGENTS.md §7 硬约束未违反

### 7.2 Sprint DoD

- [ ] §1.1 in scope 7 个任务全部 done
- [ ] `docs/m6-completion-report.md` 生成，包含每个任务的 6 段交付（改了什么 / 为什么 / 验证 / 未验证 / 风险 / 回滚）
- [ ] `python scripts/check_ai_assets.py` PASS
- [ ] git log 至少 8 个 commit（每任务 1-2 个）
- [ ] 浏览器实测：PortfolioPage 看到组合风险卡片 + 持仓表 3 列 + 默认按距止损升序
- [ ] backend pytest: 2284 + X passed / 59 failed（X = M6 新增测试数，预计 25-40）
- [ ] frontend vitest: 474 + Y passed / 23 failed（Y 预计 10-15）

---

## 8. 风险登记表

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| P0-1 相关性计算样本不足账户都过不了 30 天阈值 | 中 | 中 | 阈值改 14 天 + sample_days alert 让用户知道 |
| P0-2 enrichment service N+1 查询慢 | 中 | 中 | 批量一次拿所有 symbol 的最近 history，再 dict 查找 |
| P0-4 migration 在生产 DB 找到重复行无法 unique | 低 | 高 | 必须 dry-run-first；用户人工 review 重命名计划 |
| P1-1 alignment layer 已存在但语义不同 | 中 | 低 | 调研先做，发现冲突就改为"audit + 补测试" |
| 6 天 sprint 超时 | 高 | 中 | 砍 P1-1 / P1-3，保 P0-1 ~ P0-5 必交付 |
| `/goal` 模式跑飞跨进 P2 范围 | 中 | 高 | prompt 里明确写"M6 完成前不接受用户主动加 scope" |

---

## 9. 不在本 sprint 但需要登记的 backlog

为防止 `/goal` 模式发散，把所有 P2 与延后项明确记录在此：

- P1-2 SignalEngine 规则权重校准（大工程，依赖 v2 P&L 数据积累，M7+）
- P1-4 报告首屏风格对齐面板（依赖 P1-1 完成，M7 第一项）
- P1-5 HomePage 信号透明度卡片（依赖 P1-3 metadata，M7）
- P1-6 T-022 样本外回测验证 CLI（大工程，独立 milestone）
- P2-1 PortfolioService 拆分（架构债）
- P2-2 stockPoolStore 拆分 + localStorage key 集中化
- P2-3 北向资金 / 板块分层 / 期权流 IV
- P2-4 键盘快捷键 + 报告对比模式
- P2-5 TradingStylePanel 趋势图 + 历史对标
- P2-6 持仓表风险堆积 mini chart
- P2-7 Persona observation → PositionSizer 反馈回路
- P2-8 批量进度条
- P2-9 HomePage 文件拆分
- P2-10 经济事件日历

---

## 10. 附录：原始审计文档（要点保留）

### 10.1 交易员视角（致命缺口前 3）

1. **回测框架仍是方向正确率幻觉** — `BacktestEngine` 输出的胜率 65% 用关键词匹配算出，忽略滑点/止损/前视偏差。Kelly 输入仍然来自方向正确率而非 v2 P&L。→ M6 不直接修，但 P1-1 让算法对齐至少跑出来
2. **SignalEngine production 路径全 cash** — 4000 条记录全是 direction=cash，规则权重是常量未校准。→ P1-2 (M7)
3. **LLM 与算法冲突时只靠 prompt 约束** — T-021 标记 Done 但 alignment layer 实现可能不强制覆盖。→ M6 P1-1 闭环

### 10.2 UX 视角（顶级优先级 5 条）

1. Portfolio 实时止损警告（最危险持仓置顶）→ **M6 P0-2 覆盖**
2. 报告首屏风格对齐检查 → P1-4 (M7)
3. 快速报告对比模式 → P2-4
4. 持仓表 3 关键列（距止损% / 距止盈% / R:R）→ **M6 P0-2 覆盖**
5. 全局键盘快捷键 → P2-4

### 10.3 技术视角（P0 前 5）

1. PortfolioService 拆分（FX + Replay 两服务）→ P2-1
2. trade_uid UNIQUE + seed 隔离 → **M6 P0-4 覆盖**
3. env 变量文档 + fixture 隔离 → **M6 P0-5 覆盖**
4. localStorage key 集中化 → P2-2
5. fail-soft 可观测性 → **M6 P1-3 覆盖**

→ M6 直接覆盖了三视角共识的 P0 + 部分 P1，剩余项进 M7 backlog。

---

**End of M6 Sprint Plan**

Last review: 2026-05-17 by senior trader audit + frontend UX audit + tech debt audit.
