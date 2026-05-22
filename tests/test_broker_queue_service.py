# -*- coding: utf-8 -*-
"""Unit tests for BrokerQueueService — P0 broker queue Phase 1.

Strategy: mock the fetcher manager. No real OpenD / network access.
Aggregation口径 = 席位数/挂单笔数 (Futu BROKER 接口不返成交量).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.services.broker_queue_service import (
    BrokerQueueService,
    BrokerQueueSignal,
)


# ── helpers ──────────────────────────────────────────────────────────────


def _make_raw(bid_count: int, ask_count: int, code: str = "HK00700"):
    """Build a raw Futu-style broker-queue dict with席位明细 lists."""
    return {
        "code": code,
        "bid_brokers": [
            {"broker_id": 1000 + i, "broker_name": f"bid-{i}", "broker_pos": i}
            for i in range(bid_count)
        ],
        "ask_brokers": [
            {"broker_id": 2000 + i, "broker_name": f"ask-{i}", "broker_pos": i}
            for i in range(ask_count)
        ],
    }


# ── aggregation correctness ──────────────────────────────────────────────


@pytest.mark.unit
def test_aggregates_seat_counts_and_positive_imbalance():
    # Arrange: 8 bid seats vs 2 ask seats → strong buy
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=8, ask_count=2)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.bid_qty_total == 8
    assert signal.ask_qty_total == 2
    # imbalance = (8 - 2) / (8 + 2) = 0.6 > 0.3 → INSTITUTIONAL_BUY
    assert signal.imbalance == pytest.approx(0.6)
    assert signal.broker_status == "INSTITUTIONAL_BUY"
    assert signal.is_available is True


@pytest.mark.unit
def test_negative_imbalance_maps_to_institutional_sell():
    # Arrange: 2 bid vs 8 ask → strong sell
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=2, ask_count=8)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.imbalance == pytest.approx(-0.6)
    assert signal.broker_status == "INSTITUTIONAL_SELL"


@pytest.mark.unit
def test_mild_imbalance_maps_to_imbalance_buy_and_sell():
    # Arrange: 6 vs 4 → imbalance 0.2 → IMBALANCE_BUY
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=6, ask_count=4)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    buy_signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert buy_signal.imbalance == pytest.approx(0.2)
    assert buy_signal.broker_status == "IMBALANCE_BUY"

    # Arrange: 4 vs 6 → imbalance -0.2 → IMBALANCE_SELL
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=4, ask_count=6)
    sell_signal = service.get_broker_queue_signal("HK00700", market="hk")
    assert sell_signal.imbalance == pytest.approx(-0.2)
    assert sell_signal.broker_status == "IMBALANCE_SELL"


@pytest.mark.unit
def test_balanced_book_maps_to_neutral():
    # Arrange: 5 vs 5 → imbalance 0 → NEUTRAL
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=5, ask_count=5)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.imbalance == pytest.approx(0.0)
    assert signal.broker_status == "NEUTRAL"


# ── thin-book guard: minimum seat-count gate (审查修复 2) ──────────────────


@pytest.mark.unit
def test_thin_book_below_min_seats_forced_neutral_no_direction():
    # Arrange: 3 bid vs 1 ask = 4 seats < min → thin book, unreliable imbalance.
    # Raw imbalance would be (3-1)/4 = 0.5 (> 0.3) and falsely look INSTITUTIONAL_BUY.
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=3, ask_count=1)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert: seat totals preserved, but no directional signal emitted.
    assert signal.bid_qty_total == 3
    assert signal.ask_qty_total == 1
    assert signal.broker_status == "NEUTRAL"
    assert signal.imbalance is None  # neutralized so the engine rule cannot fire
    # We still received data — just inconclusive — so is_available stays True.
    assert signal.is_available is True


@pytest.mark.unit
def test_at_or_above_min_seats_emits_direction():
    # Arrange: 8 bid vs 2 ask = 10 seats ≥ min → reliable enough to classify.
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=8, ask_count=2)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.imbalance == pytest.approx(0.6)
    assert signal.broker_status == "INSTITUTIONAL_BUY"


@pytest.mark.unit
def test_min_seats_boundary_six_vs_two_still_thin():
    # Arrange: 4 vs 2 = 6 seats. The review flagged this exact case as a false
    # INSTITUTIONAL_BUY trigger (imbalance 0.33 on a single-seat margin).
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=4, ask_count=2)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert: 6 < min(8) → still treated as thin → NEUTRAL, no direction.
    assert signal.broker_status == "NEUTRAL"
    assert signal.imbalance is None


@pytest.mark.unit
def test_records_missing_pos_field_counts_as_one():
    # Arrange: records without broker_pos still count as one seat each
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = {
        "code": "HK00700",
        "bid_brokers": [{"broker_id": 1}, {"broker_id": 2}, {"broker_id": 3}],
        "ask_brokers": [{"broker_id": 9}],
    }
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.bid_qty_total == 3
    assert signal.ask_qty_total == 1


# ── market gating ────────────────────────────────────────────────────────


@pytest.mark.unit
def test_hk_market_tags_lv2_and_is_available():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=3, ask_count=1)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert "hk_lv2" in signal.source_notes
    assert signal.is_available is True


@pytest.mark.unit
def test_us_market_tags_delayed():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=3, ask_count=1, code="AAPL")
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("AAPL", market="us")

    # Assert
    fetcher.get_broker_queue.assert_called_once_with("AAPL")
    assert "us_delayed" in signal.source_notes


@pytest.mark.unit
def test_cn_market_skips_fetcher_and_is_unavailable():
    # Arrange
    fetcher = MagicMock()
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("600519", market="cn")

    # Assert: never call fetcher for CN (Futu BROKER unsupported on CN)
    fetcher.get_broker_queue.assert_not_called()
    assert "cn_unsupported" in signal.source_notes
    assert signal.is_available is False
    assert signal.bid_qty_total is None


@pytest.mark.unit
def test_market_inferred_from_code_when_not_passed():
    # Arrange: 6-digit code → cn → fetcher not called
    fetcher = MagicMock()
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("600519")

    # Assert
    fetcher.get_broker_queue.assert_not_called()
    assert signal.market == "cn"
    assert "cn_unsupported" in signal.source_notes


# ── enabled gating ───────────────────────────────────────────────────────


@pytest.mark.unit
def test_disabled_returns_empty_without_fetcher_call():
    # Arrange
    fetcher = MagicMock()
    service = BrokerQueueService(fetcher_manager=fetcher, enabled=False)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    fetcher.get_broker_queue.assert_not_called()
    assert "disabled" in signal.source_notes
    assert signal.is_available is False


# ── fail-soft ────────────────────────────────────────────────────────────


@pytest.mark.unit
def test_fetcher_exception_is_not_propagated():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.side_effect = RuntimeError("OpenD down")
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act — must not raise
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert isinstance(signal, BrokerQueueSignal)
    assert signal.is_available is False
    assert any("opend" in note or "error" in note for note in signal.source_notes)


@pytest.mark.unit
def test_fetcher_returns_none_yields_empty_signal():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = None
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.is_available is False
    assert "opend_unavailable" in signal.source_notes


@pytest.mark.unit
def test_no_fetcher_manager_yields_empty_signal():
    # Arrange: no fetcher injected at all
    service = BrokerQueueService(fetcher_manager=None)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert — fail-soft, no crash
    assert signal.is_available is False


@pytest.mark.unit
def test_empty_broker_lists_yield_zero_totals_and_neutral():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = {
        "code": "HK00700",
        "bid_brokers": [],
        "ask_brokers": [],
    }
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    signal = service.get_broker_queue_signal("HK00700", market="hk")

    # Assert
    assert signal.bid_qty_total == 0
    assert signal.ask_qty_total == 0
    assert signal.imbalance is None  # divisor 0 → None
    assert signal.broker_status == "NEUTRAL"
    # empty data → not available (no valid aggregate volume)
    assert signal.is_available is False


# ── as_dict contract (SignalContext slot expects a dict) ─────────────────


@pytest.mark.unit
def test_as_dict_returns_expected_keys():
    # Arrange
    fetcher = MagicMock()
    fetcher.get_broker_queue.return_value = _make_raw(bid_count=8, ask_count=2)
    service = BrokerQueueService(fetcher_manager=fetcher)

    # Act
    payload = service.get_broker_queue_signal("HK00700", market="hk").as_dict()

    # Assert
    assert set(payload.keys()) == {
        "bid_qty_total",
        "ask_qty_total",
        "imbalance",
        "broker_status",
    }
    assert payload["bid_qty_total"] == 8
    assert payload["ask_qty_total"] == 2
    assert payload["broker_status"] == "INSTITUTIONAL_BUY"


@pytest.mark.unit
def test_signal_is_frozen_immutable():
    # Arrange
    signal = BrokerQueueSignal(code="HK00700", market="hk")

    # Act / Assert — frozen dataclass must reject mutation
    with pytest.raises(Exception):
        signal.bid_qty_total = 5  # type: ignore[misc]
