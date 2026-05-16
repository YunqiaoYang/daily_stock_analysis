# -*- coding: utf-8 -*-
"""P1-D — report file title formatting for weekly trader reviews.

The reports/ directory holds three flavors of markdown today:
  - report_YYYYMMDD_HHMM.md         → daily analyses
  - market_review_YYYYMMDD.md       → market review snapshots
  - weekly_trader_review_YYYYMMDD.md → Senior Trader Persona weekly

The existing title formatter normalises the first two; the third was
introduced after the renderer was written and still renders as a raw
underscored filename. This test pins the desired Chinese title so the
frontend can list weekly reviews under a friendly label without
swallowing the leading prefix.
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from api.v1.endpoints.history import _build_report_file_title


def test_daily_report_title_uses_chinese_prefix():
    assert _build_report_file_title("report_20260516_2158.md").startswith("分析报告 ")


def test_market_review_title_uses_chinese_prefix():
    assert _build_report_file_title("market_review_20260516.md").startswith("市场复盘 ")


def test_weekly_trader_review_title_uses_chinese_prefix():
    title = _build_report_file_title("weekly_trader_review_20260516.md")
    assert title.startswith("资深交易员周报 ")
    # Carries the date suffix for de-duplication when several weeks exist.
    assert "20260516" in title


def test_unknown_prefix_falls_back_to_normalised_stem():
    assert _build_report_file_title("foo_bar.md") == "foo bar"
