# -*- coding: utf-8 -*-
"""Schemas for generic background operation tasks."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class OperationTaskTypeEnum(str, Enum):
    BACKTEST = "backtest"
    SCREENER = "screener"


class OperationTaskAccepted(BaseModel):
    task_id: str = Field(..., description="任务 ID")
    task_type: OperationTaskTypeEnum = Field(..., description="任务类型")
    title: str = Field(..., description="任务标题")
    status: str = Field(..., description="任务状态", pattern="^(pending|processing)$")
    message: Optional[str] = Field(None, description="提示信息")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="任务附加元数据")


class OperationTaskInfo(BaseModel):
    task_id: str
    task_type: OperationTaskTypeEnum
    title: str
    status: str = Field(..., pattern="^(pending|processing|completed|failed)$")
    progress: int = Field(..., ge=0, le=100)
    message: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: str
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None


class OperationTaskDetail(OperationTaskInfo):
    result: Optional[Any] = Field(None, description="任务完成后的结果载荷")


class OperationTaskListResponse(BaseModel):
    total: int
    pending: int
    processing: int
    tasks: List[OperationTaskInfo] = Field(default_factory=list)
