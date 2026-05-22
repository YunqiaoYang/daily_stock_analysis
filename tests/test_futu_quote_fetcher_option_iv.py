# -*- coding: utf-8 -*-
"""Unit tests for FutuQuoteFetcher.get_index_option_iv_pc (P1 — Futu option IV/PC).

Wires Futu option-chain ATM implied volatility + OI-based put/call ratio into
the data layer so MarketSentimentService can use them as a VIX cross-check and
a replacement for the unreliable yfinance ^PCE feed.

All tests are offline: the futu OpenQuoteContext is mocked with crafted
DataFrames. The fetcher must:
  - return {"atm_iv", "put_call_ratio"} computed from the chain + snapshot
  - tolerate alternate IV / OI column names (snapshot schema undocumented)
  - fail-soft to None when not connected / ret != RET_OK / exception
"""

import importlib.util
import logging
import sys
from unittest.mock import MagicMock

import pandas as pd
import pytest

if importlib.util.find_spec("json_repair") is None and "json_repair" not in sys.modules:
    sys.modules["json_repair"] = MagicMock()

from data_provider.futu_quote_fetcher import FutuQuoteFetcher, _normalize_iv_to_vix_scale

# RET_OK in the real futu lib is 0; the placeholder fallback also resolves to a
# stable sentinel. Import whatever the module resolved so the mock matches.
from data_provider import futu_quote_fetcher as fqf_module

RET_OK = getattr(fqf_module, "RET_OK", 0)
RET_ERROR = -1


# ---------------------------------------------------------------------------
# Crafted fixtures
# ---------------------------------------------------------------------------

def _expiration_df():
    """get_option_expiration_date result: two expiries, nearest first."""
    return pd.DataFrame(
        [
            {"strike_time": "2026-05-29", "option_expiry_date_distance": 7},
            {"strike_time": "2026-06-19", "option_expiry_date_distance": 28},
        ]
    )


def _underlying_snapshot_df(last_price: float = 500.0):
    """get_market_snapshot([underlying]) returns the spot last_price."""
    return pd.DataFrame([{"code": "US.SPY", "last_price": last_price}])


def _chain_df():
    """get_option_chain: two strikes × call/put. ATM should pick strike 500."""
    return pd.DataFrame(
        [
            {"code": "US.SPY260529C490000", "option_type": "CALL", "strike_price": 490.0},
            {"code": "US.SPY260529P490000", "option_type": "PUT", "strike_price": 490.0},
            {"code": "US.SPY260529C500000", "option_type": "CALL", "strike_price": 500.0},
            {"code": "US.SPY260529P500000", "option_type": "PUT", "strike_price": 500.0},
        ]
    )


def _option_snapshot_df(iv_col="option_implied_volatility", oi_col="option_open_interest"):
    """get_market_snapshot([option_codes]): IV (pct) + OI per contract.

    ATM (strike 500) CALL IV = 22.5.
    Put OI total = 300 + 700 = 1000; Call OI total = 200 + 300 = 500.
    Expected put/call ratio = 1000 / 500 = 2.0.
    """
    return pd.DataFrame(
        [
            {"code": "US.SPY260529C490000", iv_col: 30.0, oi_col: 200},
            {"code": "US.SPY260529P490000", iv_col: 28.0, oi_col: 300},
            {"code": "US.SPY260529C500000", iv_col: 22.5, oi_col: 300},
            {"code": "US.SPY260529P500000", iv_col: 24.0, oi_col: 700},
        ]
    )


class _StubQuoteCtx:
    """Mock OpenQuoteContext returning crafted option DataFrames."""

    def __init__(
        self,
        *,
        expiration=None,
        chain=None,
        underlying_snapshot=None,
        option_snapshot=None,
        expiration_ret=RET_OK,
        chain_ret=RET_OK,
        snapshot_ret=RET_OK,
    ):
        self._expiration = expiration if expiration is not None else _expiration_df()
        self._chain = chain if chain is not None else _chain_df()
        self._underlying_snapshot = (
            underlying_snapshot if underlying_snapshot is not None else _underlying_snapshot_df()
        )
        self._option_snapshot = (
            option_snapshot if option_snapshot is not None else _option_snapshot_df()
        )
        self._expiration_ret = expiration_ret
        self._chain_ret = chain_ret
        self._snapshot_ret = snapshot_ret

    def get_option_expiration_date(self, code):
        return self._expiration_ret, self._expiration

    def get_option_chain(self, code, start=None, end=None, **kwargs):
        return self._chain_ret, self._chain

    def get_market_snapshot(self, code_list):
        # First call (single underlying) → spot; subsequent (option codes) → option block.
        if len(code_list) == 1 and not str(code_list[0]).endswith(("C500000", "P500000")):
            # underlying snapshot path
            if str(code_list[0]) in set(self._underlying_snapshot.get("code", [])):
                return self._snapshot_ret, self._underlying_snapshot
        return self._snapshot_ret, self._option_snapshot


