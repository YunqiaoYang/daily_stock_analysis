# -*- coding: utf-8 -*-
"""P0 broker queue Phase 5 — broker_queue config loader 测试.

仿 capital_flow / position_sizer loader 测试：
- YAML 有 broker_queue 段 → 解析其 enabled
- YAML 无 broker_queue 段 → 默认 enabled=True
- BrokerQueueConfig 是 frozen dataclass，默认 enabled=True
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from src.analysis_config import BrokerQueueConfig, load_broker_queue_config


class TestBrokerQueueConfigDataclass:
    @pytest.mark.unit
    def test_default_enabled_true(self):
        cfg = BrokerQueueConfig()
        assert cfg.enabled is True

    @pytest.mark.unit
    def test_frozen_immutable(self):
        cfg = BrokerQueueConfig(enabled=False)
        with pytest.raises(Exception):
            cfg.enabled = True  # type: ignore[misc]


class TestLoadBrokerQueueConfig:
    @pytest.mark.unit
    def test_loads_enabled_from_yaml(self, tmp_path: Path):
        yaml_text = textwrap.dedent(
            """
            broker_queue:
              enabled: false
            """
        )
        cfg_file = tmp_path / "cfg.yaml"
        cfg_file.write_text(yaml_text, encoding="utf-8")

        cfg = load_broker_queue_config(str(cfg_file))

        assert cfg.enabled is False

    @pytest.mark.unit
    def test_missing_section_defaults_true(self, tmp_path: Path):
        cfg_file = tmp_path / "cfg.yaml"
        cfg_file.write_text("other_section:\n  foo: 1\n", encoding="utf-8")

        cfg = load_broker_queue_config(str(cfg_file))

        assert cfg.enabled is True

    @pytest.mark.unit
    def test_missing_enabled_key_defaults_true(self, tmp_path: Path):
        cfg_file = tmp_path / "cfg.yaml"
        cfg_file.write_text("broker_queue:\n  note: x\n", encoding="utf-8")

        cfg = load_broker_queue_config(str(cfg_file))

        assert cfg.enabled is True

    @pytest.mark.unit
    def test_unreadable_path_defaults_true(self, tmp_path: Path):
        cfg = load_broker_queue_config(str(tmp_path / "does_not_exist.yaml"))

        assert cfg.enabled is True

    @pytest.mark.unit
    def test_live_yaml_parses_broker_queue_section(self):
        """The repo YAML must declare a broker_queue section that parses."""
        cfg = load_broker_queue_config()

        assert isinstance(cfg, BrokerQueueConfig)
        assert cfg.enabled is True


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
