# -*- coding: utf-8 -*-
"""Unit tests for DataFetcherManager.get_option_iv_pc passthrough.

P1 Futu option IV/PC wiring (data layer): the manager exposes a fail-soft
passthrough to FutuQuoteFetcher.get_index_option_iv_pc.

Mirrors the broker-queue passthrough contract:
- Path A: a FutuQuoteFetcher is present and returns a dict -> manager returns it.
- Path B: no FutuQuoteFetcher present -> manager returns None (no raise).
- Path C: FutuQuoteFetcher.get_index_option_iv_pc raises -> manager returns None.
- Path D: a present FutuQuoteFetcher returning None propagates None (no raise).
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

    def __init__(self, name: str, priority: int, option_iv=None, error=None):
        self.name = name
        self.priority = priority
        self._option_iv = option_iv
        self._error = error

    def get_index_option_iv_pc(self, underlying_code: str):
        if self._error is not None:
            raise self._error
        return self._option_iv


def _sample_option_iv() -> dict:
    return {"atm_iv": 22.5, "put_call_ratio": 1.15}


@pytest.mark.unit
def test_returns_option_iv_when_futu_fetcher_present():
    """Path A: FutuQuoteFetcher present and returning a dict -> passthrough."""
    expected = _sample_option_iv()
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher("AkshareFetcher", 0),
            _DummyFetcher("FutuQuoteFetcher", 1, option_iv=expected),
        ]
    )

    result = manager.get_option_iv_pc("US.SPY")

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

    result = manager.get_option_iv_pc("US.SPY")

    assert result is None


@pytest.mark.unit
def test_returns_none_when_futu_fetcher_raises(caplog):
    """Path C: FutuQuoteFetcher.get_index_option_iv_pc raises -> fail-soft None."""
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
        result = manager.get_option_iv_pc("US.SPY")

    assert result is None


@pytest.mark.unit
def test_returns_none_when_futu_fetcher_returns_none():
    """Path D: a present FutuQuoteFetcher returning None propagates None."""
    manager = DataFetcherManager(
        fetchers=[
            _DummyFetcher("FutuQuoteFetcher", 0, option_iv=None),
        ]
    )

    result = manager.get_option_iv_pc("US.SPY")

    assert result is None
