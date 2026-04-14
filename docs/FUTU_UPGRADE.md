# 富途 API + 分析策略升级建议

## 一、富途 API 功能升级

### 1.1 订单簿 / Level-2 数据（高优先级）

**现状**: 只获取了基础报价，未使用 Level-2 数据

**可获取的数据**:
```python
# 订单簿 (Order Book)
- 每个价位的买卖盘数量
- 经纪商队列（哪些券商在这个价位挂单）
- 订单簿深度

# 逐笔成交 (Tick-by-Tick)
- 每笔成交的时间、价格、成交量
- 买盘/卖盘识别
- 主动买入/卖出方向
```

**升级方案**:

```python
class OrderFlowAnalyzer:
    """订单流分析器"""

    def __init__(self, quote_ctx):
        self.ctx = quote_ctx

    def get_order_book(self, stock_code: str, num_levels: int = 10):
        """获取订单簿数据"""
        # 需要实现: self.ctx.get_order_book(code, num_levels)
        pass

    def calculate_order_imbalance(self) -> float:
        """
        计算订单簿多空力量对比
        返回值: >0 表示买方力量强, <0 表示卖方力量强
        """
        bid_volume = sum(self.order_book['bid_qty'])
        ask_volume = sum(self.order_book['ask_qty'])
        return (bid_volume - ask_volume) / (bid_volume + ask_volume)

    def detect_order_wall(self) -> List[Dict]:
        """
        检测订单墙（大额挂单）
        订单墙通常暗示支撑/阻力位
        """
        walls = []
        for level in self.order_book:
            if level['qty'] > threshold:
                walls.append({
                    'price': level['price'],
                    'side': 'bid' if level['is_bid'] else 'ask',
                    'qty': level['qty']
                })
        return walls
```

### 1.2 经纪队列整合（高优先级）

**现状**: `get_broker_queue()` 已实现但未调用

**价值**:
- 追踪机构大单流向
- 识别券商席位聚集（主力的暗示）
- 盘口分析

**升级方案**:

```python
def analyze_broker_queue(self, stock_code: str) -> Dict:
    """
    经纪队列分析
    返回:
    - 买方经纪商排名 (机构买入信号)
    - 卖方经纪商排名 (机构卖出信号)
    - 净流入经纪商数量
    - 大行席位变化
    """
    broker_data = self.get_broker_queue(stock_code)

    bid_df = broker_data['bid_brokers']
    ask_df = broker_data['ask_brokers']

    # 计算经纪商净流入
    top_bidders = set(bid_df.head(5)['broker'])
    top_askers = set(ask_df.head(5)['broker'])

    return {
        'institutional_buyers': top_bidders,
        'institutional_sellers': top_askers,
        'smart_money_signal': len(top_bidders) > len(top_askers),
        'queue_imbalance': len(bid_df) / len(ask_df) if ask_df else 0
    }
```

### 1.3 板块数据整合（中优先级）

**Futu OpenD 提供**:
- `get_plate_list()` - 板块列表
- `get_plate_stock()` - 板块成分股

**升级方案**:

```python
def get_sector_context(self, stock_code: str) -> Dict:
    """获取个股所属板块的涨跌情况"""
    plates = self.get_stock_plates(stock_code)  # 个股所属板块

    sector_performance = {}
    for plate in plates:
        plate_stocks = self.get_plate_stock(plate)
        # 计算板块平均涨跌
        sector_performance[plate] = self.calc_plate_return(plate_stocks)

    return {
        'sector': max(sector_performance, key=sector_performance.get),
        'sector_strength': max(sector_performance.values()),
        'relative_to_market': sector_performance[stock_code] - market_return
    }
```

### 1.4 VWAP 精确计算（中优先级）

**现状**: 用简单公式 `sum(price * volume) / sum(volume)` 估算

**升级**: 利用 Level-2 逐笔数据计算真实 VWAP

```python
def calculate_true_vwap(self, stock_code: str) -> float:
    """
    利用逐笔成交数据计算精确 VWAP
    """
    # 需要订阅 TRADE_TICK 类型
    ticks = self.ctx.get_ticker_data(stock_code)  # 逐笔数据

    total_volume = 0
    vwap_sum = 0
    for tick in ticks:
        vwap_sum += tick['price'] * tick['volume']
        total_volume += tick['volume']

    return vwap_sum / total_volume if total_volume > 0 else 0
```

---

## 二、分析策略升级

### 2.1 配置化评分权重

**现状**: 硬编码 `趋势30分、乖离率20分...`

**升级**: 外部化到配置文件

```yaml
# strategies/scoring_profiles.yaml
scoring_profiles:
  aggressive:
    trend: 20        # 降低趋势权重
    momentum: 30     # 提高动量权重
    volume: 20
    support: 10
    macd: 10
    rsi: 10

  conservative:
    trend: 40        # 提高趋势权重
    momentum: 15
    volume: 15
    support: 15
    macd: 10
    rsi: 5

  default:
    trend: 30
    momentum: 20
    bias: 20
    volume: 15
    support: 5
    macd: 5
    rsi: 5
```

### 2.2 自适应阈值

