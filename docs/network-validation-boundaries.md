# 外部依赖与网络验证边界

本文记录当前仓库对离线验证、网络烟测、公共实例和限流风险的区分。代码、CI 与脚本实现优先于本文；若后续调整测试脚本、provider fallback 或外部依赖默认值，应同步更新本文件。

## 范围

- 覆盖行情、新闻搜索、LLM、通知、Futu OpenD、Docker/CI 网络 smoke 等外部依赖验证边界。
- 不覆盖真实交易下单验证。交易相关改动仍必须单独检查默认禁止真实盘、`acc_id`、风控、审计与幂等。
- 不要求 PR 在没有密钥或公网的环境里跑通真实外部依赖；必须先保证离线确定性检查可重复。

## 验证分层

| 层级 | 命令 / 入口 | 网络依赖 | CI 语义 | 适用场景 |
| --- | --- | --- | --- | --- |
| 语法与静态检查 | `python -m py_compile <files>`、`flake8` 严重错误检查 | 无 | 阻断 | 任意 Python 改动的最低验证 |
| 后端 gate | `./scripts/ci_gate.sh` | 应无外部网络依赖 | 阻断 | 默认后端验证；包含 syntax、flake8、`./test.sh code`、`./test.sh yfinance` 和 `pytest -m "not network"` |
| 离线 pytest | `python -m pytest -m "not network"` | 无；外部调用应 mock/stub | 阻断 | 单元、离线 integration、API/schema、fallback 逻辑 |
| 前端 gate | `npm run lint && npm run build` | 安装完成后无运行时外部依赖 | 触发时阻断 | Web 改动 |
| 网络 pytest | `python -m pytest -m network -q` | 有 | 非阻断观测 | 真实 provider、公共互联网、第三方服务 smoke |
| 快速真实链路 | `./test.sh quick` | 有 | 非阻断观测 | 定时或手动确认行情、搜索、LLM 链路整体可用性；默认追加 `--no-notify` |

`setup.cfg` 中定义的 pytest marker 含义：

- `unit`: 快速离线单元测试。
- `integration`: 不依赖外部网络的服务级集成测试。
- `network`: 依赖外部网络或第三方服务的测试；不得作为 PR 阻断要求。
- `benchmark`: 本地性能检查；不属于 CI gate。

当前 `network` marker 主要是预留边界；若没有实际 `@pytest.mark.network` 用例，`python -m pytest -m network -q` 不能代表真实外部依赖已覆盖。需要真实链路证据时，应结合 `./test.sh quick` 或新增明确标记的 network smoke。

## CI 边界

- `.github/workflows/ci.yml` 的 `backend-gate` 应保持离线可重复，核心入口是 `./scripts/ci_gate.sh`。
- `.github/workflows/network-smoke.yml` 只在定时或手动触发时运行，且两个步骤都 `continue-on-error: true`：
  - `python -m pytest -m network -q`
  - `./test.sh quick --no-notify`
- 网络烟测失败应看作外部环境信号，而不是直接合入阻断。处理时优先保存 provider、HTTP 状态、timeout、rate limit、DNS 或鉴权错误，而不是把失败改成离线测试断言。
- `./test.sh quick`、`us-stock`、`hk-stock`、`market`、`full` 等会调用 `main.py` 真实分析链路，通常需要公网、行情源、搜索源和 LLM 配置。`quick` 默认追加 `--no-notify`，除非调用方显式传入通知相关参数；维护 `test.sh` 时必须保留这一默认安全边界。`--no-notify` 只关闭通知发送，不代表没有其他网络调用。
- `./test.sh code` 与 `./test.sh yfinance` 当前只是代码识别和 yfinance 符号转换逻辑检查，不应访问外部网络。
- 根目录已跟踪的 `test_env.py` 是手动环境检查脚本，不属于 pytest 默认测试面；根目录临时 `test_*.py` 脚本默认被 `.gitignore` 忽略，不应作为 CI 证据。新增类似脚本时应避免在 import 或 pytest 收集阶段触发真实外部调用。

## 公共 SearXNG 实例策略

当前源码默认值：

- `Config.searxng_public_instances_enabled = True`。
- `SEARXNG_PUBLIC_INSTANCES_ENABLED` 未配置时按 `true` 解析。
- 若配置了 `SEARXNG_BASE_URLS`，只使用自建实例；不会再自动发现公共实例。
- 若未配置 `SEARXNG_BASE_URLS` 且开关为 `true`，`SearXNGSearchProvider` 会从 `https://searx.space/data/instances.json` 拉取公共实例池。
- `python main.py --futu` / 加载 Futu 上下文时，若没有配置自建 `SEARXNG_BASE_URLS`，运行时会禁用公共实例以减少 429 噪声。

建议策略：

- 离线测试和 PR 阻断 gate 中不要依赖公共 SearXNG 实例；测试里应显式 mock provider，或把 `searxng_public_instances_enabled` 设为 `False`。
- 若部署环境不能接受第三方公共实例访问、日志暴露或 429 噪声，应设置 `SEARXNG_PUBLIC_INSTANCES_ENABLED=false`。
- 若需要稳定搜索兜底，应优先配置自建 `SEARXNG_BASE_URLS`，并在实例 `settings.yml` 中启用 `format: json`。
- 网络 smoke 可以覆盖公共实例路径，但失败只记录为观测项。

