# -*- coding: utf-8 -*-
"""
===================================
持仓跟踪与交易复盘模块
===================================

职责：
1. 持久化保存每次持仓快照（JSON 文件）
2. 对比前后两次持仓，检测变动（新增/清仓/加仓/减仓/价格变化）
3. 按市场（美股/港股）分离持仓并附带货币信息
4. 对变动交易进行评价与复盘
5. 生成变动摘要 Markdown，供 AI 分析和通知使用
"""

import json
import logging
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

# 市场 → 货币映射
MARKET_CURRENCY = {
    "US": "USD",
    "HK": "HKD",
    "SH": "CNY",
    "SZ": "CNY",
    "CN": "CNY",
    "SG": "SGD",
}

# 货币符号
CURRENCY_SYMBOL = {
    "USD": "$",
    "HKD": "HK$",
    "CNY": "¥",
    "SGD": "S$",
}


@dataclass
class PositionSnapshot:
    """单只股票的持仓快照"""
    code: str               # 原始代码（如 US.AAPL, HK.00700）
    simple_code: str        # 简化代码（如 AAPL, 00700）
    stock_name: str         # 股票名称
    market: str             # 市场（US/HK/SH/SZ）
    currency: str           # 货币（USD/HKD/CNY）
    qty: float              # 持仓数量
    cost_price: float       # 成本价
    current_price: float    # 当前价格
    market_val: float       # 市值
    pl_ratio: float         # 盈亏比例（%）
    pl_val: float           # 盈亏金额
    today_pl_val: float     # 今日盈亏
    position_side: str      # 持仓方向

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PositionSnapshot":
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})

    @classmethod
    def from_futu_position(cls, pos) -> "PositionSnapshot":
        """从 FutuPosition 对象创建快照"""
        market = pos.market
        currency = MARKET_CURRENCY.get(market, "USD")
        return cls(
            code=pos.code,
            simple_code=pos.simple_code,
            stock_name=pos.stock_name,
            market=market,
            currency=currency,
            qty=pos.qty,
            cost_price=pos.cost_price,
            current_price=pos.current_price,
            market_val=pos.market_val,
            pl_ratio=pos.pl_ratio,
            pl_val=pos.pl_val,
            today_pl_val=pos.today_pl_val,
            position_side=pos.position_side,
        )


@dataclass
class PositionChange:
    """持仓变动记录"""
    code: str
    simple_code: str
    stock_name: str
    market: str
    currency: str
    change_type: str        # "new" | "closed" | "increased" | "decreased" | "unchanged"
    old_qty: float = 0.0
    new_qty: float = 0.0
    qty_change: float = 0.0
    old_cost_price: float = 0.0
    new_cost_price: float = 0.0
    old_price: float = 0.0  # 上次快照时的现价
    new_price: float = 0.0  # 本次现价
    price_change_pct: float = 0.0  # 快照间价格变动%
    old_pl_ratio: float = 0.0
    new_pl_ratio: float = 0.0
    new_market_val: float = 0.0
    new_pl_val: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PortfolioSnapshotRecord:
    """完整持仓快照记录"""
    timestamp: str                              # ISO 格式时间戳
    positions: List[Dict[str, Any]]             # 所有持仓快照
    summary: Dict[str, Any] = field(default_factory=dict)  # 汇总信息
    changes: Optional[List[Dict[str, Any]]] = None         # 与上次的变动
    trade_review: Optional[str] = None          # AI 交易复盘点评

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PortfolioSnapshotRecord":
        return cls(
            timestamp=data["timestamp"],
            positions=data["positions"],
            summary=data.get("summary", {}),
            changes=data.get("changes"),
            trade_review=data.get("trade_review"),
        )


