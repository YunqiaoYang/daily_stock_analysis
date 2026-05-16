# -*- coding: utf-8 -*-
"""
===================================
分析服务层
===================================

职责：
1. 封装股票分析逻辑
2. 调用 analyzer 和 pipeline 执行分析
3. 保存分析结果到数据库
"""

import logging
import uuid
from typing import Optional, Dict, Any, Tuple, Callable

from src.repositories.analysis_repo import AnalysisRepository
from src.report_language import (
    get_sentiment_label,
    get_localized_stock_name,
    localize_operation_advice,
    localize_trend_prediction,
    normalize_report_language,
)
from src.utils.analysis_output import extract_strategy_payload, round_numeric_payload

logger = logging.getLogger(__name__)


class AnalysisService:
    """
    分析服务
    
    封装股票分析相关的业务逻辑
    """
    
    def __init__(self):
        """初始化分析服务"""
        self.repo = AnalysisRepository()
        self.last_error: Optional[str] = None
    
    def analyze_stock(
        self,
        stock_code: str,
        report_type: str = "detailed",
        force_refresh: bool = False,
        query_id: Optional[str] = None,
        send_notification: bool = True,
        save_local_report: bool = True,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        persona_enabled: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        执行股票分析

        Args:
            stock_code: 股票代码
            report_type: 报告类型 (simple/detailed)
            force_refresh: 是否强制刷新
            query_id: 查询 ID（可选）
            send_notification: 是否发送通知（API 触发默认发送）
            save_local_report: 是否保存单股本地 Markdown 报告
            persona_enabled: 本次分析是否生成资深交易员锐评，None 沿用
                ``PERSONA_ENABLED`` 默认。

        Returns:
            分析结果字典，包含:
            - stock_code: 股票代码
            - stock_name: 股票名称
            - report: 分析报告
        """
        response, _ = self.analyze_stock_with_result(
            stock_code=stock_code,
            report_type=report_type,
            force_refresh=force_refresh,
            query_id=query_id,
            send_notification=send_notification,
            save_local_report=save_local_report,
            progress_callback=progress_callback,
            persona_enabled=persona_enabled,
        )
        return response

    def analyze_stock_with_result(
        self,
        stock_code: str,
        report_type: str = "detailed",
        force_refresh: bool = False,
        query_id: Optional[str] = None,
        send_notification: bool = True,
        save_local_report: bool = True,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        persona_enabled: Optional[bool] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Any]]:
        """
        执行股票分析，并返回 API 响应与原始 AnalysisResult。

        返回原始结果用于任务队列在批量分析结束后生成汇总 Markdown。
        """
        try:
            self.last_error = None
            # 导入分析相关模块
            from src.config import get_config
            from src.core.pipeline import StockAnalysisPipeline
            from src.enums import ReportType
            
            # 生成 query_id
            if query_id is None:
                query_id = uuid.uuid4().hex
            
            # 获取配置
            config = get_config()
            
            # 创建分析流水线
            pipeline = StockAnalysisPipeline(
                config=config,
                query_id=query_id,
                query_source="api",
                progress_callback=progress_callback,
            )
            
            # 确定报告类型 (API: simple/detailed/full/brief -> ReportType)
            rt = ReportType.from_str(report_type)
            
            # 执行分析
            result = pipeline.process_single_stock(
                code=stock_code,
                skip_analysis=False,
                single_stock_notify=send_notification,
                report_type=rt,
                save_local_report=save_local_report,
            )
            
            if result is None:
                logger.warning(f"分析股票 {stock_code} 返回空结果")
                self.last_error = self.last_error or f"分析股票 {stock_code} 返回空结果"
                return None, None

            if not getattr(result, "success", True):
                self.last_error = getattr(result, "error_message", None) or f"分析股票 {stock_code} 失败"
                logger.warning(f"分析股票 {stock_code} 未成功完成: {self.last_error}")
                return None, None

            # Persona review (M4 / P1-A) — Web 触发的分析也走 persona 路径，
            # 写入 persona_review_snapshots 后由 endpoint 的
            # load_trader_review_section 读取并填充 report.trader_review。
            # Fail-soft：任何异常都不影响分析结果返回。
            try:
                from src.core.pipeline import compute_and_persist_persona_review

                compute_and_persist_persona_review(
                    db_manager=pipeline.db,
                    enabled_override=persona_enabled,
                    env_enabled=bool(getattr(config, "persona_enabled", False)),
                    account_id=getattr(config, "persona_default_account_id", None),
                    scope="daily",
                )
            except Exception as persona_exc:
                logger.warning(
                    "Persona compute failed (non-fatal): %s",
                    persona_exc,
                    exc_info=True,
                )

            # 构建响应
            response = self._build_analysis_response(result, query_id, report_type=rt.value)
            return response, result
            
        except Exception as e:
            self.last_error = str(e)
            logger.error(f"分析股票 {stock_code} 失败: {e}", exc_info=True)
            return None, None
    
    def _build_analysis_response(
        self, 
        result: Any, 
        query_id: str,
        report_type: str = "detailed",
    ) -> Dict[str, Any]:
        """
        构建分析响应
        
        Args:
            result: AnalysisResult 对象
            query_id: 查询 ID
            report_type: 归一化后的报告类型
            
        Returns:
            格式化的响应字典
        """
        # 获取狙击点位
        sniper_points = {}
        if hasattr(result, 'get_sniper_points'):
            sniper_points = result.get_sniper_points() or {}
        
        # 计算情绪标签
        report_language = normalize_report_language(getattr(result, "report_language", "zh"))
        sentiment_label = get_sentiment_label(result.sentiment_score, report_language)
        stock_name = get_localized_stock_name(getattr(result, "name", None), result.code, report_language)
        
        strategy = extract_strategy_payload(
            {
                "dashboard": getattr(result, "dashboard", None),
                "buy_reason": getattr(result, "buy_reason", None),
                "report_language": report_language,
                "current_price": getattr(result, "current_price", None),
                "operation_advice": getattr(result, "operation_advice", None),
                "analysis_summary": getattr(result, "analysis_summary", None),
            }
        )

        # 构建报告结构
        report = {
            "meta": {
                "query_id": query_id,
                "stock_code": result.code,
                "stock_name": stock_name,
                "report_type": report_type,
                "report_language": report_language,
                "current_price": round_numeric_payload(
                    result.current_price,
                    coerce_numeric_strings=True,
                ),
                "change_pct": round_numeric_payload(
                    result.change_pct,
                    coerce_numeric_strings=True,
                ),
                "model_used": getattr(result, "model_used", None),
            },
            "summary": {
                "analysis_summary": result.analysis_summary,
                "operation_advice": localize_operation_advice(result.operation_advice, report_language),
                "trend_prediction": localize_trend_prediction(result.trend_prediction, report_language),
                "sentiment_score": result.sentiment_score,
                "sentiment_label": sentiment_label,
            },
            "strategy": {
                "ideal_buy": strategy.get("ideal_buy") or sniper_points.get("ideal_buy"),
                "ideal_buy_reason": strategy.get("ideal_buy_reason"),
                "secondary_buy": strategy.get("secondary_buy") or sniper_points.get("secondary_buy"),
                "secondary_buy_reason": strategy.get("secondary_buy_reason"),
                "stop_loss": strategy.get("stop_loss") or sniper_points.get("stop_loss"),
                "stop_loss_reason": strategy.get("stop_loss_reason"),
                "take_profit": strategy.get("take_profit") or sniper_points.get("take_profit"),
                "take_profit_reason": strategy.get("take_profit_reason"),
                "decision_reason": strategy.get("decision_reason"),
                "decision_process": strategy.get("decision_process"),
                "position_strategy": strategy.get("position_strategy"),
                "action_checklist": strategy.get("action_checklist"),
            },
            "details": {
                "news_summary": result.news_summary,
                "technical_analysis": result.technical_analysis,
                "fundamental_analysis": result.fundamental_analysis,
                "risk_warning": result.risk_warning,
            }
        }
        
        return {
            "stock_code": result.code,
            "stock_name": stock_name,
            "report": report,
        }