def _make_fetcher(stub_ctx):
    fetcher = FutuQuoteFetcher()
    fetcher._quote_ctx = stub_ctx
    fetcher._connected = True
    # _ensure_connected() returns False when futu-api is not installed (CI / this
    # env), which would short-circuit every method before the stub ctx is used.
    # We inject the stub directly, so force the connection gate True.
    fetcher._ensure_connected = lambda: True
    return fetcher


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_returns_atm_iv_and_put_call_ratio():
    """ATM IV = nearest-strike CALL IV; PCR = sum put OI / sum call OI."""
    fetcher = _make_fetcher(_StubQuoteCtx())

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    assert result["atm_iv"] == pytest.approx(22.5)
    assert result["put_call_ratio"] == pytest.approx(2.0)


@pytest.mark.unit
def test_atm_iv_picks_closest_strike_to_spot():
    """Spot 492 is closest to strike 490 → ATM CALL IV should be 30.0."""
    stub = _StubQuoteCtx(underlying_snapshot=_underlying_snapshot_df(last_price=492.0))
    fetcher = _make_fetcher(stub)

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    assert result["atm_iv"] == pytest.approx(30.0)


@pytest.mark.unit
def test_tolerates_alternate_iv_and_oi_column_names():
    """Snapshot schema is undocumented — helper must accept alternates."""
    alt_snapshot = _option_snapshot_df(iv_col="implied_volatility", oi_col="open_interest")
    stub = _StubQuoteCtx(option_snapshot=alt_snapshot)
    fetcher = _make_fetcher(stub)

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    assert result["atm_iv"] == pytest.approx(22.5)
    assert result["put_call_ratio"] == pytest.approx(2.0)


@pytest.mark.unit
def test_tolerates_third_candidate_column_names():
    """The narrowest alternates (option_iv / oi) must also resolve."""
    alt_snapshot = _option_snapshot_df(iv_col="option_iv", oi_col="oi")
    stub = _StubQuoteCtx(option_snapshot=alt_snapshot)
    fetcher = _make_fetcher(stub)

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    assert result["atm_iv"] == pytest.approx(22.5)
    assert result["put_call_ratio"] == pytest.approx(2.0)


@pytest.mark.unit
def test_decimal_iv_normalized_to_vix_scale():
    """OpenD IV 单位未文档化：小数(0.225) 须归一到 VIX 点数口径(22.5)，
    否则下游 fear-greed VIX 评分会把它误标为极度贪婪。"""
    decimal_snapshot = pd.DataFrame(
        [
            {"code": "US.SPY260529C490000", "option_implied_volatility": 0.30,
             "option_open_interest": 200},
            {"code": "US.SPY260529P490000", "option_implied_volatility": 0.28,
             "option_open_interest": 300},
            {"code": "US.SPY260529C500000", "option_implied_volatility": 0.225,
             "option_open_interest": 300},
            {"code": "US.SPY260529P500000", "option_implied_volatility": 0.24,
             "option_open_interest": 700},
        ]
    )
    fetcher = _make_fetcher(_StubQuoteCtx(option_snapshot=decimal_snapshot))

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    # 0.225 (小数) → 22.5 (点数)；PCR 不受 IV 口径影响
    assert result["atm_iv"] == pytest.approx(22.5)
    assert result["put_call_ratio"] == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# Fail-soft paths
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_returns_none_when_not_connected():
    """No OpenD connection → None (mirror get_broker_queue)."""
    fetcher = FutuQuoteFetcher()
    fetcher._connected = False
    fetcher._quote_ctx = None

    assert fetcher.get_index_option_iv_pc("US.SPY") is None


@pytest.mark.unit
def test_returns_none_when_expiration_ret_not_ok():
    """get_option_expiration_date ret != RET_OK → None."""
    stub = _StubQuoteCtx(expiration_ret=RET_ERROR)
    fetcher = _make_fetcher(stub)

    assert fetcher.get_index_option_iv_pc("US.SPY") is None