class PositionTracker:
    """
    持仓跟踪器

    职责：
    1. 将 FutuPosition 列表按市场分组（美股/港股/A股）
    2. 保存持仓快照到 JSON 文件
    3. 与上一次快照对比，检测变动
    4. 生成变动报告 Markdown
    """

    # 持仓历史文件名
    HISTORY_FILE = "position_history.json"
    # 最大保留快照数
    MAX_SNAPSHOTS = 500

    def __init__(self, data_dir: Optional[str] = None):
        """
        Args:
            data_dir: 数据目录（默认 data/）
        """
        if data_dir is None:
            data_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "data"
            )
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._history_path = self._data_dir / self.HISTORY_FILE
        self._history: List[PortfolioSnapshotRecord] = []
        self._load_history()

    # ========== 持久化 ==========

    def _load_history(self) -> None:
        """从文件加载历史记录"""
        if self._history_path.exists():
            try:
                with open(self._history_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self._history = [PortfolioSnapshotRecord.from_dict(r) for r in raw]
                logger.info(f"加载持仓历史记录 {len(self._history)} 条")
            except Exception as e:
                logger.error(f"加载持仓历史失败: {e}")
                self._history = []
        else:
            self._history = []

    def _save_history(self) -> None:
        """保存历史记录到文件"""
        try:
            # 保留最近 MAX_SNAPSHOTS 条
            if len(self._history) > self.MAX_SNAPSHOTS:
                self._history = self._history[-self.MAX_SNAPSHOTS:]
            with open(self._history_path, "w", encoding="utf-8") as f:
                json.dump(
                    [r.to_dict() for r in self._history],
                    f, ensure_ascii=False, indent=2
                )
            logger.info(f"持仓历史已保存，共 {len(self._history)} 条记录")
        except Exception as e:
            logger.error(f"保存持仓历史失败: {e}")

    def get_last_snapshot(self) -> Optional[PortfolioSnapshotRecord]:
        """获取最近一次持仓快照"""
        return self._history[-1] if self._history else None

    def get_history(self, limit: int = 20) -> List[PortfolioSnapshotRecord]:
        """获取最近 N 条历史"""
        return self._history[-limit:]

    # ========== 市场分组 ==========

    @staticmethod
    def classify_market(code: str) -> str:
        """
        判断股票代码属于哪个市场

        - US.xxx → 美股
        - HK.xxx → 港股
        - SH.xxx / SZ.xxx → A股
        """
        parts = code.split(".")
        if len(parts) > 1:
            return parts[0].upper()
        # 无前缀时根据代码特征判断
        if code.isalpha():
            return "US"
        if len(code) == 5 and code.isdigit():
            return "HK"
        return "CN"

    @staticmethod
    def group_by_market(
        positions: List[PositionSnapshot],
    ) -> Dict[str, List[PositionSnapshot]]:
        """
        按市场分组

        Returns:
            {"US": [...], "HK": [...], "CN": [...]}
        """
        groups: Dict[str, List[PositionSnapshot]] = {}
        for pos in positions:
            mkt = pos.market
            # 合并 SH/SZ 为 CN
            if mkt in ("SH", "SZ"):
                mkt = "CN"
            groups.setdefault(mkt, []).append(pos)
        return groups

    # ========== 快照与变动检测 ==========

    def take_snapshot(
        self, futu_positions: list
    ) -> Tuple[List[PositionSnapshot], List[PositionChange]]:
        """
        拍摄当前持仓快照，并与上一次对比

        Args:
            futu_positions: FutuPosition 对象列表

        Returns:
            (当前快照列表, 变动列表)
        """
        # 转换为快照
        current_snapshots = [
            PositionSnapshot.from_futu_position(p) for p in futu_positions
        ]

        # 获取上一次快照
        last_record = self.get_last_snapshot()
        last_positions: Dict[str, Dict[str, Any]] = {}
        if last_record:
            for p in last_record.positions:
                last_positions[p["code"]] = p

        # 对比
        changes = self._detect_changes(current_snapshots, last_positions)

        # 构建汇总
        groups = self.group_by_market(current_snapshots)
        summary = self._build_summary(groups)

        # 保存记录
        record = PortfolioSnapshotRecord(
            timestamp=datetime.now().isoformat(),
            positions=[s.to_dict() for s in current_snapshots],
            summary=summary,
            changes=[c.to_dict() for c in changes] if changes else None,
        )
        self._history.append(record)
        self._save_history()

        return current_snapshots, changes

    def _detect_changes(
        self,
        current: List[PositionSnapshot],
        last_map: Dict[str, Dict[str, Any]],
    ) -> List[PositionChange]:
        """检测持仓变动"""
        changes: List[PositionChange] = []
        current_codes = set()

        for snap in current:
            current_codes.add(snap.code)
            old = last_map.get(snap.code)

            if old is None:
                # 新增持仓
                changes.append(PositionChange(
                    code=snap.code,
                    simple_code=snap.simple_code,
                    stock_name=snap.stock_name,
                    market=snap.market,
                    currency=snap.currency,
                    change_type="new",
                    new_qty=snap.qty,
                    qty_change=snap.qty,
                    new_cost_price=snap.cost_price,
                    new_price=snap.current_price,
                    new_pl_ratio=snap.pl_ratio,
                    new_market_val=snap.market_val,
                    new_pl_val=snap.pl_val,
                ))
            else:
                old_qty = old.get("qty", 0)
                qty_diff = snap.qty - old_qty
                old_price = old.get("current_price", 0)
                price_chg_pct = (
                    (snap.current_price - old_price) / old_price * 100
                    if old_price else 0
                )

                if abs(qty_diff) < 0.01:
                    change_type = "unchanged"
                elif qty_diff > 0:
                    change_type = "increased"
                else:
                    change_type = "decreased"

                if change_type != "unchanged":
                    changes.append(PositionChange(
                        code=snap.code,
                        simple_code=snap.simple_code,
                        stock_name=snap.stock_name,
                        market=snap.market,
                        currency=snap.currency,
                        change_type=change_type,
                        old_qty=old_qty,
                        new_qty=snap.qty,
                        qty_change=qty_diff,
                        old_cost_price=old.get("cost_price", 0),
                        new_cost_price=snap.cost_price,
                        old_price=old_price,
                        new_price=snap.current_price,
                        price_change_pct=price_chg_pct,
                        old_pl_ratio=old.get("pl_ratio", 0),
                        new_pl_ratio=snap.pl_ratio,
                        new_market_val=snap.market_val,
                        new_pl_val=snap.pl_val,
                    ))

        # 检测已清仓的股票
        for code, old in last_map.items():
            if code not in current_codes:
                market = old.get("market", "US")
                currency = old.get("currency", MARKET_CURRENCY.get(market, "USD"))
                changes.append(PositionChange(
                    code=code,
                    simple_code=old.get("simple_code", code),
                    stock_name=old.get("stock_name", code),
                    market=market,
                    currency=currency,
                    change_type="closed",
                    old_qty=old.get("qty", 0),
                    new_qty=0,
                    qty_change=-old.get("qty", 0),
                    old_cost_price=old.get("cost_price", 0),
                    old_price=old.get("current_price", 0),
                    old_pl_ratio=old.get("pl_ratio", 0),
                ))

        return changes

    def _build_summary(
        self, groups: Dict[str, List[PositionSnapshot]]
    ) -> Dict[str, Any]:
        """构建分市场汇总"""
        summary: Dict[str, Any] = {}
        for market, positions in groups.items():
            currency = positions[0].currency if positions else "USD"
            total_val = sum(p.market_val for p in positions)
            total_pl = sum(p.pl_val for p in positions)
            total_today = sum(p.today_pl_val for p in positions)
            total_cost = sum(p.cost_price * p.qty for p in positions)
            overall_return = (total_pl / total_cost * 100) if total_cost > 0 else 0

            summary[market] = {
                "currency": currency,
                "count": len(positions),
                "total_market_val": round(total_val, 2),
                "total_pl": round(total_pl, 2),
                "total_today_pl": round(total_today, 2),
                "overall_return_pct": round(overall_return, 2),
            }
        return summary

    # ========== 更新交易复盘 ==========

    def update_trade_review(self, review: str) -> None:
        """为最近一条快照追加交易复盘点评"""
        if self._history:
            self._history[-1].trade_review = review
            self._save_history()

    # ========== 格式化输出 ==========

    def format_market_positions(
        self,
        snapshots: List[PositionSnapshot],
        target_market: str,
    ) -> str:
        """
        格式化指定市场的持仓 Markdown

        Args:
            snapshots: 所有持仓快照
            target_market: 目标市场（"US" / "HK"）
                - "US"：仅美股持仓
                - "HK"：港股 + A股持仓（共用港股账户视角）

        Returns:
            Markdown 格式的持仓信息
        """
        groups = self.group_by_market(snapshots)

        if target_market == "US":
            positions = groups.get("US", [])
            title = "美股持仓"
            currency = "USD"
            symbol = "$"
        elif target_market == "HK":
            # 港股 + A股合并（因为缺乏A股持仓数据，用港股持仓参考）
            positions = groups.get("HK", []) + groups.get("CN", [])
            title = "港股持仓"
            currency = "HKD"
            symbol = "HK$"
        else:
            positions = groups.get(target_market, [])
            title = f"{target_market}持仓"
            currency = MARKET_CURRENCY.get(target_market, "USD")
            symbol = CURRENCY_SYMBOL.get(currency, "")

        if not positions:
            return f"## 📊 {title}\n\n当前无{title}。\n"

        total_val = sum(p.market_val for p in positions)
        total_pl = sum(p.pl_val for p in positions)
        total_today = sum(p.today_pl_val for p in positions)
        total_cost = sum(p.cost_price * p.qty for p in positions)
        overall_return = (total_pl / total_cost * 100) if total_cost > 0 else 0

        lines = [
            f"## 📊 实盘{title}总览（{currency}）\n",
            f"| 指标 | 数值 |",
            f"|------|------|",
            f"| **总市值** | {symbol}{total_val:,.2f} |",
            f"| **总盈亏** | {'🟢' if total_pl >= 0 else '🔴'}{symbol}{total_pl:,.2f} |",
            f"| **今日盈亏** | {'🟢' if total_today >= 0 else '🔴'}{symbol}{total_today:,.2f} |",
            f"| **持仓数量** | {len(positions)} 只 |",
            f"| **整体收益率** | {overall_return:+.2f}% |",
            f"| **货币单位** | {currency} |",
            "",
            f"## 📋 {title}明细\n",
            f"| 代码 | 名称 | 持仓量 | 成本价({symbol}) | 现价({symbol}) | 盈亏% | 盈亏额({symbol}) | 今日盈亏({symbol}) | 市值({symbol}) | 仓位占比 |",
            f"|------|------|--------|--------|------|-------|--------|---------|------|----------|",
        ]

        for pos in positions:
            pl_emoji = "🟢" if pos.pl_ratio >= 0 else "🔴"
            today_emoji = "🟢" if pos.today_pl_val >= 0 else "🔴"
            weight = (pos.market_val / total_val * 100) if total_val > 0 else 0
            # 如果持仓中混合了不同货币（A股 CNY），标注一下
            cur_note = f"({pos.currency})" if pos.currency != currency else ""
            lines.append(
                f"| {pos.code} | {pos.stock_name}{cur_note} | {pos.qty:.0f} | "
                f"{pos.cost_price:.2f} | {pos.current_price:.2f} | "
                f"{pl_emoji}{pos.pl_ratio:+.2f}% | {pl_emoji}{pos.pl_val:+,.2f} | "
                f"{today_emoji}{pos.today_pl_val:+,.2f} | "
                f"{pos.market_val:,.0f} | {weight:.1f}% |"
            )

        # 风险指标
        lines.append("")
        lines.append(f"## ⚠️ {title}风险指标\n")
        profit_count = sum(1 for p in positions if p.pl_ratio > 0)
        loss_count = sum(1 for p in positions if p.pl_ratio < 0)
        flat_count = sum(1 for p in positions if p.pl_ratio == 0)
        lines.append(f"- **盈亏分布**: {profit_count} 盈 / {loss_count} 亏 / {flat_count} 平")

        if positions:
            max_pos = max(positions, key=lambda p: p.market_val)
            max_weight = (max_pos.market_val / total_val * 100) if total_val > 0 else 0
            lines.append(f"- **最大仓位**: {max_pos.stock_name}({max_pos.code}) 占比 {max_weight:.1f}%")

        loss_positions = [p for p in positions if p.pl_ratio < 0]
        if loss_positions:
            max_loss = min(loss_positions, key=lambda p: p.pl_ratio)
            lines.append(f"- **最大浮亏**: {max_loss.stock_name}({max_loss.code}) {max_loss.pl_ratio:+.2f}%，浮亏 {symbol}{max_loss.pl_val:+,.2f}")

        profit_positions = [p for p in positions if p.pl_ratio > 0]
        if profit_positions:
            max_profit = max(profit_positions, key=lambda p: p.pl_ratio)
            lines.append(f"- **最大浮盈**: {max_profit.stock_name}({max_profit.code}) {max_profit.pl_ratio:+.2f}%，浮盈 {symbol}{max_profit.pl_val:+,.2f}")

        return "\n".join(lines)

    def format_changes_markdown(self, changes: List[PositionChange]) -> str:
        """
        将持仓变动格式化为 Markdown

        Args:
            changes: 变动列表

        Returns:
            Markdown 格式的变动报告
        """
        if not changes:
            return ""

        lines = [
            "## 📝 持仓变动记录\n",
            "> 与上次持仓快照对比，检测到以下变动：\n",
        ]

        # 按变动类型分组
        new_positions = [c for c in changes if c.change_type == "new"]
        closed_positions = [c for c in changes if c.change_type == "closed"]
        increased = [c for c in changes if c.change_type == "increased"]
        decreased = [c for c in changes if c.change_type == "decreased"]

        if new_positions:
            lines.append("### 🆕 新建仓\n")
            for c in new_positions:
                sym = CURRENCY_SYMBOL.get(c.currency, "")
                lines.append(
                    f"- **{c.stock_name}**({c.code}) | 买入 {c.new_qty:.0f} 股 | "
                    f"成本价 {sym}{c.new_cost_price:.2f} | 现价 {sym}{c.new_price:.2f} | "
                    f"当前盈亏 {c.new_pl_ratio:+.2f}%"
                )

        if closed_positions:
            lines.append("\n### ❌ 已清仓\n")
            for c in closed_positions:
                sym = CURRENCY_SYMBOL.get(c.currency, "")
                lines.append(
                    f"- **{c.stock_name}**({c.code}) | 清仓 {abs(c.qty_change):.0f} 股 | "
                    f"成本价 {sym}{c.old_cost_price:.2f} | 上次现价 {sym}{c.old_price:.2f} | "
                    f"上次浮盈亏 {c.old_pl_ratio:+.2f}%"
                )

        if increased:
            lines.append("\n### ⬆️ 加仓\n")
            for c in increased:
                sym = CURRENCY_SYMBOL.get(c.currency, "")
                lines.append(
                    f"- **{c.stock_name}**({c.code}) | 加仓 {c.qty_change:.0f} 股 "
                    f"({c.old_qty:.0f} → {c.new_qty:.0f}) | "
                    f"成本价 {sym}{c.old_cost_price:.2f} → {sym}{c.new_cost_price:.2f} | "
                    f"现价 {sym}{c.new_price:.2f} | "
                    f"盈亏 {c.old_pl_ratio:+.2f}% → {c.new_pl_ratio:+.2f}%"
                )

        if decreased:
            lines.append("\n### ⬇️ 减仓\n")
            for c in decreased:
                sym = CURRENCY_SYMBOL.get(c.currency, "")
                lines.append(
                    f"- **{c.stock_name}**({c.code}) | 减仓 {abs(c.qty_change):.0f} 股 "
                    f"({c.old_qty:.0f} → {c.new_qty:.0f}) | "
                    f"成本价 {sym}{c.old_cost_price:.2f} → {sym}{c.new_cost_price:.2f} | "
                    f"现价 {sym}{c.new_price:.2f} | "
                    f"盈亏 {c.old_pl_ratio:+.2f}% → {c.new_pl_ratio:+.2f}%"
                )

        return "\n".join(lines)

    @staticmethod
    def _code_candidates(code: str) -> set[str]:
        """构建可比对的代码候选集合，兼容市场前缀与港股补零格式。"""
        raw = str(code or "").strip().upper()
        if not raw:
            return set()

        candidates = {raw}
        normalized = normalize_stock_code(raw).upper()
        candidates.add(normalized)

        if "." in raw:
            market, simple = raw.split(".", 1)
            candidates.add(simple)
            if market == "HK" and simple.isdigit():
                candidates.add(simple.zfill(5))
                candidates.add(simple.lstrip("0") or "0")
                candidates.add(f"HK{simple.zfill(5)}")
            elif simple.isdigit():
                candidates.add(simple.lstrip("0") or "0")

        if normalized.startswith("HK") and normalized[2:].isdigit():
            hk_digits = normalized[2:].zfill(5)
            candidates.add(hk_digits)
            candidates.add(hk_digits.lstrip("0") or "0")

        if raw.isdigit():
            candidates.add(raw.lstrip("0") or "0")

        return {candidate for candidate in candidates if candidate}

    @staticmethod
    def _parse_order_timestamp(value: str) -> datetime:
        """解析订单时间，失败时返回最小时间用于排序兜底。"""
        text = str(value or "").strip()
        if not text:
            return datetime.min

        normalized = text.replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
            try:
                return datetime.strptime(normalized, fmt)
            except ValueError:
                continue

        return datetime.min

    def _order_matches_market(self, order_code: str, target_market: str) -> bool:
        """判断订单是否属于目标持仓参考市场。"""
        market = self.classify_market(order_code)
        if market in ("SH", "SZ"):
            market = "CN"
        target = str(target_market or "").upper()
        if target == "HK":
            return market in ("HK", "CN")
        return market == target

    @staticmethod
    def _order_side_label(trd_side: str) -> str:
        """将富途交易方向转成更直观的中文标签。"""
        side = str(trd_side or "").upper()
        if "BUY" in side:
            return "买入"
        if "SELL" in side:
            return "卖出"
        return side or "未知方向"

    def format_recent_orders_markdown(
        self,
        orders: List[Any],
        target_market: str,
        stock_code: str = "",
        max_stock_orders: int = 6,
        max_market_orders: int = 12,
    ) -> str:
        """格式化近期历史成交，供 AI 结合当前技术面进行交易行为分析。"""
        if not orders:
            return ""

        market_orders = []
        related_orders = []
        target_candidates = self._code_candidates(stock_code) if stock_code else set()

        for order in orders:
            dealt_qty = float(getattr(order, "dealt_qty", 0.0) or 0.0)
            if dealt_qty <= 0:
                continue

            order_code = str(getattr(order, "code", "") or "")
            if not self._order_matches_market(order_code, target_market):
                continue

            market_orders.append(order)
            if target_candidates and (self._code_candidates(order_code) & target_candidates):
                related_orders.append(order)

        if not market_orders:
            return ""

        market_orders.sort(
            key=lambda item: self._parse_order_timestamp(
                getattr(item, "updated_time", "") or getattr(item, "create_time", "")
            ),
            reverse=True,
        )
        related_orders.sort(
            key=lambda item: self._parse_order_timestamp(
                getattr(item, "updated_time", "") or getattr(item, "create_time", "")
            ),
            reverse=True,
        )

        market_label = "美股" if str(target_market).upper() == "US" else "港股/A股"
        buy_count = sum(1 for order in market_orders if "BUY" in str(getattr(order, "trd_side", "")).upper())
        sell_count = sum(1 for order in market_orders if "SELL" in str(getattr(order, "trd_side", "")).upper())
        latest_time = getattr(market_orders[0], "updated_time", "") or getattr(market_orders[0], "create_time", "")

        seen_symbols = []
        for order in market_orders:
            symbol = f"{getattr(order, 'stock_name', '')}({getattr(order, 'code', '')})".strip()
            if symbol and symbol not in seen_symbols:
                seen_symbols.append(symbol)
            if len(seen_symbols) >= 5:
                break

        lines = [
            "## 📚 历史交易记录参考\n",
            "> 以下为近期真实成交记录，请结合当前技术位判断你的执行节奏、加减仓习惯与风控偏差。\n",
        ]

        if stock_code:
            lines.append("### 🎯 当前标的近期成交\n")
            if related_orders:
                for order in related_orders[:max_stock_orders]:
                    order_market = self.classify_market(str(getattr(order, "code", "") or ""))
                    if order_market in ("SH", "SZ"):
                        order_market = "CN"
                    currency = MARKET_CURRENCY.get(order_market, MARKET_CURRENCY.get(str(target_market).upper(), "USD"))
                    symbol = CURRENCY_SYMBOL.get(currency, "")
                    timestamp = getattr(order, "updated_time", "") or getattr(order, "create_time", "") or "未知时间"
                    dealt_price = float(getattr(order, "dealt_avg_price", 0.0) or getattr(order, "price", 0.0) or 0.0)
                    lines.append(
                        f"- {timestamp} | {self._order_side_label(getattr(order, 'trd_side', ''))} "
                        f"**{getattr(order, 'stock_name', '') or getattr(order, 'code', '')}**({getattr(order, 'code', '')}) | "
                        f"成交 {float(getattr(order, 'dealt_qty', 0.0) or 0.0):.0f} 股 | "
                        f"均价 {symbol}{dealt_price:.2f} | 状态 {getattr(order, 'order_status', '') or 'UNKNOWN'}"
                    )
            else:
                lines.append("- 最近未检索到当前标的的已成交历史订单。")
            lines.append("")

        lines.extend([
            "### 🧭 同市场近期执行概览\n",
            f"- 参考市场：{market_label}",
            f"- 已成交订单：{len(market_orders)} 笔（展示最近 {min(len(market_orders), max_market_orders)} 笔）",
            f"- 方向分布：买入 {buy_count} 笔 / 卖出 {sell_count} 笔",
        ])
        if seen_symbols:
            lines.append(f"- 涉及标的：{', '.join(seen_symbols)}")
        if latest_time:
            lines.append(f"- 最近成交时间：{latest_time}")

        lines.append("")
        lines.append("### 🕒 同市场最近成交明细\n")
        for order in market_orders[:max_market_orders]:
            order_code = str(getattr(order, "code", "") or "")
            order_market = self.classify_market(order_code)
            if order_market in ("SH", "SZ"):
                order_market = "CN"
            currency = MARKET_CURRENCY.get(order_market, MARKET_CURRENCY.get(str(target_market).upper(), "USD"))
            symbol = CURRENCY_SYMBOL.get(currency, "")
            timestamp = getattr(order, "updated_time", "") or getattr(order, "create_time", "") or "未知时间"
            dealt_price = float(getattr(order, "dealt_avg_price", 0.0) or getattr(order, "price", 0.0) or 0.0)
            dealt_qty = float(getattr(order, "dealt_qty", 0.0) or 0.0)
            lines.append(
                f"- {timestamp} | {self._order_side_label(getattr(order, 'trd_side', ''))} "
                f"**{getattr(order, 'stock_name', '') or order_code}**({order_code}) | "
                f"成交 {dealt_qty:.0f} 股 | 均价 {symbol}{dealt_price:.2f} | "
                f"状态 {getattr(order, 'order_status', '') or 'UNKNOWN'}"
            )

        return "\n".join(lines)

    def format_trade_review_prompt(self, changes: List[PositionChange]) -> str:
        """
        生成交易复盘请求的 Prompt 片段
        供 AI 分析时使用

        Args:
            changes: 变动列表

        Returns:
            Prompt 片段
        """
        if not changes:
            return ""

        lines = [
            "\n---\n",
            "## 🔄 交易复盘请求\n",
            "> 以下是自上次分析以来检测到的持仓变动，请以资深交易员身份进行复盘评价。\n",
            self.format_changes_markdown(changes),
            "",
            "### 📋 复盘要求：",
            "请对以上每笔交易变动进行评价，包括：",
            "1. **操作评价**：该笔交易的时机、价位是否合理？（优秀/良好/一般/较差）",
            "2. **盈亏分析**：如果是清仓，计算最终盈亏；如果是加减仓，分析成本变化的合理性",
            "3. **改进建议**：下次类似情况应该如何优化操作",
            "4. **整体组合影响**：该笔交易对整体持仓组合的影响（集中度、风险分散等）",
            "",
            "请在 JSON 输出中增加 `trade_review` 字段：",
            '```json',
            '"trade_review": {',
            '    "summary": "一句话总结本次交易操作（如：减仓及时锁定利润/追高建仓风险偏大）",',
            '    "trades": [',
            '        {',
            '            "code": "股票代码",',
            '            "action": "新建仓/清仓/加仓/减仓",',
            '            "rating": "优秀/良好/一般/较差",',
            '            "reason": "评价理由",',
            '            "improvement": "改进建议"',
            '        }',
            '    ],',
            '    "portfolio_impact": "对整体组合的影响分析"',
            '}',
            '```',
        ]
        return "\n".join(lines)

    def determine_reference_market(self, stock_code: str) -> str:
        """
        根据股票代码判断应该参考哪个市场的持仓

        规则：
        - 美股代码 → 参考美股持仓("US")
        - A股/港股代码 → 参考港股持仓("HK")

        Args:
            stock_code: 分析系统中的股票代码（如 AAPL, 600519, 00700）

        Returns:
            "US" 或 "HK"
        """
        # 带市场前缀
        if "." in stock_code:
            market = stock_code.split(".")[0].upper()
            if market == "US":
                return "US"
            return "HK"  # HK/SH/SZ 都参考港股持仓

        # 纯字母 → 美股
        if stock_code.isalpha():
            return "US"

        # 5位纯数字（港股）或6位纯数字（A股）→ 参考港股持仓
        return "HK"


def get_position_tracker(data_dir: Optional[str] = None) -> PositionTracker:
    """获取持仓跟踪器实例"""
    return PositionTracker(data_dir=data_dir)
