# -*- coding: utf-8 -*-
"""
Conversation Manager for Agent multi-turn chat.

Manages conversation sessions with TTL, storing message history and compact
session context for low-token follow-up answers.
"""

import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from src.storage import get_db

logger = logging.getLogger(__name__)

_REFRESH_KEYWORDS = (
    "最新",
    "刷新",
    "重新分析",
    "重跑",
    "重分析",
    "重新看",
    "重新拉取",
    "重新获取",
    "refresh",
    "latest",
    "update",
    "rerun",
    "re-run",
)


def extract_stock_code_from_text(text: str) -> str:
    """Extract a best-effort stock code from free-form text."""
    if not text:
        return ""

    stripped = str(text).strip()

    m = re.search(r"(?<!\d)((?:[03648]\d{5}|92\d{4}))(?!\d)", stripped)
    if m:
        return m.group(1)

    m = re.search(r"(?<![a-zA-Z])(hk\d{5})(?!\d)", stripped, re.IGNORECASE)
    if m:
        return m.group(1).upper()

    m = re.search(r"(?<![a-zA-Z])([A-Z]{2,5}(?:\.[A-Z]{1,2})?)(?![a-zA-Z])", stripped)
    if m:
        return m.group(1).upper()

    return ""


def should_refresh_analysis(message: str) -> bool:
    """Return True when the user explicitly asks for fresh data."""
    if not message:
        return False
    lowered = str(message).lower()
    return any(keyword in lowered or keyword in message for keyword in _REFRESH_KEYWORDS)


