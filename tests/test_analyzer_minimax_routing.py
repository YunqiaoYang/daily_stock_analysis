# -*- coding: utf-8 -*-
"""Regression tests for MiniMax routing compatibility."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from src.analyzer import GeminiAnalyzer


class AnalyzerMiniMaxRoutingTestCase(unittest.TestCase):
    def test_call_minimax_reuses_openai_compatible_key_for_minimax_base_url(self) -> None:
        with patch.object(GeminiAnalyzer, "_init_litellm", return_value=None):
            analyzer = GeminiAnalyzer()

        config = SimpleNamespace(
            minimax_llm_api_key=None,
            minimax_llm_api_keys=[],
            openai_api_key="sk-openai-minimax",
            openai_api_keys=["sk-openai-minimax"],
            openai_base_url="https://api.minimax.io/v1",
            minimax_llm_base_url=None,
            minimax_llm_model="MiniMax-M2.7",
        )
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

        with patch("requests.post", return_value=response) as mock_post:
            result = analyzer._call_minimax(
                "minimax/MiniMax-M2.7",
                [{"role": "user", "content": "hello"}],
                0.7,
                256,
                config,
            )

        self.assertEqual(result.choices[0].message.content, "ok")
        self.assertEqual(mock_post.call_args.args[0], "https://api.minimax.io/v1/chat/completions")
        self.assertEqual(
            mock_post.call_args.kwargs["headers"]["Authorization"],
            "Bearer sk-openai-minimax",
        )


if __name__ == "__main__":
    unittest.main()
