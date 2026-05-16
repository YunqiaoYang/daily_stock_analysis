# -*- coding: utf-8 -*-
"""
===================================
富途牛牛数据获取模块
===================================

职责：
1. 连接本地 OpenD 获取账户数据
2. 获取持仓信息（用于分析自己的持仓股票）
3. 获取历史订单记录
4. 提供实时行情推送（可选）

使用前提：
1. 安装富途牛牛客户端并启动 OpenD
2. 安装 futu-api: pip install futu-api
3. 配置交易密码（环境变量 FUTU_TRADE_PWD）

支持的市场：
- HK: 港股
- US: 美股
- CN: A股（沪深）
- SG: 新加坡
"""

import logging
import os
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)

# 尝试导入 futu 库
try:
    from futu import (
        OpenSecTradeContext,
        OpenQuoteContext,
        TrdMarket,
        TrdEnv,
        SecurityFirm,
        RET_OK,
        TradeOrderHandlerBase,
        ModifyOrderOp,
    )
    FUTU_AVAILABLE = True
except ImportError:
    FUTU_AVAILABLE = False
    logger.warning("futu-api 未安装，富途功能将不可用。安装命令: pip install futu-api")


class FutuMarket(Enum):
    """富途支持的市场类型"""
    HK = "HK"      # 港股
    US = "US"      # 美股
    CN = "CN"      # A股（沪深）
    SG = "SG"      # 新加坡


@dataclass
class FutuPosition:
    """持仓信息"""
    code: str                    # 股票代码（如 HK.00700, US.AAPL, SH.600519）
    stock_name: str              # 股票名称
    qty: float                   # 持仓数量
    can_sell_qty: float          # 可卖数量
    cost_price: float            # 成本价（优先使用平均成本价口径）
    market_val: float            # 市值
    pl_ratio: float              # 盈亏比例（优先使用平均成本价口径）
    pl_val: float                # 未实现盈亏金额
    today_pl_val: float          # 今日盈亏
    current_price: float         # 当前价格
    position_side: str           # 持仓方向（LONG/SHORT）
    
    @property
    def simple_code(self) -> str:
        """获取简化的股票代码（去掉市场前缀）"""
        # HK.00700 -> 00700, US.AAPL -> AAPL, SH.600519 -> 600519
        parts = self.code.split('.')
        return parts[-1] if len(parts) > 1 else self.code
    
    @property
    def market(self) -> str:
        """获取市场类型"""
        parts = self.code.split('.')
        return parts[0] if len(parts) > 1 else "UNKNOWN"
    
    def to_analysis_code(self) -> str:
        """
        转换为分析系统使用的股票代码格式
        
        港股/美股：返回简化代码（00700, AAPL）
        A股：返回6位数字代码（600519, 000001）
        """
        simple = self.simple_code
        market = self.market
        
        # A股处理
        if market in ('SH', 'SZ'):
            # 去掉可能的市场后缀，只保留数字
            return simple
        
        # 港股去掉前导零
        if market == 'HK' and simple.isdigit():
            return simple.lstrip('0') or '0'
        
        return simple


@dataclass
class FutuOrder:
    """订单信息"""
    order_id: str                # 订单ID
    code: str                    # 股票代码
    stock_name: str              # 股票名称
    trd_side: str                # 交易方向（BUY/SELL）
    order_type: str              # 订单类型
    order_status: str            # 订单状态
    qty: float                   # 订单数量
    price: float                 # 订单价格
    dealt_qty: float             # 成交数量
    dealt_avg_price: float       # 成交均价
    create_time: str             # 创建时间
    updated_time: str            # 更新时间


