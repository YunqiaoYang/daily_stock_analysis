# -*- coding: utf-8 -*-
"""
===================================
FutuQuoteFetcher - 富途 OpenD 行情数据源
===================================

基于 futu_assist.md 需求文档设计的「混合数据驱动」系统。

核心逻辑：
1. 港股（全权限）：直接使用 OpenD 实时推送，获取历史 K 线及实时行情
2. 美股（无 L1，仅外部实时报价）：
   - 利用 OpenD 获取历史 K 线（构建指标基准）
   - 结合外部实时报价（YfinanceFetcher）作为触发器
   - 在本地合成实时指标（EMA8/EMA21/RSI）

数据流向（美股）：
  盘前：OpenD get_history_kline → 截止昨收盘的 EMA/RSI 基准值
  盘中：外部源推送实时价格 → 拼接为虚拟今日 K 线 → 实时重算指标

避坑设计：
- 盘中请求历史数据时，自动剔除延迟 15 分钟的当日 K 线
- 港/美分流：港股直接用 subscribe 回调，美股走拼接逻辑
- API 额度：历史数据每天开盘前只调一次，存入内存缓存

继承 BaseFetcher，可被 DataFetcherManager 管理和故障切换。
"""

import logging
import os
import re
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

import pandas as pd

from .base import BaseFetcher, DataFetchError, STANDARD_COLUMNS
from .realtime_types import UnifiedRealtimeQuote, RealtimeSource, safe_float

logger = logging.getLogger(__name__)

# 尝试导入 futu 库
try:
    from futu import (
        OpenQuoteContext,
        RET_OK,
        KLType,
        SubType,
        KL_FIELD,
    )
    FUTU_QUOTE_AVAILABLE = True
except ImportError:
    FUTU_QUOTE_AVAILABLE = False
    logger.debug("futu-api 未安装，FutuQuoteFetcher 不可用")
    # 定义占位常量，避免引用报错
    class KLType:
        K_DAY = 'K_DAY'
    class SubType:
        QUOTE = 'QUOTE'
        BROKER = 'BROKER'
    class KL_FIELD:
        ALL = 'ALL'


def _is_hk_code(stock_code: str) -> bool:
    """判断是否为港股代码（HK开头 + 5位数字）"""
    code = stock_code.strip().upper()
    return bool(re.match(r'^HK\d{5}$', code))


def _is_us_code(stock_code: str) -> bool:
    """判断是否为美股代码（1-5个大写字母）"""
    code = stock_code.strip().upper()
    return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code))


