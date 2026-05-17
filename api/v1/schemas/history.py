# -*- coding: utf-8 -*-
"""
===================================
历史记录相关模型
===================================

职责：
1. 定义历史记录列表和详情模型
2. 定义分析报告完整模型
"""

from typing import Optional, List, Any

from pydantic import BaseModel, ConfigDict, Field


class HistoryItem(BaseModel):
    """历史记录摘要（列表展示用）"""

    id: Optional[int] = Field(None, description="分析历史记录主键 ID")
    query_id: str = Field(..., description="分析记录关联 query_id（批量分析时重复）")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    report_type: Optional[str] = Field(None, description="报告类型")
    sentiment_score: Optional[int] = Field(
        None,
        description="情绪评分（历史数据可能超出 0-100 范围，读取时不做约束）",
    )
    operation_advice: Optional[str] = Field(None, description="操作建议")
    created_at: Optional[str] = Field(None, description="创建时间")
    
    class Config:
        json_schema_extra = {
            "example": {
                "id": 1234,
                "query_id": "abc123",
                "stock_code": "600519",
                "stock_name": "贵州茅台",
                "report_type": "detailed",
                "sentiment_score": 75,
                "operation_advice": "持有",
                "created_at": "2024-01-01T12:00:00"
            }
        }


class HistoryListResponse(BaseModel):
    """历史记录列表响应"""
    
    total: int = Field(..., description="总记录数")
    page: int = Field(..., description="当前页码")
    limit: int = Field(..., description="每页数量")
    items: List[HistoryItem] = Field(default_factory=list, description="记录列表")
    
    class Config:
        json_schema_extra = {
            "example": {
                "total": 100,
                "page": 1,
                "limit": 20,
                "items": []
            }
        }


class ReportFileItem(BaseModel):
    """报告 Markdown 文件摘要。"""

    filename: str = Field(..., description="文件名")
    title: str = Field(..., description="展示标题")
    file_size: int = Field(..., description="文件大小（字节）")
    updated_at: Optional[str] = Field(None, description="最后更新时间")
    preview: Optional[str] = Field(None, description="预览摘要")


class ReportFileListResponse(BaseModel):
    """报告文件列表响应。"""

    total: int = Field(..., description="文件总数")
    items: List[ReportFileItem] = Field(default_factory=list, description="文件列表")


class ReportFileContentResponse(BaseModel):
    """单个 Markdown 报告文件内容。"""

    filename: str = Field(..., description="文件名")
    title: str = Field(..., description="展示标题")
    updated_at: Optional[str] = Field(None, description="最后更新时间")
    content: str = Field(..., description="Markdown 内容")


class DeleteHistoryRequest(BaseModel):
    """删除历史记录请求"""

    record_ids: List[int] = Field(default_factory=list, description="要删除的历史记录主键 ID 列表")


class DeleteHistoryResponse(BaseModel):
    """删除历史记录响应"""

    deleted: int = Field(..., description="实际删除的历史记录数量")


class NewsIntelItem(BaseModel):
    """新闻情报条目"""

    title: str = Field(..., description="新闻标题")
    snippet: str = Field("", description="新闻摘要（最多200字）")
    url: str = Field(..., description="新闻链接")

    class Config:
        json_schema_extra = {
            "example": {
                "title": "公司发布业绩快报，营收同比增长 20%",
                "snippet": "公司公告显示，季度营收同比增长 20%...",
                "url": "https://example.com/news/123"
            }
        }


class NewsIntelResponse(BaseModel):
    """新闻情报响应"""

    total: int = Field(..., description="新闻条数")
    items: List[NewsIntelItem] = Field(default_factory=list, description="新闻列表")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 2,
                "items": []
            }
        }


class ReportMeta(BaseModel):
    """报告元信息"""

    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))

    id: Optional[int] = Field(None, description="分析历史记录主键 ID（仅历史报告有此字段）")
    query_id: str = Field(..., description="分析记录关联 query_id（批量分析时重复）")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    report_type: Optional[str] = Field(None, description="报告类型")
    report_language: Optional[str] = Field(None, description="报告输出语言（zh/en）")
    created_at: Optional[str] = Field(None, description="创建时间")
    current_price: Optional[float] = Field(None, description="分析时股价")
    change_pct: Optional[float] = Field(None, description="分析时涨跌幅(%)")
    model_used: Optional[str] = Field(None, description="分析使用的 LLM 模型")


class ReportSummary(BaseModel):
    """报告概览区"""
    
    analysis_summary: Optional[str] = Field(None, description="关键结论")
    operation_advice: Optional[str] = Field(None, description="操作建议")
    trend_prediction: Optional[str] = Field(None, description="趋势预测")
    sentiment_score: Optional[int] = Field(
        None,
        description="情绪评分（历史数据可能超出 0-100 范围，读取时不做约束）",
    )
    sentiment_label: Optional[str] = Field(None, description="情绪标签")


class ReportPositionStrategy(BaseModel):
    """仓位与执行策略"""

    suggested_position: Optional[str] = Field(None, description="建议仓位")
    entry_plan: Optional[str] = Field(None, description="建仓或入场计划")
    risk_control: Optional[str] = Field(None, description="风控策略")
    # P0-3 (M6): Kelly cold-start markers — surface them so clients can
    # tell when the position pct came from a tiny-sample blend vs real
    # backtest data. Strictly additive: legacy clients ignore them.
    kelly_sample_status: Optional[str] = Field(
        None,
        description="凯利仓位样本状态：cold_start（样本不足）/ data_driven",
    )
    kelly_sample_count: Optional[int] = Field(
        None,
        description="支撑凯利仓位的已完成交易笔数",
    )
    kelly_reason: Optional[str] = Field(
        None,
        description="凯利仓位档位选择原因（machine-readable）",
    )


