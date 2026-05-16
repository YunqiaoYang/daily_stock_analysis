# -*- coding: utf-8 -*-
"""Unified persona-memory seam.

``PersonaMemory`` is the single object the senior-trader agent talks
to. It composes the three layers so callers don't have to know the
storage details.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Optional

from src.storage import DatabaseManager

from src.agent.persona_memory.archival import (
    ArchivalPersonaMemory,
    Observation,
)
from src.agent.persona_memory.core import CorePersonaMemory
from src.agent.persona_memory.ledger import PersonaLedger, LinkedTrade

logger = logging.getLogger(__name__)


class PersonaMemory:
    """Three-layer composite. Construct once per agent run."""

    def __init__(
        self,
        *,
        core_path: Optional[Path] = None,
        archival_db_path: Optional[Path] = None,
        db_manager: Optional[DatabaseManager] = None,
    ):
        self.core = CorePersonaMemory(path=core_path)
        self.archival = ArchivalPersonaMemory(db_path=archival_db_path)
        self.ledger = PersonaLedger(db_manager=db_manager)

    # ── public convenience ──────────────────────────────────────────────

    def read_core(self) -> str:
        return self.core.read()

    def write_core(self, content: str) -> None:
        self.core.write(content)

    def add_observations(
        self, *, account_id: int, observations: Iterable[Observation],
    ) -> int:
        return self.archival.record(
            account_id=account_id, observations=observations
        )

    def recall(
        self,
        *,
        account_id: int,
        query: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
        min_confidence: float = 0.0,
        limit: int = 10,
    ):
        return self.archival.recall(
            account_id=account_id,
            query=query,
            tags=tags,
            min_confidence=min_confidence,
            limit=limit,
        )

    def recent_trades(self, *, account_id: int, limit: int = 10) -> list[LinkedTrade]:
        return self.ledger.get_recent_trades(account_id=account_id, limit=limit)

    def trade_ids_for_account(self, account_id: int) -> list[int]:
        return self.ledger.trade_ids_for_account(account_id)

    def archival_count(self, *, account_id: int) -> int:
        return self.archival.count(account_id=account_id)
