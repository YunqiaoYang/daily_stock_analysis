# -*- coding: utf-8 -*-
"""M3 — Senior Trader Persona long-term memory.

Three layers (Letta-inspired, ~300 lines total instead of pulling in
Mem0 / LangMem / Letta):

- core (``core.py``): a single human-readable markdown file at
  ``data/memories/persona/core.md``. Always injected into the agent's
  system prompt. Distilled once a week from accumulated observations
  so it stays under ~1000 tokens. User can edit it by hand or revert
  via git — git-friendly plain text.
- archival (``archival.py``): SQLite + FTS5 store of per-run
  observations the agent extracted. Searchable by text + tag + time;
  no external vector deps. Lives in ``data/persona_memory.db`` so it
  is completely independent of the main analysis DB.
- ledger (``ledger.py``): convenience layer over ``portfolio_trades``
  + ``analysis_history`` (joined via M1's analysis_history_id). Pure
  SQL — never vectorized — to keep trade identity precise.

The package exports ``PersonaMemory`` as the single seam the agent
talks to.
"""

from src.agent.persona_memory.core import CorePersonaMemory
from src.agent.persona_memory.archival import (
    ArchivalPersonaMemory,
    Observation,
)
from src.agent.persona_memory.ledger import (
    PersonaLedger,
    LinkedTrade,
)
from src.agent.persona_memory.memory import PersonaMemory

__all__ = [
    "CorePersonaMemory",
    "ArchivalPersonaMemory",
    "Observation",
    "PersonaLedger",
    "LinkedTrade",
    "PersonaMemory",
]