公共实例运行边界：

- 公共实例列表缓存 TTL 为 3600 秒。
- 冷启动或刷新失败后 60 秒内不重复刷新。
- 单次公共实例搜索最多尝试 3 个实例。
- 公共实例请求 timeout 为 5 秒；自建实例 timeout 为 10 秒。
- 公共实例路径不走内部 HTTP retry；失败会进入 provider cooldown，最长收敛到 600 秒。
- 公共实例请求会访问第三方公共服务，存在查询暴露、服务质量波动和共享实例限流风险；敏感部署应使用自建实例或显式关闭公共实例。

## 搜索 fallback 边界

- `SearchService.search_stock_news()` 对股票新闻按 provider 顺序逐个尝试；单个 provider 失败或搜索成功但时效/相关性过滤后为空，会继续尝试下一 provider。若至少一个 provider 成功但全部被过滤，返回 `provider="Filtered"` 且 `results=[]`。
- `SearchService.search_comprehensive_intel()` 的多维度情报搜索按维度轮转 provider；某个维度失败时不保证继续尝试同维度的下一个 provider。文档或测试不能把它等同于普通股票新闻的逐 provider fallback。
- Pipeline 情报搜索阶段使用软超时预算，默认约 12 秒；超时会让主流程降级继续，但不等于底层第三方请求被硬中断。

## Rate Limit 与外部风险

| 依赖 | 常见风险 | 验证处理 |
| --- | --- | --- |
| Yahoo/yfinance | 限流、空 history、慢响应 | 离线测试 mock；网络 smoke 记录 Yahoo 错误和 Stooq 兜底是否触发 |
| Stooq | CSV 不可用、字段少于 Yahoo | 只作为美股免密钥兜底；不要要求估值字段完整 |
| AkShare / Eastmoney / Sina / Tencent | 频控、接口变更、空返回 | fallback 逻辑离线测；真实可用性放入网络 smoke |
| Tushare | token、积分、权限限制 | 无 token 环境不得阻断；权限问题记录为配置风险 |
| Futu OpenD | 本地 OpenD 未启动、账户权限、端口不可达 | 默认不跑真实交易；行情/持仓同步 smoke 需显式环境准备 |
| SearXNG 公共实例 | 429、JSON 未开启、实例质量波动、searx.space 不可达 | PR gate 禁止依赖；部署建议自建或关闭公共实例 |
| Bocha / Tavily / Brave / SerpAPI / MiniMax 搜索 | key 缺失、配额耗尽、HTTP 429/401/403 | 离线 mock key rotation 与错误语义；真实额度只做 smoke |
| RSS 新闻源 | 站点结构变更、地区阻断、发布时间缺失 | 过滤和解析离线测；真实抓取失败不阻断主流程 |
| LLM / LiteLLM | DNS、余额、模型权限、响应截断 | 配置解析离线测；真实调用需专门 smoke，且不泄露 prompt 中密钥 |
| 通知渠道 | webhook 失效、证书、限流、Markdown 解析失败 | 单渠道失败应隔离；真实发送需 `--no-notify` 以外的显式验证说明 |

搜索 provider 级 cooldown 当前边界：

- quota / usage limit / rate limit / HTTP 429 类错误会暂停 provider 约 1800 秒。
- 鉴权、无效 key、未授权、403/401 类错误会暂停 provider 约 3600 秒。
- 单个 key 连续错误达到阈值后会跳过该 key；所有 key 达到错误阈值时 provider 会暂停约 600 秒。

## 写测试时的边界

- 新增默认回归测试时，优先写入 `unit` 或离线 `integration`，用 mock/stub 覆盖请求、响应、timeout、429、401/403、空结果和 malformed payload。
- 只有确实需要访问公网或第三方服务时才标记 `@pytest.mark.network`。
- 新增网络测试必须说明所需环境变量、是否消耗额度、是否可能触发通知或交易能力。
- 网络测试不得依赖单一公共实例长期可用；应允许超时、429 或空结果被记录为观测失败。
- 数据源 fallback 测试应验证单源失败不会拖垮主流程，除非该路径按设计 fail-fast，例如日线主数据且无本地历史兜底。
- 交易、持仓同步、通知发送类 smoke 默认不能使用真实盘或真实通知，除非任务明确授权并记录环境边界。

## 交付说明要求

涉及外部依赖、网络、搜索、行情或通知的改动，交付说明至少写清：

- 已跑的离线命令。
- 是否跑了网络 smoke；若未跑，原因是什么。
- 网络 smoke 覆盖的是哪个 provider / 市场 / 通知渠道。
- 是否使用公共 SearXNG 实例；若关闭或未配置，实际搜索兜底是什么。
- 发现 rate limit、timeout、鉴权失败时，是外部环境问题、配置问题，还是代码回归。

## 常用命令

```bash
# 阻断型本地验证
./scripts/ci_gate.sh
python -m pytest -m "not network"

# 网络观测验证
python -m pytest -m network -q
./test.sh quick

# 外部依赖改动的定向离线检查示例
python -m pytest tests/test_search_searxng.py tests/test_search_news_freshness.py tests/test_stooq_fallback.py -q
python -m py_compile src/search_service.py src/config.py data_provider/yfinance_fetcher.py
```
