# 富途 OpenAPI 功能文档

## 概述

富途 OpenAPI (OpenD) 是富途牛牛提供的开放接口服务，支持港股、美股、A股（沪深）、新加坡等市场的行情获取和交易操作。

**官方文档**: https://open.futunn.com/futu-api-doc/

**Python SDK 安装**:
```bash
pip install futu-api
```

**前置条件**:
1. 安装富途牛牛客户端并启动 OpenD
2. 配置交易密码（环境变量 `FUTU_TRADE_PWD`）

---

## 市场支持

| 市场 | 代码 | 说明 |
|------|------|------|
| 港股 | HK | 全权限，实时行情 |
| 美股 | US | 无 L1 权限，仅历史数据（延迟 15 分钟） |
| A股（沪/深） | CN | 沪深市场 |
| 新加坡 | SG | 新加坡市场 |

---

## 功能模块

### 1. 行情数据 (Quote)

#### 1.1 历史 K 线

| 接口 | 说明 |
|------|------|
| `request_history_kline` | 获取历史 K 线（支持日/周/月 K、分时等） |
| `get_history_kline` | 获取历史 K 线数据 |

**K 线类型**:
- `K_DAY` - 日 K
- `K_WEEK` - 周 K
- `K_MON` - 月 K
- `K_MIN` - 分钟 K
- `K_5MIN` - 5 分钟 K
- `K_15MIN` - 15 分钟 K
- `K_30MIN` - 30 分钟 K
- `K_60MIN` - 60 分钟 K
- `K_HOUR` - 小时 K
- `K_HOUR2` - 2 小时 K
- `K_HOUR4` - 4 小时 K
- `K_M1` - 1 分钟 K
- `K_M3` - 3 分钟 K
- `K_M5` - 5 分钟 K
- `K_M15` - 15 分钟 K
- `K_M30` - 30 分钟 K
- `K_M60` - 60 分钟 K

**返回字段**:
- `time_key` - 时间
- `code` - 股票代码
- `open` - 开盘价
- `high` - 最高价
- `low` - 最低价
- `close` - 收盘价
- `volume` - 成交量
- `turnover` - 成交额
- `change_rate` - 涨跌幅

#### 1.2 实时行情

| 接口 | 说明 |
|------|------|
| `subscribe` | 订阅实时行情 |
| `get_stock_quote` | 获取股票报价 |
| `unsubscribe` | 取消订阅 |

**支持的订阅类型**:
- `QUOTE` - 实时报价
- `BROKER` - 经纪队列
- `K_LINE` - K 线推送
- `TICKER` - 逐笔推送
- `TRADE_TICK` - 成交推送
- `ORDER_BOOK` - 订单簿

**报价字段**:
- `last_price` - 最新价
- `open_price` - 开盘价
- `high_price` - 最高价
- `low_price` - 最低价
- `prev_close_price` - 昨收价
- `volume` - 成交量
- `turnover` - 成交额
- `price_spread` - 涨跌额/涨跌幅
- `volume_ratio` - 量比
- `turnover_rate` - 换手率
- `amplitude` - 振幅
- `pe_ratio` - 市盈率
- `pb_ratio` - 市净率
- `total_market_val` - 总市值
- `circ_market_val` - 流通市值

#### 1.3 经纪队列

| 接口 | 说明 |
|------|------|
| `get_broker_queue` | 获取经纪队列（大行席位分析） |

经纪队列可分析：
- 机构大单资金流向
- 买入/卖出经纪商排名
- 资金净流入/流出趋势

**已接入决策核（P0）**：经纪队列不再是孤立数据，已通过 `BrokerQueueService` → `SignalContext.broker_queue` → `SignalEngine.BROKER_INSTITUTIONAL_BUY` 规则进入算法交易信号。

- **聚合口径**：富途 BROKER 接口仅返回经纪商**席位明细**（`bid_brokers` / `ask_brokers`），**不返回成交量**。因此 `bid_qty_total` / `ask_qty_total` 按**席位数 / 挂单笔数**聚合，失衡度 `imbalance = (bid - ask) / (bid + ask)`。
- **失衡阈值**（与 `stock_analyzer` 一致）：`> 0.3` 机构买入 / `< -0.3` 机构卖出 / `±0.1` 偏强偏弱 / 其余中性。规则在 `imbalance > 0.3` 或 `broker_status == INSTITUTIONAL_BUY` 时贡献 volume 类看多权重。
- **分市场可用性**：HK（LV2 实时，权威，权重 0.3）/ US（延迟 15min，降权 0.15）/ CN（富途 BROKER 不支持，规则禁用）。市场门控由 `BrokerQueueService` 按 `detect_market` 自动处理。
- **配置开关**：`strategies/analysis_config.yaml` 的 `broker_queue.enabled`（默认 true）+ `signal_engine.market_profile.<hk|us|cn>.rule_overrides.BROKER_INSTITUTIONAL_BUY`。
- **降级不阻断**：OpenD 未启动 / 未授权 LV2 / 非 HK 市场 / 服务异常时，`BrokerQueueService` fail-soft 返回空信号，主分析流程不中断；可用率与原因记录在 `enhanced_context.data_source_availability.broker_queue`（`available` / `source_notes`）。

