# -*- coding: utf-8 -*-
"""API endpoints for the multi-strategy stock screener."""

import logging
from typing import Union

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.operation_tasks import OperationTaskAccepted
from api.v1.schemas.screener import StockScreenerResponse, StockScreenerRunRequest
from src.services.operation_task_queue import OperationTaskType, get_operation_task_queue
from src.services.stock_screener_service import StockScreenerService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/run",
    response_model=StockScreenerResponse,
    responses={
        200: {"description": "选股结果"},
        202: {"description": "后台选股任务已接受", "model": OperationTaskAccepted},
        400: {"description": "请求参数错误", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="运行多策略选股系统",
    description=(
        "按市场、股票池来源与选股策略运行筛选。"
        "当前支持 ultra_short / short_term / long_term / hot_theme / popular / undervalued 六种策略。"
    ),
)
def run_stock_screener(payload: StockScreenerRunRequest) -> Union[StockScreenerResponse, JSONResponse]:
    service = StockScreenerService()
    try:
        request_data = payload.model_dump()
        async_mode = bool(request_data.pop("async_mode", False))
        if async_mode:
            task = get_operation_task_queue().submit_task(
                task_type=OperationTaskType.SCREENER,
                title=_build_screener_task_title(payload.strategy.value, payload.market.value),
                metadata={
                    "strategy": payload.strategy.value,
                    "market": payload.market.value,
                    "universe_type": payload.universe_type.value,
                    "candidate_limit": payload.candidate_limit,
                    "result_limit": payload.result_limit,
                },
                runner=lambda progress_callback: StockScreenerService().run_screener(
                    **request_data,
                    progress_callback=progress_callback,
                ),
            )
            return JSONResponse(
                status_code=202,
                content=OperationTaskAccepted(
                    task_id=task.task_id,
                    task_type=task.task_type.value,
                    title=task.title,
                    status=task.status.value,
                    message=task.message,
                    metadata=task.metadata,
                ).model_dump(),
            )
        result = service.run_screener(**request_data)
        return StockScreenerResponse.model_validate(result)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": "bad_request", "message": str(exc)},
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("运行选股系统失败: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": "运行选股系统失败"},
        )


def _build_screener_task_title(strategy: str, market: str) -> str:
    return f"选股任务 · {strategy} · {market.upper()}"