@dataclass
class FutuDeal:
    """历史成交记录（history_deal_list_query 一行）。

    portfolio sync 用 deal_id 做幂等去重，把这些行回写到 portfolio_trades，
    与「持仓快照伪 trade」（futu_sync_seed:trade:...）共存。
    """

    deal_id: str                 # 成交单号，全局唯一
    code: str                    # 富途代码（HK.00700 / US.AMD）
    stock_name: str              # 股票名称
    deal_market: str             # HK / US / SH / SZ / CN
    qty: float                   # 成交数量
    price: float                 # 成交单价
    trd_side: str                # BUY / SELL
    create_time: str             # 成交时间（YYYY-MM-DD HH:MM:SS）


class FutuOrderHandler(TradeOrderHandlerBase if FUTU_AVAILABLE else object):
    """订单状态变动回调处理器"""
    
    def __init__(self, callback=None):
        self.callback = callback
    
    def on_recv_rsp(self, rsp_pb):
        if not FUTU_AVAILABLE:
            return
        ret_code, data, content = super().on_recv_rsp(rsp_pb)
        if ret_code == RET_OK:
            logger.info(f"【订单状态变动】\n{data[['code', 'trd_side', 'qty', 'price', 'order_status']]}")
            if self.callback:
                self.callback(data)
        else:
            logger.error(f"订单回调错误: code={ret_code}, content={content}")


