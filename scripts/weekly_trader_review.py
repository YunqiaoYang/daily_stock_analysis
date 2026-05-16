#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M4 — Senior Trader Persona standalone weekly review.

Generates a dedicated weekly markdown report (independent from the
daily dashboard) and saves it to ``reports/weekly_trader_review_*.md``.
Designed to be run from cron or GitHub Actions, but works fine
locally too:

    python scripts/weekly_trader_review.py --account 1
    python scripts/weekly_trader_review.py --account 1 --output reports/weekly.md
    python scripts/weekly_trader_review.py --account 1 --no-persist

The script:
- Calls TraderPersonaService.run_review (M3) with persist_style_snapshot=True
  so the weekly run also drops a row into trading_style_snapshots.
- Renders the same aggregate block used in the daily report.
- Writes to disk; never pushes to any notification channel (the
  operator can pipe the file into a notification command if they
  want).
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.services.trader_persona_service import TraderPersonaService
from src.services.trader_review_renderer import render_aggregate_block

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _default_output_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d")
    return Path("reports") / f"weekly_trader_review_{stamp}.md"


def run_weekly(
    *,
    account_id: int,
    output: Optional[Path] = None,
    persist_snapshot: bool = True,
) -> Path:
    output_path = Path(output) if output is not None else _default_output_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    svc = TraderPersonaService()
    result = svc.run_review(
        account_id=account_id,
        persist_style_snapshot=persist_snapshot,
        recent_trade_limit=20,   # weekly view widens the window
        recall_limit=8,
    )

    title = f"# 📊 资深交易员周报 ({datetime.now().strftime('%Y-%m-%d')})"
    lines = [
        title,
        "",
        f"> 账户 #{account_id} | 观察累积 {result.observations_recorded} 条 | "
        f"violations {len(result.validation.get('violations', []))}",
        "",
    ]
    lines.extend(render_aggregate_block(result))

    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Weekly review written to %s", output_path)
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Senior Trader Persona weekly review")
    parser.add_argument("--account", type=int, required=True,
                        help="Portfolio account id")
    parser.add_argument("--output", type=Path, default=None,
                        help="Optional output path; defaults to reports/weekly_trader_review_<date>.md")
    parser.add_argument("--no-persist", action="store_true",
                        help="Skip writing a trading_style_snapshots row")
    args = parser.parse_args()
    run_weekly(
        account_id=args.account,
        output=args.output,
        persist_snapshot=not args.no_persist,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
