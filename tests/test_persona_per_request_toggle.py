# -*- coding: utf-8 -*-
"""Per-request override for the Senior Trader Persona toggle.

The Web 'analyze' button should let the operator decide on a per-request
basis whether to spend an LLM call on the trader review. These tests pin
the contract:

  - GET /api/v1/analysis/persona-defaults returns the current env state.
  - AnalyzeRequest accepts persona_enabled (None / True / False).
  - AnalysisService.analyze_stock_with_result honours the override:
      * env-off + override True   → persona runs
      * env-on  + override False  → persona skipped
      * override None             → falls back to env
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from fastapi.testclient import TestClient

from api.app import create_app
from api.v1.schemas.analysis import AnalyzeRequest
from src.config import Config
from src.core.pipeline import compute_and_persist_persona_review
from src.services.analysis_service import AnalysisService
from src.storage import DatabaseManager


def _make_env(temp_dir: Path, *, persona_enabled: bool, account_id: int | None) -> Path:
    env_path = temp_dir / ".env"
    lines = [
        "STOCK_LIST=600519",
        "GEMINI_API_KEY=test",
        "ADMIN_AUTH_ENABLED=false",
        f"DATABASE_PATH={temp_dir / 'persona_toggle.db'}",
        f"PERSONA_ENABLED={'true' if persona_enabled else 'false'}",
    ]
    if account_id is not None:
        lines.append(f"PERSONA_DEFAULT_ACCOUNT_ID={account_id}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env_path


class PersonaDefaultsEndpointTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        os.environ.pop("PERSONA_ENABLED", None)
        os.environ.pop("PERSONA_DEFAULT_ACCOUNT_ID", None)
        self.temp_dir.cleanup()

    def _client(self, *, persona_enabled: bool, account_id: int | None) -> TestClient:
        env_path = _make_env(self.data_dir, persona_enabled=persona_enabled, account_id=account_id)
        os.environ["ENV_FILE"] = str(env_path)
        os.environ["DATABASE_PATH"] = str(self.data_dir / "persona_toggle.db")
        os.environ["PERSONA_ENABLED"] = "true" if persona_enabled else "false"
        if account_id is not None:
            os.environ["PERSONA_DEFAULT_ACCOUNT_ID"] = str(account_id)
        else:
            # Drop the inherited value from the developer's local .env so
            # the "no account configured" case actually exercises that path.
            os.environ.pop("PERSONA_DEFAULT_ACCOUNT_ID", None)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        app = create_app(static_dir=self.data_dir / "empty-static")
        return TestClient(app)

    def test_endpoint_reports_enabled_true_with_account(self) -> None:
        client = self._client(persona_enabled=True, account_id=1)
        resp = client.get("/api/v1/analysis/persona-defaults")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["enabled"], True)
        self.assertEqual(payload["default_account_id_configured"], True)

    def test_endpoint_reports_enabled_false_without_account(self) -> None:
        client = self._client(persona_enabled=False, account_id=None)
        resp = client.get("/api/v1/analysis/persona-defaults")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["enabled"], False)
        self.assertEqual(payload["default_account_id_configured"], False)


class AnalyzeRequestSchemaTestCase(unittest.TestCase):
    def test_persona_enabled_defaults_to_none(self) -> None:
        req = AnalyzeRequest(stock_code="600519")
        self.assertIsNone(req.persona_enabled)

    def test_persona_enabled_can_be_true(self) -> None:
        req = AnalyzeRequest(stock_code="600519", persona_enabled=True)
        self.assertTrue(req.persona_enabled)

    def test_persona_enabled_can_be_false(self) -> None:
        req = AnalyzeRequest(stock_code="600519", persona_enabled=False)
        self.assertFalse(req.persona_enabled)


class PersonaOverrideHelperTestCase(unittest.TestCase):
    """compute_and_persist_persona_review honours the override semantics
    that the Web toggle relies on."""

    def setUp(self) -> None:
        self.db = MagicMock()

    def test_override_false_skips_even_when_env_on(self) -> None:
        # No service call should be issued when the override forces False.
        with patch(
            "src.services.trader_persona_service.TraderPersonaService"
        ) as svc_cls:
            result = compute_and_persist_persona_review(
                db_manager=self.db,
                enabled_override=False,
                env_enabled=True,
                account_id=1,
                scope="daily",
            )
        self.assertIsNone(result)
        svc_cls.assert_not_called()

    def test_override_true_runs_even_when_env_off(self) -> None:
        review_result = SimpleNamespace(
            review={"section_summary": "ok"},
            validation={"violations": []},
            cool_down_required=False,
            observations_recorded=0,
            generated_at=datetime.now(),
        )
        with patch(
            "src.services.trader_persona_service.TraderPersonaService"
        ) as svc_cls, patch(
            "src.repositories.persona_repo.PersonaReviewSnapshotRepository"
        ) as repo_cls:
            svc_cls.return_value.run_review.return_value = review_result
            repo_cls.return_value.persist.return_value = 42
            result = compute_and_persist_persona_review(
                db_manager=self.db,
                enabled_override=True,
                env_enabled=False,
                account_id=1,
                scope="daily",
            )
        self.assertIs(result, review_result)
        svc_cls.return_value.run_review.assert_called_once_with(account_id=1)
        repo_cls.return_value.persist.assert_called_once()

    def test_override_none_falls_back_to_env(self) -> None:
        with patch(
            "src.services.trader_persona_service.TraderPersonaService"
        ) as svc_cls:
            result = compute_and_persist_persona_review(
                db_manager=self.db,
                enabled_override=None,
                env_enabled=False,
                account_id=1,
                scope="daily",
            )
        self.assertIsNone(result)
        svc_cls.assert_not_called()

    def test_account_id_missing_skips_with_log(self) -> None:
        with patch(
            "src.services.trader_persona_service.TraderPersonaService"
        ) as svc_cls:
            result = compute_and_persist_persona_review(
                db_manager=self.db,
                enabled_override=True,
                env_enabled=False,
                account_id=None,
                scope="daily",
            )
        self.assertIsNone(result)
        svc_cls.assert_not_called()


class AnalysisServiceTogglePropagationTestCase(unittest.TestCase):
    """analyze_stock_with_result must pass the per-request override to
    compute_and_persist_persona_review with the correct env fallback."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        env_path = _make_env(self.data_dir, persona_enabled=False, account_id=1)
        os.environ["ENV_FILE"] = str(env_path)
        os.environ["DATABASE_PATH"] = str(self.data_dir / "persona_toggle.db")
        os.environ["PERSONA_ENABLED"] = "false"
        os.environ["PERSONA_DEFAULT_ACCOUNT_ID"] = "1"
        Config.reset_instance()
        DatabaseManager.reset_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        os.environ.pop("PERSONA_ENABLED", None)
        os.environ.pop("PERSONA_DEFAULT_ACCOUNT_ID", None)
        self.temp_dir.cleanup()

    def _run(self, *, persona_enabled):
        service = AnalysisService()
        analysis_result = SimpleNamespace(
            success=True,
            error_message=None,
            code="600519",
            name="贵州茅台",
        )
        with patch(
            "src.core.pipeline.StockAnalysisPipeline"
        ) as pipeline_cls, patch(
            "src.core.pipeline.compute_and_persist_persona_review"
        ) as compute_patch, patch.object(
            AnalysisService, "_build_analysis_response", return_value={"ok": True}
        ):
            pipeline_instance = pipeline_cls.return_value
            pipeline_instance.process_single_stock.return_value = analysis_result
            pipeline_instance.db = SimpleNamespace()
            service.analyze_stock_with_result(
                stock_code="600519",
                persona_enabled=persona_enabled,
            )
        return compute_patch

    def test_override_true_forwards_to_compute_helper(self) -> None:
        compute_patch = self._run(persona_enabled=True)
        compute_patch.assert_called_once()
        kwargs = compute_patch.call_args.kwargs
        self.assertEqual(kwargs["enabled_override"], True)
        self.assertEqual(kwargs["env_enabled"], False)
        self.assertEqual(kwargs["account_id"], 1)

    def test_override_false_forwards_to_compute_helper(self) -> None:
        compute_patch = self._run(persona_enabled=False)
        compute_patch.assert_called_once()
        kwargs = compute_patch.call_args.kwargs
        self.assertEqual(kwargs["enabled_override"], False)

    def test_override_none_forwards_to_compute_helper(self) -> None:
        compute_patch = self._run(persona_enabled=None)
        compute_patch.assert_called_once()
        kwargs = compute_patch.call_args.kwargs
        self.assertIsNone(kwargs["enabled_override"])


if __name__ == "__main__":
    unittest.main()
