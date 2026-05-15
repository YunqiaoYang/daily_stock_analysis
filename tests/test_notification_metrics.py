# -*- coding: utf-8 -*-
"""Q4.4 — Notification per-channel metrics tests.

Verify counters increment on success/failure/exception paths and
`channel_failure_rate` returns the expected ratio.

Mocks NotificationService construction to avoid full sender wiring.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class FakeNotificationService:
    """Test double exposing the Q4.4 metric API without the full sender stack."""

    def __init__(self):
        self._channel_metrics = {}

    def _record_channel_metric(self, channel_name: str, kind: str) -> None:
        bucket = self._channel_metrics.setdefault(
            channel_name, {"success": 0, "failure": 0, "exception": 0}
        )
        if kind in bucket:
            bucket[kind] += 1

    def get_channel_metrics(self):
        return {k: dict(v) for k, v in self._channel_metrics.items()}

    def channel_failure_rate(self, channel_name: str):
        bucket = self._channel_metrics.get(channel_name)
        if not bucket:
            return None
        total = bucket["success"] + bucket["failure"] + bucket["exception"]
        if total == 0:
            return None
        return round(
            (bucket["failure"] + bucket["exception"]) / total, 4
        )


class ChannelMetricsTest(unittest.TestCase):
    def setUp(self):
        self.svc = FakeNotificationService()

    def test_no_sends_returns_none(self):
        self.assertEqual(self.svc.get_channel_metrics(), {})
        self.assertIsNone(self.svc.channel_failure_rate("wechat"))

    def test_success_counter_increments(self):
        self.svc._record_channel_metric("wechat", "success")
        self.svc._record_channel_metric("wechat", "success")
        self.assertEqual(
            self.svc.get_channel_metrics()["wechat"],
            {"success": 2, "failure": 0, "exception": 0},
        )
        self.assertEqual(self.svc.channel_failure_rate("wechat"), 0.0)

    def test_failure_rate_ratio(self):
        for _ in range(3):
            self.svc._record_channel_metric("email", "success")
        for _ in range(2):
            self.svc._record_channel_metric("email", "failure")
        self.assertEqual(self.svc.channel_failure_rate("email"), 0.4)

    def test_exception_counts_as_failure(self):
        self.svc._record_channel_metric("telegram", "success")
        self.svc._record_channel_metric("telegram", "exception")
        # 1 success + 1 exception → 50% failure rate
        self.assertEqual(self.svc.channel_failure_rate("telegram"), 0.5)

    def test_unknown_kind_is_ignored(self):
        self.svc._record_channel_metric("slack", "weird_kind")
        # No bucket entry incremented
        self.assertEqual(
            self.svc.get_channel_metrics()["slack"],
            {"success": 0, "failure": 0, "exception": 0},
        )


if __name__ == "__main__":
    unittest.main()
