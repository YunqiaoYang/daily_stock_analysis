# -*- coding: utf-8 -*-
"""Regression tests for model-specific analyzer request delay."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from src.analyzer import GeminiAnalyzer


class AnalyzerRequestDelayTestCase(unittest.TestCase):
    def test_non_gemini_models_do_not_sleep(self) -> None:
        config = SimpleNamespace(gemini_request_delay=2.0)
        with patch("src.analyzer.get_effective_litellm_models_to_try", return_value=["deepseek/deepseek-chat", "minimax/MiniMax-M2.7"]):
            self.assertEqual(GeminiAnalyzer._resolve_request_delay(config), 0.0)

    def test_gemini_models_keep_delay(self) -> None:
        config = SimpleNamespace(gemini_request_delay=2.0)
        with patch("src.analyzer.get_effective_litellm_models_to_try", return_value=["gemini/gemini-2.5-pro"]):
            self.assertEqual(GeminiAnalyzer._resolve_request_delay(config), 2.0)


if __name__ == "__main__":
    unittest.main()
