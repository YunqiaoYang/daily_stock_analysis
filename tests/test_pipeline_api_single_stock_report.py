# -*- coding: utf-8 -*-
"""Regression tests for API/Web single-stock report persistence."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from src.core.pipeline import StockAnalysisPipeline
from src.enums import ReportType


class TestPipelineApiSingleStockReport(unittest.TestCase):
    def _build_pipeline(self, *, query_source: str):
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.query_source = query_source
        pipeline.notifier = MagicMock()
        pipeline.notifier.generate_single_stock_report.return_value = "# single"
        pipeline.notifier.generate_dashboard_report.return_value = "# dashboard"
        pipeline.notifier.save_report_to_file.return_value = "/tmp/report.md"
        pipeline.fetch_and_save_stock_data = MagicMock(return_value=(True, None))
        pipeline.analyze_stock = MagicMock(
            return_value=SimpleNamespace(
                code="AAPL",
                success=True,
                operation_advice="Buy",
                sentiment_score=88,
            )
        )
        return pipeline

    def test_process_single_stock_saves_local_report_for_api_requests(self) -> None:
        pipeline = self._build_pipeline(query_source="api")

        result = pipeline.process_single_stock(
            "AAPL",
            report_type=ReportType.SIMPLE,
            analysis_query_id="query12345678",
        )

        self.assertIsNotNone(result)
        pipeline.notifier.generate_single_stock_report.assert_called_once()
        pipeline.notifier.save_report_to_file.assert_called_once()
        filename = pipeline.notifier.save_report_to_file.call_args.kwargs["filename"]
        self.assertIn("AAPL", filename)
        self.assertIn("query123", filename)

    def test_process_single_stock_skips_local_report_for_system_runs(self) -> None:
        pipeline = self._build_pipeline(query_source="system")

        result = pipeline.process_single_stock(
            "AAPL",
            report_type=ReportType.SIMPLE,
            analysis_query_id="query12345678",
        )

        self.assertIsNotNone(result)
        pipeline.notifier.generate_single_stock_report.assert_not_called()
        pipeline.notifier.save_report_to_file.assert_not_called()

    def test_process_single_stock_respects_explicit_skip_local_report_flag(self) -> None:
        pipeline = self._build_pipeline(query_source="web")

        result = pipeline.process_single_stock(
            "AAPL",
            report_type=ReportType.SIMPLE,
            analysis_query_id="query12345678",
            save_local_report=False,
        )

        self.assertIsNotNone(result)
        pipeline.notifier.generate_single_stock_report.assert_not_called()
        pipeline.notifier.save_report_to_file.assert_not_called()


if __name__ == "__main__":
    unittest.main()
