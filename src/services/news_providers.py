# -*- coding: utf-8 -*-
"""Q2.6 — NewsProvider Protocol + placeholder impl.

Real news pipelines (RSS scrape + LLM extraction → polarity / catalyst_type
labelling) are deferred to Q3. This module fixes the interface so that
NewsSignalService can be wired into pipeline construction without a real
data source. The placeholder provider returns None so the Service emits
all-None NewsSignal (fail-open).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class NewsProvider(Protocol):
    """Q2.6 contract.

    `fetch_events(code, market)` returns a list of structured event dicts:
        [
            {
                "event_polarity": float,   # [-1, +1]
                "event_recency": float,    # days since event
                "catalyst_type": str,      # see CATALYST_TYPES
                "source_notes": str,
            },
            ...
        ]
    or None on failure / no provider. NewsSignalService collapses the list
    into a single NewsSignal using recency-weighted aggregation.
    """

    def fetch_events(self, code: str, market: str) -> Optional[List[Dict[str, Any]]]:
        ...


class NullNewsProvider:
    """Placeholder implementation. Always returns None.

    Used until Q3 wires the real RSS/LLM extraction pipeline. Keeping a
    concrete impl in code means production runtime can wire a default
    provider without an `if provider is None` branch in every caller.
    """

    def fetch_events(self, code: str, market: str) -> Optional[List[Dict[str, Any]]]:
        return None


def build_default_news_provider() -> NewsProvider:
    """Factory hook — swap to a real provider in Q3 without touching callers."""
    return NullNewsProvider()