class FutuDataFetcher:
    """
    富途数据获取器
    
    功能：
    1. 获取账户持仓信息
    2. 获取历史/当日订单
    3. 订阅实时订单推送
    
    注意：
    - 需要本地运行 OpenD
    - 部分操作需要解锁交易
    """
    
    def __init__(
        self,
        host: str = '127.0.0.1',
        port: int = 11111,
        trade_password: Optional[str] = None,
        market: FutuMarket = FutuMarket.CN,
        security_firm: Optional[str] = None,
        trade_env: str = "REAL"  # REAL 或 SIMULATE
    ):
        """
        初始化富途数据获取器
        
        Args:
            host: OpenD 主机地址
            port: OpenD 端口
            trade_password: 交易密码（用于解锁交易）
            market: 默认市场
            security_firm: 券商（如 FUTU, FUTUSECURITIES 等）
            trade_env: 交易环境（REAL=真实, SIMULATE=模拟）
        """
        if not FUTU_AVAILABLE:
            raise RuntimeError("futu-api 未安装，请运行: pip install futu-api")
        
        self.host = host
        self.port = port
        self.trade_password = trade_password or os.getenv('FUTU_TRADE_PWD')
        self.market = market
        self.trade_env = TrdEnv.REAL if trade_env == "REAL" else TrdEnv.SIMULATE
        
        # 解析券商
        self.security_firm = None
        if security_firm:
            firm_val = getattr(SecurityFirm, security_firm, None)
            if firm_val is not None:
                self.security_firm = firm_val
            else:
                logger.warning(f"未知券商: {security_firm}，使用默认值")
        
        self._trd_ctx: Optional[OpenSecTradeContext] = None
        self._quote_ctx: Optional[OpenQuoteContext] = None
        self._unlocked = False
        self._real_acc_id: Optional[int] = None  # 真实账户 ID（connect 时自动探测）
        self.last_positions_error: Optional[str] = None
        
        logger.info(f"富途数据获取器初始化: host={host}, port={port}, market={market.value}")
    
    def _get_trd_market(self) -> TrdMarket:
        """根据市场类型获取 TrdMarket 枚举"""
        market_map = {
            FutuMarket.HK: TrdMarket.HK,
            FutuMarket.US: TrdMarket.US,
            FutuMarket.CN: TrdMarket.CN,
            FutuMarket.SG: TrdMarket.SG,
        }
        return market_map.get(self.market, TrdMarket.CN)

    def _ensure_quote_ctx(self) -> bool:
        """Ensure the quote context is available for watchlist queries."""
        if self._quote_ctx is not None:
            return True

        try:
            self._quote_ctx = OpenQuoteContext(host=self.host, port=self.port)
            logger.info("富途行情上下文创建成功")
            return True
        except Exception as e:
            logger.error(f"创建富途行情上下文失败: {e}")
            return False
    
    def connect(self) -> bool:
        """
        连接到 OpenD
        
        使用 TrdMarket.NONE（不过滤市场）创建连接，避免因市场过滤
        导致找不到账户。持仓查询时再按 market 字段过滤。
        
        如果未指定 SecurityFirm，会先探测真实账户的券商信息，
        然后用正确的 SecurityFirm 重新连接（否则 API 只返回模拟账户）。
        
        Returns:
            是否连接成功
        """
        try:
            # 如果未指定券商，先创建一个临时连接探测券商信息
            if not self.security_firm:
                try:
                    probe_ctx = OpenSecTradeContext(
                        filter_trdmarket=TrdMarket.NONE,
                        host=self.host,
                        port=self.port
                    )
                    ret, acc_data = probe_ctx.get_acc_list()
                    if ret == RET_OK and not acc_data.empty:
                        real_accs = acc_data[acc_data['trd_env'] == 'REAL']
                        if not real_accs.empty:
                            firm_str = str(real_accs.iloc[0]['security_firm'])
                            if firm_str and firm_str != 'N/A':
                                firm_val = getattr(SecurityFirm, firm_str, None)
                                if firm_val is not None:
                                    self.security_firm = firm_val
                                    logger.info(f"自动检测券商: {firm_str}")
                                else:
                                    logger.warning(f"未知券商枚举: {firm_str}")
                    probe_ctx.close()
                except Exception as e:
                    logger.warning(f"探测券商信息失败: {e}")
            
            # 使用 TrdMarket.NONE + 正确的 SecurityFirm 创建正式连接
            self._trd_ctx = OpenSecTradeContext(
                filter_trdmarket=TrdMarket.NONE,
                host=self.host,
                port=self.port,
                security_firm=self.security_firm
            )
            
            # 获取真实账户 acc_id
            try:
                ret, acc_data = self._trd_ctx.get_acc_list()
                if ret == RET_OK and not acc_data.empty:
                    real_accs = acc_data[acc_data['trd_env'] == 'REAL']
                    if not real_accs.empty:
                        self._real_acc_id = int(real_accs.iloc[0]['acc_id'])
                        markets = real_accs['trdmarket_auth'].tolist()
                        logger.info(f"找到真实账户: acc_id={self._real_acc_id}, 授权市场: {markets}")
                    else:
                        logger.warning("未找到真实交易账户，仅有模拟账户可用")
                        # 回退到模拟账户
                        sim_accs = acc_data[acc_data['trd_env'] == 'SIMULATE']
                        if not sim_accs.empty:
                            self._real_acc_id = int(sim_accs.iloc[0]['acc_id'])
                            self.trade_env = TrdEnv.SIMULATE
                            logger.info(f"使用模拟账户: acc_id={self._real_acc_id}")
            except Exception as e:
                logger.warning(f"获取账户列表失败: {e}")
            
            logger.info("富途交易上下文创建成功")
            return True
            
        except Exception as e:
            logger.error(f"连接 OpenD 失败: {e}")
            return False
    
    def unlock_trade(self) -> bool:
        """
        解锁交易（获取持仓等操作需要）
        
        Returns:
            是否解锁成功
        """
        if not self._trd_ctx:
            logger.error("未连接到 OpenD，请先调用 connect()")
            return False
        
        if self._unlocked:
            return True
        
        if not self.trade_password:
            logger.error("未配置交易密码 (FUTU_TRADE_PWD)")
            return False
        
        try:
            ret, data = self._trd_ctx.unlock_trade(password=self.trade_password)
            if ret == RET_OK:
                self._unlocked = True
                logger.info("交易解锁成功")
                return True
            else:
                err_msg = str(data)
                logger.error(f"交易解锁失败: {err_msg}")
                if 'disclaimer' in err_msg.lower() or 'agreed' in err_msg.lower():
                    logger.error("请先在富途牛牛客户端中同意 OpenAPI 免责声明，然后重启 OpenD")
                    logger.error(f"详情: {err_msg}")
                elif 'password' in err_msg.lower():
                    logger.error("交易密码错误，请检查 FUTU_TRADE_PWD 配置")
                return False
        except Exception as e:
            logger.error(f"交易解锁异常: {e}")
            return False
    
    def get_positions(self) -> List[FutuPosition]:
        """
        获取当前持仓
        
        Returns:
            持仓列表
        """
        if not self._trd_ctx:
            self.last_positions_error = "未连接到 OpenD"
            logger.error(self.last_positions_error)
            return []
        
        # 需要先解锁
        if not self._unlocked and not self.unlock_trade():
            self.last_positions_error = "交易解锁失败"
            return []

        def _pick_float(row, *keys: str) -> float:
            for key in keys:
                value = row.get(key)
                if value is None or value == '':
                    continue
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
            return 0.0
        
        try:
            self.last_positions_error = None
            # 指定 acc_id 查询持仓，避免 "No one available account"
            query_kwargs = dict(trd_env=self.trade_env)
            if self._real_acc_id and self.trade_env == TrdEnv.REAL:
                query_kwargs['acc_id'] = self._real_acc_id
            ret, data = self._trd_ctx.position_list_query(**query_kwargs)
            if ret != RET_OK:
                self.last_positions_error = str(data)
                logger.error(f"获取持仓失败: {data}")
                return []
            
            positions = []
            for _, row in data.iterrows():
                pos = FutuPosition(
                    code=row.get('code', ''),
                    stock_name=row.get('stock_name', ''),
                    qty=_pick_float(row, 'qty'),
                    can_sell_qty=_pick_float(row, 'can_sell_qty'),
                    cost_price=_pick_float(row, 'average_cost', 'cost_price', 'diluted_cost'),
                    market_val=_pick_float(row, 'market_val'),
                    pl_ratio=_pick_float(row, 'pl_ratio_avg_cost', 'pl_ratio'),
                    pl_val=_pick_float(row, 'unrealized_pl', 'pl_val'),
                    today_pl_val=_pick_float(row, 'today_pl_val'),
                    current_price=_pick_float(row, 'nominal_price'),
                    position_side=row.get('position_side', 'LONG')
                )
                positions.append(pos)
            
            logger.info(f"获取持仓成功，共 {len(positions)} 只股票")
            return positions
            
        except Exception as e:
            self.last_positions_error = str(e)
            logger.error(f"获取持仓异常: {e}")
            return []
    
    def get_position_codes(self) -> List[str]:
        """
        获取持仓股票代码列表（用于分析系统）
        
        Returns:
            股票代码列表（分析系统格式）
        """
        positions = self.get_positions()
        return [pos.to_analysis_code() for pos in positions]

    def get_watchlist_groups(self) -> Optional[List[Dict[str, str]]]:
        """
        获取富途自选股分组列表。

        Returns:
            分组列表，每项包含 group_name 与 group_type
        """
        if not self._ensure_quote_ctx():
            return None

        try:
            ret, data = self._quote_ctx.get_user_security_group()
            if ret != RET_OK:
                logger.error(f"获取富途自选分组失败: {data}")
                return None

            groups: List[Dict[str, str]] = []
            for _, row in data.iterrows():
                group_name = str(row.get('group_name', '') or '').strip()
                if not group_name:
                    continue
                groups.append(
                    {
                        "group_name": group_name,
                        "group_type": str(row.get('group_type', '') or '').strip().upper() or "UNKNOWN",
                    }
                )

            logger.info(f"获取富途自选分组成功，共 {len(groups)} 个")
            return groups
        except Exception as e:
            logger.error(f"获取富途自选分组异常: {e}")
            return None

    def get_watchlist(self, group_name: str) -> Optional[List[Dict[str, Any]]]:
        """
        获取指定富途自选分组下的股票列表。

        Args:
            group_name: 分组名称

        Returns:
            股票列表，每项至少包含 code/name
        """
        group_name = str(group_name or "").strip()
        if not group_name:
            return []

        if not self._ensure_quote_ctx():
            return None

        try:
            ret, data = self._quote_ctx.get_user_security(group_name)
            if ret != RET_OK:
                logger.warning("读取富途自选分组 %s 失败: %s", group_name, data)
                return None

            items: List[Dict[str, Any]] = []
            for _, row in data.iterrows():
                code = str(row.get('code', '') or '').strip()
                if not code:
                    continue
                items.append(
                    {
                        "code": code,
                        "name": str(row.get('name', '') or '').strip() or None,
                    }
                )

            logger.info("读取富途自选分组成功: %s (%d 只)", group_name, len(items))
            return items
        except Exception as e:
            logger.error("读取富途自选分组异常 [%s]: %s", group_name, e)
            return None
    
    def get_orders(
        self,
        status_filter_list: Optional[List[str]] = None
    ) -> List[FutuOrder]:
        """
        获取订单列表
        
        Args:
            status_filter_list: 状态过滤列表（如 ['SUBMITTED', 'FILLED_ALL']）
            
        Returns:
            订单列表
        """
        if not self._trd_ctx:
            logger.error("未连接到 OpenD")
            return []
        
        if not self._unlocked and not self.unlock_trade():
            return []
        
        try:
            query_kwargs = dict(trd_env=self.trade_env)
            if status_filter_list:
                query_kwargs['status_filter_list'] = status_filter_list
            if self._real_acc_id and self.trade_env == TrdEnv.REAL:
                query_kwargs['acc_id'] = self._real_acc_id
            ret, data = self._trd_ctx.order_list_query(**query_kwargs)
            if ret != RET_OK:
                logger.error(f"获取订单失败: {data}")
                return []
            
            orders = []
            for _, row in data.iterrows():
                order = FutuOrder(
                    order_id=str(row.get('order_id', '')),
                    code=row.get('code', ''),
                    stock_name=row.get('stock_name', ''),
                    trd_side=row.get('trd_side', ''),
                    order_type=row.get('order_type', ''),
                    order_status=row.get('order_status', ''),
                    qty=float(row.get('qty', 0)),
                    price=float(row.get('price', 0)),
                    dealt_qty=float(row.get('dealt_qty', 0)),
                    dealt_avg_price=float(row.get('dealt_avg_price', 0)),
                    create_time=row.get('create_time', ''),
                    updated_time=row.get('updated_time', '')
                )
                orders.append(order)
            
            logger.info(f"获取订单成功，共 {len(orders)} 条")
            return orders
            
        except Exception as e:
            logger.error(f"获取订单异常: {e}")
            return []

    def get_history_deals(
        self,
        *,
        start: str,
        end: str,
        code: str = "",
    ) -> List[FutuDeal]:
        """拉取指定日期范围内的历史成交记录。

        Futu SDK 限制 90 天窗口；start/end 用 ``YYYY-MM-DD`` 字符串。
        返回 FutuDeal 列表；任何异常或非 RET_OK 都 fail-soft 返回 []，
        由调用方（同步服务）决定是否记录告警。
        """
        if not self._trd_ctx:
            logger.warning("未连接到 OpenD，跳过历史成交查询")
            return []

        if not self._unlocked and not self.unlock_trade():
            return []

        try:
            kwargs = dict(
                code=code,
                start=start,
                end=end,
                trd_env=self.trade_env,
            )
            if self._real_acc_id and self.trade_env == TrdEnv.REAL:
                kwargs["acc_id"] = self._real_acc_id
            ret, data = self._trd_ctx.history_deal_list_query(**kwargs)
            if ret != RET_OK:
                logger.warning(f"获取历史成交失败 [{start}~{end}]: {data}")
                return []

            # SDK 返回 pandas DataFrame，但避免在 futu_fetcher 模块顶部 import
            # pandas（保持现有依赖面）。empty / iterrows 是 DataFrame 的属性，
            # 用属性检查取代 isinstance。
            iterrows = getattr(data, "iterrows", None)
            if iterrows is None:
                return []
            empty = getattr(data, "empty", False)
            if empty:
                return []

            deals: List[FutuDeal] = []
            for _, row in iterrows():
                try:
                    deals.append(
                        FutuDeal(
                            deal_id=str(row.get("deal_id", "")).strip(),
                            code=str(row.get("code", "")),
                            stock_name=str(row.get("stock_name", "")),
                            deal_market=str(row.get("deal_market", "")).strip().upper(),
                            qty=float(row.get("qty", 0.0) or 0.0),
                            price=float(row.get("price", 0.0) or 0.0),
                            trd_side=str(row.get("trd_side", "")).strip().upper(),
                            create_time=str(row.get("create_time", "")),
                        )
                    )
                except Exception as row_exc:
                    logger.warning(f"跳过格式异常的成交行: {row_exc}")
                    continue

            logger.info(f"获取历史成交成功，共 {len(deals)} 条 [{start}~{end}]")
            return deals
        except Exception as e:
            logger.error(f"获取历史成交异常 [{start}~{end}]: {e}")
            return []

    def get_account_info(self) -> Optional[Dict[str, Any]]:
        """
        获取账户信息
        
        Returns:
            账户信息字典
        """
        if not self._trd_ctx:
            logger.error("未连接到 OpenD")
            return None
        
        if not self._unlocked and not self.unlock_trade():
            return None
        
        try:
            query_kwargs = dict(trd_env=self.trade_env)
            if self._real_acc_id and self.trade_env == TrdEnv.REAL:
                query_kwargs['acc_id'] = self._real_acc_id
            ret, data = self._trd_ctx.accinfo_query(**query_kwargs)
            if ret != RET_OK:
                logger.error(f"获取账户信息失败: {data}")
                return None
            
            if data.empty:
                return None

            def _collapse_metric(values_by_currency: Dict[str, float]) -> Optional[float]:
                cleaned = [
                    float(item or 0.0)
                    for item in values_by_currency.values()
                    if abs(float(item or 0.0)) > 1e-8
                ]
                if not cleaned:
                    return 0.0
                if len(values_by_currency) == 1:
                    return cleaned[0]
                rounded = {round(item, 6) for item in cleaned}
                if len(rounded) == 1:
                    return cleaned[0]
                return None

            cash_map: Dict[str, Dict[str, float]] = {}
            total_assets_by_currency: Dict[str, float] = {}
            market_val_by_currency: Dict[str, float] = {}

            for _, row in data.iterrows():
                currency = str(row.get('currency', '') or '').strip().upper() or 'UNKNOWN'
                bucket = cash_map.setdefault(
                    currency,
                    {
                        'currency': currency,
                        'cash': 0.0,
                        'frozen_cash': 0.0,
                        'avl_withdrawal_cash': 0.0,
                        'power': 0.0,
                    },
                )
                bucket['cash'] += float(row.get('cash', 0) or 0)
                bucket['frozen_cash'] += float(row.get('frozen_cash', 0) or 0)
                bucket['avl_withdrawal_cash'] += float(row.get('avl_withdrawal_cash', 0) or 0)
                bucket['power'] += float(row.get('power', 0) or 0)
                total_assets_by_currency[currency] = float(row.get('total_assets', 0) or 0)
                market_val_by_currency[currency] = float(row.get('market_val', 0) or 0)

            cash_items = sorted(cash_map.values(), key=lambda item: item['currency'])
            summary_currency = cash_items[0]['currency'] if len(cash_items) == 1 else None
            primary_cash = cash_items[0] if len(cash_items) == 1 else None
            return {
                'total_assets': _collapse_metric(total_assets_by_currency),
                'cash': float(primary_cash.get('cash', 0.0)) if primary_cash else 0.0,
                'market_val': _collapse_metric(market_val_by_currency),
                'frozen_cash': float(primary_cash.get('frozen_cash', 0.0)) if primary_cash else 0.0,
                'avl_withdrawal_cash': float(primary_cash.get('avl_withdrawal_cash', 0.0)) if primary_cash else 0.0,
                'currency': summary_currency or 'MULTI',
                'summary_currency': summary_currency,
                'power': float(primary_cash.get('power', 0.0)) if primary_cash else 0.0,  # 购买力
                'cash_items': cash_items,
            }
            
        except Exception as e:
            logger.error(f"获取账户信息异常: {e}")
            return None
    
    def subscribe_order_updates(self, callback=None) -> bool:
        """
        订阅订单状态更新
        
        Args:
            callback: 订单变动回调函数
            
        Returns:
            是否订阅成功
        """
        if not self._trd_ctx:
            logger.error("未连接到 OpenD")
            return False
        
        try:
            handler = FutuOrderHandler(callback=callback)
            self._trd_ctx.set_handler(handler)
            logger.info("订单状态订阅成功")
            return True
        except Exception as e:
            logger.error(f"订阅订单状态失败: {e}")
            return False
    
    def format_positions_for_analysis(self) -> str:
        """
        格式化持仓信息，用于 AI 分析的上下文
        
        Returns:
            格式化的持仓信息字符串
        """
        positions = self.get_positions()
        if not positions:
            return "当前无持仓"
        
        total_pl = 0
        total_market_val = 0
        total_today_pl = 0
        for pos in positions:
            total_pl += pos.pl_val
            total_market_val += pos.market_val
            total_today_pl += pos.today_pl_val
        
        lines = ["## 📊 实盘持仓总览\n"]
        
        # 账户概览
        total_cost = sum(pos.cost_price * pos.qty for pos in positions)
        overall_return = (total_pl / total_cost * 100) if total_cost > 0 else 0
        lines.append(f"| 指标 | 数值 |")
        lines.append(f"|------|------|")
        lines.append(f"| **总市值** | {total_market_val:,.2f} |")
        lines.append(f"| **总盈亏** | {'🟢' if total_pl >= 0 else '🔴'}{total_pl:,.2f} |")
        lines.append(f"| **今日盈亏** | {'🟢' if total_today_pl >= 0 else '🔴'}{total_today_pl:,.2f} |")
        lines.append(f"| **持仓数量** | {len(positions)} 只 |")
        lines.append(f"| **整体收益率** | {overall_return:+.2f}% |")
        lines.append("")
        
        # 逐只持仓明细
        lines.append("## 📋 逐只持仓明细\n")
        lines.append("| 代码 | 名称 | 持仓量 | 成本价 | 现价 | 盈亏% | 盈亏额 | 今日盈亏 | 市值 | 仓位占比 |")
        lines.append("|------|------|--------|--------|------|-------|--------|---------|------|----------|")
        
        for pos in positions:
            pl_emoji = "🟢" if pos.pl_ratio >= 0 else "🔴"
            today_emoji = "🟢" if pos.today_pl_val >= 0 else "🔴"
            weight = (pos.market_val / total_market_val * 100) if total_market_val > 0 else 0
            lines.append(
                f"| {pos.code} | {pos.stock_name} | {pos.qty:.0f} | "
                f"{pos.cost_price:.2f} | {pos.current_price:.2f} | "
                f"{pl_emoji}{pos.pl_ratio:+.2f}% | {pl_emoji}{pos.pl_val:+,.2f} | "
                f"{today_emoji}{pos.today_pl_val:+,.2f} | "
                f"{pos.market_val:,.0f} | {weight:.1f}% |"
            )
        
        # 风险指标
        lines.append("")
        lines.append("## ⚠️ 持仓风险指标\n")
        
        # 盈亏分布
        profit_count = sum(1 for p in positions if p.pl_ratio > 0)
        loss_count = sum(1 for p in positions if p.pl_ratio < 0)
        flat_count = sum(1 for p in positions if p.pl_ratio == 0)
        lines.append(f"- **盈亏分布**: {profit_count} 盈 / {loss_count} 亏 / {flat_count} 平")
        
        # 最大单只仓位
        if positions:
            max_pos = max(positions, key=lambda p: p.market_val)
            max_weight = (max_pos.market_val / total_market_val * 100) if total_market_val > 0 else 0
            lines.append(f"- **最大仓位**: {max_pos.stock_name}({max_pos.code}) 占比 {max_weight:.1f}%")
        
        # 最大浮亏
        loss_positions = [p for p in positions if p.pl_ratio < 0]
        if loss_positions:
            max_loss = min(loss_positions, key=lambda p: p.pl_ratio)
            lines.append(f"- **最大浮亏**: {max_loss.stock_name}({max_loss.code}) {max_loss.pl_ratio:+.2f}%，浮亏 {max_loss.pl_val:+,.2f}")
        
        # 最大浮盈
        profit_positions = [p for p in positions if p.pl_ratio > 0]
        if profit_positions:
            max_profit = max(profit_positions, key=lambda p: p.pl_ratio)
            lines.append(f"- **最大浮盈**: {max_profit.stock_name}({max_profit.code}) {max_profit.pl_ratio:+.2f}%，浮盈 {max_profit.pl_val:+,.2f}")
        
        return "\n".join(lines)
    
    def close(self):
        """关闭连接"""
        if self._trd_ctx:
            self._trd_ctx.close()
            self._trd_ctx = None
            self._unlocked = False
            logger.info("富途连接已关闭")
        
        if self._quote_ctx:
            self._quote_ctx.close()
            self._quote_ctx = None
    
    def __enter__(self):
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


