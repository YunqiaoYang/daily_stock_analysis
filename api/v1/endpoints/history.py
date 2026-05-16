# -*- coding: utf-8 -*-
"""
===================================
历史记录接口
===================================

职责：
1. 提供 GET /api/v1/history 历史列表查询接口
2. 提供 GET /api/v1/history/{query_id} 历史详情查询接口
3. 兼容旧版 WebUI 使用的 GET /api/v1/history/detail/{id} 历史详情别名
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional, List

from fastapi import APIRouter, HTTPException, Query, Depends, Body

from api.deps import get_database_manager
from api.v1.schemas.history import (
    HistoryListResponse,
    HistoryItem,
    ReportFileItem,
    ReportFileListResponse,
    ReportFileContentResponse,
    DeleteHistoryRequest,
    DeleteHistoryResponse,
    NewsIntelItem,
    NewsIntelResponse,
    AnalysisReport,
    ReportMeta,
    ReportSummary,
    ReportStrategy,
    ReportDetails,
    MarkdownReportResponse,
)
from api.v1.schemas.common import ErrorResponse
from src.storage import DatabaseManager
from src.report_paths import get_reports_directory
from src.report_language import (
    get_sentiment_label,
    get_localized_stock_name,
    localize_operation_advice,
    localize_trend_prediction,
    normalize_report_language,
)
from src.services.history_service import HistoryService, MarkdownReportGenerationError
from src.utils.analysis_output import (
    extract_strategy_payload,
    normalize_strategy_point_value,
    round_numeric_payload,
)
from src.utils.data_processing import (
    normalize_model_used,
    extract_fundamental_detail_fields,
    extract_board_detail_fields,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _parse_stock_codes_param(stock_codes: Optional[str]) -> List[str]:
    if not stock_codes:
        return []
    return list(dict.fromkeys(
        item.strip()
        for item in stock_codes.split(",")
        if item and item.strip()
    ))


def _get_reports_directory() -> Path:
    return get_reports_directory()


def _build_report_file_title(filename: str) -> str:
    stem = Path(filename).stem
    compact = stem.replace("_", " ").strip()
    normalized = re.sub(r"\s+", " ", compact)
    # P1-D — Senior Trader Persona weekly reports must check FIRST because
    # the "weekly trader review" prefix overlaps the bare "report" string.
    if normalized.startswith("weekly trader review "):
        return normalized.replace("weekly trader review ", "资深交易员周报 ", 1)
    if normalized.startswith("report "):
        return normalized.replace("report ", "分析报告 ", 1)
    if normalized.startswith("market review "):
        return normalized.replace("market review ", "市场复盘 ", 1)
    return normalized or filename


def _build_report_file_item(file_path: Path) -> ReportFileItem:
    content = file_path.read_text(encoding="utf-8", errors="ignore")
    preview = re.sub(r"\s+", " ", content).strip()[:240] or None
    stat = file_path.stat()
    return ReportFileItem(
        filename=file_path.name,
        title=_build_report_file_title(file_path.name),
        file_size=int(stat.st_size),
        updated_at=datetime.fromtimestamp(stat.st_mtime).isoformat(),
        preview=preview,
    )


@router.get(
    "",
    response_model=HistoryListResponse,
    responses={
        200: {"description": "历史记录列表"},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取历史分析列表",
    description="分页获取历史分析记录摘要，支持按股票代码和日期范围筛选"
)
def get_history_list(
    stock_code: Optional[str] = Query(None, description="股票代码筛选"),
    stock_codes: Optional[str] = Query(None, description="股票代码列表筛选，逗号分隔"),
    start_date: Optional[str] = Query(None, description="开始日期 (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="结束日期 (YYYY-MM-DD)"),
    page: int = Query(1, ge=1, description="页码（从 1 开始）"),
    limit: int = Query(20, ge=1, le=100, description="每页数量"),
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> HistoryListResponse:
    """
    获取历史分析列表
    
    分页获取历史分析记录摘要，支持按股票代码和日期范围筛选
    
    Args:
        stock_code: 股票代码筛选
        start_date: 开始日期
        end_date: 结束日期
        page: 页码
        limit: 每页数量
        db_manager: 数据库管理器依赖
        
    Returns:
        HistoryListResponse: 历史记录列表
    """
    try:
        service = HistoryService(db_manager)
        
        # 使用 def 而非 async def，FastAPI 自动在线程池中执行
        result = service.get_history_list(
            stock_code=stock_code,
            stock_codes=_parse_stock_codes_param(stock_codes),
            start_date=start_date,
            end_date=end_date,
            page=page,
            limit=limit
        )
        
        # 转换为响应模型
        items = [
            HistoryItem(
                id=item.get("id"),
                query_id=item.get("query_id", ""),
                stock_code=item.get("stock_code", ""),
                stock_name=item.get("stock_name"),
                report_type=item.get("report_type"),
                sentiment_score=item.get("sentiment_score"),
                operation_advice=item.get("operation_advice"),
                created_at=item.get("created_at")
            )
            for item in result.get("items", [])
        ]
        
        return HistoryListResponse(
            total=result.get("total", 0),
            page=page,
            limit=limit,
            items=items
        )
        
    except Exception as e:
        logger.error(f"查询历史列表失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"查询历史列表失败: {str(e)}"
            }
        )


@router.get(
    "/report-files",
    response_model=ReportFileListResponse,
    responses={
        200: {"description": "报告文件列表"},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取报告 Markdown 文件列表",
    description="读取 reports 目录下的 Markdown 报告文件，供前端直接浏览完整报告文件。"
)
def get_report_files(
    limit: int = Query(20, ge=1, le=100, description="返回文件数量"),
) -> ReportFileListResponse:
    try:
        reports_dir = _get_reports_directory()
        if not reports_dir.exists():
            return ReportFileListResponse(total=0, items=[])

        files = sorted(
            [
                path for path in reports_dir.iterdir()
                if path.is_file() and path.suffix.lower() == ".md"
            ],
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        selected = files[:limit]
        items = [_build_report_file_item(file_path) for file_path in selected]
        return ReportFileListResponse(total=len(files), items=items)
    except Exception as e:
        logger.error(f"读取报告文件列表失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"读取报告文件列表失败: {str(e)}"
            }
        )


@router.get(
    "/report-files/{filename}",
    response_model=ReportFileContentResponse,
    responses={
        200: {"description": "报告文件内容"},
        404: {"description": "文件不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="读取单个 Markdown 报告文件",
    description="按文件名读取 reports 目录中的 Markdown 报告内容。"
)
def get_report_file_content(filename: str) -> ReportFileContentResponse:
    try:
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name.lower().endswith(".md"):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": f"未找到报告文件: {filename}"
                }
            )

        file_path = _get_reports_directory() / safe_name
        if not file_path.exists() or not file_path.is_file():
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": f"未找到报告文件: {filename}"
                }
            )

        stat = file_path.stat()
        return ReportFileContentResponse(
            filename=safe_name,
            title=_build_report_file_title(safe_name),
            updated_at=datetime.fromtimestamp(stat.st_mtime).isoformat(),
            content=file_path.read_text(encoding="utf-8", errors="ignore"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"读取报告文件失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"读取报告文件失败: {str(e)}"
            }
        )


@router.delete(
    "",
    response_model=DeleteHistoryResponse,
    responses={
        200: {"description": "删除成功"},
        400: {"description": "请求参数错误", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="删除历史分析记录",
    description="按历史记录主键 ID 批量删除分析历史"
)
def delete_history_records(
    request: DeleteHistoryRequest = Body(...),
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> DeleteHistoryResponse:
    """
    按主键 ID 批量删除历史分析记录。
    """
    record_ids = sorted({record_id for record_id in request.record_ids if record_id is not None})
    if not record_ids:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_request",
                "message": "record_ids 不能为空"
            }
        )

    try:
        service = HistoryService(db_manager)
        deleted = service.delete_history_records(record_ids)
        return DeleteHistoryResponse(deleted=deleted)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除历史记录失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"删除历史记录失败: {str(e)}"
            }
        )


@router.get(
    "/{record_id}",
    response_model=AnalysisReport,
    responses={
        200: {"description": "报告详情"},
        404: {"description": "报告不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取历史报告详情",
    description="根据分析历史记录 ID 或 query_id 获取完整的历史分析报告"
)
def get_history_detail(
    record_id: str,
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> AnalysisReport:
    """
    获取历史报告详情
    
    根据分析历史记录主键 ID 或 query_id 获取完整的历史分析报告。
    优先尝试按主键 ID（整数）查询，若参数不是合法整数则按 query_id 查询。
    
    Args:
        record_id: 分析历史记录主键 ID（整数）或 query_id（字符串）
        db_manager: 数据库管理器依赖
        
    Returns:
        AnalysisReport: 完整分析报告
        
    Raises:
        HTTPException: 404 - 报告不存在
    """
    try:
        service = HistoryService(db_manager)
        
        # Try integer ID first, fall back to query_id string lookup
        result = service.resolve_and_get_detail(record_id)
        
        if result is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": f"未找到 id/query_id={record_id} 的分析记录"
                }
            )
        
        # 从 context_snapshot 中提取价格信息
        # 注意：使用 `is None` 而非 `or`，避免把 0.0（平盘）误判为缺失值；
        # 同时不混用 `change_60d`（60 日累计涨跌幅）作为日内 change_pct 的兜底。
        current_price = None
        change_pct = None
        context_snapshot = result.get("context_snapshot")
        if context_snapshot and isinstance(context_snapshot, dict):
            # 优先从 enhanced_context.realtime 获取
            enhanced_context = context_snapshot.get("enhanced_context") or {}
            realtime = enhanced_context.get("realtime") or {}
            current_price = realtime.get("price")
            change_pct = realtime.get("change_pct")

            # 缺失时再从 realtime_quote_raw 兜底
            realtime_quote_raw = context_snapshot.get("realtime_quote_raw")
            if not isinstance(realtime_quote_raw, dict):
                realtime_quote_raw = {}
            if current_price is None:
                current_price = realtime_quote_raw.get("price")
            if change_pct is None:
                change_pct = realtime_quote_raw.get("change_pct")
            if change_pct is None:
                change_pct = realtime_quote_raw.get("pct_chg")
        
        raw_result = result.get("raw_result")
        if not isinstance(raw_result, dict):
            raw_result = {}
        if current_price is None:
            current_price = raw_result.get("current_price")
            change_pct = raw_result.get("change_pct")
        report_language = normalize_report_language(
            result.get("report_language")
            or raw_result.get("report_language")
            or (
                context_snapshot.get("report_language")
                if isinstance(context_snapshot, dict)
                else None
            )
        )
        strategy_source = dict(raw_result)
        strategy_source.setdefault("current_price", current_price)
        strategy_source.setdefault("report_language", report_language)
        strategy_payload = extract_strategy_payload(strategy_source)
        stock_name = get_localized_stock_name(
            result.get("stock_name"),
            result.get("stock_code", ""),
            report_language,
        )

        # 构建响应模型
        meta = ReportMeta(
            id=result.get("id"),
            query_id=result.get("query_id", ""),
            stock_code=result.get("stock_code", ""),
            stock_name=stock_name,
            report_type=result.get("report_type"),
            report_language=report_language,
            created_at=result.get("created_at"),
            current_price=round_numeric_payload(
                current_price,
                coerce_numeric_strings=True,
            ),
            change_pct=round_numeric_payload(
                change_pct,
                coerce_numeric_strings=True,
            ),
            model_used=normalize_model_used(result.get("model_used"))
        )
        
        summary = ReportSummary(
            analysis_summary=result.get("analysis_summary"),
            operation_advice=localize_operation_advice(
                result.get("operation_advice"),
                report_language,
            ),
            trend_prediction=localize_trend_prediction(
                result.get("trend_prediction"),
                report_language,
            ),
            sentiment_score=result.get("sentiment_score"),
            sentiment_label=(
                get_sentiment_label(result.get("sentiment_score"), report_language)
                if result.get("sentiment_score") is not None
                else result.get("sentiment_label")
            )
        )
        
        strategy = ReportStrategy(
            ideal_buy=strategy_payload.get("ideal_buy") or normalize_strategy_point_value(result.get("ideal_buy")),
            ideal_buy_reason=strategy_payload.get("ideal_buy_reason"),
            secondary_buy=strategy_payload.get("secondary_buy") or normalize_strategy_point_value(result.get("secondary_buy")),
            secondary_buy_reason=strategy_payload.get("secondary_buy_reason"),
            stop_loss=strategy_payload.get("stop_loss") or normalize_strategy_point_value(result.get("stop_loss")),
            stop_loss_reason=strategy_payload.get("stop_loss_reason"),
            take_profit=strategy_payload.get("take_profit") or normalize_strategy_point_value(result.get("take_profit")),
            take_profit_reason=strategy_payload.get("take_profit_reason"),
            decision_reason=strategy_payload.get("decision_reason"),
            decision_process=strategy_payload.get("decision_process"),
            position_strategy=strategy_payload.get("position_strategy"),
            action_checklist=strategy_payload.get("action_checklist"),
        )
        
        fallback_fundamental = db_manager.get_latest_fundamental_snapshot(
            query_id=result.get("query_id", ""),
            code=result.get("stock_code", ""),
        )
        extracted_fundamental = extract_fundamental_detail_fields(
            context_snapshot=result.get("context_snapshot"),
            fallback_fundamental_payload=fallback_fundamental,
        )
        extracted_boards = extract_board_detail_fields(
            context_snapshot=result.get("context_snapshot"),
            fallback_fundamental_payload=fallback_fundamental,
        )

        details = ReportDetails(
            news_content=result.get("news_content"),
            raw_result=result.get("raw_result"),
            context_snapshot=result.get("context_snapshot"),
            financial_report=extracted_fundamental.get("financial_report"),
            dividend_metrics=extracted_fundamental.get("dividend_metrics"),
            belong_boards=extracted_boards.get("belong_boards"),
            sector_rankings=extracted_boards.get("sector_rankings"),
        )

        # P1-A — surface the latest Senior Trader Persona review if one
        # exists for the configured account within the lookup window.
        # Disabled accounts return None and the response keeps its old shape.
        from src.services.persona_review_loader import load_trader_review_section
        trader_review = load_trader_review_section(
            db_manager=db_manager,
            created_at=result.get("created_at"),
        )

        return AnalysisReport(
            meta=meta,
            summary=summary,
            strategy=strategy,
            details=details,
            trader_review=trader_review,
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"查询历史详情失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"查询历史详情失败: {str(e)}"
            }
        )


@router.get(
    "/detail/{record_id}",
    response_model=AnalysisReport,
    responses={
        200: {"description": "报告详情"},
        404: {"description": "报告不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取历史报告详情（兼容旧路径）",
    description="兼容旧版 WebUI 的历史详情路径，内部复用当前 /api/v1/history/{record_id} 逻辑"
)
def get_history_detail_legacy(
    record_id: str,
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> AnalysisReport:
    """Backward-compatible alias for older Web bundles that still call /detail/{record_id}."""
    return get_history_detail(record_id=record_id, db_manager=db_manager)


@router.get(
    "/{record_id}/news",
    response_model=NewsIntelResponse,
    responses={
        200: {"description": "新闻情报列表"},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取历史报告关联新闻",
    description="根据分析历史记录 ID 获取关联的新闻情报列表（为空也返回 200）"
)
def get_history_news(
    record_id: str,
    limit: int = Query(20, ge=1, le=100, description="返回数量限制"),
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> NewsIntelResponse:
    """
    获取历史报告关联新闻

    根据分析历史记录 ID 或 query_id 获取关联的新闻情报列表。
    在内部完成 record_id → query_id 的解析。

    Args:
        record_id: 分析历史记录主键 ID（整数）或 query_id（字符串）
        limit: 返回数量限制
        db_manager: 数据库管理器依赖

    Returns:
        NewsIntelResponse: 新闻情报列表
    """
    try:
        service = HistoryService(db_manager)
        items = service.resolve_and_get_news(record_id=record_id, limit=limit)

        response_items = [
            NewsIntelItem(
                title=item.get("title", ""),
                snippet=item.get("snippet"),
                url=item.get("url", "")
            )
            for item in items
        ]

        return NewsIntelResponse(
            total=len(response_items),
            items=response_items
        )

    except Exception as e:
        logger.error(f"查询新闻情报失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"查询新闻情报失败: {str(e)}"
            }
        )


@router.get(
    "/{record_id}/markdown",
    response_model=MarkdownReportResponse,
    responses={
        200: {"description": "Markdown 格式报告"},
        404: {"description": "报告不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取历史报告 Markdown 格式",
    description="根据分析历史记录 ID 获取 Markdown 格式的完整分析报告"
)
def get_history_markdown(
    record_id: str,
    db_manager: DatabaseManager = Depends(get_database_manager)
) -> MarkdownReportResponse:
    """
    获取历史报告的 Markdown 格式内容

    根据分析历史记录 ID 或 query_id 生成与推送通知格式一致的 Markdown 报告。

    Args:
        record_id: 分析历史记录主键 ID（整数）或 query_id（字符串）
        db_manager: 数据库管理器依赖

    Returns:
        MarkdownReportResponse: Markdown 格式的完整报告

    Raises:
        HTTPException: 404 - 报告不存在
        HTTPException: 500 - 报告生成失败（服务器内部错误）
    """
    service = HistoryService(db_manager)

    try:
        markdown_content = service.get_markdown_report(record_id)
    except MarkdownReportGenerationError as e:
        logger.error(f"Markdown report generation failed for {record_id}: {e.message}")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "generation_failed",
                "message": f"生成 Markdown 报告失败: {e.message}"
            }
        )
    except Exception as e:
        logger.error(f"获取 Markdown 报告失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"获取 Markdown 报告失败: {str(e)}"
            }
        )

    if markdown_content is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "not_found",
                "message": f"未找到 id/query_id={record_id} 的分析记录"
            }
        )

    return MarkdownReportResponse(content=markdown_content)
