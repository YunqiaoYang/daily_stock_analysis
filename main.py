# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - 主调度程序
===================================

职责：
1. 协调各模块完成股票分析流程
2. 实现低并发的线程池调度
3. 全局异常处理，确保单股失败不影响整体
4. 提供命令行入口

使用方式：
    python main.py              # 正常运行
    python main.py --debug      # 调试模式
    python main.py --dry-run    # 仅获取数据不分析

交易理念（已融入分析）：
- 严进策略：不追高，乖离率 > 5% 不买入
- 趋势交易：只做 MA5>MA10>MA20 多头排列
- 效率优先：关注筹码集中度好的股票
- 买点偏好：缩量回踩 MA5/MA10 支撑
"""
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from dotenv import dotenv_values
from src.config import setup_env

_INITIAL_PROCESS_ENV = dict(os.environ)
setup_env()

# 代理配置 - 通过 USE_PROXY 环境变量控制，默认关闭
# GitHub Actions 环境自动跳过代理配置
if os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("USE_PROXY", "false").lower() == "true":
    # 本地开发环境，启用代理（可在 .env 中配置 PROXY_HOST 和 PROXY_PORT）
    proxy_host = os.getenv("PROXY_HOST", "127.0.0.1")
    proxy_port = os.getenv("PROXY_PORT", "10809")
    proxy_url = f"http://{proxy_host}:{proxy_port}"
    os.environ["http_proxy"] = proxy_url
    os.environ["https_proxy"] = proxy_url

import argparse
import asyncio
import json
import logging
import sys
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta

from data_provider.base import canonical_stock_code
from src.core.pipeline import StockAnalysisPipeline
import src.core.market_review as market_review_module
from src.core.runtime_factory import build_market_review_runtime
from src.webui_frontend import prepare_webui_frontend_assets
from src.config import get_config, Config
from src.logging_config import setup_logging


logger = logging.getLogger(__name__)
_RUNTIME_ENV_FILE_KEYS = set()


class BackgroundApiServer:
    """Own the FastAPI server thread so it can be stopped on shutdown."""

    def __init__(
        self,
        server: Any,
        thread: threading.Thread,
        *,
        loop_getter: Optional[Callable[[], Optional[asyncio.AbstractEventLoop]]] = None,
    ):
        self._server = server
        self._thread = thread
        self._loop_getter = loop_getter or (lambda: None)

    def _request_shutdown(self, *, force: bool = False) -> None:
        """Signal the server thread to exit, waking the event loop when possible."""
        self._server.should_exit = True
        if force:
            self._server.force_exit = True

        loop = self._loop_getter()
        if loop is None or not loop.is_running():
            return

        def _signal() -> None:
            self._server.should_exit = True
            if force:
                self._server.force_exit = True
                loop.stop()

        try:
            loop.call_soon_threadsafe(_signal)
        except RuntimeError as exc:
            logger.debug("FastAPI 事件循环已关闭，跳过退出信号: %s", exc)

    def stop(self, timeout_seconds: float = 10.0) -> None:
        """Request a graceful shutdown and wait briefly for the thread to exit."""
        if not self._thread.is_alive():
            return

        logger.info("正在停止 FastAPI 服务...")
        self._request_shutdown(force=False)
        self._thread.join(timeout=timeout_seconds)

        if self._thread.is_alive():
            logger.warning(
                "FastAPI 服务在 %.1f 秒内未完全退出，正在尝试强制停止...",
                timeout_seconds,
            )
            self._request_shutdown(force=True)
            self._thread.join(timeout=max(1.0, min(3.0, timeout_seconds / 3)))

        if self._thread.is_alive():
            logger.error("FastAPI 服务强制停止失败，仍有后台线程未退出")
            return

        logger.info("FastAPI 服务已停止")


def _get_active_env_path() -> Path:
    env_file = os.getenv("ENV_FILE")
    if env_file:
        return Path(env_file)
    return Path(__file__).resolve().parent / ".env"


def _read_active_env_values() -> Optional[Dict[str, str]]:
    env_path = _get_active_env_path()
    if not env_path.exists():
        return {}

    try:
        values = dotenv_values(env_path)
    except Exception as exc:  # pragma: no cover - defensive branch
        logger.warning("读取配置文件 %s 失败，继续沿用当前环境变量: %s", env_path, exc)
        return None

    return {
        str(key): "" if value is None else str(value)
        for key, value in values.items()
        if key is not None
    }


_ACTIVE_ENV_FILE_VALUES = _read_active_env_values() or {}
_RUNTIME_ENV_FILE_KEYS = {
    key for key in _ACTIVE_ENV_FILE_VALUES
    if key not in _INITIAL_PROCESS_ENV
}

# setup_env() already ran at import time above.
_env_bootstrapped = True


def _bootstrap_environment() -> None:
    """Load .env and apply optional local proxy settings.

    Guarded to be idempotent so it can safely be called from lazy-import
    paths used by API / bot consumers.
    """
    global _env_bootstrapped
    if _env_bootstrapped:
        return

    from src.config import setup_env

    setup_env()

    if os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("USE_PROXY", "false").lower() == "true":
        proxy_host = os.getenv("PROXY_HOST", "127.0.0.1")
        proxy_port = os.getenv("PROXY_PORT", "10809")
        proxy_url = f"http://{proxy_host}:{proxy_port}"
        os.environ["http_proxy"] = proxy_url
        os.environ["https_proxy"] = proxy_url

    _env_bootstrapped = True


def _setup_bootstrap_logging(debug: bool = False) -> None:
    """Initialize stderr-only logging before config is loaded.

    File handlers are deferred until ``config.log_dir`` is known (via the
    subsequent ``setup_logging()`` call) so that healthy runs never create
    log files in a hard-coded directory.
    """
    level = logging.DEBUG if debug else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    if not any(
        isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is sys.stderr
        for h in root.handlers
    ):
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(level)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root.addHandler(handler)


def _get_stock_analysis_pipeline():
    """Lazily import StockAnalysisPipeline for external consumers.

    Also ensures env/proxy bootstrap has run so that API / bot consumers
    that never call ``main()`` still get ``USE_PROXY`` applied.
    """
    _bootstrap_environment()
    from src.core.pipeline import StockAnalysisPipeline as _Pipeline

    return _Pipeline


class _LazyPipelineDescriptor:
    """Descriptor that resolves StockAnalysisPipeline on first attribute access."""

    _resolved = None

    def __set_name__(self, owner, name):
        self._name = name

    def __get__(self, obj, objtype=None):
        if self._resolved is None:
            self._resolved = _get_stock_analysis_pipeline()
        return self._resolved


class _ModuleExports:
    StockAnalysisPipeline = _LazyPipelineDescriptor()


_exports = _ModuleExports()


def __getattr__(name: str):
    if name == "StockAnalysisPipeline":
        return _exports.StockAnalysisPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _reload_env_file_values_preserving_overrides() -> None:
    """Refresh `.env`-managed env vars without clobbering process env overrides."""
    global _RUNTIME_ENV_FILE_KEYS

    latest_values = _read_active_env_values()
    if latest_values is None:
        return

    managed_keys = {
        key for key in latest_values
        if key not in _INITIAL_PROCESS_ENV
    }

    for key in _RUNTIME_ENV_FILE_KEYS - managed_keys:
        os.environ.pop(key, None)

    for key in managed_keys:
        os.environ[key] = latest_values[key]

    _RUNTIME_ENV_FILE_KEYS = managed_keys


def parse_arguments() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description='A股自选股智能分析系统',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
示例:
  python main.py                    # 正常运行
  python main.py --debug            # 调试模式
  python main.py --dry-run          # 仅获取数据，不进行 AI 分析
  python main.py --stocks 600519,000001  # 指定分析特定股票
  python main.py --no-notify        # 不发送推送通知
  python main.py --single-notify    # 启用单股推送模式（每分析完一只立即推送）
  python main.py --schedule         # 启用定时任务模式
  python main.py --market-review    # 仅运行大盘复盘
  python main.py --futu             # 使用富途牛牛持仓数据进行分析
  python main.py --futu --futu-market HK  # 分析港股持仓

富途牛牛使用说明:
  1. 启动富途牛牛客户端，确保 OpenD 服务运行中（默认端口 11111）
  2. 设置环境变量 FUTU_TRADE_PWD 为你的交易密码
  3. 使用 --futu 参数启动分析
        '''
    )

    parser.add_argument(
        '--debug',
        action='store_true',
        help='启用调试模式，输出详细日志'
    )

    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='仅获取数据，不进行 AI 分析'
    )

    parser.add_argument(
        '--stocks',
        type=str,
        help='指定要分析的股票代码，逗号分隔（覆盖配置文件）'
    )

    parser.add_argument(
        '--no-notify',
        action='store_true',
        help='不发送推送通知'
    )

    parser.add_argument(
        '--single-notify',
        action='store_true',
        help='启用单股推送模式：每分析完一只股票立即推送，而不是汇总推送'
    )

    parser.add_argument(
        '--workers',
        type=int,
        default=None,
        help='并发线程数（默认使用配置值）'
    )

    parser.add_argument(
        '--schedule',
        action='store_true',
        help='启用定时任务模式，每日定时执行'
    )

    parser.add_argument(
        '--price-monitor-only',
        action='store_true',
        help='仅运行后台价格监控任务，不执行每日分析'
    )

    parser.add_argument(
        '--no-run-immediately',
        action='store_true',
        help='定时任务启动时不立即执行一次'
    )

    parser.add_argument(
        '--market-review',
        action='store_true',
        help='仅运行大盘复盘分析'
    )

    parser.add_argument(
        '--no-market-review',
        action='store_true',
        help='跳过大盘复盘分析'
    )

    parser.add_argument(
        '--force-run',
        action='store_true',
        help='跳过交易日检查，强制执行全量分析（Issue #373）'
    )

    parser.add_argument(
        '--webui',
        action='store_true',
        help='启动 Web 管理界面'
    )

    parser.add_argument(
        '--webui-only',
        action='store_true',
        help='仅启动 Web 服务，不执行自动分析'
    )

    parser.add_argument(
        '--serve',
        action='store_true',
        help='启动 FastAPI 后端服务（同时执行分析任务）'
    )

    parser.add_argument(
        '--serve-only',
        action='store_true',
        help='仅启动 FastAPI 后端服务，不自动执行分析'
    )

    parser.add_argument(
        '--port',
        type=int,
        default=8000,
        help='FastAPI 服务端口（默认 8000）'
    )

    parser.add_argument(
        '--host',
        type=str,
        default='0.0.0.0',
        help='FastAPI 服务监听地址（默认 0.0.0.0）'
    )

    parser.add_argument(
        '--no-context-snapshot',
        action='store_true',
        help='不保存分析上下文快照'
    )
    
    parser.add_argument(
        '--futu',
        action='store_true',
        help='使用富途牛牛账户持仓数据进行分析（需要本地运行 OpenD）'
    )
    
    parser.add_argument(
        '--futu-market',
        type=str,
        choices=['CN', 'HK', 'US', 'SG'],
        default="US",
        help='富途市场类型：CN(A股)、HK(港股)、US(美股)、SG(新加坡)'
    )
    

    # === Backtest ===
    parser.add_argument(
        '--backtest',
        action='store_true',
        help='运行回测（对历史分析结果进行评估）'
    )

    parser.add_argument(
        '--backtest-code',
        type=str,
        default=None,
        help='仅回测指定股票代码'
    )

    parser.add_argument(
        '--backtest-days',
        type=int,
        default=None,
        help='回测评估窗口（交易日数，默认使用配置）'
    )

    parser.add_argument(
        '--backtest-force',
        action='store_true',
        help='强制回测（即使已有回测结果也重新计算）'
    )

    return parser.parse_args()


def _compute_trading_day_filter(
    config: Config,
    args: argparse.Namespace,
    stock_codes: List[str],
) -> Tuple[List[str], Optional[str], bool]:
    """
    Compute filtered stock list and effective market review region (Issue #373).

    Returns:
        (filtered_codes, effective_region, should_skip_all)
        - effective_region None = use config default (check disabled)
        - effective_region '' = all relevant markets closed, skip market review
        - should_skip_all: skip entire run when no stocks and no market review to run
    """
    force_run = getattr(args, 'force_run', False)
    if force_run or not getattr(config, 'trading_day_check_enabled', True):
        return (stock_codes, None, False)

    from src.core.trading_calendar import (
        get_market_for_stock,
        get_open_markets_today,
        compute_effective_region,
    )

    open_markets = get_open_markets_today()
    filtered_codes = []
    for code in stock_codes:
        mkt = get_market_for_stock(code)
        if mkt in open_markets or mkt is None:
            filtered_codes.append(code)

    if config.market_review_enabled and not getattr(args, 'no_market_review', False):
        effective_region = compute_effective_region(
            getattr(config, 'market_review_region', 'cn') or 'cn', open_markets
        )
    else:
        effective_region = None

    should_skip_all = (not filtered_codes) and (effective_region or '') == ''
    return (filtered_codes, effective_region, should_skip_all)


def run_full_analysis(
    config: Config,
    args: argparse.Namespace,
    stock_codes: Optional[List[str]] = None
):
    """
    执行完整的分析流程（个股 + 大盘复盘）

    这是定时任务调用的主函数
    """
    # Import pipeline modules outside the broad try/except so that import-time
    # failures propagate to the caller instead of being silently swallowed.
    from src.core.market_review import run_market_review
    from src.core.pipeline import StockAnalysisPipeline

    try:
        # Issue #529: Hot-reload STOCK_LIST from .env on each scheduled run
        if stock_codes is None:
            config.refresh_stock_list()

        # Issue #373: Trading day filter (per-stock, per-market)
        effective_codes = stock_codes if stock_codes is not None else config.stock_list
        filtered_codes, effective_region, should_skip = _compute_trading_day_filter(
            config, args, effective_codes
        )
        if should_skip:
            logger.info(
                "今日所有相关市场均为非交易日，跳过执行。可使用 --force-run 强制执行。"
            )
            return
        if set(filtered_codes) != set(effective_codes):
            skipped = set(effective_codes) - set(filtered_codes)
            logger.info("今日休市股票已跳过: %s", skipped)
        stock_codes = filtered_codes

        # 命令行参数 --single-notify 覆盖配置（#55）
        if getattr(args, 'single_notify', False):
            config.single_stock_notify = True
        
        # === 富途持仓数据获取（美股/港股分离 + 持仓跟踪） ===
        futu_positions_context = None  # 用于传递给 AI 的持仓上下文（结构化数据）
        position_tracker = None
        position_changes = []
        snapshots = []
        load_futu_context = (
            getattr(args, 'futu', False)
            or getattr(config, 'futu_context_auto_load', False)
        )
        if load_futu_context:
            logger.info("正在从富途牛牛获取持仓数据...")
            try:
                from data_provider.futu_fetcher import get_futu_fetcher, FUTU_AVAILABLE
                from src.position_tracker import get_position_tracker
                
                if not FUTU_AVAILABLE:
                    logger.error("futu-api 未安装，请运行: pip install futu-api")
                else:
                    # 命令行参数覆盖配置
                    futu_market = getattr(args, 'futu_market', None) or config.futu_market
                    
                    futu_fetcher = get_futu_fetcher(
                        host=config.futu_host,
                        port=config.futu_port,
                        trade_password=config.futu_trade_pwd,
                        market=futu_market
                    )
                    
                    if futu_fetcher and futu_fetcher.connect():
                        # 获取原始持仓列表
                        raw_positions = futu_fetcher.get_positions()
                        recent_orders = futu_fetcher.get_orders()
                        position_tracker = get_position_tracker()

                        if recent_orders:
                            logger.info(f"获取到 {len(recent_orders)} 条历史订单，将用于增强 AI 分析")
                        
                        if raw_positions:
                            logger.info(f"富途持仓股票: {[p.code for p in raw_positions]}")
                            
                            # === 持仓跟踪：快照 + 变动检测 ===
                            snapshots, position_changes = position_tracker.take_snapshot(raw_positions)
                            
                            if position_changes:
                                logger.info(f"检测到 {len(position_changes)} 项持仓变动")
                                for chg in position_changes:
                                    logger.info(f"  {chg.change_type}: {chg.stock_name}({chg.code}) "
                                                f"数量 {chg.old_qty:.0f} → {chg.new_qty:.0f}")
                            else:
                                logger.info("持仓无变动")
                        else:
                            logger.warning("富途账户当前无持仓")

                        if raw_positions or recent_orders:
                            # === 按市场分离持仓上下文 ===
                            # 构建结构化的持仓上下文（包含分市场数据、变动信息、历史订单）
                            futu_positions_context = {
                                'snapshots': snapshots,
                                'changes': position_changes,
                                'recent_orders': recent_orders,
                                'tracker': position_tracker,
                                'us_context': position_tracker.format_market_positions(snapshots, 'US'),
                                'hk_context': position_tracker.format_market_positions(snapshots, 'HK'),
                                'changes_markdown': position_tracker.format_changes_markdown(position_changes) if position_changes else '',
                                'trade_review_prompt': position_tracker.format_trade_review_prompt(position_changes) if position_changes else '',
                            }

                            logger.info("已获取富途持仓/交易上下文（美股/港股分离），将用于增强 AI 分析")
                            logger.info("注意：分析列表仅由 STOCK_LIST 决定，持仓与交易数据仅作为 AI 参考")
                        
                        futu_fetcher.close()
                    else:
                        logger.error("无法连接到富途 OpenD，请确保已启动富途牛牛客户端")
                        
            except Exception as e:
                logger.error(f"获取富途数据失败: {e}")
        

        # Issue #190: 个股与大盘复盘合并推送
        merge_notification = (
            getattr(config, 'merge_email_notification', False)
            and config.market_review_enabled
            and not getattr(args, 'no_market_review', False)
            and not config.single_stock_notify
        )

        # 创建调度器
        save_context_snapshot = None
        if getattr(args, 'no_context_snapshot', False):
            save_context_snapshot = False
        query_id = uuid.uuid4().hex
        if load_futu_context and not getattr(config, 'searxng_base_urls', None):
            config.searxng_public_instances_enabled = False
            logger.info("检测到富途上下文加载且未配置自建 SearXNG，已禁用公共实例以减少 429 噪声")
        pipeline = StockAnalysisPipeline(
            config=config,
            max_workers=args.workers,
            query_id=query_id,
            query_source="cli",
            save_context_snapshot=save_context_snapshot
        )

        # 1. 运行个股分析
        results = pipeline.run(
            stock_codes=stock_codes,
            dry_run=args.dry_run,
            send_notification=not args.no_notify,
            futu_positions_context=futu_positions_context,
            merge_notification=merge_notification
        )

        # === 保存 AI 交易复盘到持仓历史 ===
        if position_tracker and results:
            trade_reviews = []
            for r in results:
                if r.trade_review:
                    trade_reviews.append(f"**{r.name}({r.code})**: {json.dumps(r.trade_review, ensure_ascii=False)}")
            if trade_reviews:
                combined_review = "\n\n".join(trade_reviews)
                position_tracker.update_trade_review(combined_review)
                logger.info(f"已保存 {len(trade_reviews)} 条交易复盘到持仓历史")

        # Issue #128: 分析间隔 - 在个股分析和大盘分析之间添加延迟
        analysis_delay = getattr(config, 'analysis_delay', 0)
        if (
            analysis_delay > 0
            and config.market_review_enabled
            and not args.no_market_review
            and effective_region != ''
        ):
            logger.info(f"等待 {analysis_delay} 秒后执行大盘复盘（避免API限流）...")
            time.sleep(analysis_delay)

        # 2. 运行大盘复盘（如果启用且不是仅个股模式）
        market_report = ""
        if (
            config.market_review_enabled
            and not args.no_market_review
            and effective_region != ''
        ):
            review_result = market_review_module.run_market_review(
                notifier=pipeline.notifier,
                analyzer=pipeline.analyzer,
                search_service=pipeline.search_service,
                send_notification=not args.no_notify,
                merge_notification=merge_notification,
                override_region=effective_region,
                config=config,
            )
            # 如果有结果，赋值给 market_report 用于后续飞书文档生成
            if review_result:
                market_report = review_result

        # Issue #190: 合并推送（个股+大盘复盘）
        if merge_notification and (results or market_report) and not args.no_notify:
            parts = []
            if market_report:
                parts.append(f"# 📈 大盘复盘\n\n{market_report}")
            if results:
                dashboard_content = pipeline.notifier.generate_aggregate_report(
                    results,
                    getattr(config, 'report_type', 'simple'),
                )
                parts.append(f"# 🚀 个股决策仪表盘\n\n{dashboard_content}")
            if parts:
                combined_content = "\n\n---\n\n".join(parts)
                if pipeline.notifier.is_available():
                    if pipeline.notifier.send(combined_content, email_send_to_all=True):
                        logger.info("已合并推送（个股+大盘复盘）")
                    else:
                        logger.warning("合并推送失败")

        # 输出摘要
        if results:
            logger.info("\n===== 分析结果摘要 =====")
            for r in sorted(results, key=lambda x: x.sentiment_score, reverse=True):
                emoji = r.get_emoji()
                logger.info(
                    f"{emoji} {r.name}({r.code}): {r.operation_advice} | "
                    f"评分 {r.sentiment_score} | {r.trend_prediction}"
                )

        logger.info("\n任务执行完成")

        # === 新增：生成飞书云文档 ===
        try:
            from src.feishu_doc import FeishuDocManager

            feishu_doc = FeishuDocManager()
            if feishu_doc.is_configured() and (results or market_report):
                logger.info("正在创建飞书云文档...")

                # 1. 准备标题 "01-01 13:01大盘复盘"
                tz_cn = timezone(timedelta(hours=8))
                now = datetime.now(tz_cn)
                doc_title = f"{now.strftime('%Y-%m-%d %H:%M')} 大盘复盘"

                # 2. 准备内容 (拼接个股分析和大盘复盘)
                full_content = ""

                # 添加大盘复盘内容（如果有）
                if market_report:
                    full_content += f"# 📈 大盘复盘\n\n{market_report}\n\n---\n\n"

                # 添加个股决策仪表盘（使用 NotificationService 生成，按 report_type 分支）
                if results:
                    dashboard_content = pipeline.notifier.generate_aggregate_report(
                        results,
                        getattr(config, 'report_type', 'simple'),
                    )
                    full_content += f"# 🚀 个股决策仪表盘\n\n{dashboard_content}"

                # 3. 创建文档
                doc_url = feishu_doc.create_daily_doc(doc_title, full_content)
                if doc_url:
                    logger.info(f"飞书云文档创建成功: {doc_url}")
                    # 可选：将文档链接也推送到群里
                    if not args.no_notify:
                        pipeline.notifier.send(f"[{now.strftime('%Y-%m-%d %H:%M')}] 复盘文档创建成功: {doc_url}")

        except Exception as e:
            logger.error(f"飞书文档生成失败: {e}")

        # === Auto backtest ===
        try:
            if (
                getattr(config, 'backtest_enabled', False)
                and getattr(config, 'backtest_auto_run', False)
            ):
                from src.services.backtest_service import BacktestService

                logger.info("开始自动回测...")
                service = BacktestService()
                stats = service.run_backtest(
                    force=False,
                    eval_window_days=getattr(config, 'backtest_eval_window_days', 10),
                    min_age_days=getattr(config, 'backtest_min_age_days', 14),
                    limit=200,
                )
                logger.info(
                    f"自动回测完成: processed={stats.get('processed')} saved={stats.get('saved')} "
                    f"completed={stats.get('completed')} insufficient={stats.get('insufficient')} errors={stats.get('errors')}"
                )
        except Exception as e:
            logger.warning(f"自动回测失败（已忽略）: {e}")

    except Exception as e:
        logger.exception(f"分析流程执行失败: {e}")


def start_api_server(host: str, port: int, config: Config) -> BackgroundApiServer:
    """
    在后台线程启动 FastAPI 服务

    Args:
        host: 监听地址
        port: 监听端口
        config: 配置对象

    Returns:
        可用于显式停止服务的后台句柄
    """
    import uvicorn

    level_name = (config.log_level or "INFO").lower()
    server = uvicorn.Server(
        uvicorn.Config(
            "api.app:app",
            host=host,
            port=port,
            log_level=level_name,
            log_config=None,
        )
    )

    loop_box: Dict[str, asyncio.AbstractEventLoop] = {}

    def _run_server() -> None:
        loop = asyncio.new_event_loop()
        loop_box["loop"] = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(server.serve())
        except RuntimeError as exc:
            if server.force_exit and "Event loop stopped before Future completed" in str(exc):
                logger.debug("FastAPI 服务事件循环已强制中止")
            else:
                raise
        finally:
            try:
                pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
                try:
                    loop.run_until_complete(loop.shutdown_default_executor(timeout=0.0))
                except TypeError:
                    loop.run_until_complete(loop.shutdown_default_executor())
            except Exception as exc:
                logger.debug("FastAPI 服务事件循环收尾时忽略异常: %s", exc)
            finally:
                asyncio.set_event_loop(None)
                loop_box.pop("loop", None)
                loop.close()

    thread = threading.Thread(target=_run_server, daemon=True, name="FastAPIServer")
    thread.start()
    logger.info(f"FastAPI 服务已启动: http://{host}:{port}")
    return BackgroundApiServer(server, thread, loop_getter=lambda: loop_box.get("loop"))


def _is_truthy_env(var_name: str, default: str = "true") -> bool:
    """Parse common truthy / falsy environment values."""
    value = os.getenv(var_name, default).strip().lower()
    return value not in {"0", "false", "no", "off"}


def start_bot_stream_clients(config: Config) -> List[Callable[[], None]]:
    """Start bot stream clients when enabled and return stop callbacks."""
    stop_callbacks: List[Callable[[], None]] = []

    # 启动钉钉 Stream 客户端
    if config.dingtalk_stream_enabled:
        try:
            from bot.platforms import get_dingtalk_stream_client, DINGTALK_STREAM_AVAILABLE
            if DINGTALK_STREAM_AVAILABLE:
                client = get_dingtalk_stream_client()
                if client is not None:
                    client.start_background()
                    stop_callbacks.append(client.stop)
                    logger.info("[Main] Dingtalk Stream client started in background.")
                else:
                    logger.warning("[Main] Dingtalk Stream client failed to start.")
            else:
                logger.warning("[Main] Dingtalk Stream enabled but SDK is missing.")
                logger.warning("[Main] Run: pip install dingtalk-stream")
        except Exception as exc:
            logger.error(f"[Main] Failed to start Dingtalk Stream client: {exc}")

    # 启动飞书 Stream 客户端
    if getattr(config, 'feishu_stream_enabled', False):
        try:
            from bot.platforms import get_feishu_stream_client, FEISHU_SDK_AVAILABLE
            if FEISHU_SDK_AVAILABLE:
                client = get_feishu_stream_client()
                if client is not None:
                    client.start_background()
                    stop_callbacks.append(client.stop)
                    logger.info("[Main] Feishu Stream client started in background.")
                else:
                    logger.warning("[Main] Feishu Stream client failed to start.")
            else:
                logger.warning("[Main] Feishu Stream enabled but SDK is missing.")
                logger.warning("[Main] Run: pip install lark-oapi")
        except Exception as exc:
            logger.error(f"[Main] Failed to start Feishu Stream client: {exc}")

    return stop_callbacks


def stop_bot_stream_clients(stop_callbacks: List[Callable[[], None]]) -> None:
    """Stop any previously started bot stream clients."""
    for stop_callback in reversed(stop_callbacks):
        try:
            stop_callback()
        except Exception as exc:
            logger.warning("[Main] Failed to stop background bot client: %s", exc)


def _wait_until_interrupted() -> None:
    """Keep the current process alive until Ctrl+C is pressed."""
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("\n用户中断，准备停止后台服务...")


def _resolve_scheduled_stock_codes(stock_codes: Optional[List[str]]) -> Optional[List[str]]:
    """Scheduled runs should always read the latest persisted watchlist."""
    if stock_codes is not None:
        logger.warning(
            "定时模式下检测到 --stocks 参数；计划执行将忽略启动时股票快照，并在每次运行前重新读取最新的 STOCK_LIST。"
        )
    return None


def _reload_runtime_config() -> Config:
    """Reload config from the latest persisted `.env` values for scheduled runs."""
    _reload_env_file_values_preserving_overrides()
    Config.reset_instance()
    return get_config()


def _build_schedule_time_provider(default_schedule_time: str):
    """Read the latest schedule time directly from the active config file.

    Fallback order:
    1. Process-level env override (set before launch) → honour it.
    2. Persisted config file value (written by WebUI) → use it.
    3. Documented system default ``"18:00"`` → always fall back here so
       that clearing SCHEDULE_TIME in WebUI correctly resets the schedule.
    """
    from src.core.config_manager import ConfigManager

    _SYSTEM_DEFAULT_SCHEDULE_TIME = "18:00"
    manager = ConfigManager()

    def _provider() -> str:
        if "SCHEDULE_TIME" in _INITIAL_PROCESS_ENV:
            return os.getenv("SCHEDULE_TIME", default_schedule_time)

        config_map = manager.read_config_map()
        schedule_time = (config_map.get("SCHEDULE_TIME", "") or "").strip()
        if schedule_time:
            return schedule_time
        return _SYSTEM_DEFAULT_SCHEDULE_TIME

    return _provider


def _build_price_monitor_background_task(
    config: Config,
    *,
    runtime_mode: str = "schedule",
) -> Optional[Dict[str, Any]]:
    """Build one background polling task for price-signal monitoring."""
    if not getattr(config, "price_monitor_enabled", False):
        return None

    from src.agent.events import run_event_monitor_once
    from src.services.price_monitor_service import (
        build_price_signal_monitor,
        mark_price_monitor_cycle_failed,
        mark_price_monitor_cycle_finished,
        mark_price_monitor_cycle_started,
        register_price_monitor_runtime,
        refresh_price_signal_monitor,
    )

    monitor = build_price_signal_monitor(config=config)
    if monitor is None:
        return None

    interval_seconds = max(30, int(getattr(config, "price_monitor_interval_seconds", 60) or 60))
    register_price_monitor_runtime(monitor, interval_seconds=interval_seconds, runtime_mode=runtime_mode)
    if not getattr(monitor, "rules", []):
        logger.info("PriceMonitor 已启用，但当前没有可用点位；后台轮询会等待后续分析结果。")

    def price_monitor_task() -> None:
        mark_price_monitor_cycle_started()
        try:
            runtime_config = _reload_runtime_config()
            rule_count = refresh_price_signal_monitor(monitor, config=runtime_config)
            triggered = run_event_monitor_once(monitor)
            mark_price_monitor_cycle_finished(rule_count=rule_count, triggered_count=len(triggered))
            if triggered:
                logger.info("[PriceMonitor] 本轮触发 %d 条提醒（有效规则=%d）", len(triggered), rule_count)
        except Exception as exc:
            mark_price_monitor_cycle_failed(str(exc))
            raise

    return {
        "task": price_monitor_task,
        "interval_seconds": interval_seconds,
        "run_immediately": True,
        "name": "price_monitor",
    }


def _build_runtime_configurable_price_monitor_background_task(
    config: Config,
    *,
    runtime_mode: str = "schedule",
) -> Dict[str, Any]:
    """Build a controller task that can enable or disable price monitoring at runtime."""
    from src.agent.events import run_event_monitor_once
    from src.services.price_monitor_service import (
        build_price_signal_monitor,
        mark_price_monitor_cycle_failed,
        mark_price_monitor_cycle_finished,
        mark_price_monitor_cycle_started,
        register_price_monitor_runtime,
        refresh_price_signal_monitor,
        reset_price_monitor_runtime_state,
    )

    controller_state: Dict[str, Any] = {
        "monitor": None,
        "next_poll_at": 0.0,
    }

    def price_monitor_task() -> None:
        runtime_config = _reload_runtime_config()
        interval_seconds = max(30, int(getattr(runtime_config, "price_monitor_interval_seconds", 60) or 60))
        enabled = bool(getattr(runtime_config, "price_monitor_enabled", False))
        monitor = controller_state.get("monitor")

        if not enabled:
            if monitor is not None:
                logger.info("PriceMonitor 已从运行时配置关闭，停止后台轮询。")
                controller_state["monitor"] = None
                controller_state["next_poll_at"] = 0.0
                reset_price_monitor_runtime_state()
            return

        if monitor is None:
            monitor = build_price_signal_monitor(config=runtime_config)
            if monitor is None:
                reset_price_monitor_runtime_state()
                return
            controller_state["monitor"] = monitor
            controller_state["next_poll_at"] = 0.0
            if not getattr(monitor, "rules", []):
                logger.info("PriceMonitor 已启用，但当前没有可用点位；后台轮询会等待后续分析结果。")
            logger.info("PriceMonitor 已根据最新运行时配置注册后台轮询。")

        register_price_monitor_runtime(monitor, interval_seconds=interval_seconds, runtime_mode=runtime_mode)

        now = time.time()
        if now < float(controller_state.get("next_poll_at") or 0.0):
            return

        mark_price_monitor_cycle_started()
        try:
            rule_count = refresh_price_signal_monitor(monitor, config=runtime_config)
            triggered = run_event_monitor_once(monitor)
            mark_price_monitor_cycle_finished(rule_count=rule_count, triggered_count=len(triggered))
            if triggered:
                logger.info("[PriceMonitor] 本轮触发 %d 条提醒（有效规则=%d）", len(triggered), rule_count)
        except Exception as exc:
            mark_price_monitor_cycle_failed(str(exc))
            raise
        finally:
            controller_state["next_poll_at"] = time.time() + interval_seconds

    return {
        "task": price_monitor_task,
        "interval_seconds": 30,
        "run_immediately": True,
        "name": "price_monitor",
    }


def main() -> int:
    """
    主入口函数

    Returns:
        退出码（0 表示成功）
    """
    # 解析命令行参数
    args = parse_arguments()

    # 在配置加载前先初始化 bootstrap 日志，确保早期失败也能落盘
    try:
        _setup_bootstrap_logging(debug=args.debug)
    except Exception as exc:
        logging.basicConfig(
            level=logging.DEBUG if getattr(args, "debug", False) else logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            stream=sys.stderr,
        )
        logger.warning("Bootstrap 日志初始化失败，已回退到 stderr: %s", exc)

    # 加载配置（在 bootstrap logging 之后执行，确保异常有日志）
    try:
        config = get_config()
    except Exception as exc:
        logger.exception("加载配置失败: %s", exc)
        return 1

    # 配置日志（输出到控制台和文件）
    try:
        setup_logging(log_prefix="stock_analysis", debug=args.debug, log_dir=config.log_dir)
    except Exception as exc:
        logger.exception("切换到配置日志目录失败: %s", exc)
        return 1

    logger.info("=" * 60)
    logger.info("A股自选股智能分析系统 启动")
    logger.info(f"运行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 60)

    # 验证配置
    warnings = config.validate()
    for warning in warnings:
        logger.warning(warning)

    # 解析股票列表（统一为大写 Issue #355）
    stock_codes = None
    if args.stocks:
        stock_codes = [canonical_stock_code(c) for c in args.stocks.split(',') if (c or "").strip()]
        logger.info(f"使用命令行指定的股票列表: {stock_codes}")

    # === 处理 --webui / --webui-only 参数，映射到 --serve / --serve-only ===
    if args.webui:
        args.serve = True
    if args.webui_only:
        args.serve_only = True

    # 兼容旧版 WEBUI_ENABLED 环境变量
    if config.webui_enabled and not (args.serve or args.serve_only):
        args.serve = True

    # === 启动 Web 服务 (如果启用) ===
    start_serve = (args.serve or args.serve_only) and os.getenv("GITHUB_ACTIONS") != "true"

    # 兼容旧版 WEBUI_HOST/WEBUI_PORT：如果用户未通过 --host/--port 指定，则使用旧变量
    if start_serve:
        if args.host == '0.0.0.0' and os.getenv('WEBUI_HOST'):
            args.host = os.getenv('WEBUI_HOST')
        if args.port == 8000 and os.getenv('WEBUI_PORT'):
            args.port = int(os.getenv('WEBUI_PORT'))

    api_server_handle: Optional[BackgroundApiServer] = None
    bot_stop_callbacks: List[Callable[[], None]] = []

    try:
        if start_serve:
            if not prepare_webui_frontend_assets():
                logger.warning("前端静态资源未就绪，继续启动 FastAPI 服务（Web 页面可能不可用）")
            try:
                api_server_handle = start_api_server(host=args.host, port=args.port, config=config)
            except Exception as e:
                logger.error(f"启动 FastAPI 服务失败: {e}")

        if api_server_handle is not None:
            bot_stop_callbacks = start_bot_stream_clients(config)

        # === 仅 Web 服务模式：不自动执行分析 ===
        if args.serve_only:
            logger.info("模式: 仅 Web 服务")
            logger.info(f"Web 服务运行中: http://{args.host}:{args.port}")
            logger.info("通过 /api/v1/analysis/analyze 接口触发分析")
            logger.info(f"API 文档: http://{args.host}:{args.port}/docs")
            logger.info("按 Ctrl+C 退出...")
            _wait_until_interrupted()
            return 0

        # 模式0: 回测
        if getattr(args, 'backtest', False):
            logger.info("模式: 回测")
            from src.services.backtest_service import BacktestService

            service = BacktestService()
            stats = service.run_backtest(
                code=getattr(args, 'backtest_code', None),
                force=getattr(args, 'backtest_force', False),
                eval_window_days=getattr(args, 'backtest_days', None),
            )
            logger.info(
                f"回测完成: processed={stats.get('processed')} saved={stats.get('saved')} "
                f"completed={stats.get('completed')} insufficient={stats.get('insufficient')} errors={stats.get('errors')}"
            )
            return 0

        # 模式1: 仅大盘复盘
        if args.market_review:
            # Issue #373: Trading day check for market-review-only mode.
            # Do NOT use _compute_trading_day_filter here: that helper checks
            # config.market_review_enabled, which would wrongly block an
            # explicit --market-review invocation when the flag is disabled.
            effective_region = None
            if not getattr(args, 'force_run', False) and getattr(config, 'trading_day_check_enabled', True):
                from src.core.trading_calendar import get_open_markets_today, compute_effective_region as _compute_region
                open_markets = get_open_markets_today()
                effective_region = _compute_region(
                    getattr(config, 'market_review_region', 'cn') or 'cn', open_markets
                )
                if effective_region == '':
                    logger.info("今日大盘复盘相关市场均为非交易日，跳过执行。可使用 --force-run 强制执行。")
                    return 0

            logger.info("模式: 仅大盘复盘")
            market_runtime = build_market_review_runtime(config=config)

            market_review_module.run_market_review(
                notifier=market_runtime.notifier,
                analyzer=market_runtime.analyzer,
                search_service=market_runtime.search_service,
                send_notification=not args.no_notify,
                override_region=effective_region,
                config=config,
            )
            return 0

        # 模式2: 仅后台价格监控
        if getattr(args, 'price_monitor_only', False):
            logger.info("模式: 仅后台价格监控")
            background_task = _build_price_monitor_background_task(config, runtime_mode="price_monitor_only")
            if background_task is None:
                logger.error("价格监控未启用或初始化失败，请先设置 PRICE_MONITOR_ENABLED=true。")
                return 1

            from src.scheduler import Scheduler

            scheduler = Scheduler(schedule_time=config.schedule_time)
            scheduler.add_background_task(
                task=background_task["task"],
                interval_seconds=background_task["interval_seconds"],
                run_immediately=background_task.get("run_immediately", False),
                name=background_task.get("name"),
            )
            scheduler.run()
            return 0

        # 模式3: 定时任务模式
        if args.schedule or config.schedule_enabled:
            logger.info("模式: 定时任务")
            logger.info(f"每日执行时间: {config.schedule_time}")

            # Determine whether to run immediately:
            # Command line arg --no-run-immediately overrides config if present.
            # Otherwise use config (defaults to True).
            should_run_immediately = config.schedule_run_immediately
            if getattr(args, 'no_run_immediately', False):
                should_run_immediately = False

            logger.info(f"启动时立即执行: {should_run_immediately}")

            from src.scheduler import run_with_schedule
            scheduled_stock_codes = _resolve_scheduled_stock_codes(stock_codes)
            schedule_time_provider = _build_schedule_time_provider(config.schedule_time)

            def scheduled_task():
                runtime_config = _reload_runtime_config()
                run_full_analysis(runtime_config, args, scheduled_stock_codes)

            background_tasks = []
            background_tasks.append(
                _build_runtime_configurable_price_monitor_background_task(
                    config,
                    runtime_mode="schedule",
                )
            )

            if getattr(config, 'agent_event_monitor_enabled', False):
                from src.agent.events import build_event_monitor_from_config, run_event_monitor_once

                monitor = build_event_monitor_from_config(config)
                if monitor is not None:
                    interval_minutes = max(1, getattr(config, 'agent_event_monitor_interval_minutes', 5))

                    def event_monitor_task():
                        triggered = run_event_monitor_once(monitor)
                        if triggered:
                            logger.info("[EventMonitor] 本轮触发 %d 条提醒", len(triggered))

                    background_tasks.append({
                        "task": event_monitor_task,
                        "interval_seconds": interval_minutes * 60,
                        "run_immediately": True,
                        "name": "agent_event_monitor",
                    })
                else:
                    logger.info("EventMonitor 已启用，但未加载到有效规则，跳过后台提醒任务")

            run_with_schedule(
                task=scheduled_task,
                schedule_time=config.schedule_time,
                run_immediately=should_run_immediately,
                background_tasks=background_tasks,
                schedule_time_provider=schedule_time_provider,
            )
            return 0

        # 模式4: 正常单次运行
        if config.run_immediately:
            run_full_analysis(config, args, stock_codes)
        else:
            logger.info("配置为不立即运行分析 (RUN_IMMEDIATELY=false)")

        logger.info("\n程序执行完成")

        # 如果启用了服务且是非定时任务模式，保持程序运行
        keep_running = start_serve and not (args.schedule or config.schedule_enabled)
        if keep_running:
            logger.info("API 服务运行中 (按 Ctrl+C 退出)...")
            _wait_until_interrupted()

        return 0

    except KeyboardInterrupt:
        logger.info("\n用户中断，程序退出")
        return 130

    except Exception as e:
        logger.exception(f"程序执行失败: {e}")
        return 1

    finally:
        stop_bot_stream_clients(bot_stop_callbacks)
        if api_server_handle is not None:
            api_server_handle.stop()
        try:
            from src.services.task_queue import shutdown_task_queue_if_initialized

            shutdown_task_queue_if_initialized(wait=False, cancel_futures=True)
        except Exception as exc:
            logger.warning("停止任务队列失败: %s", exc)


if __name__ == "__main__":
    sys.exit(main())
