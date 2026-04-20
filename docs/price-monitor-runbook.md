# 前端与价格监控运行说明

本文说明以下几种常用启动方式的区别：

- `python main.py --serve --schedule`
- `python main.py --serve --schedule --no-run-immediately`
- `python main.py --serve-only`
- `python main.py --price-monitor-only`

适用场景：

- 想在 Web 前端里查看和修改价格监控配置
- 想知道定时模式启动时是否会先执行一次分析
- 想只开前端，或只跑后台价格监控

## 先说结论

`python main.py --serve --schedule` 默认会先执行一次分析，然后进入定时模式。

如果你想跳过这次启动即分析，用：

```bash
python main.py --serve --schedule --no-run-immediately
```

如果你只想开前端，不跑分析也不跑价格监控，用：

```bash
python main.py --serve-only
```

如果你只想持续盯价格，不跑每日分析，用：

```bash
python main.py --price-monitor-only
```

## 推荐启动方式

### 1. 前端可查看，后台也定时监控，但启动时不立刻分析

适合已经有最近一次分析结果，只想让前端可控、后台继续盯盘的场景。

```bash
python main.py --serve --schedule --no-run-immediately
```

行为：

- 启动 WebUI
- 启动定时任务
- 启动后台价格监控
- 不会在进程启动时立刻跑一次全量分析

### 2. 前端可查看，后台定时监控，启动时先跑一次分析

适合第一次配置好环境，想让系统先生成最新买点 / 止损 / 止盈规则，再进入后台监控。

```bash
python main.py --serve --schedule
```

行为：

- 启动 WebUI
- 启动定时任务
- 启动后台价格监控
- 立即先执行一次分析

### 3. 只开前端，不跑任何后台任务

适合只想检查配置、修改参数、查看历史结果的场景。

```bash
python main.py --serve-only
```

行为：

- 只启动 WebUI
- 不执行分析
- 不启动价格监控

### 4. 只跑后台价格监控

适合服务器上单独跑监控进程，不需要同时开 WebUI 的场景。

```bash
python main.py --price-monitor-only
```

行为：

- 不启动每日分析
- 不启动 WebUI
- 只持续轮询价格并触发通知

注意：

- 价格监控规则来自最近一次分析结果中的买点 / 止损 / 止盈
- 如果最近没有分析结果，监控进程可以启动，但没有规则可触发

## 最小配置示例

至少需要在 `.env` 中配置：

```env
PRICE_MONITOR_ENABLED=true
PRICE_MONITOR_INTERVAL_SECONDS=60
PRICE_MONITOR_STOCKS=hk00700,AAPL
PRICE_MONITOR_MAX_ANALYSIS_AGE_HOURS=24

TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

如果 `PRICE_MONITOR_STOCKS` 留空，则会继承 `STOCK_LIST`。

## 首次使用建议

如果你是第一次启用价格监控，建议按这个顺序运行：

1. 先跑一次分析，生成最近的交易计划

```bash
python main.py --stocks hk00700,AAPL
```

2. 再启动前端和后台监控

```bash
python main.py --serve --schedule --no-run-immediately
```

这样前端“系统设置 -> 价格监控”里能立刻看到规则预览，后台也会直接开始轮询。

## 前端状态的一个边界

Web 前端中的“价格监控”卡片显示的是当前 API / Web 进程里的运行状态。

这意味着：

- 如果你使用 `python main.py --serve --schedule` 启动，前端能看到当前进程确实在运行监控
- 如果你单独用另一个进程运行 `python main.py --price-monitor-only`，而 WebUI 是另一个进程，前端仍能看到配置和规则预览，但不一定能显示那个独立监控进程的实时状态

## 常见问题

### `--serve --schedule` 会不会首跑分析？

会。默认会。

跳过方法：

```bash
python main.py --serve --schedule --no-run-immediately
```

### 只想开前端，不想后台自己跑

```bash
python main.py --serve-only
```

### 只想盯盘，不想跑日报

```bash
python main.py --price-monitor-only
```

### 为什么前端显示“当前暂无可用规则”？

通常是以下原因之一：

- 最近没有分析结果
- 最近分析结果已超过 `PRICE_MONITOR_MAX_ANALYSIS_AGE_HOURS`
- 当前监控股票不在最近分析结果覆盖范围内

## 相关文档

- [完整使用指南](./full-guide.md)
- [根目录 README](../README.md)
- [变更记录](./CHANGELOG.md)
