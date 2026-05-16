# -*- coding: utf-8 -*-
"""Archival memory — searchable per-run observations.

Implementation choice: SQLite + FTS5 in a dedicated database file
``data/persona_memory.db``. FTS5 is a stdlib feature (SQLite ≥ 3.9),
no extra Python deps and no C extensions to manage on different OSes.

Why not vector search:
- Sample size is tiny (hundreds of observations). FTS5 + tag filter
  beats brute-force cosine on quality + complexity in this regime.
- The hosted LLM gateway in this project does not expose an
  embeddings endpoint, so a vector store would need either a local
  embedding model (~100MB+) or a separate provider — both add ops
  surface, both violate the "稳定性优先" rule in CLAUDE.md / §1.

Schema:
- ``observations``: id, account_id, observation_text, source_trade_id
  (nullable, FK reference but not enforced cross-DB), source_query_id,
  confidence, tags_json, observed_at, created_at.
- ``observations_fts``: FTS5 virtual table mirroring ``observation_text``
  and ``tags_json`` for text-side search. Kept in sync via triggers.

The store is single-writer (one Python process appending after each
agent run), so SQLite's default lock model is fine.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, List, Optional

logger = logging.getLogger(__name__)


def _default_db_path() -> Path:
    env = os.environ.get("PERSONA_ARCHIVAL_DB_PATH")
    if env:
        return Path(env)
    return Path("data/persona_memory.db")


@dataclass(frozen=True)
class Observation:
    """One thing the agent learned about the user during a run."""
    text: str
    confidence: float = 0.5
    tags: List[str] = field(default_factory=list)
    source_trade_id: Optional[int] = None
    source_query_id: Optional[str] = None
    observed_at: Optional[datetime] = None
    id: Optional[int] = None
    account_id: Optional[int] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.observed_at is not None:
            d["observed_at"] = self.observed_at.isoformat()
        return d


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    observation_text TEXT NOT NULL,
    source_trade_id INTEGER NULL,
    source_query_id TEXT NULL,
    confidence REAL NOT NULL DEFAULT 0.5,
    tags_json TEXT NOT NULL DEFAULT '[]',
    observed_at TIMESTAMP NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_observations_account
    ON observations(account_id, observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_observations_trade
    ON observations(source_trade_id);

-- FTS5 mirror — content-less to keep storage lean.
CREATE VIRTUAL TABLE IF NOT EXISTS observations_fts
    USING fts5(
        observation_text,
        tags_json,
        content='observations',
        content_rowid='id'
    );

CREATE TRIGGER IF NOT EXISTS observations_ai
    AFTER INSERT ON observations
BEGIN
    INSERT INTO observations_fts(rowid, observation_text, tags_json)
    VALUES (new.id, new.observation_text, new.tags_json);
END;

CREATE TRIGGER IF NOT EXISTS observations_ad
    AFTER DELETE ON observations
BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, observation_text, tags_json)
    VALUES('delete', old.id, old.observation_text, old.tags_json);
END;

CREATE TRIGGER IF NOT EXISTS observations_au
    AFTER UPDATE ON observations
BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, observation_text, tags_json)
    VALUES('delete', old.id, old.observation_text, old.tags_json);
    INSERT INTO observations_fts(rowid, observation_text, tags_json)
    VALUES (new.id, new.observation_text, new.tags_json);
END;
"""


