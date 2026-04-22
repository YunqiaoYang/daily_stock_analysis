# -*- coding: utf-8 -*-
"""Generic background task queue for long-running operations."""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

if TYPE_CHECKING:
    from asyncio import Queue as AsyncQueue

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, Optional[str]], None]
TaskRunner = Callable[[ProgressCallback], Any]


class OperationTaskStatus(str, Enum):
    """Background task lifecycle."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class OperationTaskType(str, Enum):
    """Supported operation task types."""

    BACKTEST = "backtest"
    SCREENER = "screener"


@dataclass
class OperationTaskInfo:
    """Serializable background task state."""

    task_id: str
    task_type: OperationTaskType
    title: str
    status: OperationTaskStatus = OperationTaskStatus.PENDING
    progress: int = 0
    message: Optional[str] = None
    result: Optional[Any] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    def to_dict(self, *, include_result: bool = False) -> Dict[str, Any]:
        payload = {
            "task_id": self.task_id,
            "task_type": self.task_type.value,
            "title": self.title,
            "status": self.status.value,
            "progress": self.progress,
            "message": self.message,
            "metadata": dict(self.metadata),
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "error": self.error,
        }
        if include_result:
            payload["result"] = self.result
        return payload

    def copy(self) -> "OperationTaskInfo":
        return OperationTaskInfo(
            task_id=self.task_id,
            task_type=self.task_type,
            title=self.title,
            status=self.status,
            progress=self.progress,
            message=self.message,
            result=self.result,
            error=self.error,
            metadata=dict(self.metadata),
            created_at=self.created_at,
            started_at=self.started_at,
            completed_at=self.completed_at,
        )


class OperationTaskQueue:
    """Thread-pool backed singleton queue for non-analysis operations."""

    _instance: Optional["OperationTaskQueue"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, max_workers: int = 2):
        if hasattr(self, "_initialized") and self._initialized:
            return

        self._max_workers = max_workers
        self._executor: Optional[ThreadPoolExecutor] = None
        self._tasks: Dict[str, OperationTaskInfo] = {}
        self._futures: Dict[str, Future] = {}
        self._subscribers: List["AsyncQueue"] = []
        self._subscribers_lock = threading.Lock()
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None
        self._data_lock = threading.RLock()
        self._max_history = 100
        self._initialized = True

        logger.info("[OperationTaskQueue] 初始化完成，最大并发: %s", max_workers)

    @property
    def executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self._max_workers,
                thread_name_prefix="operation_task_",
            )
        return self._executor

    def submit_task(
        self,
        *,
        task_type: OperationTaskType | str,
        title: str,
        runner: TaskRunner,
        message: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> OperationTaskInfo:
        task_enum = OperationTaskType(task_type)
        task_id = uuid.uuid4().hex
        task_info = OperationTaskInfo(
            task_id=task_id,
            task_type=task_enum,
            title=title,
            status=OperationTaskStatus.PENDING,
            progress=0,
            message=message or "任务已加入后台队列",
            metadata=dict(metadata or {}),
        )

        with self._data_lock:
            self._tasks[task_id] = task_info
            self._futures[task_id] = self.executor.submit(self._execute_task, task_id, runner)

        self._broadcast_event("task_created", task_info.to_dict())
        return task_info.copy()

    def get_task(self, task_id: str) -> Optional[OperationTaskInfo]:
        with self._data_lock:
            task = self._tasks.get(task_id)
            return task.copy() if task else None

    def list_tasks(self) -> List[OperationTaskInfo]:
        with self._data_lock:
            ordered = sorted(
                self._tasks.values(),
                key=lambda item: item.created_at,
                reverse=True,
            )
            return [task.copy() for task in ordered]

    def list_pending_tasks(self) -> List[OperationTaskInfo]:
        with self._data_lock:
            return [
                task.copy()
                for task in sorted(self._tasks.values(), key=lambda item: item.created_at, reverse=True)
                if task.status in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}
            ]

    def get_stats(self) -> Dict[str, int]:
        with self._data_lock:
            pending = sum(1 for task in self._tasks.values() if task.status == OperationTaskStatus.PENDING)
            processing = sum(1 for task in self._tasks.values() if task.status == OperationTaskStatus.PROCESSING)
            return {
                "total": len(self._tasks),
                "pending": pending,
                "processing": processing,
            }

    def subscribe(self, queue: "AsyncQueue") -> None:
        with self._subscribers_lock:
            self._subscribers.append(queue)

        try:
            self._main_loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

    def unsubscribe(self, queue: "AsyncQueue") -> None:
        with self._subscribers_lock:
            if queue in self._subscribers:
                self._subscribers.remove(queue)

    def _execute_task(self, task_id: str, runner: TaskRunner) -> None:
        self._mark_started(task_id, message="任务开始执行")

        def progress_callback(progress: int, message: Optional[str] = None) -> None:
            self._update_progress(task_id, progress=progress, message=message)

        try:
            result = runner(progress_callback)
        except Exception as exc:
            logger.error("[OperationTaskQueue] 任务执行失败: %s", exc, exc_info=True)
            self._mark_failed(task_id, error=str(exc))
            return

        self._mark_completed(task_id, result=result)

    def _mark_started(self, task_id: str, *, message: Optional[str] = None) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.status = OperationTaskStatus.PROCESSING
            task.started_at = datetime.now()
            task.progress = max(task.progress, 5)
            if message:
                task.message = message
            payload = task.to_dict()

        if payload:
            self._broadcast_event("task_started", payload)

    def _update_progress(self, task_id: str, *, progress: int, message: Optional[str]) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None or task.status not in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}:
                return
            task.status = OperationTaskStatus.PROCESSING
            if task.started_at is None:
                task.started_at = datetime.now()
            next_progress = max(0, min(int(progress), 99))
            task.progress = max(task.progress, next_progress)
            if message:
                task.message = message
            payload = task.to_dict()

        if payload:
            self._broadcast_event("task_progress", payload)

    def _mark_completed(self, task_id: str, *, result: Any) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.status = OperationTaskStatus.COMPLETED
            task.progress = 100
            task.result = result
            task.message = task.message or "任务已完成"
            task.completed_at = datetime.now()
            payload = task.to_dict(include_result=True)
            self._futures.pop(task_id, None)
            self._cleanup_history_locked()

        if payload:
            self._broadcast_event("task_completed", payload)

    def _mark_failed(self, task_id: str, *, error: str) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.status = OperationTaskStatus.FAILED
            task.progress = min(max(task.progress, 5), 100)
            task.error = error
            task.message = task.message or "任务执行失败"
            task.completed_at = datetime.now()
            payload = task.to_dict()
            self._futures.pop(task_id, None)
            self._cleanup_history_locked()

        if payload:
            self._broadcast_event("task_failed", payload)

    def _cleanup_history_locked(self) -> None:
        terminal_tasks = [
            task
            for task in self._tasks.values()
            if task.status in {OperationTaskStatus.COMPLETED, OperationTaskStatus.FAILED}
        ]
        if len(terminal_tasks) <= self._max_history:
            return

        terminal_tasks.sort(
            key=lambda item: item.completed_at or item.created_at,
            reverse=True,
        )
        keep_ids = {task.task_id for task in terminal_tasks[: self._max_history]}
        stale_ids = [
            task.task_id
            for task in terminal_tasks[self._max_history :]
            if task.task_id not in keep_ids
        ]
        for task_id in stale_ids:
            self._tasks.pop(task_id, None)
            self._futures.pop(task_id, None)

    def _broadcast_event(self, event_type: str, data: Dict[str, Any]) -> None:
        with self._subscribers_lock:
            subscribers = list(self._subscribers)

        if not subscribers:
            return

        loop = self._main_loop
        if loop is None or not loop.is_running():
            return

        event = {"type": event_type, "data": data}
        for queue in subscribers:
            try:
                asyncio.run_coroutine_threadsafe(queue.put(event), loop)
            except Exception:
                logger.debug("[OperationTaskQueue] 推送 SSE 事件失败", exc_info=True)


def get_operation_task_queue() -> OperationTaskQueue:
    """Return the singleton background operation queue."""

    return OperationTaskQueue()