def build_analysis_snapshot(
    *,
    stock_code: str,
    stock_name: str = "",
    dashboard: Optional[Dict[str, Any]] = None,
    bundle: Optional[Dict[str, Any]] = None,
    content: str = "",
    risk_flags: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a compact session snapshot for cheap follow-up answers."""
    snapshot: Dict[str, Any] = {
        "stock_code": stock_code or "",
        "stock_name": stock_name or "",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }

    dashboard = dashboard or {}
    bundle = bundle or {}

    realtime = bundle.get("realtime_quote") if isinstance(bundle.get("realtime_quote"), dict) else {}
    if realtime:
        snapshot["current_price"] = realtime.get("price")
        snapshot["change_pct"] = realtime.get("change_pct")

    if dashboard:
        dashboard_block = dashboard.get("dashboard") if isinstance(dashboard.get("dashboard"), dict) else {}
        core = dashboard_block.get("core_conclusion") if isinstance(dashboard_block.get("core_conclusion"), dict) else {}
        battle = dashboard_block.get("battle_plan") if isinstance(dashboard_block.get("battle_plan"), dict) else {}
        intelligence = dashboard_block.get("intelligence") if isinstance(dashboard_block.get("intelligence"), dict) else {}
        snapshot.update({
            "analysis_summary": dashboard.get("analysis_summary") or core.get("one_sentence") or "",
            "decision_type": dashboard.get("decision_type") or "",
            "operation_advice": dashboard.get("operation_advice") or "",
            "trend_prediction": dashboard.get("trend_prediction") or "",
            "sentiment_score": dashboard.get("sentiment_score"),
            "risk_warning": dashboard.get("risk_warning") or "",
            "key_levels": battle.get("sniper_points") if isinstance(battle.get("sniper_points"), dict) else {},
            "latest_news": intelligence.get("latest_news") or "",
        })

    if not snapshot.get("analysis_summary") and content:
        snapshot["analysis_summary"] = str(content).strip()[:400]

    if bundle:
        trend = bundle.get("trend_result") if isinstance(bundle.get("trend_result"), dict) else {}
        if trend:
            snapshot["trend_context"] = {
                "trend_status": trend.get("trend_summary", {}).get("trend_status")
                if isinstance(trend.get("trend_summary"), dict) else trend.get("trend_status"),
                "ma_alignment": trend.get("trend_summary", {}).get("ma_alignment")
                if isinstance(trend.get("trend_summary"), dict) else trend.get("ma_alignment"),
                "trend_strength": trend.get("trend_summary", {}).get("trend_strength")
                if isinstance(trend.get("trend_summary"), dict) else trend.get("trend_strength"),
            }
        latest_news = bundle.get("latest_news")
        if latest_news and not snapshot.get("latest_news"):
            first_news = latest_news[0] if isinstance(latest_news, list) and latest_news else {}
            if isinstance(first_news, dict):
                snapshot["latest_news"] = first_news.get("title") or ""

    compact_risks = []
    for flag in risk_flags or []:
        if isinstance(flag, dict):
            compact_risks.append({
                "category": flag.get("category", ""),
                "severity": flag.get("severity", "medium"),
                "description": flag.get("description", ""),
            })
    if compact_risks:
        snapshot["risk_flags"] = compact_risks[:6]

    return snapshot


def apply_snapshot_to_context(
    context: Optional[Dict[str, Any]],
    snapshot: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Merge a session snapshot into an executor context."""
    merged = dict(context or {})
    if not isinstance(snapshot, dict):
        return merged

    if snapshot.get("stock_code"):
        merged.setdefault("stock_code", snapshot["stock_code"])
    if snapshot.get("stock_name"):
        merged.setdefault("stock_name", snapshot["stock_name"])
    if snapshot.get("current_price") is not None:
        merged.setdefault("previous_price", snapshot.get("current_price"))
    if snapshot.get("change_pct") is not None:
        merged.setdefault("previous_change_pct", snapshot.get("change_pct"))
    if snapshot.get("analysis_summary"):
        merged.setdefault("previous_analysis_summary", snapshot.get("analysis_summary"))
    if snapshot.get("key_levels"):
        merged.setdefault("previous_strategy", snapshot.get("key_levels"))
    merged.setdefault("analysis_snapshot", snapshot)
    return merged


def should_answer_from_snapshot(
    message: str,
    snapshot: Optional[Dict[str, Any]],
    context: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True when a follow-up can be answered from cached snapshot only."""
    if not isinstance(snapshot, dict) or not snapshot.get("stock_code"):
        return False
    if should_refresh_analysis(message):
        return False

    current_code = str((context or {}).get("stock_code") or "").strip().upper()
    snapshot_code = str(snapshot.get("stock_code") or "").strip().upper()
    if current_code and current_code != snapshot_code:
        return False

    mentioned_code = extract_stock_code_from_text(message)
    if mentioned_code and mentioned_code.strip().upper() != snapshot_code:
        return False

    return True

@dataclass
class ConversationSession:
    """A single multi-turn conversation session."""
    session_id: str
    context: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    last_active: datetime = field(default_factory=datetime.now)

    def add_message(self, role: str, content: str):
        """Add a message to the session history."""
        get_db().save_conversation_message(self.session_id, role, content)
        self.last_active = datetime.now()

    def update_context(self, key: str, value: Any):
        """Update session context."""
        self.context[key] = value
        self.last_active = datetime.now()

    def get_history(self) -> List[Dict[str, Any]]:
        """Get message history."""
        messages = get_db().get_conversation_history(self.session_id)
        return messages

    def get_context(self) -> Dict[str, Any]:
        """Get compact session context."""
        return dict(self.context)

class ConversationManager:
    """Manages multiple conversation sessions with TTL."""
    
    def __init__(self, ttl_minutes: int = 30):
        self._sessions: Dict[str, ConversationSession] = {}
        self.ttl = timedelta(minutes=ttl_minutes)
        self._lock = threading.RLock()

    def get_or_create(self, session_id: str) -> ConversationSession:
        """Get an existing session or create a new one."""
        with self._lock:
            self._cleanup_expired()

            if session_id not in self._sessions:
                self._sessions[session_id] = ConversationSession(session_id=session_id)
                logger.info(f"Created new conversation session: {session_id}")
            else:
                # Update last active time
                self._sessions[session_id].last_active = datetime.now()

            return self._sessions[session_id]

    def add_message(self, session_id: str, role: str, content: str):
        """Add a message to a session."""
        session = self.get_or_create(session_id)
        session.add_message(role, content)

    def get_history(self, session_id: str) -> List[Dict[str, Any]]:
        """Get message history for a session."""
        session = self.get_or_create(session_id)
        return session.get_history()

    def clear(self, session_id: str):
        """Clear a session."""
        with self._lock:
            if session_id in self._sessions:
                del self._sessions[session_id]
                logger.info(f"Cleared conversation session: {session_id}")
        # We don't delete from DB here to keep history, or we could add a delete method.
        # For now, just clear from memory.

    def _cleanup_expired(self):
        """Remove expired sessions."""
        with self._lock:
            now = datetime.now()
            expired = [
                sid for sid, session in self._sessions.items()
                if now - session.last_active > self.ttl
            ]
            for sid in expired:
                del self._sessions[sid]
                logger.info(f"Cleaned up expired conversation session: {sid}")

# Global instance
conversation_manager = ConversationManager()
