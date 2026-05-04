# 股票智能分析系统 - 功能概览

## 项目简介

**daily_stock_analysis** 是一款 AI 驱动的股票智能分析系统，支持A股（沪市、深市、创业板）、港股和美股市场，提供自动化每日分析、多渠道通知推送和交易决策看板。

---

## 核心功能

### 1. 技术分析

| 市场 | 分析方式 |
|------|----------|
| A股/港股 | MA5 > MA10 > MA20 多周期均线分析 |
| 美股 | EMA8 > EMA21 动量策略 + VWAP |

**技术指标**：
- 成交量比率、换手率、均线偏离度
- 支撑/阻力位识别
- 趋势结构分析
- 筹码分布（盈利比例、平均成本、集中度分析）

### 2. 基本面分析

- **估值指标**：PE、PB
- **成长性**：营收增长、利润增长
- **业绩**：财务报表、分红数据
- **机构持仓**：机构持股变动
- **资金流向**：资金流向、龙虎榜
- **板块排名**：行业表现（涨跌幅）

### 3. 新闻与情绪分析

- **新闻搜索**：支持 Tavily、SerpAPI、Bocha、Brave、MiniMax、SearXNG
- **社交情绪**（美股）：Reddit、X (Twitter)、Polymarket
- **时效性**：可配置 1-30 天新闻窗口

### 4. 市场回顾

- 每日市场总览（A股/美股/全部）
- 主要指数：上证、深证、创业板、恒生、标普、纳斯达克、道琼斯
- 板块排名与热点板块

---

## 数据源

| 市场 | 数据源（优先级 + 故障转移） |
|------|---------------------------|
| A股 | Efinance、Akshare、Tushare、Pytdx、Baostock |
| 美股 | YFinance |
| 港股 | Futu（富途） |
| 实时行情 | 腾讯、新浪、Efinance、Akshare（可配置优先级） |
| 筹码分布 | Tushare、AkShare、Efinance |

---

## 通知渠道

| 渠道 | 配置项 |
|------|--------|
| 企业微信 | `WECHAT_WEBHOOK_URL` |
| 飞书 | `FEISHU_WEBHOOK_URL` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| Discord | `DISCORD_WEBHOOK_URL` / `DISCORD_BOT_TOKEN` |
| Slack | `SLACK_BOT_TOKEN` / `SLACK_WEBHOOK_URL` |
| Email | `EMAIL_SENDER`, `EMAIL_PASSWORD`, `EMAIL_RECEIVERS` |
| PushPlus | `PUSHPLUS_TOKEN` |
| Server酱 | `SERVERCHAN3_SENDKEY` |
| Pushover | `PUSHOVER_USER_KEY`, `PUSHOVER_API_TOKEN` |
| 自定义 Webhook | `CUSTOM_WEBHOOK_URLS` |

Markdown 转图片支持：配置 `MARKDOWN_TO_IMAGE_CHANNELS`

---

## 界面与交互

### 1. 命令行 (CLI)

```bash
python main.py                      # 普通运行
python main.py --debug              # 调试模式
python main.py --dry-run            # 仅获取数据
python main.py --schedule           # 定时模式
python main.py --market-review      # 仅市场回顾
python main.py --backtest           # 回测模式
python main.py --webui              # Web UI + 分析
python main.py --serve              # API 服务 + 分析
python main.py --serve-only         # 仅 API 服务
python main.py --stocks 600519,AAPL # 指定股票
python main.py --force-run          # 强制运行（跳过交易日检查）
```

### 2. Web UI (`apps/dsa-web/`)

- React + TypeScript + Vite + PostCSS
- 亮色/暗色主题支持
- 页面：仪表盘、股票查询、回测、持仓、设置
- 智能搜索：支持代码、名称、拼音、简称搜索
- 智能导入：图片/语音/CSV/剪贴板股票识别
- 管理员认证支持（`ADMIN_AUTH_ENABLED`）

### 3. 桌面应用 (`apps/dsa-desktop/`)

- Electron 跨平台桌面应用

### 4. FastAPI REST API (`api/`)

| 端点 | 功能 |
|------|------|
| `/api/v1/auth/` | 认证 |
| `/api/v1/agent/` | Agent/技能查询 |
| `/api/v1/analysis/` | 股票分析 |
| `/api/v1/history/` | 历史记录 |
| `/api/v1/stocks/` | 股票管理 |
| `/api/v1/backtest/` | 回测 |
| `/api/v1/system/` | 系统配置 |
| `/api/v1/usage/` | LLM 使用统计 |
| `/api/v1/portfolio/` | 持仓管理 |

### 5. 机器人平台 (`bot/`)

- 钉钉（支持 Stream 模式）
- 飞书（支持 Stream 模式）
- Discord

---

## 调度能力

1. **本地调度**：`python main.py --schedule`，通过 `SCHEDULE_TIME` 配置（默认北京时间 18:00）
2. **GitHub Actions**：工作日北京时间 18:00 自动执行
3. **交易日检查**：`TRADING_DAY_CHECK_ENABLED` 跳过非交易日
4. **强制运行**：`--force-run` 绕过交易日检查

---

## 报告生成

