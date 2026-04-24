# -*- coding: utf-8 -*-
"""Persistence behavior tests for operation task queue."""

import os
import tempfile
import threading
import unittest
import time
from datetime import datetime

from src.config import Config
from src.repositories.operation_task_repository import OperationTaskRepository
from src.storage import DatabaseManager
from src.services.operation_task_queue import (
    OperationTaskQueue,
    OperationTaskStatus,
    OperationTaskType,
    get_operation_task_queue_if_initialized,
    shutdown_operation_task_queue_if_initialized,
)


class OperationTaskQueuePersistenceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "test_tasks.db")

        os.environ["DATABASE_PATH"] = self._db_path
        Config._instance = None
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()
        self.repository = OperationTaskRepository(self.db)
        OperationTaskQueue._instance = None

    def tearDown(self) -> None:
        queue = getattr(OperationTaskQueue, "_instance", None)
        if queue is not None:
            queue.shutdown(wait=True, cancel_futures=True)
            OperationTaskQueue._instance = None
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()

    def test_completed_task_is_persisted_and_reloadable_after_restart(self) -> None:
        queue = OperationTaskQueue(repository=self.repository)
        task = queue.submit_task(
            task_type=OperationTaskType.BACKTEST,
            title="回测任务 · TSLA",
            runner=lambda _callback: {"code": "TSLA", "done": True},
        )
        future = None
        for _ in range(50):
            future = queue._futures.get(task.task_id)
            if future is not None:
                break
            time.sleep(0.05)
        self.assertIsNotNone(future)
        future.result(timeout=3)

        persisted = self.repository.get_task(task.task_id)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted["status"], "completed")

        queue.shutdown(wait=True, cancel_futures=True)
        OperationTaskQueue._instance = None
        reloaded = OperationTaskQueue(repository=self.repository)

        loaded = reloaded.get_task(task.task_id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.status, OperationTaskStatus.COMPLETED)
        self.assertEqual(loaded.result, {"code": "TSLA", "done": True})

    def test_inflight_task_is_marked_failed_when_recovered_after_restart(self) -> None:
        self.repository.upsert_task(
            {
                "task_id": "restart-pending-1",
                "task_type": "screener",
                "title": "选股任务 · hot_theme · CN",
                "status": "pending",
                "progress": 12,
                "message": "任务已加入后台队列",
                "metadata": {"strategy": "hot_theme"},
                "created_at": datetime(2026, 4, 22, 10, 0, 0).isoformat(),
            },
            persist_result=False,
        )

        reloaded = OperationTaskQueue(repository=self.repository)
        recovered = reloaded.get_task("restart-pending-1")
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.status, OperationTaskStatus.FAILED)
        self.assertEqual(recovered.error, "服务重启后任务状态不可恢复")

    def test_shutdown_helper_resets_singleton_even_without_executor(self) -> None:
        OperationTaskQueue(repository=self.repository)
        self.repository.upsert_task(
            {
                "task_id": "restart-pending-2",
                "task_type": "backtest",
                "title": "回测任务 · NVDA",
                "status": "processing",
                "progress": 40,
                "message": "任务开始执行",
                "metadata": {"code": "NVDA"},
                "created_at": datetime(2026, 4, 22, 11, 0, 0).isoformat(),
                "started_at": datetime(2026, 4, 22, 11, 1, 0).isoformat(),
            },
            persist_result=False,
        )

        shutdown_operation_task_queue_if_initialized(wait=False, cancel_futures=True)

        self.assertIsNone(get_operation_task_queue_if_initialized())

        reloaded = OperationTaskQueue(repository=self.repository)
        recovered = reloaded.get_task("restart-pending-2")
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.status, OperationTaskStatus.FAILED)
        self.assertEqual(recovered.error, "服务重启后任务状态不可恢复")

    def test_shutdown_marks_running_task_failed_and_stops_late_writeback(self) -> None:
        queue = OperationTaskQueue(repository=self.repository)
        started = threading.Event()

        def _runner(progress_callback):
            started.set()
            while True:
                progress_callback(35, "still running")
                time.sleep(0.01)

        task = queue.submit_task(
            task_type=OperationTaskType.SCREENER,
            title="选股任务 · shutdown-check",
            runner=_runner,
        )

        future = None
        for _ in range(50):
            future = queue._futures.get(task.task_id)
            if future is not None:
                break
            time.sleep(0.02)
        self.assertIsNotNone(future)
        self.assertTrue(started.wait(timeout=1))

        queue.shutdown(wait=False, cancel_futures=True)
        future.result(timeout=1)

        persisted = self.repository.get_task(task.task_id)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted["status"], "failed")
        self.assertEqual(persisted["error"], "服务关闭，后台任务已取消")