class FutuQuoteFetcher(BaseFetcher):
    """
    富途 OpenD 行情数据源

    角色：高质量历史数据库 + 港股实时行情源
    优先级：按配置动态调整（默认 1，仅在 futu_enabled 时注册）

    能力矩阵：
    ┌────────┬────────────┬────────────┬──────────────┐
    │ 市场   │ 历史K线     │ 实时行情   │ 实时指标合成  │
    ├────────┼────────────┼────────────┼──────────────┤
    │ 港股   │ ✅ 全权限   │ ✅ 实时    │ ✅ 直接计算   │
    │ 美股   │ ✅ 延迟15m  │ ❌→外部源  │ ✅ 拼接计算   │
    │ A股   │ ✅          │ ✅          │ ✅            │
    └────────┴────────────┴────────────┴──────────────┘
    """

    name = "FutuQuoteFetcher"
    priority = int(os.getenv("FUTU_QUOTE_PRIORITY", "1"))

    def __init__(
        self,
        host: str = '127.0.0.1',
        port: int = 11111,
    ):
        """
        初始化富途行情数据源

        Args:
            host: OpenD 主机地址
            port: OpenD 端口
        """
        self.host = host
        self.port = port
        self._quote_ctx: Optional[OpenQuoteContext] = None
        self._connected = False
        # 历史数据缓存 {stock_code: DataFrame}，每日盘前更新
        self._history_cache: Dict[str, pd.DataFrame] = {}
        self._cache_date: Optional[str] = None  # 缓存日期，日期变化时清空

    def _ensure_connected(self) -> bool:
        """确保行情上下文已连接"""
        if not FUTU_QUOTE_AVAILABLE:
            return False

        if self._connected and self._quote_ctx:
            return True

        try:
            self._quote_ctx = OpenQuoteContext(host=self.host, port=self.port)
            self._connected = True
            logger.info(f"[FutuQuote] OpenD 行情连接成功: {self.host}:{self.port}")
            return True
        except Exception as e:
            logger.error(f"[FutuQuote] OpenD 连接失败: {e}")
            self._connected = False
            return False

    def _to_futu_code(self, stock_code: str) -> str:
        """
        转换股票代码为富途格式

        富途格式：
        - 港股：HK.00700
        - 美股：US.AAPL
        - A股沪：SH.600519
        - A股深：SZ.000001

        Args:
            stock_code: 系统内部代码（如 HK00700, AAPL, 600519）

        Returns:
            富途格式代码
        """
        code = stock_code.strip().upper()

        # 美股：纯字母
        if _is_us_code(code):
            return f"US.{code}"

        # 港股：HK + 5 位数字
        if _is_hk_code(code):
            hk_num = code[2:]  # 去掉 HK 前缀
            return f"HK.{hk_num}"

        # 已经是富途格式
        if '.' in code and code.split('.')[0] in ('HK', 'US', 'SH', 'SZ'):
            return code

        # A股：根据代码前缀
        pure_code = code.replace('.SH', '').replace('.SZ', '')
        if pure_code.startswith(('600', '601', '603', '688')):
            return f"SH.{pure_code}"
        elif pure_code.startswith(('000', '002', '300', '301')):
            return f"SZ.{pure_code}"
        else:
            logger.warning(f"[FutuQuote] 无法识别代码 {code} 的市场，默认沪市")
            return f"SH.{pure_code}"

    def _should_refresh_cache(self) -> bool:
        """检查是否需要刷新历史缓存（每日更新一次）"""
        today = datetime.now().strftime('%Y-%m-%d')
        if self._cache_date != today:
            self._cache_date = today
            self._history_cache.clear()
            return True
        return False

    def _strip_today_delayed_bar(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        避坑：盘中请求历史数据时，剔除延迟 15 分钟的当日 K 线

        参考 futu_assist.md 第四部分-避坑指南：
        如果美股尚未收盘，get_history_kline 返回的最后一条数据
        可能是延迟 15 分钟的"当前K线"，必须删除。
        """
        if df.empty:
            return df

        today_str = datetime.now().strftime('%Y-%m-%d')
        # 检查最后一条数据的日期
        last_date = str(df.iloc[-1].get('time_key', ''))[:10]
        if last_date == today_str:
            logger.debug(f"[FutuQuote] 剔除当日延迟 K 线: {last_date}")
            return df.iloc[:-1].copy()
        return df

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 OpenD 获取历史 K 线数据

        港股/美股/A股通用，OpenD 统一提供历史日 K。
        美股数据有 15 分钟延迟，但历史收盘数据是准确的。
        """
        if not self._ensure_connected():
            raise DataFetchError("无法连接到 OpenD，请确保富途牛牛客户端已启动")

        futu_code = self._to_futu_code(stock_code)
        logger.info(f"[FutuQuote] 获取历史 K 线: {futu_code} ({start_date} ~ {end_date})")

        try:
            ret, df, page_req_key = self._quote_ctx.request_history_kline(
                futu_code,
                start=start_date,
                end=end_date,
                ktype=KLType.K_DAY,
                fields=[KL_FIELD.ALL],
                max_count=None,  # 返回全部数据
            )

            if ret != RET_OK:
                raise DataFetchError(f"OpenD 获取 {futu_code} K 线失败: {df}")

            if df.empty:
                raise DataFetchError(f"OpenD 返回空数据: {futu_code}")

            # 避坑：盘中剔除美股当日延迟 K 线
            if _is_us_code(stock_code):
                df = self._strip_today_delayed_bar(df)

            return df

        except DataFetchError:
            raise
        except Exception as e:
            raise DataFetchError(f"OpenD 获取数据异常: {e}") from e

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化 OpenD 返回的 K 线数据

        OpenD 列名映射：
        time_key -> date, open -> open, high -> high, low -> low,
        close -> close, volume -> volume, turnover -> amount,
        change_rate -> pct_chg
        """
        df = df.copy()

        column_mapping = {
            'time_key': 'date',
            'code': 'code',
            'open': 'open',
            'high': 'high',
            'low': 'low',
            'close': 'close',
            'volume': 'volume',
            'turnover': 'amount',
            'change_rate': 'pct_chg',
        }

        df = df.rename(columns=column_mapping)

        # 如果没有 amount 列，用 close * volume 估算
        if 'amount' not in df.columns:
            df['amount'] = df.get('close', 0) * df.get('volume', 0)

        # 如果没有 pct_chg 列，手动计算
        if 'pct_chg' not in df.columns:
            df['pct_chg'] = df['close'].pct_change() * 100
            df['pct_chg'] = df['pct_chg'].fillna(0).round(2)

        # 添加股票代码
        df['code'] = stock_code

        # 只保留标准列
        keep_cols = ['code'] + STANDARD_COLUMNS
        existing_cols = [col for col in keep_cols if col in df.columns]
        df = df[existing_cols]

        return df

    # ============================================
    # 实时行情接口
    # ============================================

    def get_realtime_quote(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取实时行情

        路由逻辑（参考 futu_assist.md 第二部分）：
        - 港股：OpenD 全权限，直接调用 subscribe + get_stock_quote
        - 美股：OpenD 延迟 15 分钟，仅作辅助参考（实时价格由外部源提供）
        - A股：OpenD 提供实时行情

        Args:
            stock_code: 股票代码

        Returns:
            UnifiedRealtimeQuote 对象
        """
        if not self._ensure_connected():
            return None

        futu_code = self._to_futu_code(stock_code)

        # 美股不通过 OpenD 获取实时行情（延迟 15min，不可靠）
        # 由 DataFetcherManager 路由到 YfinanceFetcher
        if _is_us_code(stock_code):
            logger.debug(f"[FutuQuote] 美股 {stock_code} 不使用 OpenD 实时行情（延迟15min）")
            return None

        try:
            # 订阅行情（报价）
            ret, err = self._quote_ctx.subscribe(futu_code, [SubType.QUOTE])
            if ret != RET_OK:
                logger.warning(f"[FutuQuote] 订阅 {futu_code} 失败: {err}")
                return None

            # 获取实时报价
            ret, df = self._quote_ctx.get_stock_quote([futu_code])
            if ret != RET_OK or df.empty:
                logger.warning(f"[FutuQuote] 获取 {futu_code} 报价失败")
                return None

            row = df.iloc[0]

            quote = UnifiedRealtimeQuote(
                code=stock_code,
                name=str(row.get('stock_name', '')),
                source=RealtimeSource.FUTU,
                price=safe_float(row.get('last_price')),
                change_pct=safe_float(row.get('price_spread')),  # 涨跌幅
                change_amount=safe_float(row.get('price_spread')),  # 涨跌额
                volume=int(row.get('volume', 0)) if row.get('volume') else None,
                amount=safe_float(row.get('turnover')),
                volume_ratio=safe_float(row.get('volume_ratio')),
                turnover_rate=safe_float(row.get('turnover_rate')),
                amplitude=safe_float(row.get('amplitude')),
                open_price=safe_float(row.get('open_price')),
                high=safe_float(row.get('high_price')),
                low=safe_float(row.get('low_price')),
                pre_close=safe_float(row.get('prev_close_price')),
                pe_ratio=safe_float(row.get('pe_ratio')),
                pb_ratio=safe_float(row.get('pb_ratio')),
                total_mv=safe_float(row.get('total_market_val')),
                circ_mv=safe_float(row.get('circ_market_val')),
            )

            logger.info(f"[FutuQuote] {stock_code} 实时行情: 价格={quote.price}")
            return quote

        except Exception as e:
            logger.warning(f"[FutuQuote] 获取 {stock_code} 实时行情失败: {e}")
            return None

    # ============================================
    # 混合数据模式：实时指标合成
    # ============================================

    def get_history_base(self, stock_code: str, days: int = 100) -> Optional[pd.DataFrame]:
        """
        获取历史数据基准（用于实时指标合成）

        参考 futu_assist.md 第二部分：
        盘前调用一次，获取过去 N 个交易日 K 线，
        计算截止昨收盘的 EMA/RSI 基准值。

        结果会被缓存，每天只调一次 OpenD API。

        Args:
            stock_code: 股票代码
            days: 历史天数（默认 100 天）

        Returns:
            标准化的历史 DataFrame
        """
        self._should_refresh_cache()

        if stock_code in self._history_cache:
            return self._history_cache[stock_code]

        try:
            df = self.get_daily_data(stock_code, days=days)
            if df is not None and not df.empty:
                self._history_cache[stock_code] = df
                logger.info(f"[FutuQuote] 缓存 {stock_code} 历史数据: {len(df)} 条")
                return df
        except Exception as e:
            logger.warning(f"[FutuQuote] 获取 {stock_code} 历史基准失败: {e}")

        return None

    def calculate_realtime_indicators(
        self,
        stock_code: str,
        current_price: float,
        current_high: Optional[float] = None,
        current_low: Optional[float] = None,
    ) -> Optional[Dict[str, float]]:
        """
        混合数据模式：将外部实时价格拼接到历史数据上，计算动态指标

        参考 futu_assist.md 第二部分-实时指标合成：
        1. 取缓存的历史 K 线
        2. 构建虚拟的今日 K 线（用外部实时价格）
        3. 拼接后重算 EMA8/EMA21/RSI

        Args:
            stock_code: 股票代码
            current_price: 外部实时价格
            current_high: 今日最高价（可选）
            current_low: 今日最低价（可选）

        Returns:
            Dict 包含 EMA8, EMA21, RSI14, 以及策略信号判定
        """
        history_df = self.get_history_base(stock_code)
        if history_df is None or history_df.empty:
            logger.warning(f"[FutuQuote] {stock_code} 无历史基准，无法合成指标")
            return None

        try:
            # 1. 复制历史数据
            temp_df = history_df.copy()

            # 2. 构建虚拟的今日 K 线
            new_row = pd.DataFrame({
                'date': [datetime.now().strftime('%Y-%m-%d')],
                'close': [current_price],
                'open': [current_price],
                'high': [current_high if current_high else current_price],
                'low': [current_low if current_low else current_price],
                'volume': [0],  # 没有实时成交量时设为 0
                'amount': [0],
                'pct_chg': [0],
            })

            # 3. 拼接
            temp_df = pd.concat([temp_df, new_row], ignore_index=True)

            # 4. 计算 EMA
            temp_df['EMA8'] = temp_df['close'].ewm(span=8, adjust=False).mean()
            temp_df['EMA21'] = temp_df['close'].ewm(span=21, adjust=False).mean()

            # 5. 计算 RSI (14 期)
            delta = temp_df['close'].diff()
            gain = delta.where(delta > 0, 0.0)
            loss = (-delta).where(delta < 0, 0.0)
            avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            rs = avg_gain / avg_loss.replace(0, float('inf'))
            temp_df['RSI'] = 100 - (100 / (1 + rs))

            # 6. 取最新值
            latest = temp_df.iloc[-1]
            ema8 = float(latest['EMA8'])
            ema21 = float(latest['EMA21'])
            rsi = float(latest['RSI']) if pd.notna(latest['RSI']) else 50.0

            # 7. 策略信号判定（US Dynamic Momentum）
            is_uptrend = ema8 > ema21
            is_momentum = rsi > 50
            gap_percent = (current_price - ema8) / current_price if current_price > 0 else 0
            is_pullback = abs(gap_percent) < 0.005

            result = {
                'EMA8': round(ema8, 4),
                'EMA21': round(ema21, 4),
                'RSI14': round(rsi, 2),
                'current_price': current_price,
                'is_uptrend': is_uptrend,
                'is_momentum': is_momentum,
                'is_pullback': is_pullback,
                'ema8_gap_pct': round(gap_percent * 100, 3),
                'signal': 'BUY' if (is_uptrend and is_momentum and is_pullback) else 'HOLD',
            }

            logger.debug(
                f"[FutuQuote] {stock_code} 合成指标: "
                f"EMA8={ema8:.2f}, EMA21={ema21:.2f}, RSI={rsi:.1f}, "
                f"信号={result['signal']}"
            )

            return result

        except Exception as e:
            logger.error(f"[FutuQuote] {stock_code} 指标合成失败: {e}")
            return None

    # ============================================
    # 辅助数据接口（延迟数据仍有价值）
    # ============================================

    def get_broker_queue(self, stock_code: str) -> Optional[Dict[str, Any]]:
        """
        获取经纪队列（大行席位分析）

        参考 futu_assist.md 第三部分：
        即使延迟 15 分钟，机构大单通常是持续性的，
        可以分析资金净流入流出趋势。

        Args:
            stock_code: 股票代码

        Returns:
            经纪队列数据
        """
        if not self._ensure_connected():
            return None

        futu_code = self._to_futu_code(stock_code)

        try:
            ret, err = self._quote_ctx.subscribe(futu_code, [SubType.BROKER])
            if ret != RET_OK:
                logger.warning(f"[FutuQuote] 订阅经纪队列失败: {err}")
                return None

            ret, bid_df, ask_df = self._quote_ctx.get_broker_queue(futu_code)
            if ret != RET_OK:
                return None

            return {
                'code': stock_code,
                'bid_brokers': bid_df.to_dict('records') if not bid_df.empty else [],
                'ask_brokers': ask_df.to_dict('records') if not ask_df.empty else [],
            }

        except Exception as e:
            logger.warning(f"[FutuQuote] 获取经纪队列失败: {e}")
            return None

    def get_stock_name(self, stock_code: str) -> Optional[str]:
        """获取股票名称"""
        if not self._ensure_connected():
            return None

        futu_code = self._to_futu_code(stock_code)

        try:
            ret, df = self._quote_ctx.get_stock_basicinfo(
                futu_code.split('.')[0] if '.' in futu_code else 'US',
                code_list=[futu_code]
            )
            if ret == RET_OK and not df.empty:
                return str(df.iloc[0].get('stock_name', ''))
        except Exception as e:
            logger.debug(f"[FutuQuote] 获取 {stock_code} 名称失败: {e}")

        return None

    def close(self):
        """关闭行情连接"""
        if self._quote_ctx:
            try:
                self._quote_ctx.close()
            except Exception:
                pass
            self._quote_ctx = None
            self._connected = False
            logger.info("[FutuQuote] 行情连接已关闭")

    def __del__(self):
        self.close()