def get_futu_fetcher(
    host: Optional[str] = None,
    port: Optional[int] = None,
    trade_password: Optional[str] = None,
    market: Optional[str] = None,
    trade_env: Optional[str] = None,
    security_firm: Optional[str] = None,
) -> Optional[FutuDataFetcher]:
    """
    获取富途数据获取器实例的便捷函数
    
    Args:
        host: OpenD 主机地址（默认从环境变量读取）
        port: OpenD 端口（默认从环境变量读取）
        trade_password: 交易密码（默认从环境变量读取）
        market: 市场类型（默认从环境变量读取）
        trade_env: 交易环境（默认从环境变量读取）
        security_firm: 券商（默认从环境变量读取）
        
    Returns:
        FutuDataFetcher 实例，如果 futu-api 未安装则返回 None
    """
    if not FUTU_AVAILABLE:
        logger.warning("futu-api 未安装，无法使用富途功能")
        return None
    
    host = host or os.getenv('FUTU_HOST', '127.0.0.1')
    port = port or int(os.getenv('FUTU_PORT', '11111'))
    trade_password = trade_password or os.getenv('FUTU_TRADE_PWD')
    market_str = market or os.getenv('FUTU_MARKET', 'CN')
    trade_env_str = (trade_env or os.getenv('FUTU_TRADE_ENV', 'REAL')).upper()
    security_firm_str = security_firm if security_firm is not None else os.getenv('FUTU_SECURITY_FIRM')
    
    try:
        market_enum = FutuMarket[market_str.upper()]
    except KeyError:
        market_enum = FutuMarket.CN
    
    return FutuDataFetcher(
        host=host,
        port=port,
        trade_password=trade_password,
        market=market_enum,
        security_firm=security_firm_str or None,
        trade_env=trade_env_str,
    )


# 导出
__all__ = [
    'FutuDataFetcher',
    'FutuPosition',
    'FutuOrder',
    'FutuMarket',
    'get_futu_fetcher',
    'FUTU_AVAILABLE',
]