class ArchivalPersonaMemory:
    """Persistent, searchable per-run observations."""

    def __init__(self, db_path: Optional[Path] = None):
        self._path = Path(db_path) if db_path is not None else _default_db_path()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    # ── connection ─────────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    # ── public api ────────────────────────────────────────────────────

    def record(
        self,
        *,
        account_id: int,
        observations: Iterable[Observation],
    ) -> int:
        """Persist a batch of observations. Returns the count actually inserted.

        Filters out anything obviously malformed (empty text). Tags are
        normalised into a JSON list.
        """
        rows: List[tuple] = []
        for o in observations:
            text = (o.text or "").strip()
            if not text:
                continue
            tags_json = json.dumps(list(o.tags or []), ensure_ascii=False)
            observed_at = (o.observed_at or datetime.now()).isoformat()
            rows.append((
                account_id,
                text,
                o.source_trade_id,
                o.source_query_id,
                float(o.confidence) if o.confidence is not None else 0.5,
                tags_json,
                observed_at,
            ))
        if not rows:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO observations
                    (account_id, observation_text, source_trade_id,
                     source_query_id, confidence, tags_json, observed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def recall(
        self,
        *,
        account_id: int,
        query: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
        min_confidence: float = 0.0,
        limit: int = 10,
    ) -> List[Observation]:
        """Retrieve relevant observations.

        - ``query``: free-text FTS5 MATCH expression. ``None`` returns
          most recent items for the account.
        - ``tags``: optional iterable; an observation is kept if any of
          the requested tags appear in its tags_json.
        - ``min_confidence``: lower bound on the stored confidence.
        """
        with self._connect() as conn:
            if query and query.strip():
                # FTS5 default tokeniser handles English well but treats
                # most CJK as a single token (unicode61). To still surface
                # Chinese matches we OR in a plain LIKE fallback. For
                # small archival sizes (≤ low thousands) the LIKE branch
                # is fast enough.
                fts_q = _fts_query(query)
                like_q = f"%{query.strip()}%"
                sql = (
                    "SELECT DISTINCT o.* FROM observations o "
                    "LEFT JOIN observations_fts f ON f.rowid = o.id "
                    "WHERE o.account_id = ? "
                    "  AND o.confidence >= ? "
                    "  AND ("
                    "      (observations_fts MATCH ?) "
                    "      OR o.observation_text LIKE ?"
                    "  ) "
                    "ORDER BY o.observed_at DESC LIMIT ?"
                )
                params = [account_id, min_confidence, fts_q, like_q, limit]
            else:
                sql = (
                    "SELECT * FROM observations "
                    "WHERE account_id = ? AND confidence >= ? "
                    "ORDER BY observed_at DESC LIMIT ?"
                )
                params = [account_id, min_confidence, limit]
            try:
                rows = list(conn.execute(sql, params))
            except sqlite3.OperationalError as exc:
                # FTS MATCH can blow up on weird syntax — degrade to LIKE only.
                logger.debug("FTS recall failed (%s); falling back to LIKE", exc)
                if query and query.strip():
                    sql = (
                        "SELECT * FROM observations "
                        "WHERE account_id = ? "
                        "  AND confidence >= ? "
                        "  AND observation_text LIKE ? "
                        "ORDER BY observed_at DESC LIMIT ?"
                    )
                    rows = list(
                        conn.execute(sql, [account_id, min_confidence, f"%{query.strip()}%", limit])
                    )
                else:
                    raise
        # Post-filter by tags in Python (FTS5 phrase match on tags_json
        # is fragile because tag JSON has braces and commas).
        wanted_tags = set(tags or [])
        out: List[Observation] = []
        for row in rows:
            try:
                stored_tags = json.loads(row["tags_json"]) if row["tags_json"] else []
            except Exception:
                stored_tags = []
            if wanted_tags and not (set(stored_tags) & wanted_tags):
                continue
            try:
                observed_at = datetime.fromisoformat(row["observed_at"]) if row["observed_at"] else None
            except Exception:
                observed_at = None
            out.append(Observation(
                id=row["id"],
                account_id=row["account_id"],
                text=row["observation_text"],
                source_trade_id=row["source_trade_id"],
                source_query_id=row["source_query_id"],
                confidence=row["confidence"],
                tags=stored_tags,
                observed_at=observed_at,
            ))
        return out

    def count(self, *, account_id: int) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM observations WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            return int(row["n"] or 0)


def _fts_query(text: str) -> str:
    """Best-effort sanitisation of the user-supplied query for FTS5.

    Strip control characters and wrap multi-word strings in double
    quotes so dashes / Chinese punctuation are treated as token text
    rather than FTS operators.
    """
    cleaned = text.replace('"', " ").strip()
    if not cleaned:
        return ""
    if " " in cleaned and not cleaned.startswith('"'):
        return f'"{cleaned}"'
    return cleaned