class ReportStrategy(BaseModel):
    """策略点位区"""
    
    ideal_buy: Optional[str] = Field(None, description="理想买入价")
    ideal_buy_reason: Optional[str] = Field(None, description="理想买入点理由")
    secondary_buy: Optional[str] = Field(None, description="第二买入价")
    secondary_buy_reason: Optional[str] = Field(None, description="第二买入点理由")
    stop_loss: Optional[str] = Field(None, description="止损价")
    stop_loss_reason: Optional[str] = Field(None, description="止损位理由")
    take_profit: Optional[str] = Field(None, description="止盈价")
    take_profit_reason: Optional[str] = Field(None, description="止盈位理由")
    decision_reason: Optional[str] = Field(None, description="整体决策理由")
    decision_process: Optional[List[str]] = Field(None, description="技术面、消息面和风险综合决策过程")
    position_strategy: Optional[ReportPositionStrategy] = Field(None, description="仓位与执行策略")
    action_checklist: Optional[List[str]] = Field(None, description="操作前检查清单")


class ReportDetails(BaseModel):
    """报告详情区"""
    
    news_content: Optional[str] = Field(None, description="新闻摘要")
    raw_result: Optional[Any] = Field(None, description="原始分析结果（JSON）")
    context_snapshot: Optional[Any] = Field(None, description="分析时上下文快照（JSON）")
    financial_report: Optional[Any] = Field(None, description="结构化财报摘要（来自 fundamental_context）")
    dividend_metrics: Optional[Any] = Field(None, description="结构化分红指标（含 TTM 口径）")
    belong_boards: Optional[Any] = Field(None, description="关联板块列表")
    sector_rankings: Optional[Any] = Field(None, description="板块涨跌榜（结构 {top, bottom}）")


class PerStockTraderReview(BaseModel):
    """P1-A — per-stock review entry from the Senior Trader Persona."""

    code: str = Field(..., description="股票代码")
    review: str = Field(..., description="资深交易员对该股的锐评")
    agreement_level: Optional[str] = Field(
        None, description="同意度：agree / neutral / dissent"
    )


class TradeTraderReview(BaseModel):
    """P1-A — review entry for a specific past trade."""

    trade_id: int = Field(..., description="portfolio_trades.id")
    comment: str = Field(..., description="对该笔交易的锐评")
    label: Optional[str] = Field(None, description="评级：good / bad / neutral")


class TraderReview(BaseModel):
    """P1-A — agg Senior Trader Persona review payload (M4 schema)."""

    verdict_one_line: Optional[str] = Field(None, description="一句话总评")
    current_portfolio_review: Optional[str] = Field(None, description="当前持仓评论")
    per_stock_reviews: Optional[List[PerStockTraderReview]] = Field(
        None, description="持仓分股锐评"
    )
    recent_trades_review: Optional[List[TradeTraderReview]] = Field(
        None, description="近期交易复盘"
    )
    style_summary_this_period: Optional[str] = Field(None, description="本期风格小结")
    advice: Optional[str] = Field(None, description="建议")
    dissent: Optional[str] = Field(None, description="异议（资深交易员的不同意见）")
    cool_down_mode: Optional[bool] = Field(
        None, description="是否处于冷静期模式"
    )


class TraderReviewValidation(BaseModel):
    """P1-A — validator outcome surfaced for transparency."""

    is_valid: bool = Field(True, description="校验是否通过")
    violations: List[str] = Field(default_factory=list, description="校验违反项")
    forced_cool_down: Optional[bool] = Field(
        None, description="是否被强制进入冷静期"
    )


class TraderReviewSection(BaseModel):
    """P1-A — top-level wrapper exposed under AnalysisReport.trader_review.

    Shape mirrors the frontend's existing ``TraderReviewSection`` type
    so the React card renders without any further mapping.
    """

    review: TraderReview = Field(..., description="资深交易员锐评内容")
    validation: Optional[TraderReviewValidation] = Field(
        None, description="校验结果"
    )
    cool_down_required: Optional[bool] = Field(
        None, description="是否需要进入冷静期"
    )
    generated_at: Optional[str] = Field(None, description="生成时间 ISO 8601")


class AnalysisReport(BaseModel):
    """完整分析报告"""

    meta: ReportMeta = Field(..., description="元信息")
    summary: ReportSummary = Field(..., description="概览区")
    strategy: Optional[ReportStrategy] = Field(None, description="策略点位区")
    details: Optional[ReportDetails] = Field(None, description="详情区")
    trader_review: Optional[TraderReviewSection] = Field(
        None, description="资深交易员锐评（P1-A，PERSONA_ENABLED 时可选填充）"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "meta": {
                    "query_id": "abc123",
                    "stock_code": "600519",
                    "stock_name": "贵州茅台",
                    "report_type": "detailed",
                    "report_language": "zh",
                    "created_at": "2024-01-01T12:00:00"
                },
                "summary": {
                    "analysis_summary": "技术面向好，建议持有",
                    "operation_advice": "持有",
                    "trend_prediction": "看多",
                    "sentiment_score": 75,
                    "sentiment_label": "乐观"
                },
                "strategy": {
                    "ideal_buy": "1800.00",
                    "secondary_buy": "1750.00",
                    "stop_loss": "1700.00",
                    "take_profit": "2000.00"
                },
                "details": None
            }
        }


class MarkdownReportResponse(BaseModel):
    """Markdown 格式报告响应"""

    content: str = Field(..., description="Markdown 格式的完整报告内容")

    class Config:
        json_schema_extra = {
            "example": {
                "content": "# 📊 贵州茅台 (600519) 分析报告\n\n> 分析日期：**2024-01-01**\n\n..."
            }
        }
