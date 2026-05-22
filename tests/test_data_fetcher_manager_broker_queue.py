# -*- coding: utf-8 -*-
"""Unit tests for DataFetcherManager.get_broker_queue passthrough.

P0 broker-queue wiring (Phase 2): the manager exposes a fail-soft
passthrough to FutuQuoteFetcher.get_broker_queue.

- Path A: a FutuQuoteFetcher is present and returns a dict -> manager returns it.
- Path B: no FutuQuoteFetcher present -> manager returns None (no raise).
- Path C: FutuQuoteFetcher.get_broker_queue raises -> manager returns None (fail-soft).
"""

import importlib.util
import logging
import sys
from unittest.mock import MagicMock

import pytest

if importlib.util.find_spec("json_repair") is None and "json_repair" not in sys.modules:
    sys.modules["json_repair"] = MagicMock()

from data_provider.base import DataFetcherManager


class _DummyFetcher:
    """Minimal fetcher stand-in matching the manager's snapshot contract."""

    def __init__(self, name: str, priority: int, broker_queue=None, error=None):
        self.name = name
        self.priority = priority
        self._broker_queue = broker_queue
        self._error = error

    def get_broker_queue(self, stock_code: str):
        if self._error is not None:
            raise self._error
        return self._broker_queue


def _sample_broker_queue(code: str = "hk00700") -> dict:
    return {
        "code": code,
        "bid_brokers": [{"broker_name": "大行A", "volume": 1000}],
        "ask_brokers": [{"broker_name": "大行B", "volume": 800}],
    }


@pytest.mark.unit
def test_returns_broker_queue_when_futu_fetcher_present():
    """Path A: FutuQuoteFetcher present and returning a dict -> passthrough."""
    expected = _sample_broker_queue()
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher("AkshareFetcher", 0),
            _DummyFetcher("FutuQuoteFetcher", 1, broker_queue=expected),
        ]
    )

    result = manager.get_broker_queue("hk00700")

    assert result is expected


@pytest.mark.unit
def test_returns_none_when_no_futu_fetcher():
    """Path B: no FutuQuoteFetcher present -> None, no raise."""
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher("AkshareFetcher", 0),
            _DummyFetcher("EfinanceFetcher", 1),
        ]
    )

    result = manager.get_broker_queue("hk00700")

    assert result is None


@pytest.mark.unit
def test_returns_none_when_futu_fetcher_raises(caplog):
    """Path C: FutuQuoteFetcher.get_broker_queue raises -> fail-soft None."""
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher(
                "FutuQuoteFetcher",
                0,
                error=RuntimeError("OpenD connection lost"),
            ),
        ]
    )

    with caplog.at_level(logging.WARNING):
        result = manager.get_broker_queue("hk00700")

    assert result is None


@pytest.mark.unit
def test_returns_none_when_futu_fetcher_returns_none():
    """A present FutuQuoteFetcher returning None propagates None (no raise)."""
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher("FutuQuoteFetcher", 0, broker_queue=None),
        ]
    )

    result = manager.get_broker_queue("hk00700")

    assert result is None
