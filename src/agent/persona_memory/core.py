# -*- coding: utf-8 -*-
"""Core memory layer — a single markdown file the persona always sees.

Design constraints
- Plain markdown so the user can read / edit / git-revert it.
- Token-bounded: we soft-cap at ~1000 tokens (~3200 chars) since it is
  always concatenated into the system prompt.
- Atomic writes: rename-after-write to avoid partial reads if the
  agent and a distillation pass collide.
- Default content shipped on first read so the agent gets a usable
  prompt before the user has any trades.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# Soft cap; the distiller respects this, but we don't truncate on read.
CORE_MEMORY_SOFT_CAP_CHARS = 3200


DEFAULT_CORE_CONTENT = """# 资深交易员对你的认知

> 这是你的长期持续档案。它会随着每一份分析报告慢慢演化。你可以手动改、也可以
> 用 `git diff data/memories/persona/core.md` 看变化。

## 风格快照
- 样本不足，等积累更多交易后再做判断。

## 已知偏好
- （待发现）

## 长期目标
- （待发现）

## 注意事项
- 我（资深交易员）只是提供锐评，从不替你 override 算法信号。
- 当你出现连续亏损或冲动重仓时，我会切到冷静期文案。
"""


def _default_core_path() -> Path:
    """Where the markdown lives. Overridable via PERSONA_CORE_PATH env."""
    env = os.environ.get("PERSONA_CORE_PATH")
    if env:
        return Path(env)
    # Default: data/memories/persona/core.md (data/ is already used for
    # the main analysis DB so it is the natural place).
    return Path("data/memories/persona/core.md")


class CorePersonaMemory:
    """Markdown-backed always-on persona memory.

    Single-writer assumption — the distiller runs in the same Python
    process that triggers it (no cross-host coordination needed).
    """

    def __init__(self, path: Optional[Path] = None):
        self._path = Path(path) if path is not None else _default_core_path()

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> str:
        """Return the current core memory text.

        Creates the file with ``DEFAULT_CORE_CONTENT`` on first read so
        downstream callers can always assume non-empty content.
        """
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(DEFAULT_CORE_CONTENT)
            return DEFAULT_CORE_CONTENT
        try:
            return self._path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("Core memory unreadable (%s); using default.", exc)
            return DEFAULT_CORE_CONTENT

    def write(self, content: str) -> None:
        """Atomically replace the core memory.

        Caller is responsible for keeping ``content`` under the soft cap;
        we log a warning but do not truncate (truncation would silently
        chop the agent's own self-image, which is the bug we *don't*
        want).
        """
        if len(content) > CORE_MEMORY_SOFT_CAP_CHARS:
            logger.info(
                "Core memory exceeds soft cap (%d > %d) — keeping anyway, "
                "but distillation should trim it on the next pass.",
                len(content), CORE_MEMORY_SOFT_CAP_CHARS,
            )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_write(content)

    def reset(self) -> None:
        """Restore the default content. Used by tests and the user."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_write(DEFAULT_CORE_CONTENT)

    # ── internal ────────────────────────────────────────────────────────

    def _atomic_write(self, content: str) -> None:
        # Write to a sibling tmp file then rename — guarantees no
        # partial read window even on simultaneous read+write.
        fd, tmp_path = tempfile.mkstemp(
            prefix=".core_", suffix=".md", dir=str(self._path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                fp.write(content)
            shutil.move(tmp_path, self._path)
        except Exception:
            # Clean up the tmp file on failure
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except Exception:
                pass
            raise
