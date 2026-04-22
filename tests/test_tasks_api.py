# -*- coding: utf-8 -*-
"""Contract tests for generic background task SSE snapshots."""

import asyncio
import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from api.v1.endpoints.tasks import operation_task_stream
from src.services.operation_task_queue import OperationTaskInfo, OperationTaskStatus, OperationTaskType


class OperationTasksApiTestCase(unittest.TestCase):
    def test_operation_task_stream_replays_all_task_states_after_subscribe(self) -> None:
        mock_queue = MagicMock()
        timestamp = datetime(2026, 4, 22, 10, 0, 0)
        mock_queue.list_tasks.return_value = [
            OperationTaskInfo(
                task_id="task-completed-1",
                task_type=OperationTaskType.BACKTEST,
                title="回测任务 · TSLA",
                status=OperationTaskStatus.COMPLETED,
                progress=100,
                message="回测已完成",
                metadata={"code": "TSLA"},
                result={"processed": 3, "saved": 3},
                created_at=timestamp,
                started_at=timestamp,
                completed_at=timestamp,
            ),
            OperationTaskInfo(
                task_id="task-failed-1",
                task_type=OperationTaskType.SCREENER,
                title="选股任务 · hot_theme · CN",
                status=OperationTaskStatus.FAILED,
                progress=72,
                message="选股失败",
                error="provider timeout",
                metadata={"strategy": "hot_theme"},
                created_at=timestamp,
                started_at=timestamp,
                completed_at=timestamp,
            ),
            OperationTaskInfo(
                task_id="task-processing-1",
                task_type=OperationTaskType.SCREENER,
                title="选股任务 · popular · US",
                status=OperationTaskStatus.PROCESSING,
                progress=48,
                message="正在补新闻",
                metadata={"strategy": "popular"},
                created_at=timestamp,
                started_at=timestamp,
            ),
            OperationTaskInfo(
                task_id="task-pending-1",
                task_type=OperationTaskType.BACKTEST,
                title="回测任务 · AAPL",
                status=OperationTaskStatus.PENDING,
                progress=0,
                message="任务已加入后台队列",
                metadata={"code": "AAPL"},
                created_at=timestamp,
            ),
        ]

        async def collect_events():
            with patch("api.v1.endpoints.tasks.get_operation_task_queue", return_value=mock_queue):
                response = await operation_task_stream()
                chunks = []
                try:
                    async for chunk in response.body_iterator:
                        chunks.append(chunk)
                        if len(chunks) >= 5:
                            break
                finally:
                    await response.body_iterator.aclose()
                return chunks

        chunks = asyncio.run(collect_events())
        events = []
        for chunk in chunks:
            if isinstance(chunk, bytes):
                chunk = chunk.decode()
            lines = chunk.strip().splitlines()
            event_name = lines[0].removeprefix("event: ")
            event_data = json.loads(lines[1].removeprefix("data: "))
            events.append({"event": event_name, "data": event_data})

        self.assertEqual(
            [event["event"] for event in events],
            ["connected", "task_completed", "task_failed", "task_progress", "task_created"],
        )
        self.assertEqual(events[1]["data"]["result"], {"processed": 3, "saved": 3})
        self.assertEqual(events[2]["data"]["status"], "failed")
        self.assertEqual(events[3]["data"]["status"], "processing")
        self.assertEqual(events[4]["data"]["status"], "pending")

        method_names = [call[0] for call in mock_queue.method_calls]
        self.assertLess(method_names.index("subscribe"), method_names.index("list_tasks"))
        mock_queue.unsubscribe.assert_called_once()


if __name__ == "__main__":
    unittest.main()