**现状**: 固定阈值 75/60/45/30

**升级**:

```python
class AdaptiveThreshold:
    """基于波动率的动态阈值"""

    def __init__(self, base_thresholds: List[float], atr_period: int = 14):
        self.base = base_thresholds  # [75, 60, 45, 30]
        self.atr_period = atr_period

    def get_thresholds(self, atr_ratio: float) -> List[float]:
        """
        根据波动率调整阈值

        Args:
            atr_ratio: 当前 ATR / 平均 ATR

        Returns:
            调整后的阈值列表
        """
        # 高波动 -> 扩大阈值范围（HOLD 区间变宽）
        adjustment = 1 + (atr_ratio - 1.5) * 0.15

        return [t * adjustment for t in self.base]

    def calculate_atr_ratio(self, df: pd.DataFrame) -> float:
        """计算 ATR 比率"""
        atr = self.calculate_atr(df, self.atr_period)
        avg_atr = df['high'].rolling(20).mean() - df['low'].rolling(20).mean()
        return atr / avg_atr.iloc[-1]
```

### 2.3 多 timeframe 分析

**现状**: 只有日线分析

**升级**:

```python
class MultiTimeframeAnalyzer:
    """多时间框架确认"""

    def analyze(self, stock_code: str) -> TrendAnalysisResult:
        # 1. 周线确认趋势方向
        weekly = self.get_weekly_data(stock_code)
        weekly_trend = self.analyze_trend(weekly)

        # 2. 日线找入场点
        daily = self.get_daily_data(stock_code)
        daily_trend = self.analyze_trend(daily)

        # 3. 60分钟线确定时机
        hourly = self.get_hourly_data(stock_code)
        entry_timing = self.analyze_entry_timing(hourly)

        # 综合判断
        if weekly_trend.bullish and daily_trend.bullish and entry_timing.ready:
            return BUY with confidence = HIGH
        elif weekly_trend.bearish:
            return SELL_IGNORE  # 逆周线不做多
```

### 2.4 市场/板块相关性整合

**现状**: 个股孤立分析

**升级**:

```python
def calculate_relative_strength(
    self,
    stock_code: str,
    index_code: str = 'SH.000001'  # 大盘
) -> float:
    """
    计算个股相对大盘的相对强弱

    返回值:
    > 0: 强于大盘
    < 0: 弱于大盘
    """
    stock_return = self.get_return(stock_code, period=20)
    index_return = self.get_return(index_code, period=20)

    # 个股涨幅 - 大盘涨幅
    relative_strength = stock_return - index_return

    # 加入板块因素
    sector_return = self.get_sector_return(stock_code)
    sector_relative = stock_return - sector_return

    return (relative_strength + sector_relative) / 2
```

### 2.5 新增技术指标

#### KDJ 指标（A股常用）

```python
def calculate_kdj(
    self,
    df: pd.DataFrame,
    n: int = 9,
    m1: int = 3,
    m2: int = 3
) -> pd.DataFrame:
    """
    KDJ 随机指标
    参数:
    - n: RSV 周期 (默认 9)
    - m1: K 周期 (默认 3)
    - m2: D 周期 (默认 3)
    """
    low_n = df['low'].rolling(n).min()
    high_n = df['high'].rolling(n).max()

    rsv = (df['close'] - low_n) / (high_n - low_n) * 100

    df['K'] = rsv.ewm(alpha=1/m1, adjust=False).mean()
    df['D'] = df['K'].ewm(alpha=1/m2, adjust=False).mean()
    df['J'] = 3 * df['K'] - 2 * df['D']

    return df

# 信号判定
def kdj_signal(self, row) -> str:
    if row['K'] < 20 and row['D'] < 20 and row['J'] < 20:
        return 'OVERSOLD'  # 超卖，可能反弹
    elif row['K'] > 80 and row['D'] > 80 and row['J'] > 80:
        return 'OVERBOUGHT'  # 超买
    elif row['K'] > row['D'] and row['K'].shift(1) <= row['D'].shift(1):
        return 'GOLDEN_CROSS'  # 金叉
    elif row['K'] < row['D'] and row['K'].shift(1) >= row['D'].shift(1):
        return 'DEAD_CROSS'  # 死叉
```

####布林带 (Bollinger Bands)

```python
def calculate_bollinger_bands(
    self,
    df: pd.DataFrame,
    period: int = 20,
    std_dev: float = 2.0
) -> pd.DataFrame:
    """布林带"""
    df['MA'] = df['close'].rolling(period).mean()
    df['BB_UPPER'] = df['MA'] + std_dev * df['close'].rolling(period).std()
    df['BB_LOWER'] = df['MA'] - std_dev * df['close'].rolling(period).std()
    df['BB_WIDTH'] = (df['BB_UPPER'] - df['BB_LOWER']) / df['MA']

    return df

def bollinger_signal(self, row) -> str:
    if row['close'] < row['BB_LOWER']:
        return 'BOLLINGER_LOWER_BREAK'  # 突破下轨，超卖
    elif row['close'] > row['BB_UPPER']:
        return 'BOLLINGER_UPPER_BREAK'  # 突破上轨，超买
    elif row['BB_WIDTH'] < 0.05:
        return 'BOLLINGER_SQUEEZE'  # 收窄，突破在即
```