| 功能 | 配置项 |
|------|--------|
| 报告类型 | `simple`（简洁）、`full`（详细）、`brief`（3-5句摘要） |
| 语言 | `zh`（中文）、`en`（英文） |
| 模板 | Jinja2（`REPORT_TEMPLATES_DIR`, `REPORT_RENDERER_ENABLED`） |
| 完整性检查 | `REPORT_INTEGRITY_ENABLED`, `REPORT_INTEGRITY_RETRY` |
| 历史对比 | `REPORT_HISTORY_COMPARE_N` |
| 仅摘要 | `REPORT_SUMMARY_ONLY` |
| 邮件合并 | `MERGE_EMAIL_NOTIFICATION` |

**报告内容**：决策看板、情绪评分、趋势预测、狙击点（入场/止损/目标）、行动清单、风险提示、市场快照

---

## AI/LLM 集成

### 支持模型（通过 LiteLLM）

| 模型服务 | 配置项 |
|----------|--------|
| AIHubMix | 推荐使用，支持 Gemini/GPT/Claude/DeepSeek/GLM/Qwen |
| Google Gemini | `GEMINI_API_KEY` |
| Anthropic Claude | `ANTHROPIC_API_KEY` |
| OpenAI/兼容 | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| DeepSeek | `DEEPSEEK_API_KEY` |
| Ollama（本地） | `OLLAMA_API_BASE` |

### 多渠道配置

```env
LLM_CHANNELS=deepseek,gemini
LLM_DEEPSEEK_API_KEY=sk-xxx
LLM_DEEPSEEK_MODELS=deepseek-chat
LLM_GEMINI_API_KEYS=key1,key2
LLM_GEMINI_MODELS=gemini-2.5-flash
```

### Agent 系统

- **架构模式**：`single` 或 `multi`
- **多 Agent 管道**：技术分析 -> 情报 -> 风险 -> 专业 -> 决策
- **编排模式**：`quick`、`standard`、`full`、`specialist`
- **记忆系统**：追踪历史分析准确率（`AGENT_MEMORY_ENABLED`）
- **自动加权**：基于回测的策略权重调整（`AGENT_SKILL_AUTOWEIGHT`）

---

## 交易策略（技能）

### 内置 11 种策略

| 策略 ID | 名称 | 说明 |
|---------|------|------|
| `bull_trend` | 多头趋势 | MA5>MA10>MA20 排列 + 均线偏离低 |
| `ma_golden_cross` | 均线金叉 | MA5 上穿 MA10/MA20 |
| `volume_breakout` | 放量突破 | 价格突破 + 成交量放大 |
| `shrink_pullback` | 缩量回踩 | 回踩均线 + 成交量收缩 |
| `bottom_volume` | 底部放量 | 筑底形态 + 成交量异动 |
| `dragon_head` | 龙首战法 | 强势趋势延续 |
| `one_yang_three_yin` | 一阳三阴 | 反转形态 |
| `box_oscillation` | 箱体震荡 | 区间震荡交易 |
| `chan_theory` | 缠中说禅 | 缠论 |
| `wave_theory` | 波浪理论 | 艾略特波浪 |
| `emotion_cycle` | 情绪周期 | 市场情绪周期 |

### 自定义策略

在 `strategies/` 目录或通过 `AGENT_SKILL_DIR` 配置 YAML 策略文件：

```yaml
name: my_strategy
display_name: 我的策略
category: trend
market_regimes: [trending_up]
default_active: true
instructions: |
  策略描述...
```

---

## 回测功能

- 配置项：`BACKTEST_ENABLED`, `BACKTEST_AUTO_RUN`, `BACKTEST_EVAL_WINDOW_DAYS`, `BACKTEST_MIN_AGE_DAYS`
- 评估历史分析准确率
- 统计：方向胜率、止损触发率、止盈触发率；支持按股票、状态、结果和 Skill 归因筛选

---

## 持仓管理

- **导入**：CSV/Excel/图片/剪贴板
- **持仓追踪**：定期快照
- **交易记录**：富途交易记录（`--futu`）
- **风险告警**：集中度、回撤、止损
- **汇率更新**：自动更新

---

## 智能股票导入

- 图片识别（Vision AI）：App 截图、持仓页面
- CSV/Excel 解析
- 剪贴板粘贴解析
- 名称转代码：本地 + 拼音 + AkShare

---

## 飞书云文档

通过 `src/feishu_doc.py` 自动创建每日云文档

---

## LLM 使用统计

`GET /api/v1/usage/summary?period=today|month|all`

---

## 核心交易原则

1. **严格入场**（不追涨）：偏离 MA5 >5% 不买入
2. **趋势交易**：仅交易 MA5>MA10>MA20 排列
3. **效率优先**：筹码集中度 <15% 优先
4. **买点偏好**：缩量回踩 MA5/MA10
5. **风险筛选**：负面新闻、业绩预警、监管动作
6. **估值关注**：PE/PB 分析

---

## 配置指南

详见：
- [完整配置指南](./full-guide.md)
- [LLM 配置指南](./LLM_CONFIG_GUIDE.md)
- [部署指南](./DEPLOY.md)
