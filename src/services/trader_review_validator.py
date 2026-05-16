# -*- coding: utf-8 -*-
"""M3 — Senior Trader Persona output validator.

The agent returns a JSON object whose schema is documented in
``docs/senior-trader-persona-plan.md §5.3.2``. This validator catches
the three failure modes the planning research called out:

1. **Hallucinated past trades** — every ``recent_trades_review[].trade_id``
   must exist in ``portfolio_trades`` for the same account.
2. **Sycophancy / lack of dissent** — the ``dissent`` field must be a
   substantive non-placeholder string (re-uses ``is_llm_failure_value``
   from the existing P0-1 utility).
3. **Revenge-trade cool-down** — when the user's measured
   ``revenge_gap_hours`` is below the configured threshold, the agent
   must have ``cool_down_mode`` set to True.

The validator does not delete bad output wholesale — instead it returns
a ``ValidationOutcome`` describing which fields were stripped/clamped
and why. Renderers can surface the warning while still showing the rest
of the review. This matches the "fail soft" rule from CLAUDE.md.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

from src.utils.llm_failure import is_llm_failure_value

logger = logging.getLogger(__name__)


# Below this gap, persona must enter cool-down mode (cannot encourage
# new positions). Matches docs/senior-trader-persona-plan.md §5.3.2.
REVENGE_COOL_DOWN_HOURS = 24.0


@dataclass(frozen=True)
class ValidationOutcome:
    """Result of validating one persona review payload."""
    cleaned: Dict[str, Any]
    violations: List[str] = field(default_factory=list)
    stripped_trade_ids: List[int] = field(default_factory=list)
    forced_cool_down: bool = False
    is_valid: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cleaned": self.cleaned,
            "violations": list(self.violations),
            "stripped_trade_ids": list(self.stripped_trade_ids),
            "forced_cool_down": self.forced_cool_down,
            "is_valid": self.is_valid,
        }


def validate_review(
    *,
    review: Dict[str, Any],
    valid_trade_ids: Iterable[int],
    revenge_gap_hours: Optional[float] = None,
) -> ValidationOutcome:
    """Validate a persona-review JSON payload.

    Inputs:
    - ``review``: the LLM output (after JSON parse). Mutated copy returned
      in ``cleaned``; the original is untouched.
    - ``valid_trade_ids``: trade IDs that genuinely belong to this user's
      account. Anything outside this set is hallucinated.
    - ``revenge_gap_hours``: the measured M2 metric, if any. ``None``
      means we cannot enforce the cool-down rule.

    Output:
    - ``ValidationOutcome`` with ``cleaned`` (the sanitised payload),
      ``violations`` (list of human-readable problems), and bookkeeping
      for what was changed.
    """
    cleaned = copy.deepcopy(review) if isinstance(review, dict) else {}
    valid_set: Set[int] = {int(t) for t in valid_trade_ids if t is not None}
    violations: List[str] = []
    stripped_ids: List[int] = []
    forced_cool_down = False

    # ── 0. Defence in depth: persona output must never carry an
    #       algorithm-signal override. The agent prompt forbids it, but
    #       we also drop any such field on the way out so a future
    #       prompt regression cannot accidentally let the LLM stamp a
    #       direction onto the report.
    forbidden_keys = [
        k for k in list(cleaned.keys())
        if k in {"algorithm_signal", "signal_override", "decision_type"}
        or k.startswith("algorithm_")
    ]
    for k in forbidden_keys:
        violations.append(
            f"persona attempted to write reserved field {k!r} — dropped"
        )
        cleaned.pop(k, None)

    # ── 1. Drop hallucinated trade references ────────────────────────────
    raw_recent = cleaned.get("recent_trades_review")
    if isinstance(raw_recent, list):
        kept: List[Any] = []
        for entry in raw_recent:
            if not isinstance(entry, dict):
                violations.append("recent_trades_review entry is not a dict")
                continue
            tid = entry.get("trade_id")
            try:
                tid_int = int(tid) if tid is not None else None
            except (TypeError, ValueError):
                tid_int = None
            if tid_int is None or tid_int not in valid_set:
                violations.append(
                    f"recent_trades_review references unknown trade_id={tid!r}"
                )
                stripped_ids.append(tid_int if tid_int is not None else -1)
                continue
            kept.append(entry)
        cleaned["recent_trades_review"] = kept

    # ── 2. Dissent quota ─────────────────────────────────────────────────
    dissent = cleaned.get("dissent")
    if is_llm_failure_value(dissent):
        violations.append(
            "dissent field empty or placeholder — persona must include at "
            "least one explicit '我不同意…' point"
        )
        cleaned["dissent"] = (
            "（系统标记：本次未生成异议项；建议复跑或人工补充。）"
        )

    # ── 3. Revenge-trade cool-down ───────────────────────────────────────
    if revenge_gap_hours is not None and revenge_gap_hours < REVENGE_COOL_DOWN_HOURS:
        if not bool(cleaned.get("cool_down_mode")):
            violations.append(
                f"revenge_gap_hours={revenge_gap_hours:.1f}h < "
                f"{REVENGE_COOL_DOWN_HOURS}h — forcing cool_down_mode=True"
            )
            cleaned["cool_down_mode"] = True
            forced_cool_down = True
        # Always overwrite the advice so it cannot recommend new entries
        cleaned["advice"] = (
            "冷静期：最近一次亏损落地不到 24 小时，建议暂停开新仓，"
            "等情绪稳定后再做决定。"
        )

    return ValidationOutcome(
        cleaned=cleaned,
        violations=violations,
        stripped_trade_ids=stripped_ids,
        forced_cool_down=forced_cool_down,
        is_valid=len(violations) == 0,
    )