#### 1.4 股票基本信息

| 接口 | 说明 |
|------|------|
| `get_stock_basicinfo` | 获取股票基本信息 |

---

### 2. 交易功能 (Trade)

#### 2.1 账户管理

| 接口 | 说明 |
|------|------|
| `get_acc_list` | 获取账户列表 |
| `accinfo_query` | 查询账户信息 |
| `unlock_trade` | 解锁交易 |

**账户信息字段**:
- `total_assets` - 总资产
- `cash` - 现金
- `market_val` - 持仓市值
- `frozen_cash` - 冻结资金
- `avl_withdrawal_cash` - 可取资金
- `currency` - 币种
- `power` - 购买力

#### 2.2 持仓查询

| 接口 | 说明 |
|------|------|
| `position_list_query` | 查询持仓列表 |

**持仓字段**:
- `code` - 股票代码
- `stock_name` - 股票名称
- `qty` - 持仓数量
- `can_sell_qty` - 可卖数量
- `cost_price` - 成本价
- `average_cost` - 平均成本
- `market_val` - 市值
- `pl_ratio_avg_cost` - 盈亏比例（按平均成本）
- `pl_ratio` - 盈亏比例
- `unrealized_pl` / `pl_val` - 未实现盈亏
- `today_pl_val` - 今日盈亏
- `nominal_price` - 当前价格
- `position_side` - 持仓方向（LONG/SHORT）

#### 2.3 订单管理

| 接口 | 说明 |
|------|------|
| `order_list_query` | 查询订单列表 |
| `place_order` | 下单 |
| `modify_order` | 修改订单 |
| `cancel_order` | 取消订单 |

**订单字段**:
- `order_id` - 订单 ID
- `code` - 股票代码
- `stock_name` - 股票名称
- `trd_side` - 交易方向（BUY/SELL）
- `order_type` - 订单类型
- `order_status` - 订单状态
- `qty` - 订单数量
- `price` - 订单价格
- `dealt_qty` - 成交数量
- `dealt_avg_price` - 成交均价
- `create_time` - 创建时间
- `updated_time` - 更新时间

**订单状态**:
- `SUBMITTED` - 已提交
- `FILLED_ALL` - 全部成交
- `FILLED_PART` - 部分成交
- `CANCELLED_ALL` - 全部取消
- `CANCELLED_PART` - 部分取消
- `FAILED` - 下单失败

#### 2.4 订单推送

| 接口 | 说明 |
|------|------|
| `set_handler` | 设置订单状态变动回调 |

---

### 3. 市场数据 (Market)

#### 3.1 市场行情

| 接口 | 说明 |
|------|------|
| `get_market_snapshot` | 获取市场快照 |
| `get_stock_filter` | 条件选股 |

#### 3.2 板块数据

| 接口 | 说明 |
|------|------|
| `get_plate_list` | 获取板块列表 |
| `get_plate_stock` | 获取板块成分股 |

---

### 4. 数据获取器实现

本项目在 `data_provider/futu_fetcher.py` 和 `data_provider/futu_quote_fetcher.py` 中实现了富途 API 的封装：

#### FutuDataFetcher（交易数据获取器）

```python
from data_provider.futu_fetcher import get_futu_fetcher

fetcher = get_futu_fetcher(
    host='127.0.0.1',
    port=11111,
    trade_password='your_password',
    market='CN'  # CN/HK/US/SG
)

with fetcher:
    # 获取持仓
    positions = fetcher.get_positions()

    # 获取订单
    orders = fetcher.get_orders()

    # 获取账户信息
    account = fetcher.get_account_info()

    # 格式化持仓（用于 AI 分析）
    report = fetcher.format_positions_for_analysis()
```

#### FutuQuoteFetcher（行情数据获取器）

```python
from data_provider.futu_quote_fetcher import FutuQuoteFetcher

fetcher = FutuQuoteFetcher(host='127.0.0.1', port=11111)

# 获取实时行情
quote = fetcher.get_realtime_quote('HK00700')

# 获取历史 K 线
df = fetcher.get_daily_data('HK00700', days=100)

# 计算实时指标（混合模式）
indicators = fetcher.calculate_realtime_indicators('AAPL', current_price=150.0)

# 获取经纪队列
broker_queue = fetcher.get_broker_queue('HK00700')
```

---

### 5. 混合数据模式（美股策略）

由于美股 L1 行情有 15 分钟延迟，项目实现了**混合数据模式**：

