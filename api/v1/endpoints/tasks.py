# -*- coding: utf-8 -*-
"""Generic background operation task endpoints."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.operation_tasks import (
    OperationTaskDetail,
    OperationTaskInfo,
    OperationTaskListResponse,
)
from src.services.operation_task_queue import (
    OperationTaskInfo as QueueTaskInfo,
    OperationTaskStatus,
    get_operation_task_queue,
)

router = APIRouter()


@router.get(
    "",
    response_model=OperationTaskListResponse,
    responses={200: {"description": "后台任务列表"}},
    summary="获取后台任务列表",
)
def list_operation_tasks() -> OperationTaskListResponse:
    task_queue = get_operation_task_queue()
    stats = task_queue.get_stats()
    tasks = [
        OperationTaskInfo(**task.to_dict())
        for task in task_queue.list_tasks()
    ]
    return OperationTaskListResponse(
        total=stats["total"],
        pending=stats["pending"],
        processing=stats["processing"],
        tasks=tasks,
    )


@router.get(
    "/stream",
    responses={200: {"description": "SSE 事件流", "content": {"text/event-stream": {}}}},
    summary="后台任务状态 SSE 流",
)
async def operation_task_stream():
    async def event_generator():
        task_queue = get_operation_task_queue()
        event_queue: asyncio.Queue = asyncio.Queue()
        task_queue.subscribe(event_queue)

        try:
            yield _format_sse_event("connected", {"message": "Connected to operation task stream"})

            for task in task_queue.list_tasks():
                yield _format_task_snapshot_event(task)

            while True:
                try:
                    event = await asyncio.wait_for(event_queue.get(), timeout=30)
                    yield _format_sse_event(event["type"], event["data"])
                except asyncio.TimeoutError:
                    yield _format_sse_event("heartbeat", {"timestamp": datetime.now().isoformat()})
        except asyncio.CancelledError:
            pass
        finally:
            task_queue.unsubscribe(event_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{task_id}",
    response_model=OperationTaskDetail,
    responses={
        200: {"description": "后台任务详情"},
        404: {"description": "任务不存在", "model": ErrorResponse},
    },
    summary="查询后台任务详情",
)
def get_operation_task(task_id: str) -> OperationTaskDetail:
    task = get_operation_task_queue().get_task(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": f"任务 {task_id} 不存在或已过期"},
        )
    return OperationTaskDetail(**task.to_dict(include_result=True))


def _format_sse_event(event_type: str, data: Dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _format_task_snapshot_event(task: QueueTaskInfo) -> str:
    include_result = task.status == OperationTaskStatus.COMPLETED
    event_type = {
        OperationTaskStatus.PENDING: "task_created",
        OperationTaskStatus.PROCESSING: "task_progress",
        OperationTaskStatus.COMPLETED: "task_completed",
        OperationTaskStatus.FAILED: "task_failed",
    }[task.status]
    return _format_sse_event(event_type, task.to_dict(include_result=include_result))
