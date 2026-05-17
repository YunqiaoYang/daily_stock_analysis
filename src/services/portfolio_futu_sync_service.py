# -*- coding: utf-8 -*-
"""Futu OpenD to portfolio seed-sync service."""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from data_provider.base import canonical_stock_code
from data_provider.futu_fetcher import (
    FUTU_AVAILABLE,
    FutuDeal,
    FutuPosition,
    get_futu_fetcher,
)
from src.config import get_config
from src.repositories.portfolio_repo import PortfolioRepository
from src.services.portfolio_service import PortfolioConflictError, PortfolioService
from src.storage import DatabaseManager, PortfolioCashLedger, PortfolioCorporateAction, PortfolioTrade

logger = logging.getLogger(__name__)

FUTU_SYNC_NOTE_PREFIX = "futu_sync_seed"
FUTU_SYNC_TRADE_NOTE_PREFIX = f"{FUTU_SYNC_NOTE_PREFIX}:position"
FUTU_SYNC_CASH_NOTE = f"{FUTU_SYNC_NOTE_PREFIX}:cash"
FUTU_SYNC_TRADE_UID_PREFIX = f"{FUTU_SYNC_NOTE_PREFIX}:trade"
FUTU_SYNC_QUOTE_SOURCE = "futu-sync"

# Real historical deals from Futu (history_deal_list_query) sit in
# portfolio_trades alongside the seed snapshots. They are namespaced so
# replay logic can tell them apart from seed pseudo-trades.
FUTU_REAL_DEAL_UID_PREFIX = "futu_real:deal"
FUTU_REAL_DEAL_NOTE_PREFIX = "futu_real_deal"

EPS = 1e-8


# P0-4 (M6) — Account-scoped trade_uid builders.
# Embedding ``account_id`` in the uid is *defence in depth*: the table
# already has a ``UNIQUE(account_id, trade_uid)`` constraint so two
# different accounts CAN technically share the same uid, but co-locating
# the account number in the uid string makes operational mistakes (a
# cross-account cleanup script, a manual SQL delete) much harder to
# trigger. The legacy uid shape (without account id) is still recognised
# by ``_is_seed_trade`` / ``_is_real_deal_trade`` so existing rows do
# not need to be migrated before this code lands.
def make_seed_trade_uid(*, account_id: int, market: str, symbol: str) -> str:
    return f"{FUTU_SYNC_TRADE_UID_PREFIX}:{account_id}:{market}:{symbol}"


def make_real_deal_trade_uid(*, account_id: int, deal_id: str) -> str:
    return f"{FUTU_REAL_DEAL_UID_PREFIX}:{account_id}:{deal_id}"


