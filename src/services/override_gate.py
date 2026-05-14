# -*- coding: utf-8 -*-
"""LLM override 降级 gate — DSA 信号质量重构 北极星 #3.

GOAL.md: "LLM override 后的 P&L ≥ 纯算法基线 P&L（同一回测口径下），
否则降级为只能解释、不能 override"

本 service 实现「per-stock」的降级判定：
- 输入: 某 stock 最近 N 笔 v2 回测样本（algorithm-track + llm_override-track）
- 输出: should_allow_override(code, sample_min, recent_n) -> (bool, reason)
- 当 override track 平均 net_return < algorithm track 平均 net_return 时，
  下游禁止写 signal_override（LLM 只能解释，不能 override）

设计原则:
- fail-open: 数据不足 / 错误 → 允许 override（避免无理由降级到完全 LLM-mute）
- 只读 v2 数据（CLAUDE.md 北极星 #4 + test_v1_legacy_isolation.py 锁死）
- 不依赖外部数据 provider
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OverrideGateDecision:
    """Outcome of override-gate evaluation for one stock."""
    allow_override: bool
    reason: str
    algorithm_avg_return: Optional[float] = None
    override_avg_return: Optional[float] = None
    sample_count: int = 0


class OverrideGate:
    """Decide per-stock whether LLM is still allowed to write signal_override.

    Implementation reads only v2 backtest data via BacktestService.get_stock_summary
    when available; otherwise falls back to scanning AnalysisHistory for paired
    signal_override / algorithm_signal rows. Always returns a decision — never raises.
    """

    def __init__(
        self,
        db_manager: Any = None,
        min_samples: int = 5,
        lookback_count: int = 30,
        tolerance_pct: float = 0.0,
    ):
        """
        Args:
            db_manager: DatabaseManager instance (lazy resolved when None)
            min_samples: below this many paired samples, override remains allowed
            lookback_count: limit how many recent records to consider per stock
            tolerance_pct: allow override even if it underperforms algorithm by
                up to this many percentage points (default strict 0.0).
        """
        self.db_manager = db_manager
        self.min_samples = max(1, int(min_samples))
        self.lookback_count = max(self.min_samples, int(lookback_count))
        self.tolerance_pct = float(tolerance_pct)

    # ── public API ───────────────────────────────────────────────────────

    def should_allow_override(self, code: str) -> OverrideGateDecision:
        """Main entry — never raises, always returns a decision."""
        if not code:
            return OverrideGateDecision(
                allow_override=True, reason="empty_code_fail_open"
            )

        try:
            pairs = self._collect_paired_returns(code)
        except Exception:
            logger.warning(
                "OverrideGate collect_paired_returns failed for %s — fail-open",
                code, exc_info=True,
            )
            return OverrideGateDecision(
                allow_override=True, reason="collection_error_fail_open"
            )

        if len(pairs) < self.min_samples:
            return OverrideGateDecision(
                allow_override=True,
                reason=f"insufficient_samples ({len(pairs)} < {self.min_samples})",
                sample_count=len(pairs),
            )

        algo_returns = [p[0] for p in pairs]
        override_returns = [p[1] for p in pairs]
        algo_avg = sum(algo_returns) / len(algo_returns)
        override_avg = sum(override_returns) / len(override_returns)

        # Allow override only if override avg ≥ algorithm avg - tolerance
        if override_avg >= algo_avg - self.tolerance_pct:
            return OverrideGateDecision(
                allow_override=True,
                reason=f"override_meets_baseline (algo={algo_avg:.3f}, override={override_avg:.3f})",
                algorithm_avg_return=round(algo_avg, 4),
                override_avg_return=round(override_avg, 4),
                sample_count=len(pairs),
            )

        return OverrideGateDecision(
            allow_override=False,
            reason=f"override_underperforms (algo={algo_avg:.3f} > override={override_avg:.3f}, n={len(pairs)})",
            algorithm_avg_return=round(algo_avg, 4),
            override_avg_return=round(override_avg, 4),
            sample_count=len(pairs),
        )

    # ── internal ─────────────────────────────────────────────────────────

    def _collect_paired_returns(self, code: str) -> List[Tuple[float, float]]:
        """Pull recent records for `code` where both algorithm and LLM-override
        net returns can be computed, from v2 BacktestResult only.

        Returns a list of (algorithm_net_return_pct, override_net_return_pct) tuples.
        """
        db = self._resolve_db()
        if db is None:
            return []

        from sqlalchemy import and_, desc, select
        from src.storage import AnalysisHistory, BacktestResult

        with db.get_session() as session:
            # Pull recent analyses for this stock that have BOTH a signal_override
            # AND a paired v2 BacktestResult. Limit by lookback_count.
            q = (
                select(AnalysisHistory)
                .where(
                    and_(
                        AnalysisHistory.code == code,
                        AnalysisHistory.signal_override.isnot(None),
                        AnalysisHistory.algorithm_signal.isnot(None),
                    )
                )
                .order_by(desc(AnalysisHistory.created_at))
                .limit(self.lookback_count)
            )
            histories = list(session.execute(q).scalars().all())

            if not histories:
                return []

            history_ids = [h.id for h in histories]

            # Get v2 backtest results paired with these histories
            br_q = select(BacktestResult).where(
                and_(
                    BacktestResult.analysis_history_id.in_(history_ids),
                    BacktestResult.engine_version == "v2",
                )
            )
            results = list(session.execute(br_q).scalars().all())

        pairs: List[Tuple[float, float]] = []
        results_by_history: dict = {}
        for r in results:
            results_by_history.setdefault(r.analysis_history_id, []).append(r)

        for h in histories:
            # Sanity-check signal_override actually carries a reason (not just NULL/"null")
            so_raw = h.signal_override
            if not so_raw:
                continue
            try:
                so = json.loads(so_raw) if isinstance(so_raw, str) else so_raw
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(so, dict) or not so.get("reason"):
                continue

            # Algorithm net return = algorithm-track return from BacktestResult
            algo_return: Optional[float] = None
            override_return: Optional[float] = None

            for r in results_by_history.get(h.id, []):
                src = getattr(r, "signal_source", None)
                ret = getattr(r, "net_return_pct", None)
                if ret is None:
                    continue
                if src == "algorithm" and algo_return is None:
                    algo_return = float(ret)
                elif src in ("llm_override", "llm") and override_return is None:
                    override_return = float(ret)

            if algo_return is not None and override_return is not None:
                pairs.append((algo_return, override_return))

        return pairs

    def _resolve_db(self):
        if self.db_manager is not None:
            return self.db_manager
        try:
            from src.storage import DatabaseManager
            return DatabaseManager.get_instance()
        except Exception:
            return None