```
盘前：OpenD get_history_kline → 截止昨收盘的 EMA/RSI 基准值
盘中：外部源推送实时价格 → 拼接为虚拟今日 K 线 → 实时重算指标
```

**优势**：
- 利用 OpenD 获取高质量历史数据
- 结合外部实时价格作为触发器
- 本地合成 EMA8/EMA21/RSI 等指标

**避坑指南**：
1. 盘中请求历史数据时，自动剔除延迟 15 分钟的当日 K 线
2. 港股直接用 `subscribe` 回调，美股走拼接逻辑
3. 历史数据每天开盘前只调一次，存入内存缓存

---

### 6. 配置项

| 环境变量 | 说明 | 默认值 |
|---------|------|--------|
| `FUTU_ENABLED` | 是否启用 Futu 相关能力 | `false` |
| `FUTU_HOST` | OpenD 主机地址 | `127.0.0.1` |
| `FUTU_PORT` | OpenD 端口 | `11111` |
| `FUTU_TRADE_PWD` | 交易密码 | - |
| `FUTU_MARKET` | 默认市场 | `CN` |
| `FUTU_TRADE_ENV` | 交易环境（`REAL`/`SIMULATE`） | `REAL` |
| `FUTU_SECURITY_FIRM` | 券商枚举（可选，留空自动探测） | - |
| `FUTU_QUOTE_PRIORITY` | 行情优先级 | `1` |

---

### 7. Portfolio 持仓页同步

`/portfolio` 页面现已支持把 Futu OpenD 当前账户状态直接同步进本地 portfolio 台账。

**同步内容**：
- 当前持仓：按“种子买入交易”写入 `portfolio_trades`
- 当前现金：按“种子现金分录”写入 `portfolio_cash_ledger`，支持逐币种现金明细同步
- 当前价格：写入 portfolio 专用报价缓存，不覆盖共享 `stock_daily`，仅供持仓页估值使用

**同步方式**：
- `POST /api/v1/portfolio/imports/futu/sync`
- 页面提供：
  - `立即同步 Futu`
  - `开启自动同步`
  - `保存基准币`（修改当前 portfolio 账户的计价基准币）

**当前实现约束**：
- 自动同步是**页面存活期间的轮询同步**，不是后台常驻守护进程
- 为避免与手工台账事件双记账，目标账户必须是**专用 Futu 账户**
- `as_of` 仅允许留空或传当天日期；该接口同步的是 OpenD 当前实盘状态，不支持把今日持仓/报价回填到历史日期
- 若同步撞上 portfolio 账本写锁，接口会返回 `409 portfolio_busy`；页面级自动同步会保留轮询并在下个周期继续重试，手动同步也可直接重试
- 若账户中已有手工 `trade / cash / corporate action` 事件，接口会拒绝覆盖同步
- 当前仅同步 `LONG` 持仓；暂不覆盖做空仓位与新加坡市场持仓
- 同步完成后，持仓页会额外展示 OpenD 返回的原始账户摘要（总资产 / 证券市值 / 逐币种现金明细），用于和本地台账口径对照
- 切换到另一个具体账户时，页面会清空上一账户的 Futu 原始摘要与最近同步提示，避免把 OpenD 结果误挂到错误账户
- 当 `/portfolio` 只有一个账户时，页面会直接允许同步、录入和删除修正，不再要求先切换出“全部账户”视图

---

### 8. 测试脚本

```bash
# 基本测试
python scripts/test_futu_api.py

# 指定参数
python scripts/test_futu_api.py --host 127.0.0.1 --port 11111 --market HK

# 同时列出订单
python scripts/test_futu_api.py --list-orders
```

---

### 9. 代码示例

#### 连接 OpenD 并获取持仓

```python
from data_provider.futu_fetcher import FutuDataFetcher, FutuMarket

fetcher = FutuDataFetcher(
    host='127.0.0.1',
    port=11111,
    trade_password='your_password',
    market=FutuMarket.HK
)

fetcher.connect()
fetcher.unlock_trade()

positions = fetcher.get_positions()
for pos in positions:
    print(f"{pos.code} {pos.stock_name}: {pos.qty} 股，成本 {pos.cost_price}")

fetcher.close()
```

#### 获取实时行情并计算指标

```python
from data_provider.futu_quote_fetcher import FutuQuoteFetcher

fetcher = FutuQuoteFetcher()

# 获取港股实时行情（全权限）
quote = fetcher.get_realtime_quote('HK00700')
print(f"腾讯控股现价: {quote.price}")

# 对于美股，使用混合模式
indicators = fetcher.calculate_realtime_indicators('NVDA', current_price=500.0)
print(f"EMA8: {indicators['EMA8']}, EMA21: {indicators['EMA21']}, RSI: {indicators['RSI14']}")
print(f"信号: {indicators['signal']}")

fetcher.close()
```
