# -*- coding: utf-8 -*-
"""Helpers for resolving report output paths consistently."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from src.config import get_config


def get_project_root() -> Path:
    """Return the repository root used by runtime path resolution."""
    return Path(__file__).resolve().parent.parent


def get_reports_directory(config: Optional[object] = None) -> Path:
    """Resolve REPORT_DIR relative to the project root when needed."""
    active_config = config or get_config()
    raw_path = getattr(active_config, "report_dir", "./reports") or "./reports"
    reports_dir = Path(str(raw_path))
    if reports_dir.is_absolute():
        return reports_dir
    return (get_project_root() / reports_dir).resolve()
