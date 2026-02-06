# -*- coding: utf-8 -*-
"""
===================================
单股票独立日志系统
===================================

职责：
1. 为每只股票维护独立的日志文件
2. 记录核心精华信息用于复盘
3. 支持历史回顾和趋势追踪
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List

from src.config import get_config

logger = logging.getLogger(__name__)


class StockLogger:
    """
    单股票独立日志管理器
    
    功能：
    1. 为每只股票创建独立的日志文件 (stock_logs/{code}.md)
    2. 记录每次分析的核心结论
    3. 保留历史分析记录供后续复盘参考
    """
    
    def __init__(self, log_dir: Optional[str] = None):
        """
        初始化股票日志管理器
        
        Args:
            log_dir: 日志目录（默认 stock_logs/）
        """
        if log_dir is None:
            config = get_config()
            base_dir = getattr(config, 'report_dir', './reports')
            log_dir = os.path.join(base_dir, 'stock_logs')
        
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"股票日志目录: {self.log_dir.absolute()}")
    
    def get_log_path(self, code: str) -> Path:
        """获取股票日志文件路径"""
        # 确保代码安全（只保留字母数字和点）
        safe_code = ''.join(c for c in code if c.isalnum() or c == '.')
        return self.log_dir / f"{safe_code}.md"
    
    def log_analysis(
        self,
        code: str,
        name: str,
        result: Any,
        context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        记录一次分析结果到股票日志
        
        Args:
            code: 股票代码
            name: 股票名称
            result: AnalysisResult 对象
            context: 额外上下文信息
            
        Returns:
            是否记录成功
        """
        try:
            log_path = self.get_log_path(code)
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            date_str = datetime.now().strftime('%Y-%m-%d')
            
            # 构建日志条目
            entry_lines = [
                f"\n## 📅 {date_str} {datetime.now().strftime('%H:%M')}",
                "",
            ]
            
            # 核心结论
            if result:
                emoji = getattr(result, 'get_emoji', lambda: '📊')()
                score = getattr(result, 'sentiment_score', 0)
                advice = getattr(result, 'operation_advice', '未知')
                trend = getattr(result, 'trend_prediction', '未知')
                decision_type = getattr(result, 'decision_type', 'hold')
                confidence = getattr(result, 'confidence_level', '中')
                
                entry_lines.extend([
                    f"**{emoji} 操作建议: {advice}** | 评分: {score} | 趋势: {trend} | 置信度: {confidence}",
                    "",
                ])
                
                # 一句话总结
                summary = getattr(result, 'analysis_summary', '')
                if summary:
                    entry_lines.extend([
                        f"> {summary[:200]}{'...' if len(summary) > 200 else ''}",
                        "",
                    ])
                
                # 核心看点
                key_points = getattr(result, 'key_points', '')
                if key_points:
                    entry_lines.append(f"**核心看点**: {key_points}")
                
                # 买入/持仓理由
                buy_reason = getattr(result, 'buy_reason', '')
                if buy_reason:
                    entry_lines.append(f"**操作理由**: {buy_reason}")
                
                # 狙击点位
                dashboard = getattr(result, 'dashboard', {}) or {}
                battle = dashboard.get('battle_plan', {}) or {}
                sniper = battle.get('sniper_points', {}) or {}
                if sniper:
                    ideal_buy = sniper.get('ideal_buy', '-')
                    stop_loss = sniper.get('stop_loss', '-')
                    take_profit = sniper.get('take_profit', '-')
                    entry_lines.extend([
                        "",
                        f"**狙击点位**: 买点 {ideal_buy} | 止损 {stop_loss} | 目标 {take_profit}",
                    ])
                
                # 风险警报
                risk_warning = getattr(result, 'risk_warning', '')
                if risk_warning:
                    entry_lines.extend([
                        "",
                        f"⚠️ **风险提示**: {risk_warning}",
                    ])
                
                # 上下文信息（价格、量比等）
                if context:
                    realtime = context.get('realtime', {})
                    if realtime:
                        price = realtime.get('price', '-')
                        volume_ratio = realtime.get('volume_ratio', '-')
                        turnover = realtime.get('turnover_rate', '-')
                        entry_lines.extend([
                            "",
                            f"**行情快照**: 价格 {price} | 量比 {volume_ratio} | 换手率 {turnover}%",
                        ])
            else:
                entry_lines.extend([
                    "❌ 分析失败或无结果",
                    "",
                ])
            
            # 分隔线
            entry_lines.extend([
                "",
                "---",
            ])
            
            entry_content = '\n'.join(entry_lines)
            
            # 写入日志文件（追加模式）
            # 如果文件不存在，先写入标题
            if not log_path.exists():
                header = f"# 📈 {name} ({code}) 分析日志\n\n"
                header += f"> 首次记录: {date_str}\n\n---\n"
                with open(log_path, 'w', encoding='utf-8') as f:
                    f.write(header)
            
            # 追加日志条目
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(entry_content)
            
            logger.debug(f"[{code}] 分析日志已记录: {log_path}")
            return True
            
        except Exception as e:
            logger.error(f"[{code}] 记录分析日志失败: {e}")
            return False
    
    def get_recent_entries(
        self,
        code: str,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        获取股票最近的分析记录（用于 AI 复盘参考）
        
        Args:
            code: 股票代码
            limit: 最大返回条数
            
        Returns:
            最近分析记录列表
        """
        log_path = self.get_log_path(code)
        if not log_path.exists():
            return []
        
        try:
            with open(log_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # 按日期分割条目（以 "## 📅" 开头）
            entries = []
            current_entry = []
            
            for line in content.split('\n'):
                if line.startswith('## 📅'):
                    if current_entry:
                        entries.append('\n'.join(current_entry))
                    current_entry = [line]
                else:
                    current_entry.append(line)
            
            if current_entry:
                entries.append('\n'.join(current_entry))
            
            # 返回最近的 N 条（按时间倒序）
            recent = entries[-limit:] if len(entries) > limit else entries
            recent.reverse()
            
            return [{'content': entry} for entry in recent]
            
        except Exception as e:
            logger.error(f"[{code}] 读取历史日志失败: {e}")
            return []
    
    def get_history_summary(self, code: str, days: int = 30) -> str:
        """
        获取股票历史分析摘要（供 AI 参考）
        
        Args:
            code: 股票代码
            days: 回顾天数
            
        Returns:
            历史摘要文本
        """
        entries = self.get_recent_entries(code, limit=days)
        if not entries:
            return ""
        
        summary_lines = [
            f"### 📜 历史分析回顾（最近 {len(entries)} 次）",
            "",
        ]
        
        for entry in entries[:5]:  # 只显示最近5条
            content = entry.get('content', '')
            # 提取日期和核心建议
            lines = content.split('\n')
            if lines:
                summary_lines.append(lines[0])  # 日期行
                for line in lines[1:6]:  # 核心几行
                    if line.strip():
                        summary_lines.append(line)
                summary_lines.append("")
        
        return '\n'.join(summary_lines)


# 全局单例
_stock_logger: Optional[StockLogger] = None


def get_stock_logger() -> StockLogger:
    """获取股票日志管理器单例"""
    global _stock_logger
    if _stock_logger is None:
        _stock_logger = StockLogger()
    return _stock_logger
