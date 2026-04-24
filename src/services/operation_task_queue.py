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

from src.repositories.operation_task_repository import OperationTaskRepository

if TYPE_CHECKING:
    from asyncio import Queue as AsyncQueue

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, Optional[str]], None]
TaskRunner = Callable[[ProgressCallback], Any]


class OperationTaskCancelledError(RuntimeError):
    """Raised when a background operation task is cancelled during shutdown."""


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

    def __init__(
        self,
        max_workers: int = 2,
        *,
        repository: Optional[OperationTaskRepository] = None,
    ):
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
        self._repository = repository or OperationTaskRepository()
        self._shutdown = False
        self._initialized = True

        self._load_historical_tasks()
        logger.info("[OperationTaskQueue] 初始化完成，最大并发: %s", max_workers)

    @property
    def executor(self) -> ThreadPoolExecutor:
        if self._shutdown:
            raise RuntimeError("后台任务队列已关闭，请重新初始化后再提交任务。")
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
            if self._shutdown:
                raise RuntimeError("后台任务队列已关闭，请重新初始化后再提交任务。")
            self._tasks[task_id] = task_info
            self._persist_task(task_info)
            self._futures[task_id] = self.executor.submit(self._execute_task, task_id, runner)

        self._broadcast_event("task_created", task_info.to_dict())
        return task_info.copy()

    def get_task(self, task_id: str) -> Optional[OperationTaskInfo]:
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is not None:
                return task.copy()

            persisted = self._repository.get_task(task_id)
            if persisted is None:
                return None
            return self._task_from_payload(persisted)

    def list_tasks(self) -> List[OperationTaskInfo]:
        with self._data_lock:
            ordered = sorted(
                self._tasks.values(),
                key=lambda item: item.created_at,
                reverse=True,
            )
            if ordered:
                return [task.copy() for task in ordered]

            persisted_tasks = self._repository.list_tasks(limit=self._max_history)
            return [
                task_info
                for task_info in [
                    self._task_from_payload(payload) for payload in persisted_tasks
                ]
                if task_info is not None
            ]

    def list_pending_tasks(self) -> List[OperationTaskInfo]:
        with self._data_lock:
            return [
                task.copy()
                for task in sorted(self._tasks.values(), key=lambda item: item.created_at, reverse=True)
                if task.status in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}
            ]

    def get_stats(self) -> Dict[str, int]:
        return self._repository.get_stats()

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
            self._raise_if_task_cancelled(task_id)
            self._update_progress(task_id, progress=progress, message=message)

        try:
            self._raise_if_task_cancelled(task_id)
            result = runner(progress_callback)
            self._raise_if_task_cancelled(task_id)
        except OperationTaskCancelledError as exc:
            logger.info("[OperationTaskQueue] 任务已取消: %s", exc)
            return
        except Exception as exc:
            logger.error("[OperationTaskQueue] 任务执行失败: %s", exc, exc_info=True)
            self._mark_failed(task_id, error=str(exc))
            return

        self._mark_completed(task_id, result=result)

    def _mark_started(self, task_id: str, *, message: Optional[str] = None) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None or task.status != OperationTaskStatus.PENDING:
                return
            task.status = OperationTaskStatus.PROCESSING
            task.started_at = datetime.now()
            task.progress = max(task.progress, 5)
            if message:
                task.message = message
            self._persist_task(task)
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
            self._persist_task(task)
            payload = task.to_dict()

        if payload:
            self._broadcast_event("task_progress", payload)

    def _mark_completed(self, task_id: str, *, result: Any) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None or task.status not in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}:
                return
            task.status = OperationTaskStatus.COMPLETED
            task.progress = 100
            task.result = result
            task.message = task.message or "任务已完成"
            task.completed_at = datetime.now()
            self._persist_task(task, include_result=True)
            payload = task.to_dict(include_result=True)
            self._futures.pop(task_id, None)
            self._cleanup_history_locked()

        if payload:
            self._broadcast_event("task_completed", payload)

    def _mark_failed(self, task_id: str, *, error: str) -> None:
        payload: Optional[Dict[str, Any]] = None
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None or task.status not in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}:
                return
            task.status = OperationTaskStatus.FAILED
            task.progress = min(max(task.progress, 5), 100)
            task.error = error
            task.message = task.message or "任务执行失败"
            task.completed_at = datetime.now()
            self._persist_task(task, include_result=False)
            payload = task.to_dict()
            self._futures.pop(task_id, None)
            self._cleanup_history_locked()

        if payload:
            self._broadcast_event("task_failed", payload)

    def _cleanup_history_locked(self) -> None:
        try:
            _ = self._repository.prune_terminal_tasks(self._max_history)
        except Exception:
            logger.debug("[OperationTaskQueue] 清理持久化历史失败", exc_info=True)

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

    def _load_historical_tasks(self) -> None:
        try:
            rows = self._repository.list_tasks(limit=self._max_history)
        except Exception:
            logger.debug("[OperationTaskQueue] 加载历史任务失败", exc_info=True)
            return

        if not rows:
            return

        now = datetime.now()
        with self._data_lock:
            for payload in rows:
                task = self._task_from_payload(payload)
                if task is None:
                    continue
                self._tasks[task.task_id] = task

            stale_ids = []
            for task in self._tasks.values():
                if task.status not in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}:
                    continue
                task.status = OperationTaskStatus.FAILED
                task.progress = min(max(task.progress, 5), 100)
                task.error = task.error or "服务重启后任务状态不可恢复"
                task.message = task.message or "服务重启后任务中断"
                task.completed_at = now
                stale_ids.append(task.task_id)

            for task_id in stale_ids:
                task = self._tasks.get(task_id)
                if task is None:
                    continue
                self._persist_task(task, include_result=False)

    def _task_from_payload(self, payload: Dict[str, Any]) -> Optional[OperationTaskInfo]:
        task_type = self._normalize_task_type(payload.get("task_type"))
        status = self._normalize_status(payload.get("status"))
        if task_type is None or status is None:
            return None

        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            return None

        return OperationTaskInfo(
            task_id=task_id,
            task_type=task_type,
            title=str(payload.get("title") or "任务"),
            status=status,
            progress=max(0, min(int(payload.get("progress") or 0), 100)),
            message=payload.get("message"),
            result=payload.get("result"),
            error=payload.get("error"),
            metadata=payload.get("metadata") or {},
            created_at=self._normalize_datetime(payload.get("created_at")) or datetime.now(),
            started_at=self._normalize_datetime(payload.get("started_at")),
            completed_at=self._normalize_datetime(payload.get("completed_at")),
        )

    @staticmethod
    def _normalize_task_type(value: Any) -> Optional[OperationTaskType]:
        if isinstance(value, OperationTaskType):
            return value
        if value is None:
            return None
        try:
            return OperationTaskType(str(value).strip().lower())
        except ValueError:
            return None

    @staticmethod
    def _normalize_status(value: Any) -> Optional[OperationTaskStatus]:
        if isinstance(value, OperationTaskStatus):
            return value
        if value is None:
            return None
        try:
            return OperationTaskStatus(str(value).strip().lower())
        except ValueError:
            return None

    @staticmethod
    def _normalize_datetime(value: Any) -> Optional[datetime]:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return None
        return None

    def _persist_task(
        self,
        task: OperationTaskInfo,
        *,
        include_result: bool = False,
    ) -> None:
        self._repository.upsert_task(
            task.to_dict(include_result=include_result),
            persist_result=include_result,
        )

    def _raise_if_task_cancelled(self, task_id: str) -> None:
        with self._data_lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise OperationTaskCancelledError(f"后台任务 {task_id} 不存在或已被清理。")
            if task.status == OperationTaskStatus.FAILED and task.error == "服务关闭，后台任务已取消":
                raise OperationTaskCancelledError(f"后台任务 {task_id} 因服务关闭被取消。")

    def _fail_inflight_tasks_for_shutdown(self) -> None:
        payloads: List[Dict[str, Any]] = []
        now = datetime.now()

        with self._data_lock:
            for task in self._tasks.values():
                if task.status not in {OperationTaskStatus.PENDING, OperationTaskStatus.PROCESSING}:
                    continue
                task.status = OperationTaskStatus.FAILED
                task.progress = min(max(task.progress, 5), 100)
                task.error = "服务关闭，后台任务已取消"
                task.message = "服务关闭，后台任务已取消"
                task.completed_at = now
                self._persist_task(task, include_result=False)
                payloads.append(task.to_dict())

            self._futures.clear()
            self._cleanup_history_locked()

        for payload in payloads:
            self._broadcast_event("task_failed", payload)

    def shutdown(self, *, wait: bool = False, cancel_futures: bool = True) -> None:
        executor_to_shutdown: Optional[ThreadPoolExecutor] = None
        with self._data_lock:
            if self._shutdown:
                executor_to_shutdown = self._executor
                self._executor = None
            else:
                self._shutdown = True
                self._fail_inflight_tasks_for_shutdown()
                executor_to_shutdown = self._executor
                self._executor = None

        if executor_to_shutdown is not None:
            executor_to_shutdown.shutdown(wait=wait, cancel_futures=cancel_futures)

        with self._subscribers_lock:
            self._subscribers.clear()
            self._main_loop = None

        with self.__class__._instance_lock:
            if self.__class__._instance is self:
                self.__class__._instance = None

        logger.info("[OperationTaskQueue] 线程池已关闭 (wait=%s, cancel_futures=%s)", wait, cancel_futures)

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


def get_operation_task_queue_if_initialized() -> Optional[OperationTaskQueue]:
    """Return existing singleton without creating it."""

    return OperationTaskQueue._instance


def shutdown_operation_task_queue_if_initialized(
    *,
    wait: bool = False,
    cancel_futures: bool = True,
) -> None:
    """Shutdown the background operation queue if it was initialized."""
    queue = get_operation_task_queue_if_initialized()
    if queue is None:
        return
    queue.shutdown(wait=wait, cancel_futures=cancel_futures)
