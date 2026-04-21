# -*- coding: utf-8 -*-
"""Regression tests for pipeline stage timeout guards."""

import os
import sys
import time
import unittest
from threading import Event

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from src.core.pipeline import StockAnalysisPipeline


class TestPipelineSearchTimeout(unittest.TestCase):
    def test_stage_timeout_limits_hanging_search_workers(self) -> None:
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.max_workers = 1

        unblock = Event()

        def _hanging_task():
            unblock.wait(timeout=0.5)
            return {"news": []}

        try:
            result, err = pipeline._run_with_stage_timeout(_hanging_task, 0.01, "intel")
            self.assertIsNone(result)
            self.assertIn("timeout", err or "")

            result2, err2 = pipeline._run_with_stage_timeout(_hanging_task, 0.01, "intel")
            self.assertIsNone(result2)
            self.assertIn("worker pool exhausted", err2 or "")
        finally:
            unblock.set()
            time.sleep(0.02)


if __name__ == "__main__":
    unittest.main()
