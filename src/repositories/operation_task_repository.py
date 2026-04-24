# -*- coding: utf-8 -*-
"""
===================================
通用后台任务持久化仓储
===================================

职责：
1. 保存 operation task 的状态快照
2. 读取任务清单、单任务详情
3. 提供状态统计与终态清理能力
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import desc

from src.storage import DatabaseManager, OperationTask

logger = logging.getLogger(__name__)


class OperationTaskRepository:
    """Repository for `operation_tasks` persistence."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        """
        初始化仓储。

        Args:
            db_manager: 可选的数据库管理器。
        """
        self.db = db_manager or DatabaseManager.get_instance()

    @staticmethod
    def _safe_json_dumps(value: Any) -> str:
        if value is None:
            return "{}"
        try:
            return json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return json.dumps(str(value), ensure_ascii=False)

    @staticmethod
    def _safe_json_loads(value: Optional[str], *, default: Any) -> Any:
        if value is None:
            return default

        if isinstance(value, (dict, list)):
            return value

        if not value:
            return default

        try:
            return json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return default

    def _to_payload(self, row: OperationTask) -> Dict[str, Any]:
        return {
            "task_id": row.task_id,
            "task_type": row.task_type,
            "title": row.title,
            "status": row.status,
            "progress": row.progress,
            "message": row.message,
            "result": self._safe_json_loads(row.result_json, default=None),
            "error": row.error,
            "metadata": self._safe_json_loads(row.metadata_json, default={}),
            "created_at": row.created_at,
            "started_at": row.started_at,
            "completed_at": row.completed_at,
        }

    @staticmethod
    def _to_datetime(value: Optional[Any]) -> Optional[datetime]:
        if value is None or isinstance(value, datetime):
            return value

        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return None

        return None

    def upsert_task(
        self,
        task_payload: Dict[str, Any],
        *,
        persist_result: bool = True,
    ) -> None:
        """Insert-or-replace task snapshot by `task_id`."""
        task_id = task_payload.get("task_id")
        if not task_id:
            logger.debug("忽略无效任务快照：缺少 task_id")
            return

        try:
            with self.db.session_scope() as session:
                row = session.query(OperationTask).filter_by(task_id=task_id).one_or_none()
                if row is None:
                    row = OperationTask(task_id=task_id)
                    session.add(row)

                row.task_id = task_id
                row.task_type = str(task_payload.get("task_type", "")).strip()
                row.title = str(task_payload.get("title", "")).strip() or "任务"
                row.status = str(task_payload.get("status", "pending")).strip()
                row.progress = int(task_payload.get("progress", 0) or 0)
                row.message = task_payload.get("message")
                if persist_result:
                    row.result_json = self._safe_json_dumps(task_payload.get("result"))
                row.error = task_payload.get("error")
                row.metadata_json = self._safe_json_dumps(task_payload.get("metadata") or {})
                row.created_at = self._to_datetime(task_payload.get("created_at")) or row.created_at
                row.started_at = self._to_datetime(task_payload.get("started_at"))
                row.completed_at = self._to_datetime(task_payload.get("completed_at"))
        except Exception:
            logger.warning("保存 operation task 快照失败", exc_info=True)

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        try:
            with self.db.session_scope() as session:
                row = session.query(OperationTask).filter_by(task_id=task_id).one_or_none()
                if row is None:
                    return None
                return self._to_payload(row)
        except Exception:
            logger.debug("读取 operation task 详情失败: %s", task_id, exc_info=True)
            return None

    def list_tasks(self, limit: int = 100) -> List[Dict[str, Any]]:
        """List tasks by created time descending."""
        if limit <= 0:
            return []

        try:
            with self.db.session_scope() as session:
                rows = (
                    session.query(OperationTask)
                    .order_by(desc(OperationTask.created_at))
                    .limit(limit)
                    .all()
                )
                return [self._to_payload(row) for row in rows]
        except Exception:
            logger.debug("读取 operation task 列表失败", exc_info=True)
            return []

    def get_stats(self) -> Dict[str, int]:
        """Return total / pending / processing counts from database."""
        try:
            with self.db.session_scope() as session:
                return {
                    "total": int(session.query(OperationTask).count()),
                    "pending": int(session.query(OperationTask).filter_by(status="pending").count()),
                    "processing": int(session.query(OperationTask).filter_by(status="processing").count()),
                }
        except Exception:
            logger.debug("读取 operation task 统计失败", exc_info=True)
            return {"total": 0, "pending": 0, "processing": 0}

    def delete_task(self, task_id: str) -> None:
        try:
            with self.db.session_scope() as session:
                session.query(OperationTask).filter_by(task_id=task_id).delete(synchronize_session=False)
        except Exception:
            logger.warning("删除 operation task 快照失败: %s", task_id, exc_info=True)

    def prune_terminal_tasks(self, keep_latest: int = 100) -> int:
        """Keep only the most recent `keep_latest` terminal tasks."""
        if keep_latest <= 0:
            return 0

        try:
            with self.db.session_scope() as session:
                terminal = (
                    session.query(OperationTask)
                    .filter(OperationTask.status.in_(["completed", "failed"]))
                    .all()
                )
                terminal.sort(
                    key=lambda row: row.completed_at or row.created_at or datetime.min,
                    reverse=True,
                )
                stale_rows = terminal[keep_latest:]
                stale_ids = [row.id for row in stale_rows if row.id is not None]
                if not stale_ids:
                    return 0

                deleted = (
                    session.query(OperationTask)
                    .filter(OperationTask.id.in_(stale_ids))
                    .delete(synchronize_session=False)
                )
                return int(deleted)
        except Exception:
            logger.warning("清理历史 operation task 失败", exc_info=True)
            return 0
