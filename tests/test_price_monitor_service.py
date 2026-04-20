# -*- coding: utf-8 -*-
"""Tests for background price monitor rule generation and runtime syncing."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


class _FakeDB:
    def __init__(self, records_by_code):
        self._records_by_code = records_by_code

    def get_analysis_history(self, code=None, query_id=None, days=30, limit=50, exclude_query_id=None):
        if code is None:
            return []
        return list(self._records_by_code.get(code, []))[:limit]


def _record(*, code: str, current_price: float, sniper_points: dict, created_at: datetime | None = None):
    payload = {
        "code": code,
        "current_price": current_price,
        "dashboard": {
            "battle_plan": {
                "sniper_points": sniper_points,
            }
        },
    }
    return SimpleNamespace(
        id=1,
        query_id=f"query-{code}",
        code=code,
        created_at=created_at or datetime.now(),
        raw_result=json.dumps(payload, ensure_ascii=False),
        ideal_buy=None,
        secondary_buy=None,
        stop_loss=None,
        take_profit=None,
    )


class TestPriceMonitorRuleGeneration(unittest.TestCase):
    def test_builds_buy_stop_take_profit_rules_from_latest_analysis(self):
        from src.services.price_monitor_service import build_price_monitor_rules_from_latest_analysis

        config = SimpleNamespace(
            price_monitor_enabled=True,
            price_monitor_stocks="",
            stock_list=["HK00700"],
            price_monitor_max_analysis_age_hours=24,
        )
        db = _FakeDB({
            "HK00700": [
                _record(
                    code="HK00700",
                    current_price=100.0,
                    sniper_points={
                        "ideal_buy": "95",
                        "stop_loss": "90",
                        "take_profit": "110",
                    },
                )
            ]
        })

        rules = build_price_monitor_rules_from_latest_analysis(config=config, db_manager=db)

        self.assertEqual(len(rules), 3)
        rules_by_point = {rule.metadata["point_key"]: rule for rule in rules}
        self.assertEqual(rules_by_point["ideal_buy"].direction, "below")
        self.assertEqual(rules_by_point["stop_loss"].direction, "below")
        self.assertEqual(rules_by_point["take_profit"].direction, "above")
        self.assertEqual(rules_by_point["take_profit"].metadata["signal_type"], "take_profit")

    def test_breakout_and_pullback_points_keep_expected_directions(self):
        from src.services.price_monitor_service import build_price_monitor_rules_from_latest_analysis

        config = SimpleNamespace(
            price_monitor_enabled=True,
            price_monitor_stocks="AAPL",
            stock_list=[],
            price_monitor_max_analysis_age_hours=24,
        )
        db = _FakeDB({
            "AAPL": [
                _record(
                    code="AAPL",
                    current_price=100.0,
                    sniper_points={
                        "breakout_buy": "105",
                        "pullback_buy": "98",
                        "stop_loss": "94",
                        "take_profit": "112",
                    },
                )
            ]
        })

        rules = build_price_monitor_rules_from_latest_analysis(config=config, db_manager=db)

        self.assertEqual(len(rules), 4)
        rules_by_point = {rule.metadata["point_key"]: rule for rule in rules}
        self.assertEqual(rules_by_point["breakout_buy"].direction, "above")
        self.assertEqual(rules_by_point["pullback_buy"].direction, "below")
        self.assertEqual(rules_by_point["stop_loss"].direction, "below")
        self.assertEqual(rules_by_point["take_profit"].direction, "above")

    def test_skips_stale_analysis_records(self):
        from src.services.price_monitor_service import build_price_monitor_rules_from_latest_analysis

        config = SimpleNamespace(
            price_monitor_enabled=True,
            price_monitor_stocks="TSLA",
            stock_list=[],
            price_monitor_max_analysis_age_hours=6,
        )
        db = _FakeDB({
            "TSLA": [
                _record(
                    code="TSLA",
                    current_price=100.0,
                    sniper_points={"ideal_buy": "95"},
                    created_at=datetime.now() - timedelta(hours=12),
                )
            ]
        })

        rules = build_price_monitor_rules_from_latest_analysis(config=config, db_manager=db)

        self.assertEqual(rules, [])

    def test_get_price_monitor_status_returns_preview_rules_when_runtime_not_registered(self):
        from src.services.price_monitor_service import get_price_monitor_status, reset_price_monitor_runtime_state

        reset_price_monitor_runtime_state()
        config = SimpleNamespace(
            price_monitor_enabled=True,
            schedule_enabled=False,
            price_monitor_stocks="AAPL",
            stock_list=[],
            price_monitor_interval_seconds=60,
            price_monitor_max_analysis_age_hours=24,
        )
        db = _FakeDB({
            "AAPL": [
                _record(
                    code="AAPL",
                    current_price=100.0,
                    sniper_points={
                        "ideal_buy": "95",
                        "take_profit": "110",
                    },
                )
            ]
        })

        status = get_price_monitor_status(config=config, db_manager=db)

        self.assertTrue(status["enabled"])
        self.assertFalse(status["runtime_active"])
        self.assertEqual(status["rule_source"], "preview")
        self.assertEqual(status["monitored_stocks"], ["AAPL"])
        self.assertEqual(status["rule_count"], 2)
        self.assertIn("未运行后台监控任务", status["message"])


class TestEventMonitorRuntimeEnhancements(unittest.IsolatedAsyncioTestCase):
    async def test_check_all_reuses_one_quote_fetch_for_same_stock(self):
        from src.agent.events import EventMonitor, PriceAlert

        monitor = EventMonitor()
        monitor.add_alert(PriceAlert(stock_code="HK00700", direction="above", price=1800.0))
        monitor.add_alert(PriceAlert(stock_code="HK00700", direction="above", price=1790.0))

        quote = SimpleNamespace(price=1810.0)
        with patch("src.agent.events.asyncio.to_thread", new=AsyncMock(return_value=quote)) as to_thread:
            triggered = await monitor.check_all()

        self.assertEqual(len(triggered), 2)
        self.assertEqual(to_thread.await_count, 1)


class TestEventMonitorRuleSync(unittest.TestCase):
    def test_sync_rules_preserves_triggered_status_for_same_signature(self):
        from src.agent.events import AlertStatus, EventMonitor, PriceAlert

        monitor = EventMonitor()
        existing = PriceAlert(stock_code="AAPL", direction="above", price=180.0)
        existing.status = AlertStatus.TRIGGERED
        existing.triggered_at = 123.0
        monitor.add_alert(existing)

        replacement = PriceAlert(stock_code="AAPL", direction="above", price=180.0)
        monitor.sync_rules([replacement])

        self.assertEqual(len(monitor.rules), 1)
        self.assertEqual(monitor.rules[0].status, AlertStatus.TRIGGERED)
        self.assertEqual(monitor.rules[0].triggered_at, 123.0)

    def test_sync_rules_resets_status_for_new_query_id(self):
        from src.agent.events import AlertStatus, EventMonitor, PriceAlert

        monitor = EventMonitor()
        existing = PriceAlert(
            stock_code="AAPL",
            direction="above",
            price=180.0,
            metadata={"source": "latest_analysis", "point_key": "take_profit", "signal_type": "take_profit", "query_id": "old"},
        )
        existing.status = AlertStatus.TRIGGERED
        existing.triggered_at = 123.0
        monitor.add_alert(existing)

        replacement = PriceAlert(
            stock_code="AAPL",
            direction="above",
            price=180.0,
            metadata={"source": "latest_analysis", "point_key": "take_profit", "signal_type": "take_profit", "query_id": "new"},
        )
        monitor.sync_rules([replacement])

        self.assertEqual(len(monitor.rules), 1)
        self.assertEqual(monitor.rules[0].status, AlertStatus.ACTIVE)
        self.assertIsNone(monitor.rules[0].triggered_at)

    def test_get_price_monitor_status_uses_runtime_monitor_snapshot(self):
        from src.agent.events import AlertStatus, EventMonitor, PriceAlert
        from src.services.price_monitor_service import (
            get_price_monitor_status,
            mark_price_monitor_cycle_finished,
            register_price_monitor_runtime,
            reset_price_monitor_runtime_state,
        )

        reset_price_monitor_runtime_state()
        monitor = EventMonitor()
        runtime_rule = PriceAlert(
            stock_code="AAPL",
            direction="above",
            price=180.0,
            metadata={
                "source": "latest_analysis",
                "point_key": "take_profit",
                "signal_type": "take_profit",
                "analysis_time": "2026-04-20T09:30:00",
                "query_id": "query-aapl",
            },
        )
        runtime_rule.status = AlertStatus.TRIGGERED
        monitor.add_alert(runtime_rule)
        register_price_monitor_runtime(monitor, interval_seconds=90, runtime_mode="schedule")
        mark_price_monitor_cycle_finished(rule_count=1, triggered_count=1)

        config = SimpleNamespace(
            price_monitor_enabled=True,
            schedule_enabled=True,
            price_monitor_stocks="AAPL",
            stock_list=[],
            price_monitor_interval_seconds=90,
            price_monitor_max_analysis_age_hours=24,
        )

        status = get_price_monitor_status(config=config)

        self.assertTrue(status["runtime_active"])
        self.assertEqual(status["runtime_mode"], "schedule")
        self.assertEqual(status["rule_source"], "runtime")
        self.assertEqual(status["triggered_rule_count"], 1)
        self.assertEqual(status["last_triggered_count"], 1)
        self.assertEqual(status["rules"][0]["status"], "triggered")
        self.assertEqual(status["rules"][0]["point_key"], "take_profit")

        reset_price_monitor_runtime_state()
