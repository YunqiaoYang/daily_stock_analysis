# -*- coding: utf-8 -*-
"""Backtest orchestration service."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select

from src.config import get_config
from src.core.backtest_engine import OVERALL_SENTINEL_CODE, BacktestEngine, EvaluationConfig
from src.core.pnl_simulator import (
    CN_COST_MODEL,
    CostModel,
    DailyBar,
    HK_COST_MODEL,
    TradeSignal,
    US_COST_MODEL,
)
from src.market_context import detect_market
from src.repositories.backtest_repo import BacktestRepository
from src.repositories.stock_repo import StockRepository
from src.storage import BacktestResult, BacktestSummary, DatabaseManager

logger = logging.getLogger(__name__)


class BacktestService:
    """Service layer to run and query backtests."""

    MAX_DYNAMIC_SUMMARY_ROWS = 2000

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()
        self.repo = BacktestRepository(self.db)
        self.stock_repo = StockRepository(self.db)

    def run_backtest(
        self,
        *,
        code: Optional[str] = None,
        force: bool = False,
        eval_window_days: Optional[int] = None,
        min_age_days: Optional[int] = None,
        limit: int = 200,
    ) -> Dict[str, Any]:
        config = get_config()

        if eval_window_days is None:
            eval_window_days = getattr(config, "backtest_eval_window_days", 10)
        if min_age_days is None:
            min_age_days = getattr(config, "backtest_min_age_days", 14)

        engine_version = getattr(config, "backtest_engine_version", "v2")
        neutral_band_pct = float(getattr(config, "backtest_neutral_band_pct", 2.0))

        eval_config = EvaluationConfig(
            eval_window_days=int(eval_window_days),
            neutral_band_pct=neutral_band_pct,
            engine_version=str(engine_version),
        )

        candidates = self.repo.get_candidates(
            code=code,
            min_age_days=int(min_age_days),
            limit=int(limit),
            eval_window_days=int(eval_window_days),
            engine_version=str(engine_version),
            force=force,
        )

        processed = 0
        completed = 0
        insufficient = 0
        errors = 0
        touched_codes: set[str] = set()

        results_to_save: List[BacktestResult] = []

        for analysis in candidates:
            processed += 1
            touched_codes.add(analysis.code)

            try:
                analysis_date = self._resolve_analysis_date(analysis)
                if analysis_date is None:
                    errors += 1
                    results_to_save.append(
                        BacktestResult(
                            analysis_history_id=analysis.id,
                            code=analysis.code,
                            eval_window_days=int(eval_window_days),
                            engine_version=str(engine_version),
                            eval_status="error",
                            evaluated_at=datetime.now(),
                            operation_advice=analysis.operation_advice,
                        )
                    )
                    continue
                start_daily = self.stock_repo.get_start_daily(code=analysis.code, analysis_date=analysis_date)

                if start_daily is None or start_daily.close is None:
                    self._try_fill_daily_data(code=analysis.code, analysis_date=analysis_date, eval_window_days=eval_window_days)
                    start_daily = self.stock_repo.get_start_daily(code=analysis.code, analysis_date=analysis_date)

                if start_daily is None or start_daily.close is None:
                    insufficient += 1
                    results_to_save.append(
                        BacktestResult(
                            analysis_history_id=analysis.id,
                            code=analysis.code,
                            analysis_date=analysis_date,
                            eval_window_days=int(eval_window_days),
                            engine_version=str(engine_version),
                            eval_status="insufficient_data",
                            evaluated_at=datetime.now(),
                            operation_advice=analysis.operation_advice,
                        )
                    )
                    continue

                forward_bars = self.stock_repo.get_forward_bars(
                    code=analysis.code,
                    analysis_date=start_daily.date,
                    eval_window_days=int(eval_window_days),
                )

                if len(forward_bars) < int(eval_window_days):
                    self._try_fill_daily_data(code=analysis.code, analysis_date=start_daily.date, eval_window_days=eval_window_days)
                    forward_bars = self.stock_repo.get_forward_bars(
                        code=analysis.code,
                        analysis_date=start_daily.date,
                        eval_window_days=int(eval_window_days),
                    )

                if engine_version == "v2":
                    evaluation = self._evaluate_v2(
                        analysis=analysis,
                        start_daily=start_daily,
                        forward_bars=forward_bars,
                        eval_config=eval_config,
                    )
                else:
                    evaluation = BacktestEngine.evaluate_single(
                        operation_advice=analysis.operation_advice,
                        analysis_date=start_daily.date,
                        start_price=float(start_daily.close),
                        forward_bars=forward_bars,
                        stop_loss=analysis.stop_loss,
                        take_profit=analysis.take_profit,
                        config=eval_config,
                    )

                status = evaluation.get("eval_status")
                if status in ("insufficient_data", "untestable"):
                    insufficient += 1
                elif status == "completed":
                    completed += 1
                else:
                    errors += 1

                results_to_save.append(
                    self._evaluation_to_result(
                        evaluation=evaluation,
                        analysis=analysis,
                        eval_window_days=int(eval_window_days),
                        engine_version=str(engine_version),
                    )
                )

            except Exception as exc:
                errors += 1
                logger.error(f"回测失败: {analysis.code}#{analysis.id}: {exc}")
                results_to_save.append(
                    BacktestResult(
                        analysis_history_id=analysis.id,
                        code=analysis.code,
                        analysis_date=self._resolve_analysis_date(analysis),
                        eval_window_days=int(eval_window_days),
                        engine_version=str(engine_version),
                        eval_status="error",
                        evaluated_at=datetime.now(),
                        operation_advice=analysis.operation_advice,
                    )
                )

        saved = 0
        if results_to_save:
            saved = self.repo.save_results_batch(results_to_save, replace_existing=force)

        if saved:
            self._recompute_summaries(
                touched_codes=sorted(touched_codes),
                eval_window_days=int(eval_window_days),
                engine_version=str(engine_version),
            )

        return {
            "processed": processed,
            "saved": saved,
            "completed": completed,
            "insufficient": insufficient,
            "errors": errors,
        }

    def get_recent_evaluations(
        self,
        *,
        code: Optional[str],
        eval_window_days: Optional[int] = None,
        eval_status: Optional[str] = None,
        outcome: Optional[str] = None,
        skill_id: Optional[str] = None,
        days: Optional[int] = None,
        limit: int = 50,
        page: int = 1,
        analysis_date_from: Optional[date] = None,
        analysis_date_to: Optional[date] = None,
    ) -> Dict[str, Any]:
        config = get_config()
        engine_version = str(getattr(config, "backtest_engine_version", "v2"))

        # When date filters are active and no explicit window is requested,
        # infer the smallest available window to stay aligned with summary metrics.
        if eval_window_days is None and (analysis_date_from is not None or analysis_date_to is not None):
            windows = self.repo.get_distinct_eval_windows(
                code=code,
                engine_version=engine_version,
                analysis_date_from=analysis_date_from,
                analysis_date_to=analysis_date_to,
            )
            if windows:
                eval_window_days = windows[0]

        offset = max(page - 1, 0) * limit
        rows, total = self.repo.get_results_paginated(
            code=code,
            eval_window_days=eval_window_days,
            eval_status=eval_status,
            outcome=outcome,
            skill_id=skill_id,
            engine_version=engine_version,
            analysis_date_from=analysis_date_from,
            analysis_date_to=analysis_date_to,
            days=days,
            offset=offset,
            limit=limit,
        )
        items = [self._result_to_dict(result, stock_name, trend_prediction) for result, stock_name, trend_prediction, _ in rows]
        return {"total": total, "page": page, "limit": limit, "items": items}

    def get_summary(
        self,
        *,
        scope: str,
        code: Optional[str],
        eval_window_days: Optional[int] = None,
        analysis_date_from: Optional[date] = None,
        analysis_date_to: Optional[date] = None,
    ) -> Optional[Dict[str, Any]]:
        config = get_config()
        engine_version = str(getattr(config, "backtest_engine_version", "v2"))
        lookup_code = OVERALL_SENTINEL_CODE if scope == "overall" else code

        if analysis_date_from is not None or analysis_date_to is not None:
            ew = int(eval_window_days) if eval_window_days is not None else None
            count = self.repo.count_results(
                code=code,
                eval_window_days=ew,
                engine_version=engine_version,
                analysis_date_from=analysis_date_from,
                analysis_date_to=analysis_date_to,
            )
            if count > self.MAX_DYNAMIC_SUMMARY_ROWS:
                raise ValueError(
                    "Date-filtered summary matches too many rows; narrow the analysis date range or stock code."
                )
            rows = self.repo.list_results(
                code=code,
                eval_window_days=ew,
                engine_version=engine_version,
                analysis_date_from=analysis_date_from,
                analysis_date_to=analysis_date_to,
            )
            return self._build_dynamic_summary(
                rows=rows,
                scope=scope,
                code=lookup_code,
                eval_window_days=int(eval_window_days) if eval_window_days is not None else None,
                engine_version=engine_version,
                max_rows=self.MAX_DYNAMIC_SUMMARY_ROWS,
            )

        summary = self.repo.get_summary(
            scope=scope,
            code=lookup_code,
            eval_window_days=eval_window_days,
            engine_version=engine_version,
        )
        if summary is None:
            return None
        return self._summary_to_dict(summary)

    def get_global_summary(self, *, eval_window_days: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Return overall backtest metrics normalized for Agent memory consumers."""
        return self._normalize_learning_summary(
            self.get_summary(scope="overall", code=None, eval_window_days=eval_window_days)
        )

    def get_stock_summary(self, code: str, *, eval_window_days: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Return per-stock backtest metrics normalized for Agent memory consumers."""
        return self._normalize_learning_summary(
            self.get_summary(scope="stock", code=code, eval_window_days=eval_window_days)
        )

    def get_skill_summary(self, skill_id: str, *, eval_window_days: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Return skill-like summary metrics for Agent memory consumers.

        The current backtest storage layer only persists overall / per-stock rollups.
        Re-using the overall rollup here would fabricate skill-specific performance
        and mislead auto-weighting. Until real skill-tagged summaries exist, return
        ``None`` so downstream callers fall back to neutral weighting.
        """
        return None

    def get_strategy_summary(self, strategy_id: str, *, eval_window_days: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Compatibility wrapper for legacy strategy-based callers."""
        summary = self.get_skill_summary(strategy_id, eval_window_days=eval_window_days)
        if summary is None:
            return None
        normalized = dict(summary)
        normalized["strategy_id"] = strategy_id
        return normalized

    def _resolve_analysis_date(self, analysis) -> Optional[date]:
        parsed = self.repo.parse_analysis_date_from_snapshot(analysis.context_snapshot)
        if parsed:
            return parsed
        if getattr(analysis, "created_at", None):
            return analysis.created_at.date()
        logger.warning(f"无法确定分析日期，跳过记录: {analysis.code}#{getattr(analysis, 'id', '?')}")
        return None

    @staticmethod
    def _build_trade_signal(analysis) -> Optional[TradeSignal]:
        """Build TradeSignal from analysis record, preferring algorithm_signal."""
        # T-017: Prefer algorithm_signal when available
        algo_raw = getattr(analysis, "algorithm_signal", None)
        if algo_raw:
            import json as _json
            algo = _json.loads(algo_raw) if isinstance(algo_raw, str) else algo_raw
            if isinstance(algo, dict):
                direction = algo.get("direction", "cash")
                return TradeSignal(
                    direction=direction,
                    entry_price=algo.get("entry_price"),
                    stop_loss=algo.get("stop_loss"),
                    take_profit=algo.get("take_profit"),
                    signal_source=algo.get("signal_source", "algorithm"),
                    confidence=algo.get("confidence"),
                )

        # Fallback: LLM-based signal
        position = BacktestEngine.infer_position_recommendation(analysis.operation_advice)
        if position != "long":
            return TradeSignal(direction="cash", signal_source="llm")

        entry_price = (
            float(analysis.simulated_entry_price)
            if getattr(analysis, "simulated_entry_price", None) is not None
            else None
        )
        return TradeSignal(
            direction="long",
            entry_price=entry_price,
            stop_loss=float(analysis.stop_loss) if getattr(analysis, "stop_loss", None) is not None else None,
            take_profit=float(analysis.take_profit) if getattr(analysis, "take_profit", None) is not None else None,
            signal_source="llm",
        )

    @staticmethod
    def _bars_to_daily_bars(forward_bars) -> List[DailyBar]:
        """Convert forward bar objects to DailyBar dataclasses."""
        return [
            DailyBar(
                date=b.date if hasattr(b, "date") else b.date,
                open=float(b.open) if b.open is not None else 0.0,
                high=float(b.high) if b.high is not None else 0.0,
                low=float(b.low) if b.low is not None else 0.0,
                close=float(b.close) if b.close is not None else 0.0,
            )
            for b in forward_bars
        ]

    @staticmethod
    def _select_cost_model(code: str) -> CostModel:
        market = detect_market(code)
        if market == "us":
            return US_COST_MODEL
        if market == "hk":
            return HK_COST_MODEL
        return CN_COST_MODEL

    @classmethod
    def _evaluate_v2(cls, *, analysis, start_daily, forward_bars, eval_config) -> Dict[str, Any]:
        """Run v2 evaluation with P&L simulation."""
        signal = cls._build_trade_signal(analysis)
        bars = cls._bars_to_daily_bars([start_daily, *list(forward_bars)])
        evaluation = BacktestEngine.evaluate_single_v2(
            signal=signal,
            forward_bars=bars,
            cost_model=cls._select_cost_model(getattr(analysis, "code", "")),
            config=eval_config,
        )
        evaluation["analysis_date"] = start_daily.date
        return evaluation

    @staticmethod
    def _evaluation_to_result(
        *,
        evaluation: Dict[str, Any],
        analysis,
        eval_window_days: int,
        engine_version: str,
    ) -> BacktestResult:
        """Map evaluation dict to BacktestResult ORM model."""
        common = {
            "analysis_history_id": analysis.id,
            "code": analysis.code,
            "analysis_date": evaluation.get("analysis_date") or evaluation.get("entry_date"),
            "eval_window_days": int(evaluation.get("eval_window_days") or eval_window_days),
            "engine_version": str(evaluation.get("engine_version") or engine_version),
            "eval_status": str(evaluation.get("eval_status") or "error"),
            "evaluated_at": datetime.now(),
            "operation_advice": evaluation.get("operation_advice") or analysis.operation_advice,
        }

        if engine_version == "v2":
            return BacktestResult(
                **common,
                # v2 P&L fields
                net_return_pct=evaluation.get("net_return_pct"),
                total_cost_pct=evaluation.get("total_cost_pct"),
                entry_price=evaluation.get("entry_price"),
                exit_price=evaluation.get("exit_price"),
                exit_reason=evaluation.get("exit_reason"),
                holding_days=evaluation.get("holding_days"),
                max_adverse_excursion=evaluation.get("max_adverse_excursion"),
                max_favorable_excursion=evaluation.get("max_favorable_excursion"),
                signal_source=evaluation.get("signal_source"),
                # v2 also populates the general price fields
                start_price=evaluation.get("entry_price"),
                stock_return_pct=evaluation.get("gross_return_pct"),
                simulated_entry_price=evaluation.get("entry_price"),
                simulated_exit_price=evaluation.get("exit_price"),
                simulated_exit_reason=evaluation.get("exit_reason"),
                simulated_return_pct=evaluation.get("net_return_pct"),
                # v1 compat: mark deprecated fields as None for v2
                direction_expected=None,
                direction_correct=None,
                outcome=None,
            )

        return BacktestResult(
            **common,
            position_recommendation=evaluation.get("position_recommendation"),
            start_price=evaluation.get("start_price"),
            end_close=evaluation.get("end_close"),
            max_high=evaluation.get("max_high"),
            min_low=evaluation.get("min_low"),
            stock_return_pct=evaluation.get("stock_return_pct"),
            direction_expected=evaluation.get("direction_expected"),
            direction_correct=evaluation.get("direction_correct"),
            outcome=evaluation.get("outcome"),
            stop_loss=evaluation.get("stop_loss"),
            take_profit=evaluation.get("take_profit"),
            hit_stop_loss=evaluation.get("hit_stop_loss"),
            hit_take_profit=evaluation.get("hit_take_profit"),
            first_hit=evaluation.get("first_hit"),
            first_hit_date=evaluation.get("first_hit_date"),
            first_hit_trading_days=evaluation.get("first_hit_trading_days"),
            simulated_entry_price=evaluation.get("simulated_entry_price"),
            simulated_exit_price=evaluation.get("simulated_exit_price"),
            simulated_exit_reason=evaluation.get("simulated_exit_reason"),
            simulated_return_pct=evaluation.get("simulated_return_pct"),
        )

    def _try_fill_daily_data(self, *, code: str, analysis_date: date, eval_window_days: int) -> None:
        try:
            from data_provider.base import DataFetcherManager

            # fetch a window that covers start + forward bars
            end_date = analysis_date + timedelta(days=max(eval_window_days * 2, 30))
            manager = DataFetcherManager()
            df, source = manager.get_daily_data(
                stock_code=code,
                start_date=analysis_date.strftime("%Y-%m-%d"),
                end_date=end_date.strftime("%Y-%m-%d"),
                days=eval_window_days * 2,
            )
            if df is None or df.empty:
                return
            self.db.save_daily_data(df, code=code, data_source=source)
        except Exception as exc:
            logger.warning(f"补全日线数据失败({code}): {exc}")

    def _recompute_summaries(self, *, touched_codes: List[str], eval_window_days: int, engine_version: str) -> None:
        with self.db.get_session() as session:
            if engine_version == "v2":
                compute_fn = BacktestEngine.compute_summary_v2
            else:
                compute_fn = BacktestEngine.compute_summary

            # overall
            overall_rows = session.execute(
                select(BacktestResult).where(
                    and_(
                        BacktestResult.eval_window_days == eval_window_days,
                        BacktestResult.engine_version == engine_version,
                    )
                )
            ).scalars().all()
            overall_data = compute_fn(
                results=overall_rows,
                scope="overall",
                code=OVERALL_SENTINEL_CODE,
                eval_window_days=eval_window_days,
                engine_version=engine_version,
            )
            overall_summary = self._build_summary_model(overall_data)
            self.repo.upsert_summary(overall_summary)

            for code in touched_codes:
                rows = session.execute(
                    select(BacktestResult).where(
                        and_(
                            BacktestResult.code == code,
                            BacktestResult.eval_window_days == eval_window_days,
                            BacktestResult.engine_version == engine_version,
                        )
                    )
                ).scalars().all()
                data = compute_fn(
                    results=rows,
                    scope="stock",
                    code=code,
                    eval_window_days=eval_window_days,
                    engine_version=engine_version,
                )
                summary = self._build_summary_model(data)
                self.repo.upsert_summary(summary)

    @staticmethod
    def _build_summary_model(summary_data: Dict[str, Any]) -> BacktestSummary:
        engine_version = summary_data.get("engine_version", "v2")
        base = {
            "scope": summary_data.get("scope"),
            "code": summary_data.get("code"),
            "eval_window_days": summary_data.get("eval_window_days"),
            "engine_version": engine_version,
            "computed_at": datetime.now(),
            "total_evaluations": summary_data.get("total_evaluations") or 0,
            "completed_count": summary_data.get("completed_count") or 0,
            "insufficient_count": summary_data.get("insufficient_count") or 0,
            "win_rate_pct": summary_data.get("win_rate_pct"),
            "advice_breakdown_json": json.dumps(summary_data.get("advice_breakdown") or {}, ensure_ascii=False),
            "diagnostics_json": json.dumps(summary_data.get("diagnostics") or {}, ensure_ascii=False),
        }

        if engine_version == "v2":
            base.update({
                "profit_factor": summary_data.get("profit_factor"),
                "expectancy": summary_data.get("expectancy"),
                "max_drawdown_pct": summary_data.get("max_drawdown_pct"),
                "sharpe_ratio": summary_data.get("sharpe_ratio"),
                "total_net_return_pct": summary_data.get("total_net_return_pct"),
                "total_gross_return_pct": summary_data.get("total_gross_return_pct"),
                "untestable_count": summary_data.get("untestable_count") or 0,
                "profitable_count": summary_data.get("profitable_count") or 0,
                "unprofitable_count": summary_data.get("unprofitable_count") or 0,
                "avg_win_pct": summary_data.get("avg_win_pct"),
                "avg_loss_pct": summary_data.get("avg_loss_pct"),
                "avg_simulated_return_pct": summary_data.get("avg_net_return_pct"),
                # v1 compat (deprecated for v2)
                "long_count": 0,
                "cash_count": 0,
                "win_count": 0,
                "loss_count": 0,
                "neutral_count": 0,
            })
            return BacktestSummary(**base)

        base.update({
            "long_count": summary_data.get("long_count") or 0,
            "cash_count": summary_data.get("cash_count") or 0,
            "win_count": summary_data.get("win_count") or 0,
            "loss_count": summary_data.get("loss_count") or 0,
            "neutral_count": summary_data.get("neutral_count") or 0,
            "direction_accuracy_pct": summary_data.get("direction_accuracy_pct"),
            "neutral_rate_pct": summary_data.get("neutral_rate_pct"),
            "avg_stock_return_pct": summary_data.get("avg_stock_return_pct"),
            "avg_simulated_return_pct": summary_data.get("avg_simulated_return_pct"),
            "stop_loss_trigger_rate": summary_data.get("stop_loss_trigger_rate"),
            "take_profit_trigger_rate": summary_data.get("take_profit_trigger_rate"),
            "ambiguous_rate": summary_data.get("ambiguous_rate"),
            "avg_days_to_first_hit": summary_data.get("avg_days_to_first_hit"),
        })
        return BacktestSummary(**base)

    @staticmethod
    def _result_to_dict(
        row: BacktestResult,
        stock_name: Optional[str] = None,
        trend_prediction: Optional[str] = None,
    ) -> Dict[str, Any]:
        base = {
            "analysis_history_id": row.analysis_history_id,
            "code": row.code,
            "stock_name": stock_name,
            "analysis_date": row.analysis_date.isoformat() if row.analysis_date else None,
            "eval_window_days": row.eval_window_days,
            "engine_version": row.engine_version,
            "eval_status": row.eval_status,
            "evaluated_at": row.evaluated_at.isoformat() if row.evaluated_at else None,
            "operation_advice": row.operation_advice,
            "trend_prediction": trend_prediction,
            "start_price": row.start_price,
            "actual_return_pct": row.stock_return_pct,
        }

        if row.engine_version == "v2":
            base.update({
                "net_return_pct": row.net_return_pct,
                "total_cost_pct": row.total_cost_pct,
                "entry_price": row.entry_price,
                "exit_price": row.exit_price,
                "exit_reason": row.exit_reason,
                "holding_days": row.holding_days,
                "max_adverse_excursion": row.max_adverse_excursion,
                "max_favorable_excursion": row.max_favorable_excursion,
                "signal_source": row.signal_source,
                "simulated_return_pct": row.net_return_pct,
            })
            return base

        base.update({
            "position_recommendation": row.position_recommendation,
            "end_close": row.end_close,
            "max_high": row.max_high,
            "min_low": row.min_low,
            "stock_return_pct": row.stock_return_pct,
            "actual_movement": BacktestService._actual_movement_from_return(row.stock_return_pct),
            "direction_expected": row.direction_expected,
            "direction_correct": row.direction_correct,
            "outcome": row.outcome,
            "stop_loss": row.stop_loss,
            "take_profit": row.take_profit,
            "hit_stop_loss": row.hit_stop_loss,
            "hit_take_profit": row.hit_take_profit,
            "first_hit": row.first_hit,
            "first_hit_date": row.first_hit_date.isoformat() if row.first_hit_date else None,
            "first_hit_trading_days": row.first_hit_trading_days,
            "simulated_entry_price": row.simulated_entry_price,
            "simulated_exit_price": row.simulated_exit_price,
            "simulated_exit_reason": row.simulated_exit_reason,
            "simulated_return_pct": row.simulated_return_pct,
        })
        return base

    @staticmethod
    def _summary_to_dict(row: BacktestSummary) -> Dict[str, Any]:
        base = {
            "scope": row.scope,
            "code": None if row.code == OVERALL_SENTINEL_CODE else row.code,
            "eval_window_days": row.eval_window_days,
            "engine_version": row.engine_version,
            "computed_at": row.computed_at.isoformat() if row.computed_at else None,
            "total_evaluations": row.total_evaluations,
            "completed_count": row.completed_count,
            "insufficient_count": row.insufficient_count,
            "win_rate_pct": row.win_rate_pct,
            "advice_breakdown": json.loads(row.advice_breakdown_json) if row.advice_breakdown_json else {},
            "diagnostics": json.loads(row.diagnostics_json) if row.diagnostics_json else {},
        }

        if row.engine_version == "v2":
            base.update({
                "profit_factor": row.profit_factor,
                "expectancy": row.expectancy,
                "max_drawdown_pct": row.max_drawdown_pct,
                "sharpe_ratio": row.sharpe_ratio,
                "total_net_return_pct": row.total_net_return_pct,
                "total_gross_return_pct": row.total_gross_return_pct,
                "untestable_count": row.untestable_count,
                "profitable_count": row.profitable_count,
                "unprofitable_count": row.unprofitable_count,
                "avg_win_pct": row.avg_win_pct,
                "avg_loss_pct": row.avg_loss_pct,
                "avg_simulated_return_pct": row.avg_simulated_return_pct,
                "avg_net_return_pct": row.avg_simulated_return_pct,
            })
            return base

        base.update({
            "long_count": row.long_count,
            "cash_count": row.cash_count,
            "win_count": row.win_count,
            "loss_count": row.loss_count,
            "neutral_count": row.neutral_count,
            "direction_accuracy_pct": row.direction_accuracy_pct,
            "neutral_rate_pct": row.neutral_rate_pct,
            "avg_stock_return_pct": row.avg_stock_return_pct,
            "avg_simulated_return_pct": row.avg_simulated_return_pct,
            "stop_loss_trigger_rate": row.stop_loss_trigger_rate,
            "take_profit_trigger_rate": row.take_profit_trigger_rate,
            "ambiguous_rate": row.ambiguous_rate,
            "avg_days_to_first_hit": row.avg_days_to_first_hit,
        })
        return base

    @staticmethod
    def _normalize_learning_summary(summary: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Normalize summary metrics to the ratio-based shape expected by Agent memory."""
        if summary is None:
            return None

        normalized = dict(summary)
        normalized["win_rate"] = BacktestService._pct_to_ratio(summary.get("win_rate_pct"), default=0.5)

        engine_version = summary.get("engine_version", "v2")
        if engine_version == "v2":
            # Use profit_factor and expectancy as primary quality signals
            normalized["profit_factor"] = summary.get("profit_factor")
            normalized["expectancy"] = summary.get("expectancy")
            normalized["direction_accuracy"] = BacktestService._pct_to_ratio(
                summary.get("win_rate_pct"),
                default=0.5,
            )
        else:
            normalized["direction_accuracy"] = BacktestService._pct_to_ratio(
                summary.get("direction_accuracy_pct"),
                default=0.5,
            )

        avg_return_pct = summary.get("avg_simulated_return_pct") or summary.get("avg_net_return_pct")
        if avg_return_pct is None:
            avg_return_pct = summary.get("avg_stock_return_pct")
        normalized["avg_return"] = BacktestService._pct_to_ratio(avg_return_pct, default=0.0)
        return normalized

    @staticmethod
    def _pct_to_ratio(value: Optional[float], default: float = 0.0) -> float:
        try:
            return float(value) / 100.0
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _actual_movement_from_return(value: Optional[float]) -> Optional[str]:
        if value is None:
            return None
        try:
            actual_return = float(value)
        except (TypeError, ValueError):
            return None
        if actual_return > 0:
            return "up"
        if actual_return < 0:
            return "down"
        return "flat"

    @staticmethod
    def _build_dynamic_summary(
        *,
        rows: List[BacktestResult],
        scope: str,
        code: Optional[str],
        eval_window_days: Optional[int],
        engine_version: str,
        max_rows: Optional[int] = None,
    ) -> Dict[str, Any]:
        filtered_rows = [row for row in rows if getattr(row, "engine_version", None) == engine_version]
        if eval_window_days is not None:
            summary_window_days = int(eval_window_days)
        else:
            window_values = sorted({
                int(row.eval_window_days)
                for row in filtered_rows
                if getattr(row, "eval_window_days", None) is not None
            })
            if len(window_values) > 1:
                logger.warning(
                    "Multiple eval_window_days values found for dynamic summary; using %s for engine_version=%s, scope=%s, code=%s",
                    window_values[0],
                    engine_version,
                    scope,
                    code,
                )
            if window_values:
                summary_window_days = window_values[0]
            else:
                summary_window_days = int(getattr(get_config(), "backtest_eval_window_days", 10))

        filtered_rows = [
            row for row in filtered_rows if getattr(row, "eval_window_days", None) == summary_window_days
        ]

        if max_rows is not None and len(filtered_rows) > max_rows:
            raise ValueError(
                "Date-filtered summary matches too many rows; narrow the analysis date range or stock code."
            )

        if engine_version == "v2":
            compute_fn = BacktestEngine.compute_summary_v2
        else:
            compute_fn = BacktestEngine.compute_summary
        summary = compute_fn(
            results=filtered_rows,
            scope=scope,
            code=code,
            eval_window_days=summary_window_days,
            engine_version=engine_version,
        )
        summary["code"] = None if summary.get("code") == OVERALL_SENTINEL_CODE else summary.get("code")
        summary["computed_at"] = datetime.now().isoformat()
        return summary

    # ── T-021 data coverage audit (reusable for T-022) ──────────────────────

    def audit_data_coverage(
        self,
        *,
        code: Optional[str] = None,
        analysis_date_from: Optional[date] = None,
        analysis_date_to: Optional[date] = None,
    ) -> Dict[str, Any]:
        """Audit historical data coverage for backtest comparability.

        Answers: "Is the historical data sufficient to fairly compare
        Track A (LLM) vs Track B (SignalEngine)?"

        Returns a dict with coverage metrics suitable for T-022 pre-audit.
        """
        from src.storage import AnalysisHistory

        with self.db.get_session() as session:
            q = session.query(AnalysisHistory)
            if code:
                q = q.filter(AnalysisHistory.code == code)
            if analysis_date_from:
                q = q.filter(AnalysisHistory.created_at >= analysis_date_from)
            if analysis_date_to:
                q = q.filter(AnalysisHistory.created_at < analysis_date_to)
            records = q.all()

        total = len(records)

        # LLM parseable signals: records with raw_result containing JSON
        llm_signal_count = 0
        algorithm_signal_count = 0
        rule_replay_count = 0

        for r in records:
            raw = getattr(r, "raw_result", None)
            if raw and isinstance(raw, str):
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        if data.get("operation_advice") or data.get("decision_type"):
                            llm_signal_count += 1
                except (json.JSONDecodeError, TypeError):
                    pass

            # Algorithm signal: check context_snapshot for algorithm_signal
            ctx = getattr(r, "context_snapshot", None)
            if ctx and isinstance(ctx, str):
                try:
                    snap = json.loads(ctx)
                    if isinstance(snap, dict):
                        enhanced = snap.get("enhanced_context") or snap
                        algo = enhanced.get("algorithm_signal")
                        if algo and isinstance(algo, dict) and algo.get("direction"):
                            algorithm_signal_count += 1
                            if algo.get("_replay", False):
                                rule_replay_count += 1
                except (json.JSONDecodeError, TypeError):
                    pass

        # Price series availability: records with non-null ideal_buy or current_price
        with self.db.get_session() as session:
            from src.storage import DailyData
            codes = set(r.code for r in records)
            price_available = 0
            for c in codes:
                has_data = session.query(DailyData.id).filter(
                    DailyData.code == c
                ).limit(1).first()
                if has_data:
                    price_available += 1

        # v1/v2 mixing risk
        with self.db.get_session() as session:
            v1_count = session.query(BacktestResult.id).filter(
                BacktestResult.engine_version == "v1"
            ).count()
            v2_count = session.query(BacktestResult.id).filter(
                BacktestResult.engine_version == "v2"
            ).count()

        v1_v2_mixing = v1_count > 0 and v2_count > 0

        return {
            "total_analysis_records": total,
            "llm_signal_records": llm_signal_count,
            "algorithm_signal_records": algorithm_signal_count,
            "rule_replay_records": rule_replay_count,
            "price_series_available_codes": price_available,
            "total_unique_codes": len(set(r.code for r in records)),
            "v1_backtest_count": v1_count,
            "v2_backtest_count": v2_count,
            "v1_v2_mixing_risk": v1_v2_mixing,
            "untestable_note": (
                "insufficient_power" if total < 30 or llm_signal_count < 30
                else None
            ),
            "audited_at": datetime.now().isoformat(),
        }