#### OBV (能量潮)

```python
def calculate_obv(self, df: pd.DataFrame) -> pd.DataFrame:
    """OBV 累积能量潮"""
    df['OBV'] = (np.sign(df['close'].diff()) * df['volume']).fillna(0).cumsum()
    df['OBV_MA'] = df['OBV'].rolling(20).mean()

    return df

def obv_signal(self, row) -> str:
    if row['OBV'] > row['OBV_MA'] and row['OBV'] > row['OBV'].shift(1):
        return 'OBV_BULLISH'  # 资金流入
    elif row['OBV'] < row['OBV_MA']:
        return 'OBV_BEARISH'  # 资金流出
```

### 2.6 筹码分布整合

**现状**: 筹码分布已获取但未入分析

**升级**:

```python
def integrate_chip_analysis(self, stock_code: str) -> Dict:
    """
    整合筹码分布到分析决策
    """
    chip = self.get_chip_distribution(stock_code)

    return {
        'cost90': chip.cost_90,      # 90% 筹码成本
        'cost70': chip.cost_70,      # 70% 筹码成本
        'avg_cost': chip.average_cost,
        'chip_concentration': chip.concentration_ratio,

        # 分析信号
        'support_level': chip.dense_area_low,   # 支撑位
        'resistance_level': chip.dense_area_high,  # 压力位

        # 预警
        'high_concentration_alert': chip.concentration_ratio > 0.7,
        '分散程度差_alert': chip.concentration_ratio < 0.3
    }

def chip_confirmed_entry(
    self,
    trend_signal: str,
    chip: Dict
) -> bool:
    """
    筹码分布确认的入场信号
    只有当买入信号 + 筹码分散(主力已吸筹)才入场
    """
    if trend_signal not in ['BUY', 'STRONG_BUY']:
        return False

    # 筹码分散度适中（主力建仓期）
    if 0.3 < chip['concentration_ratio'] < 0.6:
        return True

    # 股价在筹码密集区上方（突破）
    if trend_signal == 'STRONG_BUY' and \
       self.current_price > chip['resistance_level']:
        return True

    return False
```

---

## 三、升级优先级建议

| 优先级 | 升级项 | 预期收益 | 实施难度 |
|--------|--------|----------|----------|
| P0 | 配置化评分权重 | 高 - 策略可调 | 低 |
| P0 | 自适应阈值 | 高 - 减少假信号 | 低 |
| P1 | 经纪队列整合 | 高 - 机构动向 | 中 |
| P1 | 多 timeframe 确认 | 高 - 信号质量 | 中 |
| P1 | KDJ + 布林带 | 中 - 指标丰富 | 低 |
| P2 | 订单簿分析 | 高 - 精确择时 | 高 |
| P2 | 板块相关性 | 中 - 联动分析 | 中 |
| P2 | OBV/MFI | 中 - 资金流 | 低 |
| P3 | Level-2 VWAP | 中 - 精确日内 | 高 |
| P3 | 筹码分布整合 | 高 - 成本分析 | 中 |

---

## 四、架构升级建议

### 4.1 分析策略配置化

```
strategies/
├── profiles/           # 策略配置
│   ├── aggressive.yaml
│   ├── conservative.yaml
│   └── default.yaml
├── indicators/        # 指标配置
│   ├── ma_params.yaml
│   ├── macd_params.yaml
│   └── custom_indicators.yaml
└── signals/           # 信号配置
    ├── thresholds.yaml
    └── combinations.yaml
```

### 4.2 模块化解耦

```python
# 新的分析架构
class StockAnalyzer:
    def __init__(self, config: StrategyConfig):
        self.indicators = IndicatorEngine(config.indicators)
        self.scoring = ScoringEngine(config.weights)
        self.filters = FilterChain(config.filters)

    def analyze(self, stock_code: str) -> AnalysisResult:
        data = self.fetch_data(stock_code)

        # 1. 计算所有指标
        ind_result = self.indicators.calculate(data)

        # 2. 执行过滤器
        if not self.filters.pass_all(ind_result):
            return FILTERED_OUT

        # 3. 评分
        score = self.scoring.evaluate(ind_result)

        # 4. 信号生成
        signal = self.signal_generator.generate(score, ind_result)

        # 5. 附加上下文
        context = self.enrich_context(stock_code, signal)

        return AnalysisResult(signal=signal, score=score, context=context)
```

---

## 五、实施路线图

### Phase 1: 快速提升（1-2周）
1. 配置化评分权重和阈值
2. 添加 KDJ、布林带指标
3. 自适应阈值计算
4. 多 timeframe 周线确认

### Phase 2: 数据整合（2-3周）
1. 经纪队列分析整合
2. 板块相关性整合
3. 筹码分布整合
4. OBV/MFI 资金流指标

### Phase 3: 深度优化（3-4周）
1. Level-2 订单簿分析
2. 逐笔成交订单流
3. 精确 VWAP 计算
4. 智能策略参数优化
