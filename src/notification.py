# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - 通知层
===================================

职责：
1. 汇总分析结果生成日报
2. 支持 Markdown 格式输出
3. 多渠道推送（自动识别）：
   - 企业微信 Webhook
   - 飞书 Webhook
   - Telegram Bot
   - 邮件 SMTP
   - Pushover（手机/桌面推送）
"""
import logging
import re
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from enum import Enum

from src.config import get_config
from src.analyzer import AnalysisResult
from src.enums import ReportType
from src.market_context import detect_market
from src.report_paths import get_reports_directory
from src.report_language import (
    get_localized_stock_name,
    get_report_labels,
    get_signal_level,
    localize_chip_health,
    localize_operation_advice,
    localize_trend_prediction,
    normalize_report_language,
)
from bot.models import BotMessage
from src.utils.analysis_output import extract_strategy_payload
from src.utils.data_processing import normalize_model_used
from src.utils.llm_failure import (
    get_failure_label,
    is_llm_failure_value,
    is_report_llm_failure,
)
from src.services.trader_review_renderer import (
    render_aggregate_block,
    render_per_stock_block,
)
from src.notification_sender import (
    AstrbotSender,
    CustomWebhookSender,
    DiscordSender,
    EmailSender,
    FeishuSender,
    PushoverSender,
    PushplusSender,
    Serverchan3Sender,
    SlackSender,
    TelegramSender,
    WechatSender,
    WECHAT_IMAGE_MAX_BYTES
)

logger = logging.getLogger(__name__)


class NotificationChannel(Enum):
    """通知渠道类型"""
    WECHAT = "wechat"      # 企业微信
    FEISHU = "feishu"      # 飞书
    TELEGRAM = "telegram"  # Telegram
    EMAIL = "email"        # 邮件
    PUSHOVER = "pushover"  # Pushover（手机/桌面推送）
    PUSHPLUS = "pushplus"  # PushPlus（国内推送服务）
    SERVERCHAN3 = "serverchan3"  # Server酱3（手机APP推送服务）
    CUSTOM = "custom"      # 自定义 Webhook
    DISCORD = "discord"    # Discord 机器人 (Bot)
    SLACK = "slack"        # Slack
    ASTRBOT = "astrbot"
    UNKNOWN = "unknown"    # 未知


class ChannelDetector:
    """
    渠道检测器 - 简化版
    
    根据配置直接判断渠道类型（不再需要 URL 解析）
    """
    
    @staticmethod
    def get_channel_name(channel: NotificationChannel) -> str:
        """获取渠道中文名称"""
        names = {
            NotificationChannel.WECHAT: "企业微信",
            NotificationChannel.FEISHU: "飞书",
            NotificationChannel.TELEGRAM: "Telegram",
            NotificationChannel.EMAIL: "邮件",
            NotificationChannel.PUSHOVER: "Pushover",
            NotificationChannel.PUSHPLUS: "PushPlus",
            NotificationChannel.SERVERCHAN3: "Server酱3",
            NotificationChannel.CUSTOM: "自定义Webhook",
            NotificationChannel.DISCORD: "Discord机器人",
            NotificationChannel.SLACK: "Slack",
            NotificationChannel.ASTRBOT: "ASTRBOT机器人",
            NotificationChannel.UNKNOWN: "未知渠道",
        }
        return names.get(channel, "未知渠道")


class NotificationService(
    AstrbotSender,
    CustomWebhookSender,
    DiscordSender,
    EmailSender,
    FeishuSender,
    PushoverSender,
    PushplusSender,
    Serverchan3Sender,
    SlackSender,
    TelegramSender,
    WechatSender
):
    """
    通知服务
    
    职责：
    1. 生成 Markdown 格式的分析日报
    2. 向所有已配置的渠道推送消息（多渠道并发）
    3. 支持本地保存日报
    
    支持的渠道：
    - 企业微信 Webhook
    - 飞书 Webhook
    - Telegram Bot
    - 邮件 SMTP
    - Pushover（手机/桌面推送）
    
    注意：所有已配置的渠道都会收到推送
    """
    
    def __init__(self, source_message: Optional[BotMessage] = None):
        """
        初始化通知服务
        
        检测所有已配置的渠道，推送时会向所有渠道发送
        """
        config = get_config()
        self._source_message = source_message
        self._context_channels: List[str] = []

        # Markdown 转图片（Issue #289）
        self._markdown_to_image_channels = set(
            getattr(config, 'markdown_to_image_channels', []) or []
        )
        self._markdown_to_image_max_chars = getattr(
            config, 'markdown_to_image_max_chars', 15000
        )

        # 仅分析结果摘要（Issue #262）：true 时只推送汇总，不含个股详情
        self._report_summary_only = getattr(config, 'report_summary_only', False)
        self._history_compare_cache: Dict[Tuple[int, Tuple[Tuple[str, str], ...]], Dict[str, List[Dict[str, Any]]]] = {}

        # Q4.4 — per-channel send/failure counters (in-process metric).
        # Each entry tracks lifetime success / failure / exception counts.
        # Use get_channel_metrics() to read; cleared on process restart.
        self._channel_metrics: Dict[str, Dict[str, int]] = {}

        # 初始化各渠道
        AstrbotSender.__init__(self, config)
        CustomWebhookSender.__init__(self, config)
        DiscordSender.__init__(self, config)
        EmailSender.__init__(self, config)
        FeishuSender.__init__(self, config)
        PushoverSender.__init__(self, config)
        PushplusSender.__init__(self, config)
        Serverchan3Sender.__init__(self, config)
        SlackSender.__init__(self, config)
        TelegramSender.__init__(self, config)
        WechatSender.__init__(self, config)

        # 检测所有已配置的渠道
        self._available_channels = self._detect_all_channels()
        if self._has_context_channel():
            self._context_channels.append("钉钉会话")

        if not self._available_channels and not self._context_channels:
            logger.warning("未配置有效的通知渠道，将不发送推送通知")
        else:
            channel_names = [ChannelDetector.get_channel_name(ch) for ch in self._available_channels]
            channel_names.extend(self._context_channels)
            logger.info(f"已配置 {len(channel_names)} 个通知渠道：{', '.join(channel_names)}")

    def _normalize_report_type(self, report_type: Any) -> ReportType:
        """Normalize string/enum input into ReportType."""
        if isinstance(report_type, ReportType):
            return report_type
        return ReportType.from_str(report_type)

    def _get_report_language(self, payload: Optional[Any] = None) -> str:
        """Resolve report language from result payload or global config."""
        if isinstance(payload, list):
            for item in payload:
                language = getattr(item, "report_language", None)
                if language:
                    return normalize_report_language(language)
        elif payload is not None:
            language = getattr(payload, "report_language", None)
            if language:
                return normalize_report_language(language)

        return normalize_report_language(getattr(get_config(), "report_language", "zh"))


    def _get_display_name(self, result: AnalysisResult, language: Optional[str] = None) -> str:
        report_language = normalize_report_language(language or self._get_report_language(result))
        display_name = self._escape_md(
            get_localized_stock_name(result.name, result.code, report_language)
        )
        code = str(getattr(result, "code", "") or "").strip()
        if code:
            short_code = code.split(".")[-1]
            if len(short_code) > 2 and short_code[:2].isalpha() and short_code[2:].isdigit():
                short_code = short_code[2:]
            for suffix in (f"（{code}）", f"({code})"):
                if display_name.endswith(suffix):
                    display_name = display_name[: -len(suffix)].strip()
            if short_code and short_code != code:
                for suffix in (f"（{short_code}）", f"({short_code})"):
                    if display_name.endswith(suffix):
                        trimmed = display_name[: -len(suffix)].strip()
                        if trimmed == code or trimmed.endswith(code):
                            display_name = trimmed
            for suffix in ("（代码）", "(代码)"):
                if display_name.endswith(suffix):
                    display_name = display_name[: -len(suffix)].strip()
        if display_name in {"待确认股票", "股票", "Unknown", "Unknown Stock"}:
            return self._escape_md(code) or display_name
        return display_name or self._escape_md(code)

    @staticmethod
    def _format_stock_name_with_code(display_name: str, code: str, spaced: bool = False) -> str:
        clean_name = (display_name or "").strip()
        clean_code = str(code or "").strip()
        if not clean_code:
            return clean_name
        if not clean_name:
            return clean_code
        normalized_name = clean_name.replace("（", "(").replace("）", ")").upper()
        normalized_code = clean_code.upper()
        if clean_name.upper() == normalized_code or normalized_name.endswith(f"({normalized_code})"):
            return clean_name
        connector = f" ({clean_code})" if spaced else f"({clean_code})"
        return f"{clean_name}{connector}"

    @staticmethod
    def _is_placeholder_metric(value: Any) -> bool:
        if value is None:
            return True
        text = str(value).strip().lower()
        return text in {"", "-", "n/a", "na", "none", "null", "未知", "待补充"}

    @classmethod
    def _format_metric_value(cls, value: Any, suffix: str = "") -> str:
        if cls._is_placeholder_metric(value):
            return "N/A"
        text = str(value).strip()
        if suffix and not text.endswith(suffix):
            return f"{text}{suffix}"
        return text

    @staticmethod
    def _get_market_label(code: str, report_language: str) -> str:
        normalized = str(code or "").strip().upper()
        if normalized.startswith(("US.", "NASDAQ", "NYSE")):
            return "美股" if report_language != "en" else "US"
        market = detect_market(code)
        if market == "hk":
            return "港股" if report_language != "en" else "Hong Kong"
        if market == "us":
            return "美股" if report_language != "en" else "US"
        if market == "cn":
            return "A股" if report_language != "en" else "CN A-share"
        return "未知市场" if report_language != "en" else "Unknown market"

    @classmethod
    def _build_battle_plan_reasons(
        cls,
        result: AnalysisResult,
        report_language: str,
        price_data: Dict[str, Any],
        chip_data: Dict[str, Any],
        sniper: Dict[str, Any],
        position: Dict[str, Any],
        checklist: List[Any],
    ) -> List[str]:
        if report_language == "en":
            return []

        reasons: List[str] = []
        current_price = price_data.get('current_price')
        support = price_data.get('support_level')
        resistance = price_data.get('resistance_level')
        bias = price_data.get('bias_ma5') or price_data.get('bias_ema8')
        is_us_style = cls._is_us_style_dashboard(price_data, sniper)
        primary_label, secondary_label = cls._get_action_point_labels(is_us_style, report_language)
        if is_us_style:
            primary_buy_raw = sniper.get('breakout_buy') or sniper.get('ideal_buy')
            secondary_buy_raw = sniper.get('pullback_buy') or sniper.get('secondary_buy')
        else:
            primary_buy_raw = sniper.get('ideal_buy') or sniper.get('breakout_buy')
            secondary_buy_raw = sniper.get('secondary_buy') or sniper.get('pullback_buy')
        ideal_buy = cls._clean_sniper_value(primary_buy_raw or support or 'N/A')
        secondary_buy = cls._clean_sniper_value(secondary_buy_raw or current_price or 'N/A')
        stop_loss = cls._clean_sniper_value(sniper.get('stop_loss', support or 'N/A'))
        take_profit = cls._clean_sniper_value(sniper.get('take_profit', resistance or 'N/A'))
        trend_text = localize_trend_prediction(getattr(result, 'trend_prediction', ''), report_language)

        if trend_text:
            reasons.append(f"当前整体趋势判断为“{trend_text}”，所以计划默认更重视顺势执行和关键位失效后的快速应对。")

        profit_ratio = chip_data.get('profit_ratio')
        avg_cost = chip_data.get('avg_cost')
        if profit_ratio and avg_cost:
            reasons.append(f"当前持仓盈亏 {profit_ratio}、成本约 {avg_cost}，因此计划同时兼顾锁盈/止损，而不是只看当天波动。")
        elif profit_ratio:
            reasons.append(f"当前持仓盈亏 {profit_ratio}，所以这份计划默认带有锁盈或控制回撤的考虑。")

        if ideal_buy != 'N/A':
            if support and str(ideal_buy) == str(cls._clean_sniper_value(support)):
                reasons.append(f"{primary_label}放在 {ideal_buy}，主要参考当前关键支撑位，目的是等待更好的风险收益比。")
            else:
                reasons.append(f"{primary_label}放在 {ideal_buy}，用于避免直接追价，优先等待价格回到更有支撑的位置。")
        if secondary_buy != 'N/A':
            if current_price and str(secondary_buy) == str(cls._clean_sniper_value(current_price)):
                reasons.append(f"{secondary_label}贴近当前价 {secondary_buy}，表示只有在走势继续确认时才考虑小仓跟随。")
            else:
                reasons.append(f"{secondary_label}设在 {secondary_buy}，作为主计划未命中时的备选执行位。")
        if stop_loss != 'N/A':
            reasons.append(f"止损位设在 {stop_loss}，一旦跌破说明当前判断失效，应先退出再重新评估。")
        if take_profit != 'N/A':
            reasons.append(f"目标位参考 {take_profit}，接近该区域时更容易遇到抛压，适合分批兑现而不是一次性赌穿。")

        suggested_position = cls._format_report_field(position.get('suggested_position'))
        entry_plan = cls._format_report_field(position.get('entry_plan'))
        risk_control = cls._format_report_field(position.get('risk_control'))
        if suggested_position and not cls._is_placeholder_text(suggested_position):
            reasons.append(f"仓位安排：{suggested_position}。")
        if entry_plan and not cls._is_placeholder_text(entry_plan):
            reasons.append(f"建仓逻辑：{entry_plan}")
        if risk_control and not cls._is_placeholder_text(risk_control):
            reasons.append(f"风控逻辑：{risk_control}")

        if bias not in (None, "", "N/A"):
            reasons.append(f"当前价格相对均线的偏离约为 {bias}%，因此计划更强调等回踩确认或先控制风险，而不是直接追价。")

        focus_checks: List[str] = []
        for item in checklist or []:
            text = cls._format_report_item(item)
            if not text:
                continue
            if text.startswith("❌") or text.startswith("⚠️"):
                focus_checks.append(text)
            if len(focus_checks) >= 2:
                break
        if focus_checks:
            reasons.append(f"执行前重点检查：{'；'.join(focus_checks)}")

        deduped: List[str] = []
        for reason in reasons:
            if reason and reason not in deduped:
                deduped.append(reason)
        return deduped[:8]

    @staticmethod
    def _is_placeholder_text(text: str) -> bool:
        normalized = (text or "").strip().lower()
        if not normalized:
            return True
        if normalized in {"n/a", "na", "none", "null", "-", "待补充"}:
            return True
        return normalized.startswith("数据缺失")

    @classmethod
    def _normalize_labeled_text(cls, text: str) -> str:
        raw = (text or "").strip()
        if not raw:
            return ""
        splitter = re.compile(r";\s*(?=[^;:：]{1,40}\s*[:：])")
        segments = [segment.strip() for segment in splitter.split(raw) if segment.strip()]
        if len(segments) < 2:
            return raw

        pairs: List[tuple[str, str]] = []
        for segment in segments:
            if "：" in segment:
                key, value = segment.split("：", 1)
            elif ":" in segment:
                key, value = segment.split(":", 1)
            else:
                return raw
            key = key.strip().replace("_", " ").lower()
            value = value.strip()
            if not key or not value:
                return raw
            pairs.append((key, value))

        pair_map: Dict[str, str] = {}
        for key, value in pairs:
            pair_map.setdefault(key, value)

        event_detail_keys = (
            "alert",
            "title",
            "headline",
            "summary",
            "message",
            "content",
            "description",
            "detail",
            "impact",
            "effect",
            "reason",
            "notes",
            "note",
        )
        if any(key in pair_map for key in event_detail_keys):
            parts: List[str] = []
            for key in ("date", "published date", "time"):
                value = pair_map.get(key)
                if value and value not in parts:
                    parts.append(value)
                    break
            event_type = pair_map.get("type") or pair_map.get("risk")
            main_text = ""
            for key in event_detail_keys:
                value = pair_map.get(key)
                if value:
                    main_text = value
                    break
            if event_type and event_type != main_text:
                parts.append(event_type)
            if main_text:
                parts.append(main_text)
            return " | ".join(parts) if parts else raw

        label_map = {
            "valuation": "估值",
            "earnings outlook": "业绩预期",
            "dividend yield": "股息率",
            "valuation framework": "估值框架",
            "key metrics note": "指标说明",
            "market sentiment": "市场情绪",
            "financial data": "财务数据",
            "southbound fund": "南向资金",
            "note": "说明",
            "notes": "说明",
        }
        note_value = pair_map.get("note") or pair_map.get("notes")
        non_placeholder_values = [
            value
            for _, value in pairs
            if not cls._is_placeholder_text(value)
        ]
        if note_value and len(non_placeholder_values) == 1:
            return note_value

        formatted_parts: List[str] = []
        for key, value in pairs:
            if cls._is_placeholder_text(value) and note_value and key not in {"note", "notes"}:
                continue
            label = label_map.get(key)
            if label:
                formatted_parts.append(f"{label}: {value}")
            else:
                formatted_parts.append(value)
        return "；".join(formatted_parts) if formatted_parts else raw

    @staticmethod
    def _format_report_item(item: Any) -> str:
        if item is None:
            return ""
        if isinstance(item, str):
            return NotificationService._normalize_labeled_text(item.strip())
        if isinstance(item, dict):
            prefix_parts: List[str] = []
            detail_parts: List[str] = []
            for key in ("date", "published_date", "time"):
                value = item.get(key)
                if value:
                    text = str(value).strip()
                    if text and text not in prefix_parts:
                        prefix_parts.append(text)
            for key in (
                "alert",
                "title",
                "headline",
                "risk",
                "type",
                "summary",
                "message",
                "content",
                "description",
                "detail",
                "impact",
                "effect",
                "reason",
                "notes",
            ):
                value = item.get(key)
                if value:
                    text = str(value).strip()
                    if text and text not in detail_parts:
                        detail_parts.append(text)
            parts = prefix_parts + detail_parts
            if not parts:
                for key, value in item.items():
                    text = str(value).strip()
                    if not text:
                        continue
                    label = str(key).replace("_", " ")
                    parts.append(f"{label}: {text}")
                    if len(parts) >= 4:
                        break
            return " | ".join(parts) if parts else str(item)
        if isinstance(item, (list, tuple, set)):
            parts = [NotificationService._format_report_item(part) for part in item]
            parts = [part for part in parts if part]
            return "；".join(parts)
        return str(item).strip()

    @classmethod
    def _format_report_field(cls, value: Any) -> str:
        if isinstance(value, (list, tuple, set)):
            parts = [cls._format_report_item(item) for item in value]
            parts = [part for part in parts if part]
            deduped: List[str] = []
            has_placeholder = False
            for part in parts:
                if cls._is_placeholder_text(part):
                    if has_placeholder:
                        continue
                    has_placeholder = True
                if part in deduped:
                    continue
                deduped.append(part)
            return "；".join(deduped)
        return cls._format_report_item(value)

    @staticmethod
    def _format_news_evidence_item(item: Any) -> str:
        """Format one structured news evidence item for Markdown reports."""
        if not isinstance(item, dict):
            return NotificationService._format_report_item(item)

        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        source = str(item.get("source") or "").strip()
        published_date = str(item.get("published_date") or item.get("date") or "").strip()
        url = str(item.get("url") or "").strip()

        prefix_parts = [part for part in (published_date, source) if part]
        prefix = f"{' | '.join(prefix_parts)} | " if prefix_parts else ""
        text = f"{prefix}{title}".strip()
        if snippet:
            text = f"{text}: {snippet[:180]}"
        if url:
            text = f"{text} ({url})"
        return text.strip()

    @staticmethod
    def _format_enhanced_indicators_block(
        enhanced: Dict[str, Any],
        report_language: str,
    ) -> List[str]:
        """Render MACD / RSI / ADX / OBV / Ichimoku / ATR from
        `dashboard.data_perspective.enhanced_indicators`.

        Returns markdown lines (empty list when there is nothing to render).
        Section heading is added by the caller so it stays consistent with
        the surrounding dashboard structure.
        """
        if not isinstance(enhanced, dict) or not enhanced:
            return []
        lines: List[str] = []

        # MACD + RSI
        macd_rsi = enhanced.get("macd_rsi") if isinstance(enhanced.get("macd_rsi"), dict) else {}
        macd_lines: List[str] = []
        if macd_rsi:
            dif = macd_rsi.get("dif")
            dea = macd_rsi.get("dea")
            bar = macd_rsi.get("bar")
            macd_status = macd_rsi.get("macd_status")
            if any(v not in (None, "") for v in (dif, dea, bar)):
                macd_lines.append(
                    f"**📈 MACD**: DIF={dif} | DEA={dea} | BAR={bar}"
                    + (f" | {macd_status}" if macd_status else "")
                )
            rsi_status = macd_rsi.get("rsi_status")
            rsi_vals = [
                ("RSI(6)", macd_rsi.get("rsi_6")),
                ("RSI(12)", macd_rsi.get("rsi_12")),
                ("RSI(24)", macd_rsi.get("rsi_24")),
            ]
            rsi_render = " | ".join(
                f"{label} {val}" for label, val in rsi_vals if val not in (None, "")
            )
            if rsi_render or rsi_status:
                rsi_line = "**📊 RSI**: "
                if rsi_render:
                    rsi_line += rsi_render
                if rsi_status:
                    rsi_line += (" | " if rsi_render else "") + str(rsi_status)
                macd_lines.append(rsi_line)
        lines.extend(macd_lines)

        # ADX
        adx = enhanced.get("adx") if isinstance(enhanced.get("adx"), dict) else {}
        if adx:
            value = adx.get("value")
            regime = adx.get("regime")
            di_plus = adx.get("di_plus")
            di_minus = adx.get("di_minus")
            signal = adx.get("signal")
            if value not in (None, ""):
                parts = [f"ADX={value}"]
                if regime:
                    parts.append(f"regime={regime}")
                if di_plus not in (None, ""):
                    parts.append(f"+DI={di_plus}")
                if di_minus not in (None, ""):
                    parts.append(f"-DI={di_minus}")
                line = "**🎯 ADX**: " + " | ".join(parts)
                if signal:
                    line += f"  \n    {signal}"
                lines.append(line)

        # OBV
        obv = enhanced.get("obv") if isinstance(enhanced.get("obv"), dict) else {}
        if obv:
            div = obv.get("divergence")
            sig = obv.get("signal")
            if div or sig:
                lines.append(
                    f"**📉 OBV**: divergence={div or 'none'}"
                    + (f" | {sig}" if sig else "")
                )

        # Ichimoku (US-style; cloud may be zero when not yet computed)
        ichi = enhanced.get("ichimoku") if isinstance(enhanced.get("ichimoku"), dict) else {}
        if ichi and (ichi.get("tenkan") or ichi.get("kijun") or ichi.get("cloud_top")):
            tenkan = ichi.get("tenkan")
            kijun = ichi.get("kijun")
            top = ichi.get("cloud_top")
            bot = ichi.get("cloud_bottom")
            sig = ichi.get("signal")
            parts = []
            if tenkan not in (None, ""):
                parts.append(f"Tenkan={tenkan}")
            if kijun not in (None, ""):
                parts.append(f"Kijun={kijun}")
            # Skip the cloud range entirely when both bounds are zero — it's
            # the "数据不足" sentinel and prints as Cloud=[0.0, 0.0].
            if (top not in (None, 0, 0.0)) or (bot not in (None, 0, 0.0)):
                parts.append(f"Cloud=[{bot}, {top}]")
            line = "**☁️ Ichimoku**: " + " | ".join(parts)
            if sig:
                line += f" | {sig}"
            lines.append(line)

        # ATR
        atr = enhanced.get("atr") if isinstance(enhanced.get("atr"), dict) else {}
        if atr:
            atr_val = atr.get("atr")
            ratio = atr.get("ratio")
            if atr_val not in (None, "") or ratio not in (None, ""):
                lines.append(
                    f"**🌡️ ATR**: {atr_val}"
                    + (f" (波动率比 {ratio}%)" if ratio not in (None, "") else "")
                )

        return lines

    @staticmethod
    def _format_chan_theory_block(
        chan: Dict[str, Any],
        report_language: str,
    ) -> List[str]:
        """Render Chan theory output from `dashboard.data_perspective.chan_theory`.

        Skips entirely when there is no signal to show beyond defaults.
        """
        if not isinstance(chan, dict) or not chan:
            return []
        trend_status = chan.get("trend_status")
        current_position = chan.get("current_position")
        hub_count = chan.get("hub_count")
        divergence_count = chan.get("divergence_count")
        buy_signals = chan.get("buy_signals") or []
        sell_signals = chan.get("sell_signals") or []

        # Skip when literally nothing is interesting
        meaningful = (
            (trend_status and trend_status != "unknown")
            or (hub_count and hub_count > 0)
            or (divergence_count and divergence_count > 0)
            or buy_signals
            or sell_signals
        )
        if not meaningful:
            return []

        lines = []
        summary_parts = []
        if trend_status:
            summary_parts.append(f"趋势={trend_status}")
        if current_position:
            summary_parts.append(f"位置={current_position}")
        if hub_count is not None:
            summary_parts.append(f"中枢数={hub_count}")
        if divergence_count is not None:
            summary_parts.append(f"背驰数={divergence_count}")
        if summary_parts:
            lines.append("**🌀 缠论**: " + " | ".join(summary_parts))
        if buy_signals:
            lines.append("- 买点信号:")
            for item in buy_signals[:4]:
                lines.append(f"  - {item}")
        if sell_signals:
            lines.append("- 卖点信号:")
            for item in sell_signals[:4]:
                lines.append(f"  - {item}")
        return lines

    @staticmethod
    def _format_algorithm_signal_block(
        result: AnalysisResult,
        report_language: str,
    ) -> List[str]:
        """Render the SignalEngine algorithm signal (Q0/P1 — M5/M6 authority)."""
        algo = getattr(result, "algorithm_signal", None)
        if not isinstance(algo, dict) or not algo:
            return []
        direction = algo.get("direction") or "cash"
        entry = algo.get("entry_price")
        stop = algo.get("stop_loss")
        tp = algo.get("take_profit")
        conf = algo.get("confidence")
        rules = algo.get("triggered_rules") or []
        signal_source = algo.get("signal_source") or "algorithm"

        direction_emoji = {
            "long": "🟢",
            "cash": "⚪",
            "short": "🔴",
        }.get(direction.lower(), "⚪")
        header = (
            f"**{direction_emoji} 算法方向**: {direction}"
            + (f" | confidence={conf:.2f}" if isinstance(conf, (int, float)) else "")
            + f" | source={signal_source}"
        )
        lines = [header]
        if any(v not in (None, "") for v in (entry, stop, tp)):
            entry_str = entry if entry not in (None, "") else "—"
            stop_str = stop if stop not in (None, "") else "—"
            tp_str = tp if tp not in (None, "") else "—"
            lines.append(f"- 算法价位: entry={entry_str} | stop_loss={stop_str} | take_profit={tp_str}")
        if rules:
            lines.append(f"- 触发规则 ({len(rules)} 条):")
            for r in rules[:8]:
                if isinstance(r, dict):
                    name = r.get("name") or "?"
                    category = r.get("category") or "?"
                    evidence = r.get("evidence") or ""
                    if evidence:
                        lines.append(f"  - `{name}` ({category}) — {evidence}")
                    else:
                        lines.append(f"  - `{name}` ({category})")
                else:
                    lines.append(f"  - `{r}`")

        override = getattr(result, "signal_override", None)
        if isinstance(override, dict) and override:
            reason = override.get("reason") or ""
            divergence = override.get("divergence_pct")
            lines.append(
                "- ⚠️ LLM override 请求: " + str(reason or "(no reason)")
                + (f" | 偏离 {divergence}%" if divergence not in (None, "") else "")
            )
        return lines

    @staticmethod
    def _format_market_sentiment_block(
        dashboard: Dict[str, Any],
        result: AnalysisResult,
    ) -> List[str]:
        """Render market sentiment thermometer + sector sentiment when present.

        Looks at `dashboard.market_sentiment`, falls back to result.market_sentiment
        when only the string snapshot is available.
        """
        if not isinstance(dashboard, dict):
            dashboard = {}
        snap = dashboard.get("market_sentiment")
        if not isinstance(snap, dict):
            snap = {}
        temperature = snap.get("temperature") or snap.get("regime")
        score = snap.get("score") or snap.get("composite_score")
        pct_1y = snap.get("percentile_1y") or snap.get("rolling_1y_pct")
        pct_3y = snap.get("percentile_3y") or snap.get("rolling_3y_pct")
        components = snap.get("components") if isinstance(snap.get("components"), dict) else {}
        sector = snap.get("sector_sentiment") if isinstance(snap.get("sector_sentiment"), dict) else {}

        lines: List[str] = []
        if temperature or score is not None:
            temp_emoji = {
                "risk_on": "🔥",
                "risk_off": "🥶",
                "neutral": "🌤️",
            }.get(str(temperature).lower(), "🌡️")
            parts = []
            if temperature:
                parts.append(f"温度={temperature}")
            if score is not None:
                parts.append(f"score={score}")
            if pct_1y is not None:
                parts.append(f"1y分位={pct_1y}")
            if pct_3y is not None:
                parts.append(f"3y分位={pct_3y}")
            lines.append(f"**{temp_emoji} 市场情绪**: " + " | ".join(parts))
        if components:
            component_render = " | ".join(
                f"{k}={v}" for k, v in components.items() if v not in (None, "")
            )
            if component_render:
                lines.append(f"- 子项: {component_render}")
        if sector:
            sector_name = sector.get("sector_name") or sector.get("name") or ""
            sector_strength = sector.get("strength") or sector.get("score")
            sector_signal = sector.get("signal") or sector.get("momentum")
            sector_parts = []
            if sector_name:
                sector_parts.append(f"板块={sector_name}")
            if sector_strength is not None:
                sector_parts.append(f"强度={sector_strength}")
            if sector_signal:
                sector_parts.append(f"信号={sector_signal}")
            if sector_parts:
                lines.append("- 板块: " + " | ".join(sector_parts))

        # Plain-text fallback only when no structured snapshot exists
        if not lines:
            text = getattr(result, "market_sentiment", "") or ""
            if text and text.strip() and text != "待补充":
                lines.append(f"**🌡️ 市场情绪**: {text}")
        return lines

    @staticmethod
    def _format_fundamental_signal_block(
        dashboard: Dict[str, Any],
        result: AnalysisResult,
    ) -> List[str]:
        """Render Q2 FundamentalSignal: PE/PB/ROE/quality/valuation_zscore."""
        if not isinstance(dashboard, dict):
            dashboard = {}
        fund = dashboard.get("fundamental_signal")
        if not isinstance(fund, dict):
            fund = {}
        valuation_z = fund.get("valuation_zscore")
        earnings = fund.get("earnings_surprise")
        revision = fund.get("revision_momentum")
        quality = fund.get("quality_score")
        raw_pe = fund.get("raw_pe") or fund.get("pe")
        raw_pb = fund.get("raw_pb") or fund.get("pb")
        raw_roe = fund.get("raw_roe") or fund.get("roe")
        source_notes = fund.get("source_notes")

        if all(
            v in (None, "") for v in (valuation_z, earnings, revision, quality, raw_pe, raw_pb, raw_roe)
        ):
            # Plain-text fallback when no structured fundamentals exist
            text = getattr(result, "fundamental_analysis", "") or ""
            if text and text.strip() and text != "待补充":
                return [f"**🧮 基本面**: {text}"]
            return []

        lines = []
        header_parts = []
        if raw_pe not in (None, ""):
            header_parts.append(f"PE={raw_pe}")
        if raw_pb not in (None, ""):
            header_parts.append(f"PB={raw_pb}")
        if raw_roe not in (None, ""):
            try:
                roe_pct = float(raw_roe) * 100 if abs(float(raw_roe)) < 1.5 else float(raw_roe)
                header_parts.append(f"ROE={roe_pct:.1f}%")
            except (TypeError, ValueError):
                header_parts.append(f"ROE={raw_roe}")
        if header_parts:
            lines.append("**🧮 基本面 (Fundamental)**: " + " | ".join(header_parts))
        signal_parts = []
        if valuation_z is not None:
            signal_parts.append(f"估值z={valuation_z}")
        if earnings is not None:
            signal_parts.append(f"EPS surprise={earnings}%")
        if revision is not None:
            signal_parts.append(f"营收增长={revision}%")
        if quality is not None:
            signal_parts.append(f"质量分={quality}")
        if signal_parts:
            lines.append("- " + " | ".join(signal_parts))
        if source_notes:
            lines.append(f"- 数据源: `{source_notes}`")
        return lines

    @staticmethod
    def _format_key_points_block(
        result: AnalysisResult,
        report_language: str,
    ) -> List[str]:
        """Render result.key_points + short/medium-term outlooks when present."""
        lines: List[str] = []
        key_points_raw = getattr(result, "key_points", "") or ""
        if key_points_raw.strip() and key_points_raw.strip() != "待补充":
            # Split on common delimiters: "\n", ";", "；", "•"
            items = [
                s.strip().lstrip("-•").strip()
                for s in key_points_raw.replace("；", ";").replace("•", "\n").split("\n")
                if s.strip()
            ]
            if len(items) <= 1 and ";" in key_points_raw:
                items = [s.strip() for s in key_points_raw.split(";") if s.strip()]
            if items:
                lines.append("**✨ 关键看点**:")
                for item in items[:6]:
                    lines.append(f"- {item}")
        short_out = getattr(result, "short_term_outlook", "") or ""
        medium_out = getattr(result, "medium_term_outlook", "") or ""
        if short_out.strip() and short_out.strip() != "待补充":
            lines.append(f"- 🕐 短期 (1-3 日): {short_out.strip()}")
        if medium_out.strip() and medium_out.strip() != "待补充":
            lines.append(f"- 🗓️ 中期 (1-2 周): {medium_out.strip()}")
        return lines

    @staticmethod
    def _format_risk_management_block(
        dashboard: Dict[str, Any],
    ) -> List[str]:
        """Render LLM-provided risk_management / entry_signals / exit_signals /
        avoid_signals from the dashboard root.
        """
        if not isinstance(dashboard, dict) or not dashboard:
            return []
        risk = dashboard.get("risk_management")
        entry = dashboard.get("entry_signals")
        exit_ = dashboard.get("exit_signals")
        avoid = dashboard.get("avoid_signals")
        lines: List[str] = []
        if isinstance(risk, dict) and risk:
            simple_pairs = []
            nested_blocks = []
            for k, v in risk.items():
                if v in (None, ""):
                    continue
                if isinstance(v, dict):
                    inner = " · ".join(
                        f"{ik}={iv}" for ik, iv in v.items() if iv not in (None, "")
                    )
                    if inner:
                        nested_blocks.append(f"  - {k}: {inner}")
                else:
                    simple_pairs.append(f"{k}: {v}")
            if simple_pairs:
                lines.append("**🛡️ 风险管理**: " + " | ".join(simple_pairs))
                lines.extend(nested_blocks)
            elif nested_blocks:
                lines.append("**🛡️ 风险管理**:")
                lines.extend(nested_blocks)
        if isinstance(entry, dict) and entry:
            lines.append("**🎯 LLM 入场信号**:")
            for name, payload in entry.items():
                if isinstance(payload, dict):
                    snippet = " | ".join(f"{k}={v}" for k, v in payload.items() if v not in (None, ""))
                    lines.append(f"- {name}: {snippet}")
                else:
                    lines.append(f"- {name}: {payload}")
        if isinstance(exit_, dict) and exit_:
            snippet = " | ".join(f"{k}={v}" for k, v in exit_.items() if v not in (None, ""))
            if snippet:
                lines.append(f"**🚪 LLM 出场信号**: {snippet}")
        if isinstance(avoid, list) and avoid:
            lines.append("**🚫 应避免**:")
            for item in avoid[:6]:
                lines.append(f"- {item}")
        return lines

    @staticmethod
    def _build_default_position_advice(result: AnalysisResult, report_language: str) -> Dict[str, str]:
        if report_language == "en":
            if getattr(result, "decision_type", "") == "buy":
                return {
                    "no_position": "Wait for pullback confirmation before scaling in.",
                    "has_position": "Hold existing position and manage risk with a clear stop.",
                }
            if getattr(result, "decision_type", "") == "sell":
                return {
                    "no_position": "Do not open a new position until risk is released.",
                    "has_position": "Reduce exposure or stop out first to avoid passive drawdown.",
                }
            return {
                "no_position": "Stay patient and wait for a clearer trigger.",
                "has_position": "Keep position sizing controlled and wait for confirmation.",
            }

        if getattr(result, "decision_type", "") == "buy":
            return {
                "no_position": "空仓者建议：等待回踩确认后分批试仓，不要直接追价。",
                "has_position": "持仓者建议：可继续持有，并按止损位管理仓位。",
            }
        if getattr(result, "decision_type", "") == "sell":
            return {
                "no_position": "空仓者建议：暂不介入，等待风险释放后再观察。",
                "has_position": "持仓者建议：优先减仓或止损，避免被动承受回撤。",
            }
        return {
            "no_position": "空仓者建议：先观望，等待更清晰的触发条件。",
            "has_position": "持仓者建议：控制仓位，等待趋势进一步确认。",
        }

    @classmethod
    def _normalize_position_advice(
        cls,
        value: Any,
        result: AnalysisResult,
        report_language: str,
    ) -> Dict[str, str]:
        defaults = cls._build_default_position_advice(result, report_language)
        if not isinstance(value, dict):
            return defaults
        suspicious_values = {
            "",
            "-",
            "n/a",
            "na",
            "none",
            "null",
            "true",
            "false",
            "buy",
            "hold",
            "sell",
            "yes",
            "no",
            "是",
            "否",
            "买入",
            "卖出",
            "持有",
            "观望",
            "待补充",
        }
        normalized: Dict[str, str] = {}
        for key in ("no_position", "has_position"):
            text = cls._format_report_field(value.get(key)).strip()
            if not text or text.lower() in suspicious_values or len(text) <= 4:
                normalized[key] = defaults[key]
            else:
                normalized[key] = text
        return normalized

    @classmethod
    def _build_fallback_sniper_points(cls, price_data: Dict[str, Any]) -> Dict[str, Any]:
        """Synthesize a sniper-points dict from price_position data.

        P0-4 follow-up — refuses to emit ``ideal_buy == stop_loss``. When the
        only available reference is ``support_level``, ``stop_loss`` is left as
        ``"N/A"`` so the renderer surfaces "—" / 待补充 instead of a
        misleading matching pair (root cause of report_20260515_2356 regression
        where 突破买点 == 止损位 = support).
        """
        support = (
            price_data.get("support_level")
            or price_data.get("ma10")
            or price_data.get("ema21")
            or price_data.get("ma5")
            or price_data.get("ema8")
        )
        current_price = price_data.get("current_price", "N/A")
        resistance = price_data.get("resistance_level", "N/A")
        # P0-4 — Prefer an independent ATR-based stop. Only fall back to
        # `support` when it would NOT collide with ideal_buy.
        atr_stop = price_data.get("atr_stop_loss")
        ideal_buy = support or current_price or "N/A"
        if atr_stop not in (None, "", "N/A"):
            stop_loss = atr_stop
        elif support not in (None, "", "N/A") and str(support) != str(ideal_buy):
            stop_loss = support
        else:
            stop_loss = "N/A"
        return {
            "ideal_buy": ideal_buy,
            "secondary_buy": current_price or "N/A",
            "stop_loss": stop_loss,
            "take_profit": resistance or "N/A",
        }

    @staticmethod
    def _build_fallback_position_strategy(result: AnalysisResult, report_language: str) -> Dict[str, str]:
        if report_language == "en":
            return {
                "suggested_position": "Keep position size modest",
                "entry_plan": "Enter only after confirmation; avoid chasing extended moves.",
                "risk_control": "Use support as the first stop reference and reassess on breakdown.",
            }
        return {
            "suggested_position": "轻仓或按原计划持有",
            "entry_plan": "仅在触发条件明确后行动，避免情绪化追涨杀跌。",
            "risk_control": "以关键支撑位作为第一止损参考，跌破后重新评估。",
        }

    def _get_history_compare_context(self, results: List[AnalysisResult]) -> Dict[str, Any]:
        """Fetch and cache history comparison data for markdown rendering."""
        config = get_config()
        history_compare_n = getattr(config, 'report_history_compare_n', 0)
        if history_compare_n <= 0 or not results:
            return {"history_by_code": {}}

        cache_key = (
            history_compare_n,
            tuple(sorted((r.code, getattr(r, 'query_id', '') or '') for r in results)),
        )
        if cache_key in self._history_compare_cache:
            return {"history_by_code": self._history_compare_cache[cache_key]}

        try:
            from src.services.history_comparison_service import get_signal_changes_batch

            exclude_ids: Dict[str, str] = {}
            for result in results:
                query_id = getattr(result, 'query_id', None)
                if query_id:
                    exclude_ids[result.code] = query_id
            codes = list(dict.fromkeys(r.code for r in results))
            history_by_code = get_signal_changes_batch(
                codes,
                limit=history_compare_n,
                exclude_query_ids=exclude_ids,
            )
        except Exception as e:
            logger.debug("History comparison skipped: %s", e)
            history_by_code = {}

        self._history_compare_cache[cache_key] = history_by_code
        return {"history_by_code": history_by_code}

    def generate_aggregate_report(
        self,
        results: List[AnalysisResult],
        report_type: Any,
        report_date: Optional[str] = None,
        persona_result: Optional[Any] = None,
    ) -> str:
        """Generate the aggregate report content used by merge/save/push paths."""
        normalized_type = self._normalize_report_type(report_type)
        if normalized_type == ReportType.BRIEF:
            return self.generate_brief_report(results, report_date=report_date)
        return self.generate_dashboard_report(
            results, report_date=report_date, persona_result=persona_result,
        )

    def _collect_models_used(self, results: List[AnalysisResult]) -> List[str]:
        models: List[str] = []
        for result in results:
            model = normalize_model_used(getattr(result, "model_used", None))
            if model:
                models.append(model)
        return list(dict.fromkeys(models))
    
    def _detect_all_channels(self) -> List[NotificationChannel]:
        """
        检测所有已配置的渠道
        
        Returns:
            已配置的渠道列表
        """
        channels = []
        
        # 企业微信
        if self._wechat_url:
            channels.append(NotificationChannel.WECHAT)
        
        # 飞书
        if self._feishu_url:
            channels.append(NotificationChannel.FEISHU)
        
        # Telegram
        if self._is_telegram_configured():
            channels.append(NotificationChannel.TELEGRAM)
        
        # 邮件
        if self._is_email_configured():
            channels.append(NotificationChannel.EMAIL)
        
        # Pushover
        if self._is_pushover_configured():
            channels.append(NotificationChannel.PUSHOVER)

        # PushPlus
        if self._pushplus_token:
            channels.append(NotificationChannel.PUSHPLUS)

       # Server酱3
        if self._serverchan3_sendkey:
            channels.append(NotificationChannel.SERVERCHAN3)
       
        # 自定义 Webhook
        if self._custom_webhook_urls:
            channels.append(NotificationChannel.CUSTOM)
        
        # Discord
        if self._is_discord_configured():
            channels.append(NotificationChannel.DISCORD)
        # Slack
        if self._is_slack_configured():
            channels.append(NotificationChannel.SLACK)
        # AstrBot
        if self._is_astrbot_configured():
            channels.append(NotificationChannel.ASTRBOT)
        return channels

    def is_available(self) -> bool:
        """检查通知服务是否可用（至少有一个渠道或上下文渠道）"""
        return len(self._available_channels) > 0 or self._has_context_channel()
    
    def get_available_channels(self) -> List[NotificationChannel]:
        """获取所有已配置的渠道"""
        return self._available_channels
    
    def get_channel_names(self) -> str:
        """获取所有已配置渠道的名称"""
        names = [ChannelDetector.get_channel_name(ch) for ch in self._available_channels]
        if self._has_context_channel():
            names.append("钉钉会话")
        return ', '.join(names)

    # ===== Context channel =====
    def _has_context_channel(self) -> bool:
        """判断是否存在基于消息上下文的临时渠道（如钉钉会话、飞书会话）"""
        return (
            self._extract_dingtalk_session_webhook() is not None
            or self._extract_feishu_reply_info() is not None
        )

    def _extract_dingtalk_session_webhook(self) -> Optional[str]:
        """从来源消息中提取钉钉会话 Webhook（用于 Stream 模式回复）"""
        if not isinstance(self._source_message, BotMessage):
            return None
        raw_data = getattr(self._source_message, "raw_data", {}) or {}
        if not isinstance(raw_data, dict):
            return None
        session_webhook = (
            raw_data.get("_session_webhook")
            or raw_data.get("sessionWebhook")
            or raw_data.get("session_webhook")
            or raw_data.get("session_webhook_url")
        )
        if not session_webhook and isinstance(raw_data.get("headers"), dict):
            session_webhook = raw_data["headers"].get("sessionWebhook")
        return session_webhook

    def _extract_feishu_reply_info(self) -> Optional[Dict[str, str]]:
        """
        从来源消息中提取飞书回复信息（用于 Stream 模式回复）
        
        Returns:
            包含 chat_id 的字典，或 None
        """
        if not isinstance(self._source_message, BotMessage):
            return None
        if getattr(self._source_message, "platform", "") != "feishu":
            return None
        chat_id = getattr(self._source_message, "chat_id", "")
        if not chat_id:
            return None
        return {"chat_id": chat_id}

    def send_to_context(self, content: str) -> bool:
        """
        向基于消息上下文的渠道发送消息（例如钉钉 Stream 会话）
        
        Args:
            content: Markdown 格式内容
        """
        return self._send_via_source_context(content)
    
    def _send_via_source_context(self, content: str) -> bool:
        """
        使用消息上下文（如钉钉/飞书会话）发送一份报告
        
        主要用于从机器人 Stream 模式触发的任务，确保结果能回到触发的会话。
        """
        success = False
        
        # 尝试钉钉会话
        session_webhook = self._extract_dingtalk_session_webhook()
        if session_webhook:
            try:
                if self._send_dingtalk_chunked(session_webhook, content, max_bytes=20000):
                    logger.info("已通过钉钉会话（Stream）推送报告")
                    success = True
                else:
                    logger.error("钉钉会话（Stream）推送失败")
            except Exception as e:
                logger.error(f"钉钉会话（Stream）推送异常: {e}")

        # 尝试飞书会话
        feishu_info = self._extract_feishu_reply_info()
        if feishu_info:
            try:
                if self._send_feishu_stream_reply(feishu_info["chat_id"], content):
                    logger.info("已通过飞书会话（Stream）推送报告")
                    success = True
                else:
                    logger.error("飞书会话（Stream）推送失败")
            except Exception as e:
                logger.error(f"飞书会话（Stream）推送异常: {e}")

        return success

    def _send_feishu_stream_reply(self, chat_id: str, content: str) -> bool:
        """
        通过飞书 Stream 模式发送消息到指定会话
        
        Args:
            chat_id: 飞书会话 ID
            content: 消息内容
            
        Returns:
            是否发送成功
        """
        try:
            from bot.platforms.feishu_stream import FeishuReplyClient, FEISHU_SDK_AVAILABLE
            if not FEISHU_SDK_AVAILABLE:
                logger.warning("飞书 SDK 不可用，无法发送 Stream 回复")
                return False
            
            from src.config import get_config
            config = get_config()
            
            app_id = getattr(config, 'feishu_app_id', None)
            app_secret = getattr(config, 'feishu_app_secret', None)
            
            if not app_id or not app_secret:
                logger.warning("飞书 APP_ID 或 APP_SECRET 未配置")
                return False
            
            # 创建回复客户端
            reply_client = FeishuReplyClient(app_id, app_secret)
            
            # 飞书文本消息有长度限制，需要分批发送
            max_bytes = getattr(config, 'feishu_max_bytes', 20000)
            content_bytes = len(content.encode('utf-8'))
            
            if content_bytes > max_bytes:
                return self._send_feishu_stream_chunked(reply_client, chat_id, content, max_bytes)
            
            return reply_client.send_to_chat(chat_id, content)
            
        except ImportError as e:
            logger.error(f"导入飞书 Stream 模块失败: {e}")
            return False
        except Exception as e:
            logger.error(f"飞书 Stream 回复异常: {e}")
            return False

    def _send_feishu_stream_chunked(
        self, 
        reply_client, 
        chat_id: str, 
        content: str, 
        max_bytes: int
    ) -> bool:
        """
        分批发送长消息到飞书（Stream 模式）
        
        Args:
            reply_client: FeishuReplyClient 实例
            chat_id: 飞书会话 ID
            content: 完整消息内容
            max_bytes: 单条消息最大字节数
            
        Returns:
            是否全部发送成功
        """
        import time
        
        def get_bytes(s: str) -> int:
            return len(s.encode('utf-8'))
        
        # 按段落或分隔线分割
        if "\n---\n" in content:
            sections = content.split("\n---\n")
            separator = "\n---\n"
        elif "\n### " in content:
            parts = content.split("\n### ")
            sections = [parts[0]] + [f"### {p}" for p in parts[1:]]
            separator = "\n"
        else:
            # 按行分割
            sections = content.split("\n")
            separator = "\n"
        
        chunks = []
        current_chunk = []
        current_bytes = 0
        separator_bytes = get_bytes(separator)
        
        for section in sections:
            section_bytes = get_bytes(section) + separator_bytes
            
            if current_bytes + section_bytes > max_bytes:
                if current_chunk:
                    chunks.append(separator.join(current_chunk))
                current_chunk = [section]
                current_bytes = section_bytes
            else:
                current_chunk.append(section)
                current_bytes += section_bytes
        
        if current_chunk:
            chunks.append(separator.join(current_chunk))
        
        # 发送每个分块
        success = True
        for i, chunk in enumerate(chunks):
            if i > 0:
                time.sleep(0.5)  # 避免请求过快
            
            if not reply_client.send_to_chat(chat_id, chunk):
                success = False
                logger.error(f"飞书 Stream 分块 {i+1}/{len(chunks)} 发送失败")
        
        return success
        
    def generate_daily_report(
        self,
        results: List[AnalysisResult],
        report_date: Optional[str] = None
    ) -> str:
        """
        生成 Markdown 格式的日报（详细版）

        Args:
            results: 分析结果列表
            report_date: 报告日期（默认今天）

        Returns:
            Markdown 格式的日报内容
        """
        if report_date is None:
            report_date = datetime.now().strftime('%Y-%m-%d')
        report_language = self._get_report_language(results)
        labels = get_report_labels(report_language)

        # 标题
        report_lines = [
            f"# 📅 {report_date} {labels['report_title']}",
            "",
            f"> {labels['analyzed_prefix']} **{len(results)}** {labels['stock_unit']} | "
            f"{labels['generated_at_label']}：{datetime.now().strftime('%H:%M:%S')}",
            "",
            "---",
            "",
        ]
        
        # 按评分排序（高分在前）
        sorted_results = sorted(
            results, 
            key=lambda x: x.sentiment_score, 
            reverse=True
        )
        
        # 统计信息 - 使用 decision_type 字段准确统计
        buy_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'buy')
        sell_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'sell')
        hold_count = sum(1 for r in results if getattr(r, 'decision_type', '') in ('hold', ''))
        avg_score = sum(r.sentiment_score for r in results) / len(results) if results else 0
        
        report_lines.extend([
            f"## 📊 {labels['summary_heading']}",
            "",
            "| 指标 | 数值 |",
            "|------|------|",
            f"| 🟢 {labels['buy_label']} | **{buy_count}** {labels['stock_unit_compact']} |",
            f"| 🟡 {labels['watch_label']} | **{hold_count}** {labels['stock_unit_compact']} |",
            f"| 🔴 {labels['sell_label']} | **{sell_count}** {labels['stock_unit_compact']} |",
            f"| 📈 {labels['avg_score_label']} | **{avg_score:.1f}** |",
            "",
            "---",
            "",
        ])
        
        # Issue #262: summary_only 时仅输出摘要，跳过个股详情
        if self._report_summary_only:
            report_lines.extend([f"## 📊 {labels['summary_heading']}", ""])
            for r in sorted_results:
                _, emoji, _ = self._get_signal_level(r)
                report_lines.append(
                    f"{emoji} **{self._format_stock_name_with_code(self._get_display_name(r, report_language), r.code)}**: "
                    f"{localize_operation_advice(r.operation_advice, report_language)} | "
                    f"{labels['score_label']} {r.sentiment_score} | "
                    f"{localize_trend_prediction(r.trend_prediction, report_language)}"
                )
        else:
            report_lines.extend([f"## 📈 {labels['report_title']}", ""])
            # 逐个股票的详细分析
            for result in sorted_results:
                _, emoji, _ = self._get_signal_level(result)
                confidence_stars = result.get_confidence_stars() if hasattr(result, 'get_confidence_stars') else '⭐⭐'
                
                report_lines.extend([
                    f"### {emoji} {self._format_stock_name_with_code(self._get_display_name(result, report_language), result.code, spaced=True)}",
                    "",
                    f"**{labels['action_advice_label']}：{localize_operation_advice(result.operation_advice, report_language)}** | "
                    f"**{labels['score_label']}：{result.sentiment_score}** | "
                    f"**{labels['trend_label']}：{localize_trend_prediction(result.trend_prediction, report_language)}** | "
                    f"**Confidence：{confidence_stars}**",
                    "",
                ])

                self._append_market_snapshot(report_lines, result)
                
                # 核心看点
                if hasattr(result, 'key_points') and result.key_points:
                    report_lines.extend([
                        f"**🎯 核心看点**：{result.key_points}",
                        "",
                    ])
                
                # 买入/卖出理由
                if hasattr(result, 'buy_reason') and result.buy_reason:
                    report_lines.extend([
                        f"**💡 操作理由**：{result.buy_reason}",
                        "",
                    ])
                
                # 走势分析
                if hasattr(result, 'trend_analysis') and result.trend_analysis:
                    report_lines.extend([
                        "#### 📉 走势分析",
                        f"{result.trend_analysis}",
                        "",
                    ])
                
                # 短期/中期展望
                outlook_lines = []
                if hasattr(result, 'short_term_outlook') and result.short_term_outlook:
                    outlook_lines.append(f"- **短期（1-3日）**：{result.short_term_outlook}")
                if hasattr(result, 'medium_term_outlook') and result.medium_term_outlook:
                    outlook_lines.append(f"- **中期（1-2周）**：{result.medium_term_outlook}")
                if outlook_lines:
                    report_lines.extend([
                        "#### 🔮 市场展望",
                        *outlook_lines,
                        "",
                    ])
                
                # 技术面分析
                tech_lines = []
                if result.technical_analysis:
                    tech_lines.append(f"**综合**：{result.technical_analysis}")
                if hasattr(result, 'ma_analysis') and result.ma_analysis:
                    tech_lines.append(f"**均线**：{result.ma_analysis}")
                if hasattr(result, 'volume_analysis') and result.volume_analysis:
                    tech_lines.append(f"**量能**：{result.volume_analysis}")
                if hasattr(result, 'pattern_analysis') and result.pattern_analysis:
                    tech_lines.append(f"**形态**：{result.pattern_analysis}")
                if tech_lines:
                    report_lines.extend([
                        "#### 📊 技术面分析",
                        *tech_lines,
                        "",
                    ])
                
                # 基本面分析
                fund_lines = []
                if hasattr(result, 'fundamental_analysis') and result.fundamental_analysis:
                    fund_lines.append(result.fundamental_analysis)
                if hasattr(result, 'sector_position') and result.sector_position:
                    fund_lines.append(f"**板块地位**：{result.sector_position}")
                if hasattr(result, 'company_highlights') and result.company_highlights:
                    fund_lines.append(f"**公司亮点**：{result.company_highlights}")
                if fund_lines:
                    report_lines.extend([
                        "#### 🏢 基本面分析",
                        *fund_lines,
                        "",
                    ])
                
                # 消息面/情绪面
                news_lines = []
                if result.news_summary:
                    news_lines.append(f"**新闻摘要**：{result.news_summary}")
                if hasattr(result, 'market_sentiment') and result.market_sentiment:
                    news_lines.append(f"**市场情绪**：{result.market_sentiment}")
                if hasattr(result, 'hot_topics') and result.hot_topics:
                    news_lines.append(f"**相关热点**：{result.hot_topics}")
                if news_lines:
                    report_lines.extend([
                        "#### 📰 消息面/情绪面",
                        *news_lines,
                        "",
                    ])
                
                # 综合分析
                if result.analysis_summary:
                    report_lines.extend([
                        "#### 📝 综合分析",
                        result.analysis_summary,
                        "",
                    ])
                
                # 风险提示
                if hasattr(result, 'risk_warning') and result.risk_warning:
                    report_lines.extend([
                        f"⚠️ **风险提示**：{result.risk_warning}",
                        "",
                    ])
                
                # 数据来源说明
                if hasattr(result, 'search_performed') and result.search_performed:
                    report_lines.append("*🔍 已执行联网搜索*")
                if hasattr(result, 'data_sources') and result.data_sources:
                    report_lines.append(f"*📋 数据来源：{result.data_sources}*")
                
                # 错误信息（如果有）
                if not result.success and result.error_message:
                    report_lines.extend([
                        "",
                        f"❌ **分析异常**：{result.error_message[:100]}",
                    ])
                
                report_lines.extend([
                    "",
                    "---",
                    "",
                ])
        
        # 底部信息（去除免责声明）
        report_lines.extend([
            "",
            f"*{labels['generated_at_label']}：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*",
        ])
        
        return "\n".join(report_lines)
    
    @staticmethod
    def _escape_md(name: str) -> str:
        """Escape markdown special characters in stock names (e.g. *ST → \\*ST)."""
        return name.replace('*', r'\*') if name else name

    @staticmethod
    def _clean_sniper_value(value: Any) -> str:
        """Normalize sniper point values and remove redundant label prefixes."""
        if value is None:
            return 'N/A'
        if isinstance(value, (int, float)):
            return str(value)
        if not isinstance(value, str):
            return str(value)
        if not value or value == 'N/A':
            return value
        prefixes = ['理想买入点：', '次优买入点：', '止损位：', '目标位：',
                     '突破买点：', '回踩买点：',
                     '理想买入点:', '次优买入点:', '止损位:', '目标位:',
                     '突破买点:', '回踩买点:',
                     'Ideal Entry:', 'Secondary Entry:', 'Breakout Entry:', 'Pullback Entry:', 'Stop Loss:', 'Target:']
        for prefix in prefixes:
            if value.startswith(prefix):
                value = value[len(prefix):]
                break
        return re.sub(r'\s*[（(][^()（）]+[)）]\s*$', '', value).strip()

    @staticmethod
    def _is_us_style_dashboard(price_data: Dict[str, Any], sniper: Dict[str, Any]) -> bool:
        """Detect US momentum dashboard fields."""
        return any(key in price_data for key in ('ema8', 'ema21', 'vwap')) or any(
            key in sniper for key in ('breakout_buy', 'pullback_buy')
        )

    @staticmethod
    def _get_action_point_labels(is_us_style: bool, report_language: str) -> Tuple[str, str]:
        """Return display labels for entry points by market style."""
        if is_us_style:
            return (
                ('Breakout Entry', 'Pullback Entry')
                if report_language == 'en'
                else ('突破买点', '回踩买点')
            )
        return (
            ('Ideal Entry', 'Secondary Entry')
            if report_language == 'en'
            else ('理想买入点', '次优买入点')
        )

    @staticmethod
    def _get_structure_label(is_us_style: bool, report_language: str) -> str:
        """Return trend structure label by market style."""
        if is_us_style:
            return 'Trend Structure' if report_language == 'en' else '趋势结构'
        return 'MA Alignment' if report_language == 'en' else '均线排列'

    @staticmethod
    def _get_sniper_value(sniper: Dict[str, Any], primary: str, fallback: str) -> Any:
        """Read action-point fields with backward-compatible fallback names."""
        return sniper.get(primary) or sniper.get(fallback, 'N/A')

    def _get_signal_level(self, result: AnalysisResult) -> tuple:
        """Get localized signal level and color based on operation advice."""
        return get_signal_level(
            result.operation_advice,
            result.sentiment_score,
            self._get_report_language(result),
        )
    
    def generate_dashboard_report(
        self,
        results: List[AnalysisResult],
        report_date: Optional[str] = None,
        persona_result: Optional[Any] = None,
    ) -> str:
        """
        生成决策仪表盘格式的日报（详细版）

        格式：市场概览 + 重要信息 + 核心结论 + 数据透视 + 作战计划

        Args:
            results: 分析结果列表
            report_date: 报告日期（默认今天）

        Returns:
            Markdown 格式的决策仪表盘日报
        """
        config = get_config()
        report_language = self._get_report_language(results)
        labels = get_report_labels(report_language)
        reason_label = "Rationale" if report_language == "en" else "操作理由"
        risk_warning_label = "Risk Warning" if report_language == "en" else "风险提示"
        technical_heading = "Technicals" if report_language == "en" else "技术面"
        ma_label = "Moving Averages" if report_language == "en" else "均线"
        volume_analysis_label = "Volume" if report_language == "en" else "量能"
        news_heading = "News Flow" if report_language == "en" else "消息面"
        if getattr(config, 'report_renderer_enabled', False) and results:
            from src.services.report_renderer import render
            out = render(
                platform='markdown',
                results=results,
                report_date=report_date,
                summary_only=self._report_summary_only,
                extra_context={
                    **self._get_history_compare_context(results),
                    "report_language": report_language,
                },
            )
            if out:
                return out

        if report_date is None:
            report_date = datetime.now().strftime('%Y-%m-%d')

        # 按评分排序（高分在前）
        sorted_results = sorted(results, key=lambda x: x.sentiment_score, reverse=True)

        # 统计信息 - 使用 decision_type 字段准确统计
        buy_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'buy')
        sell_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'sell')
        hold_count = sum(1 for r in results if getattr(r, 'decision_type', '') in ('hold', ''))

        report_lines = [
            f"# 🎯 {report_date} {labels['dashboard_title']}",
            "",
            f"> {labels['analyzed_prefix']} **{len(results)}** {labels['stock_unit']} | "
            f"🟢{labels['buy_label']}:{buy_count} 🟡{labels['watch_label']}:{hold_count} 🔴{labels['sell_label']}:{sell_count}",
            "",
        ]

        # === 新增：分析结果摘要 (Issue #112) ===
        if results:
            report_lines.extend([
                f"## 📊 {labels['summary_heading']}",
                "",
            ])
            for r in sorted_results:
                _, signal_emoji, _ = self._get_signal_level(r)
                display_name = self._get_display_name(r, report_language)
                report_lines.append(
                    f"{signal_emoji} **{self._format_stock_name_with_code(display_name, r.code)}**: "
                    f"{localize_operation_advice(r.operation_advice, report_language)} | "
                    f"{labels['score_label']} {r.sentiment_score} | "
                    f"{localize_trend_prediction(r.trend_prediction, report_language)}"
                )
            report_lines.extend([
                "",
                "---",
                "",
            ])

        # M4 — 资深交易员总评（跨股聚合），放在 summary 之后、per-stock 详情之前
        if persona_result is not None:
            try:
                aggregate_lines = render_aggregate_block(persona_result)
            except Exception as exc:
                logger.warning("persona aggregate render failed: %s", exc, exc_info=True)
                aggregate_lines = []
            if aggregate_lines:
                report_lines.extend(aggregate_lines)

        # 逐个股票的决策仪表盘（Issue #262: summary_only 时跳过详情）
        if not self._report_summary_only:
            for result in sorted_results:
                signal_text, signal_emoji, _ = self._get_signal_level(result)
                dashboard = result.dashboard if hasattr(result, 'dashboard') and result.dashboard else {}
                
                # 股票名称（优先使用 dashboard 或 result 中的名称，转义 *ST 等特殊字符）
                stock_name = self._get_display_name(result, report_language)
                
                report_lines.extend([
                    f"## {signal_emoji} {self._format_stock_name_with_code(stock_name, result.code, spaced=True)}",
                    "",
                ])

                report_lines.extend([
                    "### 🏷️ 标的信息",
                    "",
                    f"- 股票名称: {stock_name}",
                    f"- 股票代码: {result.code}",
                    f"- 所属市场: {self._get_market_label(result.code, report_language)}",
                    "",
                ])
                
                # ========== 舆情与基本面概览（放在最前面）==========
                intel = dashboard.get('intelligence', {}) if dashboard else {}
                sentiment_summary = self._format_report_field(
                    intel.get('sentiment_summary') or getattr(result, 'market_sentiment', '')
                )
                earnings_outlook = self._format_report_field(
                    intel.get('earnings_outlook') or getattr(result, 'fundamental_analysis', '')
                )
                risk_alerts = intel.get('risk_alerts', []) if intel else []
                if not risk_alerts and getattr(result, 'risk_warning', None):
                    risk_alerts = [getattr(result, 'risk_warning')]
                catalysts = intel.get('positive_catalysts', []) if intel else []
                latest_news = self._format_report_field(
                    intel.get('latest_news') or getattr(result, 'news_summary', '')
                )
                if sentiment_summary or earnings_outlook or risk_alerts or catalysts or latest_news:
                    report_lines.extend([
                        f"### 📰 {labels['info_heading']}",
                        "",
                    ])
                    # 舆情情绪总结
                    if sentiment_summary:
                        report_lines.append(f"**💭 {labels['sentiment_summary_label']}**: {sentiment_summary}")
                    # 业绩预期
                    if earnings_outlook:
                        report_lines.append(f"**📊 {labels['earnings_outlook_label']}**: {earnings_outlook}")
                    # 风险警报（醒目显示）
                    if risk_alerts:
                        report_lines.append("")
                        report_lines.append(f"**🚨 {labels['risk_alerts_label']}**:")
                        for alert in risk_alerts:
                            formatted_alert = self._format_report_item(alert)
                            if formatted_alert:
                                report_lines.append(f"- {formatted_alert}")
                    # 利好催化
                    if catalysts:
                        report_lines.append("")
                        report_lines.append(f"**✨ {labels['positive_catalysts_label']}**:")
                        for cat in catalysts:
                            formatted_cat = self._format_report_item(cat)
                            if formatted_cat:
                                report_lines.append(f"- {formatted_cat}")
                    # 最新消息
                    if latest_news:
                        report_lines.append("")
                        report_lines.append(f"**📢 {labels['latest_news_label']}**: {latest_news}")
                    news_items = intel.get('news_items', []) if isinstance(intel, dict) else []
                    if news_items:
                        evidence_label = "News Evidence" if report_language == "en" else "新闻证据"
                        report_lines.append("")
                        report_lines.append(f"**🧾 {evidence_label}**:")
                        for item in news_items[:5]:
                            formatted_item = self._format_news_evidence_item(item)
                            if formatted_item:
                                report_lines.append(f"- {formatted_item}")
                    report_lines.append("")
                
                # ========== 核心结论 ==========
                core = dashboard.get('core_conclusion', {}) if dashboard else {}
                one_sentence = core.get('one_sentence') or result.analysis_summary or result.buy_reason or "待补充"
                time_sense = core.get('time_sensitivity', labels['default_time_sensitivity'])
                pos_advice = self._normalize_position_advice(
                    core.get('position_advice', {}) if core else {},
                    result,
                    report_language,
                )

                # P0-1 follow-up — Markdown fail-loud: when any of the four
                # core LLM fields reads as a placeholder, replace 核心结论 with
                # a 决策未生成 warning block and suppress 作战计划 emission
                # downstream. Matches the Web Badge behavior in
                # apps/dsa-web/src/utils/llmFailure.ts so md / web stay aligned.
                report_failure = is_report_llm_failure(
                    analysis_summary=result.analysis_summary,
                    operation_advice=result.operation_advice,
                    trend_prediction=result.trend_prediction,
                    one_sentence=one_sentence,
                )
                if report_failure:
                    failure_label = get_failure_label(report_language)
                    if report_language == "en":
                        rerun_hint = (
                            "Rerun this analysis: the LLM left core decision "
                            "fields empty or as placeholders, so the action plan "
                            "has been suppressed to prevent acting on a missing "
                            "decision."
                        )
                    else:
                        rerun_hint = (
                            "请重新运行本次分析：LLM 未给出核心决策字段，"
                            "为避免基于缺失结论做出操作，作战计划已自动隐藏。"
                        )
                    report_lines.extend([
                        f"### ⚠️ {failure_label}",
                        "",
                        f"> {rerun_hint}",
                        "",
                    ])

                report_lines.extend([
                    f"### 📌 {labels['core_conclusion_heading']}",
                    "",
                    f"**{signal_emoji} {signal_text}** | {localize_trend_prediction(result.trend_prediction, report_language)}",
                    "",
                    f"> **{labels['one_sentence_label']}**: {one_sentence}",
                    "",
                    f"⏰ **{labels['time_sensitivity_label']}**: {time_sense}",
                    "",
                ])
                # 持仓分类建议
                if pos_advice:
                    report_lines.extend([
                        f"| {labels['position_status_label']} | {labels['action_advice_label']} |",
                        "|---------|---------|",
                        f"| 🆕 **{labels['no_position_label']}** | {pos_advice.get('no_position', localize_operation_advice(result.operation_advice, report_language))} |",
                        f"| 💼 **{labels['has_position_label']}** | {pos_advice.get('has_position', labels['continue_holding'])} |",
                        "",
                    ])

                self._append_market_snapshot(report_lines, result)
                
                # ========== 数据透视 ==========
                data_persp = dashboard.get('data_perspective', {}) if dashboard else {}
                price_data = {}
                chip_data = {}
                if data_persp:
                    trend_data = data_persp.get('trend_status', {})
                    price_data = data_persp.get('price_position', {})
                    vol_data = data_persp.get('volume_analysis', {})
                    chip_data = data_persp.get('chip_structure', {})
                    is_us_style = self._is_us_style_dashboard(price_data, {})
                    
                    report_lines.extend([
                        f"### 📊 {labels['data_perspective_heading']}",
                        "",
                    ])
                    # 趋势状态
                    if trend_data:
                        is_bullish = (
                            f"✅ {labels['yes_label']}"
                            if trend_data.get('is_bullish', False)
                            else f"❌ {labels['no_label']}"
                        )
                        structure_label = self._get_structure_label(is_us_style, report_language)
                        report_lines.extend([
                            f"**{structure_label}**: {trend_data.get('ma_alignment', 'N/A')} | "
                            f"{labels['bullish_alignment_label']}: {is_bullish} | "
                            f"{labels['trend_strength_label']}: {trend_data.get('trend_score', 'N/A')}/100",
                            "",
                        ])
                    # 价格位置
                    if price_data:
                        bias_status = price_data.get('bias_status', 'N/A')
                        if self._is_us_style_dashboard(price_data, {}):
                            report_lines.extend([
                                f"| {labels['price_metrics_label']} | {labels['current_price_label']} |",
                                "|---------|------|",
                                f"| {labels['current_price_label']} | {price_data.get('current_price', 'N/A')} |",
                                f"| EMA8 | {price_data.get('ema8', 'N/A')} |",
                                f"| EMA21 | {price_data.get('ema21', 'N/A')} |",
                                f"| SMA50 | {price_data.get('sma50', 'N/A')} |",
                                f"| VWAP | {price_data.get('vwap', 'N/A')} ({price_data.get('price_vs_vwap', 'N/A')}) |",
                                f"| 乖离率(EMA8) | {price_data.get('bias_ema8', 'N/A')}% |",
                                f"| {labels['support_level_label']} | {price_data.get('support_level', 'N/A')} |",
                                f"| {labels['resistance_level_label']} | {price_data.get('resistance_level', 'N/A')} |",
                                "",
                            ])
                        else:
                            report_lines.extend([
                                f"| {labels['price_metrics_label']} | {labels['current_price_label']} |",
                                "|---------|------|",
                                f"| {labels['current_price_label']} | {price_data.get('current_price', 'N/A')} |",
                                f"| {labels['ma5_label']} | {price_data.get('ma5', 'N/A')} |",
                                f"| {labels['ma10_label']} | {price_data.get('ma10', 'N/A')} |",
                                f"| {labels['ma20_label']} | {price_data.get('ma20', 'N/A')} |",
                                f"| {labels['bias_ma5_label']} | {price_data.get('bias_ma5', 'N/A')}% {bias_status} |",
                                f"| {labels['support_level_label']} | {price_data.get('support_level', 'N/A')} |",
                                f"| {labels['resistance_level_label']} | {price_data.get('resistance_level', 'N/A')} |",
                                "",
                            ])
                    # 量能分析
                    if vol_data:
                        volume_ratio_display = self._format_metric_value(vol_data.get('volume_ratio'))
                        turnover_rate_display = self._format_metric_value(vol_data.get('turnover_rate'), "%")
                        volume_lines = [
                            f"**{labels['volume_label']}**: {labels['volume_ratio_label']} {volume_ratio_display} ({vol_data.get('volume_status', '')}) | "
                            f"{labels['turnover_rate_label']} {turnover_rate_display}",
                        ]
                        # P0-1 follow-up: skip the 💡 line when meaning is empty
                        # so the markdown does not render a dangling "💡 **".
                        volume_meaning = (vol_data.get('volume_meaning') or '').strip()
                        if volume_meaning:
                            volume_lines.append(f"💡 *{volume_meaning}*")
                        volume_lines.append("")
                        report_lines.extend(volume_lines)
                    # 筹码结构
                    if chip_data:
                        chip_health = localize_chip_health(chip_data.get('chip_health', 'N/A'), report_language)
                        report_lines.extend([
                            f"**{labels['chip_label']}**: {chip_data.get('profit_ratio', 'N/A')} | {chip_data.get('avg_cost', 'N/A')} | "
                            f"{chip_data.get('concentration', 'N/A')} {chip_health}",
                            "",
                        ])

                    # 增强技术指标 (MACD / RSI / ADX / OBV / Ichimoku / ATR)
                    enhanced = data_persp.get('enhanced_indicators', {}) if data_persp else {}
                    enhanced_lines = self._format_enhanced_indicators_block(enhanced, report_language)
                    if enhanced_lines:
                        heading = "Enhanced Indicators" if report_language == "en" else "增强指标"
                        report_lines.append(f"#### 🧪 {heading}")
                        report_lines.append("")
                        report_lines.extend(enhanced_lines)
                        report_lines.append("")

                    # 缠论
                    chan = data_persp.get('chan_theory', {}) if data_persp else {}
                    chan_lines = self._format_chan_theory_block(chan, report_language)
                    if chan_lines:
                        chan_heading = "Chan Theory" if report_language == "en" else "缠论分析"
                        report_lines.append(f"#### 🌀 {chan_heading}")
                        report_lines.append("")
                        report_lines.extend(chan_lines)
                        report_lines.append("")

                # ========== 算法信号 + 市场情绪 + 基本面 + 关键看点 + 风险管理 ==========
                # 这些块从结构化 dashboard 数据渲染，独立于 data_perspective 是否存在。
                algo_lines = self._format_algorithm_signal_block(result, report_language)
                sentiment_lines = self._format_market_sentiment_block(dashboard, result)
                fundamental_lines = self._format_fundamental_signal_block(dashboard, result)
                key_points_lines = self._format_key_points_block(result, report_language)
                risk_mgmt_lines = self._format_risk_management_block(dashboard)

                if algo_lines or sentiment_lines or fundamental_lines or key_points_lines or risk_mgmt_lines:
                    quant_heading = "Quant Signals" if report_language == "en" else "量化信号与情境"
                    report_lines.extend([
                        f"### 🤖 {quant_heading}",
                        "",
                    ])
                    if algo_lines:
                        report_lines.extend(algo_lines)
                        report_lines.append("")
                    if sentiment_lines:
                        report_lines.extend(sentiment_lines)
                        report_lines.append("")
                    if fundamental_lines:
                        report_lines.extend(fundamental_lines)
                        report_lines.append("")
                    if key_points_lines:
                        report_lines.extend(key_points_lines)
                        report_lines.append("")
                    if risk_mgmt_lines:
                        report_lines.extend(risk_mgmt_lines)
                        report_lines.append("")

                # ========== 作战计划 ==========
                # P0-1 follow-up — Suppress 作战计划 entirely when the LLM
                # output is a placeholder; the warning block emitted above
                # tells the user to rerun. This prevents the renderer fallback
                # from synthesizing misleading 突破买点/止损位 pairs (e.g. the
                # report_20260515_2356 WDC 358.47/358.47 regression).
                if report_failure:
                    battle = {}
                    sniper = {}
                else:
                    battle = dashboard.get('battle_plan', {}) if dashboard else {}
                    sniper = battle.get('sniper_points', {}) if battle else {}
                    if price_data:
                        fallback_sniper = self._build_fallback_sniper_points(price_data)
                        merged_sniper = dict(sniper) if isinstance(sniper, dict) else {}
                        for key, fallback_value in fallback_sniper.items():
                            if merged_sniper.get(key) in (None, "", "-", "N/A", "待补充"):
                                merged_sniper[key] = fallback_value
                        sniper = merged_sniper
                if report_failure:
                    position = {}
                    checklist = []
                else:
                    position = battle.get('position_strategy', {}) if battle else {}
                    if price_data or getattr(result, 'buy_reason', None) or getattr(result, 'risk_warning', None):
                        fallback_position = self._build_fallback_position_strategy(result, report_language)
                        merged_position = dict(position) if isinstance(position, dict) else {}
                        for key, fallback_value in fallback_position.items():
                            if merged_position.get(key) in (None, "", "-", "N/A", "待补充"):
                                merged_position[key] = fallback_value
                        position = merged_position
                    checklist = battle.get('action_checklist', []) if battle else []
                if sniper or position or checklist:
                    report_lines.extend([
                        f"### 🎯 {labels['battle_plan_heading']}",
                        "",
                    ])
                    # 狙击点位
                    if sniper:
                        is_us_style = self._is_us_style_dashboard(price_data, sniper)
                        primary_label, secondary_label = self._get_action_point_labels(is_us_style, report_language)
                        ideal_buy = self._get_sniper_value(sniper, 'breakout_buy', 'ideal_buy') if is_us_style else self._get_sniper_value(sniper, 'ideal_buy', 'breakout_buy')
                        secondary_buy = self._get_sniper_value(sniper, 'pullback_buy', 'secondary_buy') if is_us_style else self._get_sniper_value(sniper, 'secondary_buy', 'pullback_buy')
                        report_lines.extend([
                            f"**📍 {labels['action_points_heading']}**",
                            "",
                            f"| {labels['action_points_heading']} | {labels['current_price_label']} |",
                            "|---------|------|",
                            f"| 🎯 {primary_label} | {self._clean_sniper_value(ideal_buy)} |",
                            f"| 🔵 {secondary_label} | {self._clean_sniper_value(secondary_buy)} |",
                            f"| 🛑 {labels['stop_loss_label']} | {self._clean_sniper_value(sniper.get('stop_loss', 'N/A'))} |",
                            f"| 🎊 {labels['take_profit_label']} | {self._clean_sniper_value(sniper.get('take_profit', 'N/A'))} |",
                            "",
                        ])
                    # 仓位策略
                    if position:
                        report_lines.extend([
                            f"**💰 {labels['suggested_position_label']}**: {position.get('suggested_position', 'N/A')}",
                            f"- {labels['entry_plan_label']}: {position.get('entry_plan', 'N/A')}",
                            f"- {labels['risk_control_label']}: {position.get('risk_control', 'N/A')}",
                            "",
                        ])
                    battle_plan_reasons = self._build_battle_plan_reasons(
                        result=result,
                        report_language=report_language,
                        price_data=price_data,
                        chip_data=chip_data,
                        sniper=sniper if isinstance(sniper, dict) else {},
                        position=position if isinstance(position, dict) else {},
                        checklist=checklist if isinstance(checklist, list) else [],
                    )
                    if battle_plan_reasons:
                        report_lines.extend([
                            "**🧠 作战计划解释**",
                            "",
                        ])
                        for reason in battle_plan_reasons:
                            report_lines.append(f"- {reason}")
                        report_lines.append("")
                    strategy_payload = extract_strategy_payload(
                        {
                            "dashboard": getattr(result, "dashboard", None),
                            "buy_reason": getattr(result, "buy_reason", None),
                            "report_language": report_language,
                            "current_price": getattr(result, "current_price", None),
                            "operation_advice": getattr(result, "operation_advice", None),
                            "analysis_summary": getattr(result, "analysis_summary", None),
                        }
                    )
                    decision_process = strategy_payload.get("decision_process") or []
                    if decision_process:
                        process_heading = "Decision Process" if report_language == "en" else "决策过程"
                        report_lines.extend([
                            f"**🔎 {process_heading}**",
                            "",
                        ])
                        for step in decision_process[:5]:
                            report_lines.append(f"- {step}")
                        report_lines.append("")
                    # 检查清单
                    if checklist:
                        report_lines.extend([
                            f"**✅ {labels['checklist_heading']}**",
                            "",
                        ])
                        for item in checklist:
                            report_lines.append(f"- {item}")
                        report_lines.append("")
                
                # 如果没有 dashboard，显示传统格式
                if not dashboard:
                    # 操作理由
                    if result.buy_reason:
                        report_lines.extend([
                            f"**💡 {reason_label}**: {result.buy_reason}",
                            "",
                        ])
                    # 风险提示
                    if result.risk_warning:
                        report_lines.extend([
                            f"**⚠️ {risk_warning_label}**: {result.risk_warning}",
                            "",
                        ])
                    # 技术面分析
                    if result.ma_analysis or result.volume_analysis:
                        report_lines.extend([
                            f"### 📊 {technical_heading}",
                            "",
                        ])
                        if result.ma_analysis:
                            report_lines.append(f"**{ma_label}**: {result.ma_analysis}")
                        if result.volume_analysis:
                            report_lines.append(f"**{volume_analysis_label}**: {result.volume_analysis}")
                        report_lines.append("")
                    # 消息面
                    if result.news_summary:
                        report_lines.extend([
                            f"### 📰 {news_heading}",
                            f"{result.news_summary}",
                            "",
                        ])

                # M4 — Senior Trader Persona per-stock 锐评 (between the stock
                # body and the trailing `---` separator).
                if persona_result is not None:
                    try:
                        per_stock_lines = render_per_stock_block(
                            persona_result, code=result.code,
                        )
                    except Exception as exc:
                        logger.warning(
                            "persona per-stock render failed for %s: %s",
                            result.code, exc, exc_info=True,
                        )
                        per_stock_lines = []
                    if per_stock_lines:
                        report_lines.extend(per_stock_lines)

                report_lines.extend([
                    "---",
                    "",
                ])
        
        # 底部（去除免责声明）
        report_lines.extend([
            "",
            f"*{labels['generated_at_label']}：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*",
        ])
        
        return "\n".join(report_lines)
    
    def generate_wechat_dashboard(self, results: List[AnalysisResult]) -> str:
        """
        生成企业微信决策仪表盘精简版（控制在4000字符内）
        
        只保留核心结论和狙击点位
        
        Args:
            results: 分析结果列表
            
        Returns:
            精简版决策仪表盘
        """
        config = get_config()
        report_language = self._get_report_language(results)
        labels = get_report_labels(report_language)
        if getattr(config, 'report_renderer_enabled', False) and results:
            from src.services.report_renderer import render
            out = render(
                platform='wechat',
                results=results,
                report_date=datetime.now().strftime('%Y-%m-%d'),
                summary_only=self._report_summary_only,
                extra_context={"report_language": report_language},
            )
            if out:
                return out

        report_date = datetime.now().strftime('%Y-%m-%d')
        
        # 按评分排序
        sorted_results = sorted(results, key=lambda x: x.sentiment_score, reverse=True)
        
        # 统计 - 使用 decision_type 字段准确统计
        buy_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'buy')
        sell_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'sell')
        hold_count = sum(1 for r in results if getattr(r, 'decision_type', '') in ('hold', ''))
        
        lines = [
            f"## 🎯 {report_date} {labels['dashboard_title']}",
            "",
            f"> {len(results)} {labels['stock_unit']} | "
            f"🟢{labels['buy_label']}:{buy_count} 🟡{labels['watch_label']}:{hold_count} 🔴{labels['sell_label']}:{sell_count}",
            "",
        ]
        
        # Issue #262: summary_only 时仅输出摘要列表
        if self._report_summary_only:
            lines.append(f"**📊 {labels['summary_heading']}**")
            lines.append("")
            for r in sorted_results:
                _, signal_emoji, _ = self._get_signal_level(r)
                stock_name = self._get_display_name(r, report_language)
                lines.append(
                    f"{signal_emoji} **{self._format_stock_name_with_code(stock_name, r.code)}**: "
                    f"{localize_operation_advice(r.operation_advice, report_language)} | "
                    f"{labels['score_label']} {r.sentiment_score} | "
                    f"{localize_trend_prediction(r.trend_prediction, report_language)}"
                )
        else:
            for result in sorted_results:
                signal_text, signal_emoji, _ = self._get_signal_level(result)
                dashboard = result.dashboard if hasattr(result, 'dashboard') and result.dashboard else {}
                core = dashboard.get('core_conclusion', {}) if dashboard else {}
                battle = dashboard.get('battle_plan', {}) if dashboard else {}
                intel = dashboard.get('intelligence', {}) if dashboard else {}
                
                # 股票名称
                stock_name = self._get_display_name(result, report_language)
                
                # 标题行：信号等级 + 股票名称
                lines.append(f"### {signal_emoji} **{signal_text}** | {self._format_stock_name_with_code(stock_name, result.code)}")
                lines.append("")
                
                # 核心决策（一句话）
                one_sentence = core.get('one_sentence', result.analysis_summary) if core else result.analysis_summary
                if one_sentence:
                    lines.append(f"📌 **{one_sentence[:80]}**")
                    lines.append("")
                
                # 重要信息区（舆情+基本面）
                info_lines = []
                
                # 业绩预期
                if intel.get('earnings_outlook'):
                    outlook = str(intel['earnings_outlook'])[:60]
                    info_lines.append(f"📊 {labels['earnings_outlook_label']}: {outlook}")
                if intel.get('sentiment_summary'):
                    sentiment = str(intel['sentiment_summary'])[:50]
                    info_lines.append(f"💭 {labels['sentiment_summary_label']}: {sentiment}")
                if info_lines:
                    lines.extend(info_lines)
                    lines.append("")
                
                # 风险警报（最重要，醒目显示）
                risks = intel.get('risk_alerts', []) if intel else []
                if risks:
                    lines.append(f"🚨 **{labels['risk_alerts_label']}**:")
                    for risk in risks[:2]:  # 最多显示2条
                        risk_str = str(risk)
                        risk_text = risk_str[:50] + "..." if len(risk_str) > 50 else risk_str
                        lines.append(f"   • {risk_text}")
                    lines.append("")
                
                # 利好催化
                catalysts = intel.get('positive_catalysts', []) if intel else []
                if catalysts:
                    lines.append(f"✨ **{labels['positive_catalysts_label']}**:")
                    for cat in catalysts[:2]:  # 最多显示2条
                        cat_str = str(cat)
                        cat_text = cat_str[:50] + "..." if len(cat_str) > 50 else cat_str
                        lines.append(f"   • {cat_text}")
                    lines.append("")
                
                # 狙击点位
                sniper = battle.get('sniper_points', {}) if battle else {}
                if sniper:
                    is_us_style = self._is_us_style_dashboard({}, sniper)
                    primary_label, _ = self._get_action_point_labels(is_us_style, report_language)
                    ideal_buy = str(self._get_sniper_value(sniper, 'breakout_buy', 'ideal_buy') if is_us_style else self._get_sniper_value(sniper, 'ideal_buy', 'breakout_buy'))
                    stop_loss = str(sniper.get('stop_loss', ''))
                    take_profit = str(sniper.get('take_profit', ''))
                    points = []
                    if ideal_buy:
                        points.append(f"🎯{primary_label}:{ideal_buy[:15]}")
                    if stop_loss:
                        points.append(f"🛑{labels['stop_loss_label']}:{stop_loss[:15]}")
                    if take_profit:
                        points.append(f"🎊{labels['take_profit_label']}:{take_profit[:15]}")
                    if points:
                        lines.append(" | ".join(points))
                        lines.append("")
                
                # 持仓建议
                pos_advice = self._normalize_position_advice(
                    core.get('position_advice', {}) if core else {},
                    result,
                    report_language,
                )
                if pos_advice:
                    no_pos = str(pos_advice.get('no_position', ''))
                    has_pos = str(pos_advice.get('has_position', ''))
                    if no_pos:
                        lines.append(f"🆕 {labels['no_position_label']}: {no_pos[:50]}")
                    if has_pos:
                        lines.append(f"💼 {labels['has_position_label']}: {has_pos[:50]}")
                    lines.append("")
                
                # 检查清单简化版
                checklist = battle.get('action_checklist', []) if battle else []
                if checklist:
                    # 只显示不通过的项目
                    failed_checks = [str(c) for c in checklist if str(c).startswith('❌') or str(c).startswith('⚠️')]
                    if failed_checks:
                        lines.append(f"**{labels['failed_checks_heading']}**:")
                        for check in failed_checks[:3]:
                            lines.append(f"   {check[:40]}")
                        lines.append("")
                
                lines.append("---")
                lines.append("")
        
        # 底部
        lines.append(f"*{labels['report_time_label']}: {datetime.now().strftime('%H:%M')}*")
        models = self._collect_models_used(results)
        if models:
            lines.append(f"*{labels['analysis_model_label']}: {', '.join(models)}*")

        content = "\n".join(lines)

        return content

    def generate_brief_report(
        self,
        results: List[AnalysisResult],
        report_date: Optional[str] = None,
    ) -> str:
        """
        Generate brief report (3-5 sentences per stock) for mobile/push.

        Args:
            results: Analysis results list (use [result] for single stock).
            report_date: Report date (default: today).

        Returns:
            Brief markdown content.
        """
        if report_date is None:
            report_date = datetime.now().strftime('%Y-%m-%d')
        report_language = self._get_report_language(results)
        labels = get_report_labels(report_language)
        config = get_config()
        if getattr(config, 'report_renderer_enabled', False) and results:
            from src.services.report_renderer import render
            out = render(
                platform='brief',
                results=results,
                report_date=report_date,
                summary_only=False,
                extra_context={"report_language": report_language},
            )
            if out:
                return out
        # Fallback: brief summary from dashboard report
        if not results:
            return f"# {report_date} {labels['brief_title']}\n\n{labels['no_results']}"
        sorted_results = sorted(results, key=lambda x: x.sentiment_score, reverse=True)
        buy_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'buy')
        sell_count = sum(1 for r in results if getattr(r, 'decision_type', '') == 'sell')
        hold_count = sum(1 for r in results if getattr(r, 'decision_type', '') in ('hold', ''))
        lines = [
            f"# {report_date} {labels['brief_title']}",
            "",
            f"> {len(results)} {labels['stock_unit_compact']} | 🟢{buy_count} 🟡{hold_count} 🔴{sell_count}",
            "",
        ]
        for r in sorted_results:
            _, emoji, _ = self._get_signal_level(r)
            name = self._get_display_name(r, report_language)
            dash = r.dashboard or {}
            core = dash.get('core_conclusion', {}) or {}
            one = (core.get('one_sentence') or r.analysis_summary or '')[:60]
            lines.append(
                f"**{name}({r.code})** {emoji} "
                f"{localize_operation_advice(r.operation_advice, report_language)} | "
                f"{labels['score_label']} {r.sentiment_score} | {one}"
            )
        lines.append("")
        lines.append(f"*{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
        return "\n".join(lines)

    def generate_single_stock_report(self, result: AnalysisResult) -> str:
        """
        生成单只股票的分析报告（用于单股推送模式 #55）
        
        格式精简但信息完整，适合每分析完一只股票立即推送
        
        Args:
            result: 单只股票的分析结果
            
        Returns:
            Markdown 格式的单股报告
        """
        report_date = datetime.now().strftime('%Y-%m-%d %H:%M')
        report_language = self._get_report_language(result)
        labels = get_report_labels(report_language)
        signal_text, signal_emoji, _ = self._get_signal_level(result)
        dashboard = result.dashboard if hasattr(result, 'dashboard') and result.dashboard else {}
        core = dashboard.get('core_conclusion', {}) if dashboard else {}
        battle = dashboard.get('battle_plan', {}) if dashboard else {}
        intel = dashboard.get('intelligence', {}) if dashboard else {}
        strategy_payload = extract_strategy_payload(
            {
                "dashboard": dashboard,
                "buy_reason": getattr(result, "buy_reason", None),
                "report_language": report_language,
                "current_price": getattr(result, "current_price", None),
                "operation_advice": getattr(result, "operation_advice", None),
                "analysis_summary": getattr(result, "analysis_summary", None),
            }
        )
        
        # 股票名称（转义 *ST 等特殊字符）
        stock_name = self._get_display_name(result, report_language)
        
        lines = [
            f"## {signal_emoji} {self._format_stock_name_with_code(stock_name, result.code, spaced=True)}",
            "",
            f"> {report_date} | {labels['score_label']}: **{result.sentiment_score}** | {localize_trend_prediction(result.trend_prediction, report_language)}",
            "",
        ]

        self._append_market_snapshot(lines, result)
        
        # 核心决策（一句话）
        one_sentence = core.get('one_sentence', result.analysis_summary) if core else result.analysis_summary
        if one_sentence:
            lines.extend([
                f"### 📌 {labels['core_conclusion_heading']}",
                "",
                f"**{signal_text}**: {one_sentence}",
                "",
            ])
        
        # 重要信息（舆情+基本面）
        info_added = False
        if intel:
            if intel.get('earnings_outlook'):
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                lines.append(f"📊 **{labels['earnings_outlook_label']}**: {str(intel['earnings_outlook'])[:100]}")
            
            if intel.get('sentiment_summary'):
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                lines.append(f"💭 **{labels['sentiment_summary_label']}**: {str(intel['sentiment_summary'])[:80]}")
            
            # 风险警报
            risks = intel.get('risk_alerts', [])
            if risks:
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                lines.append("")
                lines.append(f"🚨 **{labels['risk_alerts_label']}**:")
                for risk in risks[:3]:
                    lines.append(f"- {self._format_report_item(risk)[:90]}")
            
            # 利好催化
            catalysts = intel.get('positive_catalysts', [])
            if catalysts:
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                lines.append("")
                lines.append(f"✨ **{labels['positive_catalysts_label']}**:")
                for cat in catalysts[:3]:
                    lines.append(f"- {self._format_report_item(cat)[:90]}")

            latest_news = self._format_report_field(intel.get('latest_news') or getattr(result, 'news_summary', ''))
            if latest_news:
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                lines.append("")
                lines.append(f"📢 **{labels['latest_news_label']}**: {latest_news[:160]}")

            news_items = intel.get('news_items', [])
            if news_items:
                if not info_added:
                    lines.append(f"### 📰 {labels['info_heading']}")
                    lines.append("")
                    info_added = True
                evidence_label = "News Evidence" if report_language == "en" else "新闻证据"
                lines.append("")
                lines.append(f"🧾 **{evidence_label}**:")
                for item in news_items[:4]:
                    formatted_item = self._format_news_evidence_item(item)
                    if formatted_item:
                        lines.append(f"- {formatted_item[:220]}")
        
        if info_added:
            lines.append("")
        
        # 狙击点位
        sniper = battle.get('sniper_points', {}) if battle else {}
        if sniper:
            is_us_style = self._is_us_style_dashboard({}, sniper)
            primary_label, secondary_label = self._get_action_point_labels(is_us_style, report_language)
            lines.extend([
                f"### 🎯 {labels['action_points_heading']}",
                "",
                f"| {primary_label} | {secondary_label} | {labels['stop_loss_label']} | {labels['take_profit_label']} |",
                "|------|------|------|------|",
            ])
            ideal_buy = self._clean_sniper_value(strategy_payload.get("ideal_buy") or (self._get_sniper_value(sniper, 'breakout_buy', 'ideal_buy') if is_us_style else self._get_sniper_value(sniper, 'ideal_buy', 'breakout_buy')))
            secondary_buy = self._clean_sniper_value(strategy_payload.get("secondary_buy") or (self._get_sniper_value(sniper, 'pullback_buy', 'secondary_buy') if is_us_style else self._get_sniper_value(sniper, 'secondary_buy', 'pullback_buy')))
            stop_loss = self._clean_sniper_value(strategy_payload.get("stop_loss") or sniper.get('stop_loss', '-'))
            take_profit = self._clean_sniper_value(strategy_payload.get("take_profit") or sniper.get('take_profit', '-'))
            lines.append(f"| {ideal_buy} | {secondary_buy} | {stop_loss} | {take_profit} |")
            lines.append("")

        strategy_reasons = [
            (labels["ideal_buy_reason_label"], strategy_payload.get("ideal_buy_reason")),
            (labels["secondary_buy_reason_label"], strategy_payload.get("secondary_buy_reason")),
            (labels["stop_loss_reason_label"], strategy_payload.get("stop_loss_reason")),
            (labels["take_profit_reason_label"], strategy_payload.get("take_profit_reason")),
            (labels["decision_reason_label"], strategy_payload.get("decision_reason")),
        ]
        if any(reason for _, reason in strategy_reasons):
            lines.extend([
                f"### 🧠 {labels['strategy_reason_heading']}",
                "",
            ])
            for label, reason in strategy_reasons:
                if reason:
                    lines.append(f"- **{label}**: {reason}")
            lines.append("")

        decision_process = strategy_payload.get("decision_process") or []
        if decision_process:
            process_heading = "Decision Process" if report_language == "en" else "决策过程"
            lines.extend([
                f"### 🔎 {process_heading}",
                "",
            ])
            for step in decision_process[:5]:
                lines.append(f"- {step}")
            lines.append("")

        # 持仓建议
        pos_advice = self._normalize_position_advice(
            core.get('position_advice', {}) if core else {},
            result,
            report_language,
        )
        if pos_advice:
            lines.extend([
                f"### 💼 {labels['position_advice_heading']}",
                "",
                f"- 🆕 **{labels['no_position_label']}**: {pos_advice.get('no_position', localize_operation_advice(result.operation_advice, report_language))}",
                f"- 💼 **{labels['has_position_label']}**: {pos_advice.get('has_position', labels['continue_holding'])}",
                "",
            ])
        
        lines.append("---")
        model_used = normalize_model_used(getattr(result, "model_used", None))
        if model_used:
            lines.append(f"*{labels['analysis_model_label']}: {model_used}*")
        lines.append(f"*{labels['not_investment_advice']}*")

        return "\n".join(lines)

    # Display name mapping for realtime data sources
    _SOURCE_DISPLAY_NAMES = {
        "tencent": {"zh": "腾讯财经", "en": "Tencent Finance"},
        "akshare_em": {"zh": "东方财富", "en": "Eastmoney"},
        "akshare_sina": {"zh": "新浪财经", "en": "Sina Finance"},
        "akshare_qq": {"zh": "腾讯财经", "en": "Tencent Finance"},
        "efinance": {"zh": "东方财富(efinance)", "en": "Eastmoney (efinance)"},
        "tushare": {"zh": "Tushare Pro", "en": "Tushare Pro"},
        "sina": {"zh": "新浪财经", "en": "Sina Finance"},
        "yfinance": {"zh": "Yahoo Finance", "en": "Yahoo Finance"},
        "stooq": {"zh": "Stooq", "en": "Stooq"},        "stooq": {"zh": "Stooq", "en": "Stooq"},
        "longbridge": {"zh": "长桥", "en": "Longbridge"},
        "fallback": {"zh": "降级兜底", "en": "Fallback"},
    }

    def _get_source_display_name(self, source: Any, language: Optional[str]) -> str:
        raw_source = str(source or "N/A")
        mapping = self._SOURCE_DISPLAY_NAMES.get(raw_source)
        if not mapping:
            return raw_source
        return mapping[normalize_report_language(language)]

    def _append_market_snapshot(self, lines: List[str], result: AnalysisResult) -> None:
        snapshot = getattr(result, 'market_snapshot', None)
        if not snapshot:
            return

        report_language = self._get_report_language(result)
        labels = get_report_labels(report_language)

        lines.extend([
            f"### 📈 {labels['market_snapshot_heading']}",
            "",
            f"| {labels['close_label']} | {labels['prev_close_label']} | {labels['open_label']} | {labels['high_label']} | {labels['low_label']} | {labels['change_pct_label']} | {labels['change_amount_label']} | {labels['amplitude_label']} | {labels['volume_label']} | {labels['amount_label']} |",
            "|------|------|------|------|------|-------|-------|------|--------|--------|",
            f"| {snapshot.get('close', 'N/A')} | {snapshot.get('prev_close', 'N/A')} | "
            f"{snapshot.get('open', 'N/A')} | {snapshot.get('high', 'N/A')} | "
            f"{snapshot.get('low', 'N/A')} | {snapshot.get('pct_chg', 'N/A')} | "
            f"{snapshot.get('change_amount', 'N/A')} | {snapshot.get('amplitude', 'N/A')} | "
            f"{snapshot.get('volume', 'N/A')} | {snapshot.get('amount', 'N/A')} |",
        ])

        if "price" in snapshot:
            display_source = self._get_source_display_name(snapshot.get('source', 'N/A'), report_language)
            volume_ratio_display = self._format_metric_value(snapshot.get('volume_ratio'))
            turnover_rate_display = self._format_metric_value(snapshot.get('turnover_rate'), "%")
            lines.extend([
                "",
                f"| {labels['current_price_label']} | {labels['volume_ratio_label']} | {labels['turnover_rate_label']} | {labels['source_label']} |",
                "|-------|------|--------|----------|",
                f"| {snapshot.get('price', 'N/A')} | {volume_ratio_display} | "
                f"{turnover_rate_display} | {display_source} |",
            ])

        lines.append("")

    def _should_use_image_for_channel(
        self, channel: NotificationChannel, image_bytes: Optional[bytes]
    ) -> bool:
        """
        Decide whether to send as image for the given channel (Issue #289).

        Fallback rules (send as Markdown text instead of image):
        - image_bytes is None: conversion failed / imgkit not installed / content over max_chars
        - WeChat: image exceeds ~2MB limit
        """
        if channel.value not in self._markdown_to_image_channels or image_bytes is None:
            return False
        if channel == NotificationChannel.WECHAT and len(image_bytes) > WECHAT_IMAGE_MAX_BYTES:
            logger.warning(
                "企业微信图片超限 (%d bytes)，回退为 Markdown 文本发送",
                len(image_bytes),
            )
            return False
        return True

    def send(
        self,
        content: str,
        email_stock_codes: Optional[List[str]] = None,
        email_send_to_all: bool = False
    ) -> bool:
        """
        统一发送接口 - 向所有已配置的渠道发送

        遍历所有已配置的渠道，逐一发送消息

        Fallback rules (Markdown-to-image, Issue #289):
        - When image_bytes is None (conversion failed / imgkit not installed /
          content over max_chars): all channels configured for image will send
          as Markdown text instead.
        - When WeChat image exceeds ~2MB: that channel falls back to Markdown text.

        Args:
            content: 消息内容（Markdown 格式）
            email_stock_codes: 股票代码列表（可选，用于邮件渠道路由到对应分组邮箱，Issue #268）
            email_send_to_all: 邮件是否发往所有配置邮箱（用于大盘复盘等无股票归属的内容）

        Returns:
            是否至少有一个渠道发送成功
        """
        context_success = self.send_to_context(content)

        if not self._available_channels:
            if context_success:
                logger.info("已通过消息上下文渠道完成推送（无其他通知渠道）")
                return True
            logger.warning("通知服务不可用，跳过推送")
            return False

        # Markdown to image (Issue #289): convert once if any channel needs it.
        # Per-channel decision via _should_use_image_for_channel (see send() docstring for fallback rules).
        image_bytes = None
        channels_needing_image = {
            ch for ch in self._available_channels
            if ch.value in self._markdown_to_image_channels
        }
        if channels_needing_image:
            from src.md2img import markdown_to_image
            image_bytes = markdown_to_image(
                content, max_chars=self._markdown_to_image_max_chars
            )
            if image_bytes:
                logger.info("Markdown 已转换为图片，将向 %s 发送图片",
                            [ch.value for ch in channels_needing_image])
            elif channels_needing_image:
                try:
                    from src.config import get_config
                    engine = getattr(get_config(), "md2img_engine", "wkhtmltoimage")
                except Exception:
                    engine = "wkhtmltoimage"
                hint = (
                    "npm i -g markdown-to-file" if engine == "markdown-to-file"
                    else "wkhtmltopdf (apt install wkhtmltopdf / brew install wkhtmltopdf)"
                )
                logger.warning(
                    "Markdown 转图片失败，将回退为文本发送。请检查 MARKDOWN_TO_IMAGE_CHANNELS 配置并安装 %s",
                    hint,
                )

        channel_names = self.get_channel_names()
        logger.info(f"正在向 {len(self._available_channels)} 个渠道发送通知：{channel_names}")

        success_count = 0
        fail_count = 0

        for channel in self._available_channels:
            channel_name = ChannelDetector.get_channel_name(channel)
            use_image = self._should_use_image_for_channel(channel, image_bytes)
            try:
                if channel == NotificationChannel.WECHAT:
                    if use_image and image_bytes is not None:
                        result = self._send_wechat_image(image_bytes)
                    else:
                        result = self.send_to_wechat(content)
                elif channel == NotificationChannel.FEISHU:
                    result = self.send_to_feishu(content)
                elif channel == NotificationChannel.TELEGRAM:
                    if use_image and image_bytes is not None:
                        result = self._send_telegram_photo(image_bytes)
                    else:
                        result = self.send_to_telegram(content)
                elif channel == NotificationChannel.EMAIL:
                    receivers = None
                    if email_send_to_all and self._stock_email_groups:
                        receivers = self.get_all_email_receivers()
                    elif email_stock_codes and self._stock_email_groups:
                        receivers = self.get_receivers_for_stocks(email_stock_codes)
                    if use_image and image_bytes is not None:
                        result = self._send_email_with_inline_image(
                            image_bytes, receivers=receivers
                        )
                    else:
                        result = self.send_to_email(content, receivers=receivers)
                elif channel == NotificationChannel.PUSHOVER:
                    result = self.send_to_pushover(content)
                elif channel == NotificationChannel.PUSHPLUS:
                    result = self.send_to_pushplus(content)
                elif channel == NotificationChannel.SERVERCHAN3:
                    result = self.send_to_serverchan3(content)
                elif channel == NotificationChannel.CUSTOM:
                    if use_image and image_bytes is not None:
                        result = self._send_custom_webhook_image(
                            image_bytes, fallback_content=content
                        )
                    else:
                        result = self.send_to_custom(content)
                elif channel == NotificationChannel.DISCORD:
                    result = self.send_to_discord(content)
                elif channel == NotificationChannel.SLACK:
                    if use_image and image_bytes is not None:
                        result = self._send_slack_image(
                            image_bytes, fallback_content=content
                        )
                    else:
                        result = self.send_to_slack(content)
                elif channel == NotificationChannel.ASTRBOT:
                    result = self.send_to_astrbot(content)
                else:
                    logger.warning(f"不支持的通知渠道: {channel}")
                    result = False

                if result:
                    success_count += 1
                    self._record_channel_metric(channel_name, "success")
                else:
                    fail_count += 1
                    self._record_channel_metric(channel_name, "failure")

            except Exception as e:
                logger.error(f"{channel_name} 发送失败: {e}")
                fail_count += 1
                self._record_channel_metric(channel_name, "exception")

        logger.info(f"通知发送完成：成功 {success_count} 个，失败 {fail_count} 个")
        return success_count > 0 or context_success

    def _record_channel_metric(self, channel_name: str, kind: str) -> None:
        """Q4.4 — increment a per-channel metric counter (in-process)."""
        bucket = self._channel_metrics.setdefault(
            channel_name, {"success": 0, "failure": 0, "exception": 0}
        )
        if kind in bucket:
            bucket[kind] += 1

    def get_channel_metrics(self) -> Dict[str, Dict[str, int]]:
        """Q4.4 — return a snapshot of per-channel send/failure counters."""
        return {k: dict(v) for k, v in self._channel_metrics.items()}

    def channel_failure_rate(self, channel_name: str) -> Optional[float]:
        """Q4.4 — convenience: failure ratio for one channel; None when no sends."""
        bucket = self._channel_metrics.get(channel_name)
        if not bucket:
            return None
        total = bucket["success"] + bucket["failure"] + bucket["exception"]
        if total == 0:
            return None
        return round(
            (bucket["failure"] + bucket["exception"]) / total, 4
        )
   
    def save_report_to_file(
        self, 
        content: str, 
        filename: Optional[str] = None
    ) -> str:
        """
        保存日报到本地文件
        
        Args:
            content: 日报内容
            filename: 文件名（可选，默认按日期生成）
            
        Returns:
            保存的文件路径
        """
        if filename is None:
            date_str = datetime.now().strftime('%Y%m%d_%H%M')
            filename = f"report_{date_str}.md"
        
        reports_dir = get_reports_directory()
        reports_dir.mkdir(parents=True, exist_ok=True)
        
        filepath = reports_dir / filename
        
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        
        logger.info(f"日报已保存到: {filepath}")
        return str(filepath)


class NotificationBuilder:
    """
    通知消息构建器
    
    提供便捷的消息构建方法
    """
    
    @staticmethod
    def build_simple_alert(
        title: str,
        content: str,
        alert_type: str = "info"
    ) -> str:
        """
        构建简单的提醒消息
        
        Args:
            title: 标题
            content: 内容
            alert_type: 类型（info, warning, error, success）
        """
        emoji_map = {
            "info": "ℹ️",
            "warning": "⚠️",
            "error": "❌",
            "success": "✅",
        }
        emoji = emoji_map.get(alert_type, "📢")
        
        return f"{emoji} **{title}**\n\n{content}"