class PortfolioFutuSyncService:
    """Sync current Futu account state into the existing portfolio ledger."""

    def __init__(
        self,
        *,
        portfolio_service: Optional[PortfolioService] = None,
        repo: Optional[PortfolioRepository] = None,
        db: Optional[DatabaseManager] = None,
    ) -> None:
        self.portfolio_service = portfolio_service or PortfolioService()
        self.repo = repo or PortfolioRepository()
        self.db = db or DatabaseManager.get_instance()

    def sync_account(
        self,
        *,
        account_id: int,
        as_of: Optional[date] = None,
    ) -> Dict[str, Any]:
        as_of_date = as_of or date.today()
        self._validate_as_of_date(as_of=as_of, as_of_date=as_of_date)
        account = self.repo.get_account(account_id, include_inactive=False)
        if account is None:
            raise ValueError(f"Active account not found: {account_id}")

        positions, account_info = self._load_futu_snapshot()
        if account_info is None and not positions:
            raise ValueError("无法读取 Futu 账户数据，请确认 OpenD 已启动且交易密码配置正确。")

        warnings: List[str] = []
        skipped_positions = 0
        saved_quote_count = 0
        pending_quotes: List[Tuple[str, float, float]] = []
        seed_cash_by_currency: Dict[str, float] = {}

        with self.repo.portfolio_write_session() as session:
            account_row = self.repo.get_account_in_session(
                session=session,
                account_id=account_id,
                include_inactive=False,
            )
            if account_row is None:
                raise ValueError(f"Active account not found: {account_id}")

            self._ensure_account_is_seed_managed(session=session, account_id=account_id)
            removed_trade_count, removed_cash_count = self._clear_existing_seed_events(
                session=session,
                account_id=account_id,
            )

            seed_trade_count = 0
            for position in positions:
                normalized = self._normalize_position(position)
                if normalized is None:
                    skipped_positions += 1
                    warning = self._build_skip_warning(position)
                    if warning:
                        warnings.append(warning)
                    continue

                symbol, market, currency, trade_price, quote_price = normalized
                self.repo.add_trade_in_session(
                    session=session,
                    account_id=account_id,
                    trade_uid=make_seed_trade_uid(
                        account_id=account_id,
                        market=market,
                        symbol=symbol,
                    ),
                    symbol=symbol,
                    market=market,
                    currency=currency,
                    trade_date=as_of_date,
                    side="buy",
                    quantity=float(position.qty),
                    price=trade_price,
                    fee=0.0,
                    tax=0.0,
                    note=f"{FUTU_SYNC_TRADE_NOTE_PREFIX}:{position.code}",
                    dedup_hash=None,
                )
                seed_trade_count += 1
                seed_cash_by_currency[currency] = seed_cash_by_currency.get(currency, 0.0) + (
                    trade_price * float(position.qty)
                )
                pending_quotes.append((symbol, quote_price, float(position.qty)))

            cash_amount = 0.0
            cash_currency = self._normalize_currency(account_row.base_currency)
            cash_items: List[Dict[str, float | str]] = []
            if account_info:
                cash_items = self._normalize_cash_items(
                    account_info=account_info,
                    fallback_currency=account_row.base_currency,
                )
                if len(cash_items) == 1:
                    cash_amount = float(cash_items[0].get("cash", 0.0) or 0.0)
                    cash_currency = self._normalize_currency(str(cash_items[0].get("currency") or account_row.base_currency))
                elif cash_items:
                    cash_currency = self._normalize_currency(
                        str(account_info.get("summary_currency") or account_row.base_currency)
                    )
                for cash_item in cash_items:
                    item_currency = self._normalize_currency(str(cash_item.get("currency") or account_row.base_currency))
                    item_cash = float(cash_item.get("cash", 0.0) or 0.0)
                    seed_cash_by_currency[item_currency] = seed_cash_by_currency.get(item_currency, 0.0) + item_cash

            cash_direction = self._derive_cash_direction(cash_items)
            cash_entry_count = 0
            for entry_currency, entry_amount in sorted(seed_cash_by_currency.items()):
                if abs(entry_amount) <= EPS:
                    continue
                self.repo.add_cash_ledger_in_session(
                    session=session,
                    account_id=account_id,
                    event_date=as_of_date,
                    direction="in" if entry_amount >= 0 else "out",
                    amount=abs(entry_amount),
                    currency=entry_currency,
                    note=FUTU_SYNC_CASH_NOTE,
                )
                cash_entry_count += 1

        for symbol, quote_price, quantity in pending_quotes:
            try:
                saved_quote_count += self._save_quote_snapshot(
                    symbol=symbol,
                    quote_price=quote_price,
                    quantity=quantity,
                    as_of_date=as_of_date,
                )
            except Exception as exc:
                logger.warning("保存 Futu 同步报价失败 [%s]: %s", symbol, exc, exc_info=True)
                warnings.append(f"同步成功，但报价缓存写入失败：{symbol}")

        total_assets = None
        market_val = None
        if account_info is not None:
            raw_total_assets = account_info.get("total_assets")
            raw_market_val = account_info.get("market_val")
            if raw_total_assets is not None:
                total_assets = float(raw_total_assets)
            if raw_market_val is not None:
                market_val = float(raw_market_val)

        sync_message = f"已从 Futu 同步 {seed_trade_count} 个持仓"
        if cash_direction is not None:
            sync_message += f" 和 {cash_entry_count} 条现金分录（实际现金为 {cash_direction}）"
        if warnings:
            sync_message += f"，另有 {len(warnings)} 条提示"

        return {
            "account_id": account_id,
            "as_of": as_of_date.isoformat(),
            "connected": True,
            "positions_count": len(positions),
            "seed_trade_count": seed_trade_count,
            "removed_trade_count": removed_trade_count,
            "removed_cash_count": removed_cash_count,
            "cash_amount": round(cash_amount, 6),
            "cash_currency": cash_currency,
            "cash_direction": cash_direction,
            "cash_entry_count": cash_entry_count,
            "summary_currency": account_info.get("summary_currency") if account_info else None,
            "cash_items": cash_items,
            "quotes_updated_count": saved_quote_count,
            "skipped_positions": skipped_positions,
            "total_assets": round(total_assets, 6) if total_assets is not None else None,
            "market_val": round(market_val, 6) if market_val is not None else None,
            "warnings": warnings,
            "message": sync_message,
        }

    def backfill_trades(
        self,
        *,
        account_id: int,
        start: date,
        end: date,
    ) -> Dict[str, Any]:
        """Pull Futu real history_deals into portfolio_trades, deduped by deal_id.

        Unlike ``sync_account`` (which rewrites a "seed buy" snapshot every
        call), this path is append-only and idempotent: each Futu deal_id maps
        to exactly one PortfolioTrade row keyed by
        ``futu_real:deal:<deal_id>``. Replays performed by
        ``PortfolioService._build_positions`` already treat real deals as
        authoritative when both flavours coexist for the same symbol.

        Returns a small summary so the caller (script / API) can log the
        outcome without re-reading the table.
        """
        if start > end:
            raise ValueError(f"backfill_trades: start {start} > end {end}")
        account = self.repo.get_account(account_id, include_inactive=False)
        if account is None:
            raise ValueError(f"Active account not found: {account_id}")

        deals = self._load_futu_history_deals(start=start, end=end)

        inserted = 0
        duplicates = 0
        skipped = 0
        warnings: List[str] = []

        with self.repo.portfolio_write_session() as session:
            for deal in deals:
                normalized = self._normalize_history_deal(deal)
                if normalized is None:
                    skipped += 1
                    warnings.append(
                        f"跳过暂不支持的成交：deal_id={deal.deal_id} code={deal.code}"
                    )
                    continue
                symbol, market, currency, side, qty, price, trade_date = normalized
                trade_uid = make_real_deal_trade_uid(
                    account_id=account_id,
                    deal_id=deal.deal_id,
                )
                if self.repo.has_trade_uid_in_session(
                    session=session, account_id=account_id, trade_uid=trade_uid
                ):
                    duplicates += 1
                    continue
                self.repo.add_trade_in_session(
                    session=session,
                    account_id=account_id,
                    trade_uid=trade_uid,
                    symbol=symbol,
                    market=market,
                    currency=currency,
                    trade_date=trade_date,
                    side=side,
                    quantity=qty,
                    price=price,
                    fee=0.0,
                    tax=0.0,
                    note=f"{FUTU_REAL_DEAL_NOTE_PREFIX}:{deal.deal_id}",
                    dedup_hash=None,
                )
                inserted += 1

        return {
            "account_id": account_id,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "fetched_count": len(deals),
            "inserted_count": inserted,
            "duplicate_count": duplicates,
            "skipped_count": skipped,
            "warnings": warnings,
        }

    def _load_futu_history_deals(self, *, start: date, end: date) -> List[FutuDeal]:
        if not FUTU_AVAILABLE:
            raise ValueError("futu-api 未安装，无法回填历史成交。")

        config = get_config()
        fetcher = get_futu_fetcher(
            host=getattr(config, "futu_host", None),
            port=getattr(config, "futu_port", None),
            trade_password=getattr(config, "futu_trade_pwd", None),
            market=getattr(config, "futu_market", None),
            trade_env=getattr(config, "futu_trade_env", None),
            security_firm=getattr(config, "futu_security_firm", None),
        )
        if fetcher is None:
            raise ValueError("未能初始化 Futu 连接。")
        try:
            connected = fetcher.connect()
            if not connected:
                raise ValueError("连接 Futu OpenD 失败。")
            return fetcher.get_history_deals(
                start=start.isoformat(),
                end=end.isoformat(),
            )
        finally:
            try:
                fetcher.close()
            except Exception:
                logger.debug("关闭 Futu 连接失败", exc_info=True)

    def _normalize_history_deal(
        self, deal: FutuDeal
    ) -> Optional[Tuple[str, str, str, str, float, float, date]]:
        qty = float(deal.qty or 0.0)
        price = float(deal.price or 0.0)
        if qty <= EPS or price <= EPS:
            return None

        market_prefix = (deal.deal_market or "").upper()
        # Futu code is like "US.AMD" / "HK.00700" / "SH.600519".
        code = (deal.code or "").strip().upper()
        if "." in code:
            simple_code = code.split(".", 1)[1]
        else:
            simple_code = code

        if market_prefix == "HK":
            symbol = canonical_stock_code(f"HK{simple_code.zfill(5)}")
            market = "hk"
            currency = "HKD"
        elif market_prefix == "US":
            symbol = canonical_stock_code(simple_code)
            market = "us"
            currency = "USD"
        elif market_prefix in {"SH", "SZ", "CN"}:
            symbol = canonical_stock_code(simple_code)
            market = "cn"
            currency = "CNY"
        else:
            return None

        side = (deal.trd_side or "").upper()
        if side == "BUY":
            normalized_side = "buy"
        elif side == "SELL":
            normalized_side = "sell"
        else:
            return None

        trade_date = self._parse_deal_date(deal.create_time)
        return symbol, market, currency, normalized_side, qty, price, trade_date

    @staticmethod
    def _parse_deal_date(create_time: str) -> date:
        value = (create_time or "").strip()
        if not value:
            return date.today()
        # Accept both "YYYY-MM-DD HH:MM:SS" and "YYYY-MM-DD".
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return date.today()

    @staticmethod
    def _validate_as_of_date(*, as_of: Optional[date], as_of_date: date) -> None:
        if as_of is None:
            return
        if as_of_date != date.today():
            raise ValueError("Futu 实盘同步仅支持当天日期；如需历史快照，请不要回填旧的 as_of。")

    def _load_futu_snapshot(self) -> Tuple[List[FutuPosition], Optional[Dict[str, Any]]]:
        if not FUTU_AVAILABLE:
            raise ValueError("futu-api 未安装，无法同步 Futu 账户。")

        config = get_config()
        fetcher = get_futu_fetcher(
            host=getattr(config, "futu_host", None),
            port=getattr(config, "futu_port", None),
            trade_password=getattr(config, "futu_trade_pwd", None),
            market=getattr(config, "futu_market", None),
            trade_env=getattr(config, "futu_trade_env", None),
            security_firm=getattr(config, "futu_security_firm", None),
        )
        if fetcher is None:
            raise ValueError("未能初始化 Futu 连接。")

        try:
            connected = fetcher.connect()
            if not connected:
                raise ValueError("连接 Futu OpenD 失败。")
            positions = fetcher.get_positions()
            position_error = getattr(fetcher, "last_positions_error", None)
            if isinstance(position_error, str) and position_error.strip():
                raise ValueError(f"Futu 持仓查询失败：{position_error}")
            account_info = fetcher.get_account_info()
            return positions, account_info
        finally:
            try:
                fetcher.close()
            except Exception:
                logger.debug("关闭 Futu 连接失败", exc_info=True)

    def _ensure_account_is_seed_managed(self, *, session: Any, account_id: int) -> None:
        trades = session.execute(
            select(PortfolioTrade).where(PortfolioTrade.account_id == account_id)
        ).scalars().all()
        cash_rows = session.execute(
            select(PortfolioCashLedger).where(PortfolioCashLedger.account_id == account_id)
        ).scalars().all()
        corp_rows = session.execute(
            select(PortfolioCorporateAction).where(PortfolioCorporateAction.account_id == account_id)
        ).scalars().all()

        # Both seed snapshots and Futu real-deal backfill rows are managed by
        # this service — they may coexist on the same account. Only truly
        # foreign rows (manual CSV imports, hand-entered trades) should block
        # the destructive sync_account flow.
        foreign_trade_count = sum(
            1
            for row in trades
            if not self._is_seed_trade(row) and not self._is_real_deal_trade(row)
        )
        non_seed_cash_count = sum(1 for row in cash_rows if not self._is_seed_cash(row))
        non_seed_corp_count = len(corp_rows)

        if foreign_trade_count or non_seed_cash_count or non_seed_corp_count:
            raise PortfolioConflictError(
                "目标账户已包含手工台账事件，无法直接覆盖同步。"
                "请为 Futu 实盘同步使用专用账户，或先清空该账户下的 trade/cash/corporate action 事件。"
            )

    def _clear_existing_seed_events(self, *, session: Any, account_id: int) -> Tuple[int, int]:
        trades = session.execute(
            select(PortfolioTrade).where(PortfolioTrade.account_id == account_id)
        ).scalars().all()
        cash_rows = session.execute(
            select(PortfolioCashLedger).where(PortfolioCashLedger.account_id == account_id)
        ).scalars().all()

        removed_trade_count = 0
        removed_cash_count = 0
        for row in trades:
            # Wipe seed-snapshot trades only; real-deal rows survive each
            # sync pass so the trade history accumulates idempotently.
            if not self._is_seed_trade(row):
                continue
            if self.repo.delete_trade_in_session(session=session, trade_id=int(row.id)):
                removed_trade_count += 1
        for row in cash_rows:
            if not self._is_seed_cash(row):
                continue
            if self.repo.delete_cash_ledger_in_session(session=session, entry_id=int(row.id)):
                removed_cash_count += 1
        return removed_trade_count, removed_cash_count

    @staticmethod
    def _is_seed_trade(row: PortfolioTrade) -> bool:
        note = str(getattr(row, "note", "") or "")
        trade_uid = str(getattr(row, "trade_uid", "") or "")
        return note.startswith(FUTU_SYNC_TRADE_NOTE_PREFIX) or trade_uid.startswith(FUTU_SYNC_TRADE_UID_PREFIX)

    @staticmethod
    def _is_real_deal_trade(row: PortfolioTrade) -> bool:
        note = str(getattr(row, "note", "") or "")
        trade_uid = str(getattr(row, "trade_uid", "") or "")
        return note.startswith(FUTU_REAL_DEAL_NOTE_PREFIX) or trade_uid.startswith(FUTU_REAL_DEAL_UID_PREFIX)

    @staticmethod
    def _is_seed_cash(row: PortfolioCashLedger) -> bool:
        note = str(getattr(row, "note", "") or "")
        return note == FUTU_SYNC_CASH_NOTE

    def _normalize_position(
        self,
        position: FutuPosition,
    ) -> Optional[Tuple[str, str, str, float, float]]:
        if float(position.qty or 0.0) <= EPS:
            return None
        if str(position.position_side or "LONG").upper() != "LONG":
            return None

        market_prefix = str(position.market or "").upper()
        simple_code = str(position.simple_code or "").strip().upper()
        if market_prefix == "HK":
            symbol = canonical_stock_code(f"HK{simple_code.zfill(5)}")
            market = "hk"
            currency = "HKD"
        elif market_prefix == "US":
            symbol = canonical_stock_code(simple_code)
            market = "us"
            currency = "USD"
        elif market_prefix in {"SH", "SZ", "CN"}:
            symbol = canonical_stock_code(simple_code)
            market = "cn"
            currency = "CNY"
        else:
            return None

        quote_price = float(position.current_price or 0.0)
        trade_price = float(position.cost_price or 0.0)
        if trade_price <= EPS:
            trade_price = quote_price
        if trade_price <= EPS:
            return None
        if quote_price <= EPS:
            quote_price = trade_price
        return symbol, market, currency, trade_price, quote_price

    def _build_skip_warning(self, position: FutuPosition) -> Optional[str]:
        if float(position.qty or 0.0) <= EPS:
            return None
        if str(position.position_side or "LONG").upper() != "LONG":
            return f"跳过非 LONG 持仓：{position.code}"
        market_prefix = str(position.market or "").upper()
        if market_prefix not in {"HK", "US", "SH", "SZ", "CN"}:
            return f"跳过暂不支持的市场持仓：{position.code}"
        if float(position.cost_price or 0.0) <= EPS and float(position.current_price or 0.0) <= EPS:
            return f"跳过缺少有效价格的持仓：{position.code}"
        return None

    def _save_quote_snapshot(
        self,
        *,
        symbol: str,
        quote_price: float,
        quantity: float,
        as_of_date: date,
    ) -> int:
        if quote_price <= EPS:
            return 0
        self.repo.save_quote_cache(
            symbol=symbol,
            quote_date=as_of_date,
            close=quote_price,
            source=FUTU_SYNC_QUOTE_SOURCE,
        )
        return 1

    def _normalize_cash_items(
        self,
        *,
        account_info: Dict[str, Any],
        fallback_currency: str,
    ) -> List[Dict[str, float | str]]:
        raw_items = list(account_info.get("cash_items") or [])
        if not raw_items:
            raw_items = [
                {
                    "currency": account_info.get("currency") or fallback_currency,
                    "cash": account_info.get("cash", 0.0) or 0.0,
                    "frozen_cash": account_info.get("frozen_cash", 0.0) or 0.0,
                    "avl_withdrawal_cash": account_info.get("avl_withdrawal_cash", 0.0) or 0.0,
                    "power": account_info.get("power", 0.0) or 0.0,
                }
            ]

        grouped: Dict[str, Dict[str, float | str]] = {}
        for raw_item in raw_items:
            currency = self._normalize_currency(str(raw_item.get("currency") or fallback_currency))
            bucket = grouped.setdefault(
                currency,
                {
                    "currency": currency,
                    "cash": 0.0,
                    "frozen_cash": 0.0,
                    "avl_withdrawal_cash": 0.0,
                    "power": 0.0,
                },
            )
            bucket["cash"] = float(bucket["cash"]) + float(raw_item.get("cash", 0.0) or 0.0)
            bucket["frozen_cash"] = float(bucket["frozen_cash"]) + float(raw_item.get("frozen_cash", 0.0) or 0.0)
            bucket["avl_withdrawal_cash"] = float(bucket["avl_withdrawal_cash"]) + float(
                raw_item.get("avl_withdrawal_cash", 0.0) or 0.0
            )
            bucket["power"] = float(bucket["power"]) + float(raw_item.get("power", 0.0) or 0.0)

        return [grouped[currency] for currency in sorted(grouped.keys())]

    @staticmethod
    def _derive_cash_direction(cash_items: List[Dict[str, float | str]]) -> Optional[str]:
        non_zero_values = [
            float(item.get("cash", 0.0) or 0.0)
            for item in cash_items
            if abs(float(item.get("cash", 0.0) or 0.0)) > EPS
        ]
        if not non_zero_values:
            return None
        if all(value >= -EPS for value in non_zero_values):
            return "in"
        if all(value <= EPS for value in non_zero_values):
            return "out"
        return "mixed"

    @staticmethod
    def _normalize_currency(value: str) -> str:
        return (value or "").strip().upper() or "CNY"