@pytest.mark.unit
def test_returns_none_when_chain_ret_not_ok():
    """get_option_chain ret != RET_OK → None."""
    stub = _StubQuoteCtx(chain_ret=RET_ERROR)
    fetcher = _make_fetcher(stub)

    assert fetcher.get_index_option_iv_pc("US.SPY") is None


@pytest.mark.unit
def test_returns_none_when_chain_empty():
    """Empty chain (no option data / no entitlement) → None."""
    stub = _StubQuoteCtx(chain=pd.DataFrame())
    fetcher = _make_fetcher(stub)

    assert fetcher.get_index_option_iv_pc("US.SPY") is None


@pytest.mark.unit
def test_returns_none_when_quote_ctx_raises(caplog):
    """Any exception inside the call → fail-soft None, no raise."""
    stub = _StubQuoteCtx()

    def _boom(code):
        raise RuntimeError("OpenD option subscription quota exceeded")

    stub.get_option_expiration_date = _boom
    fetcher = _make_fetcher(stub)

    with caplog.at_level(logging.WARNING):
        result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is None


@pytest.mark.unit
def test_returns_none_when_no_iv_and_no_oi_columns():
    """Snapshot present but neither IV nor OI columns resolvable → None."""
    blind_snapshot = pd.DataFrame(
        [
            {"code": "US.SPY260529C500000", "some_other_field": 1},
            {"code": "US.SPY260529P500000", "some_other_field": 2},
        ]
    )
    stub = _StubQuoteCtx(option_snapshot=blind_snapshot)
    fetcher = _make_fetcher(stub)

    assert fetcher.get_index_option_iv_pc("US.SPY") is None


@pytest.mark.unit
def test_put_call_only_when_iv_missing_returns_pcr():
    """If IV column missing but OI present, still return pcr (atm_iv None)."""
    # OI present, IV column absent entirely.
    oi_only = pd.DataFrame(
        [
            {"code": "US.SPY260529C490000", "option_open_interest": 200},
            {"code": "US.SPY260529P490000", "option_open_interest": 300},
            {"code": "US.SPY260529C500000", "option_open_interest": 300},
            {"code": "US.SPY260529P500000", "option_open_interest": 700},
        ]
    )
    stub = _StubQuoteCtx(option_snapshot=oi_only)
    fetcher = _make_fetcher(stub)

    result = fetcher.get_index_option_iv_pc("US.SPY")

    assert result is not None
    assert result["atm_iv"] is None
    assert result["put_call_ratio"] == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# F5 — IV normalization sanity guards
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), -0.5, 0.0])
def test_normalize_iv_rejects_non_finite_or_nonpositive(bad):
    """None/NaN/inf/negative/zero IV → None (clean degrade, no fabricated signal)."""
    assert _normalize_iv_to_vix_scale(bad) is None


@pytest.mark.unit
def test_normalize_iv_decimal_scaled_to_points():
    """合法小数 0.225 → 22.5 点数."""
    assert _normalize_iv_to_vix_scale(0.225) == pytest.approx(22.5)


@pytest.mark.unit
def test_normalize_iv_points_passthrough():
    """合法点数 22.5 → 22.5（不重复缩放）."""
    assert _normalize_iv_to_vix_scale(22.5) == pytest.approx(22.5)


@pytest.mark.unit
def test_normalize_iv_drops_implausibly_large():
    """超出合理带（>200 点，单位错位）→ None，不喂下游产生捏造极端分."""
    assert _normalize_iv_to_vix_scale(250.0) is None
    assert _normalize_iv_to_vix_scale(201.0) is None


@pytest.mark.unit
def test_normalize_iv_high_but_within_band_kept():
    """带内的高值保留：1.99(小数)→199 点(≤200) 保留；150% 隐波 1.5→150 保留."""
    assert _normalize_iv_to_vix_scale(1.99) == pytest.approx(199.0)
    assert _normalize_iv_to_vix_scale(1.5) == pytest.approx(150.0)


@pytest.mark.unit
def test_normalize_iv_boundary_2_0_stays_points_but_within_band():
    """边界 2.0 视为点数（2.0 VIX 点，极低但合法且在带内）→ 2.0."""
    assert _normalize_iv_to_vix_scale(2.0) == pytest.approx(2.0)
