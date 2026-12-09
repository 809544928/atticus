"""Tests for ``QueryValidatorConfig`` + ``get_query_validator_config``."""

from __future__ import annotations

from unittest.mock import patch

from atticus.tools.custom_metrics import config as _cfg_mod
from atticus.tools.custom_metrics.config import (
    QueryValidatorConfig,
    get_query_validator_config,
)


def _patch_raw(value):
    return patch.object(
        _cfg_mod.dynamic_settings,
        "query_validator_config",
        value,
        create=True,
    )


class TestQueryValidatorConfigDefaults:
    def test_all_defaults_match_first_launch_policy(self):
        cfg = QueryValidatorConfig()
        assert cfg.enabled is True
        assert cfg.enable_layer3_dryrun is False
        assert cfg.enable_dryrun_slow_engines is False
        assert cfg.enable_prompt_injection is True


class TestGetQueryValidatorConfigHappyPath:
    def test_returns_defaults_when_setting_missing(self):
        with _patch_raw(None):
            cfg = get_query_validator_config()
        assert isinstance(cfg, QueryValidatorConfig)
        assert cfg.enabled is True
        assert cfg.enable_layer3_dryrun is False

    def test_parses_json_string(self):
        raw = (
            '{"enabled": false, "enable_layer3_dryrun": true, '
            '"enable_dryrun_slow_engines": true, "enable_prompt_injection": false}'
        )
        with _patch_raw(raw):
            cfg = get_query_validator_config()
        assert cfg.enabled is False
        assert cfg.enable_layer3_dryrun is True
        assert cfg.enable_dryrun_slow_engines is True
        assert cfg.enable_prompt_injection is False

    def test_accepts_dict_directly_for_tests(self):
        with _patch_raw({"enable_layer3_dryrun": True}):
            cfg = get_query_validator_config()
        assert cfg.enable_layer3_dryrun is True
        # Unspecified fields fall back to pydantic defaults.
        assert cfg.enabled is True
        assert cfg.enable_prompt_injection is True

    def test_partial_json_falls_back_to_defaults_for_missing_fields(self):
        with _patch_raw('{"enable_prompt_injection": false}'):
            cfg = get_query_validator_config()
        assert cfg.enable_prompt_injection is False
        assert cfg.enabled is True  # default
        assert cfg.enable_layer3_dryrun is False


class TestGetQueryValidatorConfigFallback:
    def test_empty_string_falls_back(self):
        with _patch_raw(""):
            cfg = get_query_validator_config()
        assert cfg == QueryValidatorConfig()

    def test_invalid_json_falls_back(self):
        with _patch_raw("not a json"):
            cfg = get_query_validator_config()
        assert cfg == QueryValidatorConfig()

    def test_json_array_falls_back(self):
        with _patch_raw("[1, 2, 3]"):
            cfg = get_query_validator_config()
        assert cfg == QueryValidatorConfig()

    def test_wrong_type_falls_back(self):
        with _patch_raw(42):
            cfg = get_query_validator_config()
        assert cfg == QueryValidatorConfig()

    def test_validation_error_falls_back(self):
        # ``enabled`` expects bool; giving it a dict should fail validation
        # and return defaults rather than raise.
        with _patch_raw({"enabled": {"nested": "bad"}}):
            cfg = get_query_validator_config()
        assert cfg == QueryValidatorConfig()


class TestConfigRegisteredInDynamicSettings:
    """The config key must be registered so the admin UI can edit it."""

    def test_config_key_has_definition(self):
        from atticus.infra.config_definitions import ALL_CONFIG_DEFINITIONS

        assert "query_validator_config" in ALL_CONFIG_DEFINITIONS
        definition = ALL_CONFIG_DEFINITIONS["query_validator_config"]
        assert definition.config_type is str  # stored as JSON string
        # Default value must itself be a valid config.
        default_cfg = QueryValidatorConfig.model_validate_json(definition.default_value)
        assert default_cfg.enabled is True
        assert default_cfg.enable_layer3_dryrun is False
        assert default_cfg.enable_prompt_injection is True
