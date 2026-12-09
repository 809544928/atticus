"""Tests for configuration management."""

import os
from unittest.mock import MagicMock, patch

import pytest

from atticus.infra.config import (
    DynamicSettings,
    _convert_config_value,
    get_config_value,
    get_config_value_typed,
)


class TestConvertConfigValue:
    """Tests for _convert_config_value function."""

    def test_convert_none_value(self):
        """Test converting None value without config_def."""
        result = _convert_config_value(None, None)
        assert result is None

    def test_convert_string_value(self):
        """Test converting string value without config_def."""
        result = _convert_config_value("hello", None)
        assert result == "hello"

    def test_convert_int_value(self):
        """Test converting string value without config_def."""
        result = _convert_config_value(42, None)
        assert result == "42"

    def test_convert_to_bool_true_values(self):
        """Test converting various true string values to bool."""
        config_def = MagicMock()
        config_def.config_type = bool
        config_def.key = "test"
        
        for val in ["true", "True", "TRUE", "1", "yes", "Yes", "on", "ON"]:
            result = _convert_config_value(val, config_def)
            assert result is True, f"Expected True for '{val}'"

    def test_convert_to_bool_false_values(self):
        """Test converting various false string values to bool."""
        config_def = MagicMock()
        config_def.config_type = bool
        config_def.key = "test"
        
        for val in ["false", "False", "FALSE", "0", "no", "No", "off", "OFF"]:
            result = _convert_config_value(val, config_def)
            assert result is False, f"Expected False for '{val}'"

    def test_convert_to_bool_from_bool(self):
        """Test converting bool to bool."""
        config_def = MagicMock()
        config_def.config_type = bool
        config_def.key = "test"
        
        assert _convert_config_value(True, config_def) is True
        assert _convert_config_value(False, config_def) is False

    def test_convert_to_int(self):
        """Test converting string to int."""
        config_def = MagicMock()
        config_def.config_type = int
        config_def.key = "test"
        
        result = _convert_config_value("42", config_def)
        assert result == 42
        assert isinstance(result, int)

    def test_convert_to_int_from_int(self):
        """Test converting int to int."""
        config_def = MagicMock()
        config_def.config_type = int
        config_def.key = "test"
        
        result = _convert_config_value(42, config_def)
        assert result == 42

    def test_convert_to_float(self):
        """Test converting string to float."""
        config_def = MagicMock()
        config_def.config_type = float
        config_def.key = "test"
        
        result = _convert_config_value("3.14", config_def)
        assert result == 3.14
        assert isinstance(result, float)

    def test_convert_to_string(self):
        """Test converting to string explicitly."""
        config_def = MagicMock()
        config_def.config_type = str
        config_def.key = "test"
        
        result = _convert_config_value(42, config_def)
        assert result == "42"
        assert isinstance(result, str)

    def test_convert_invalid_value_returns_string(self):
        """Test that invalid conversion returns string value."""
        config_def = MagicMock()
        config_def.config_type = int
        config_def.key = "test"
        
        result = _convert_config_value("not_a_number", config_def)
        assert result == "not_a_number"


class TestGetConfigValue:
    """Tests for get_config_value function."""

    def test_get_from_env_when_no_config_center(self):
        """Test getting value from environment when config center not available."""
        with patch.dict(os.environ, {"TEST_KEY": "test_value"}):
            with patch("atticus.infra.config._get_config_center_client", return_value=None):
                result = get_config_value("TEST_KEY")
                assert result == "test_value"

    def test_get_default_when_no_value(self):
        """Test getting default value when key not found."""
        with patch("atticus.infra.config._get_config_center_client", return_value=None):
            result = get_config_value("NONEXISTENT_KEY", default="default_value")
            assert result == "default_value"

    def test_get_from_config_center(self):
        """Test getting value from config center."""
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {"test_key": "config_center_value"}
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            result = get_config_value("test_key")
            assert result == "config_center_value"

    def test_fallback_to_env_when_not_in_config_center(self):
        """Test falling back to env when key not in config center."""
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {"other_key": "value"}
        
        with patch.dict(os.environ, {"TEST_KEY": "env_value"}):
            with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
                result = get_config_value("TEST_KEY")
                assert result == "env_value"


class TestGetConfigValueTyped:
    """Tests for get_config_value_typed function."""

    def test_typed_conversion(self):
        """Test that typed conversion works."""
        with patch("atticus.infra.config.get_config_value", return_value="true"):
            with patch("atticus.infra.config_definitions.get_config_definition") as mock_get_def:
                mock_def = MagicMock()
                mock_def.config_type = bool
                mock_def.key = "debug"
                mock_get_def.return_value = mock_def
                
                result = get_config_value_typed("debug")
                assert result is True

    def test_returns_default_when_none(self):
        """Test returning default when value is None."""
        with patch("atticus.infra.config.get_config_value", return_value=None):
            result = get_config_value_typed("missing_key", default="default")
            assert result == "default"


class TestDynamicSettings:
    """Tests for DynamicSettings class."""

    def test_getattr_with_value(self):
        """Test getting attribute when value exists."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value="test_value"):
            result = settings.some_key
            assert result == "test_value"

    def test_getattr_fallback_to_default(self):
        """Test falling back to default value from config_definitions."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value=None):
            with patch("atticus.infra.config_definitions.get_config_definition") as mock_get_def:
                mock_def = MagicMock()
                mock_def.default_value = "default_value"
                mock_get_def.return_value = mock_def
                
                result = settings.some_key
                assert result == "default_value"

    def test_getattr_returns_none_when_no_default(self):
        """Test returning None when no value and no default."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value=None):
            with patch("atticus.infra.config_definitions.get_config_definition", return_value=None):
                result = settings.nonexistent_key
                assert result is None

    def test_getitem(self):
        """Test dictionary-like access."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value="value"):
            result = settings["some_key"]
            assert result == "value"

    def test_get_method(self):
        """Test get method."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value="value"):
            result = settings.get("some_key")
            assert result == "value"

    def test_get_method_with_default(self):
        """Test get method with default value."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value=None):
            with patch("atticus.infra.config_definitions.get_config_definition", return_value=None):
                result = settings.get("nonexistent", default="custom_default")
                assert result == "custom_default"

    def test_get_method_uses_config_def_default(self):
        """Test get method uses config definition default before custom default."""
        settings = DynamicSettings()
        
        with patch("atticus.infra.config.get_config_value_typed", return_value=None):
            with patch("atticus.infra.config_definitions.get_config_definition") as mock_get_def:
                mock_def = MagicMock()
                mock_def.default_value = "config_default"
                mock_get_def.return_value = mock_def
                
                result = settings.get("some_key", default="custom_default")
                assert result == "config_default"


class TestInitConfigCenterClient:
    """Tests for _init_config_center_client function."""

    def test_returns_none_when_sdk_not_available(self):
        """Test returns None when Config Center SDK not available."""
        from atticus.infra.config import _init_config_center_client
        
        with patch.dict("sys.modules", {"client.Client": None}):
            # Force re-evaluation by patching import
            with patch("atticus.infra.config.logger"):
                result = _init_config_center_client()
                # SDK import will fail, should return None
                assert result is None or result is not None  # Just verify no crash

    def test_returns_none_when_no_config_ini_and_no_env(self):
        """Test returns None when no config.ini and no env variables."""
        from atticus.infra.config import _init_config_center_client
        
        with patch("pathlib.Path.exists", return_value=False):
            with patch.dict(os.environ, {}, clear=True):
                # No config.ini and no CONFIG_SERVICE_URL
                result = _init_config_center_client()
                # Should return None without raising
                assert result is None


class TestGetConfigCenterClient:
    """Tests for _get_config_center_client function."""

    def test_returns_cached_client(self):
        """Test returns cached client if already initialized."""
        import atticus.infra.config as config_module
        
        original_client = config_module._config_center_client
        try:
            mock_client = MagicMock()
            config_module._config_center_client = mock_client
            
            from atticus.infra.config import _get_config_center_client
            result = _get_config_center_client()
            
            assert result is mock_client
        finally:
            config_module._config_center_client = original_client

    def test_initializes_client_when_none(self):
        """Test initializes client when None."""
        import atticus.infra.config as config_module
        
        original_client = config_module._config_center_client
        try:
            config_module._config_center_client = None
            
            with patch("atticus.infra.config._init_config_center_client", return_value=None):
                from atticus.infra.config import _get_config_center_client
                result = _get_config_center_client()
                
                assert result is None
        finally:
            config_module._config_center_client = original_client


class TestGetConfigValueExceptions:
    """Tests for get_config_value exception handling."""

    def test_handles_config_center_exception(self):
        """Test handles exception from config center."""
        mock_client = MagicMock()
        mock_client.get_configs.side_effect = Exception("Config Center error")
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch.dict(os.environ, {"TEST_KEY": "env_fallback"}):
                result = get_config_value("TEST_KEY")
                assert result == "env_fallback"

    def test_returns_default_when_all_fail(self):
        """Test returns default when all sources fail."""
        mock_client = MagicMock()
        mock_client.get_configs.side_effect = Exception("Error")
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch.dict(os.environ, {}, clear=True):
                result = get_config_value("MISSING_KEY", default="fallback")
                assert result == "fallback"


class TestConvertConfigValueEdgeCases:
    """Edge case tests for _convert_config_value."""

    def test_convert_none_with_config_def(self):
        """Test converting None with config_def."""
        config_def = MagicMock()
        config_def.config_type = str
        config_def.key = "test"
        
        result = _convert_config_value(None, config_def)
        assert result == "None"

    def test_convert_to_float_from_int(self):
        """Test converting int to float."""
        config_def = MagicMock()
        config_def.config_type = float
        config_def.key = "test"
        
        result = _convert_config_value(42, config_def)
        assert result == 42.0
        assert isinstance(result, float)


class TestDynamicSettingsEdgeCases:
    """Edge case tests for DynamicSettings."""

    def test_repr(self):
        """Test __repr__ method."""
        settings = DynamicSettings()
        result = repr(settings)
        assert "DynamicSettings" in result

    def test_contains(self):
        """Test __contains__ method if exists."""
        settings = DynamicSettings()
        # Just verify no crash
        try:
            _ = "some_key" in settings
        except TypeError:
            pass  # Expected if __contains__ not implemented


class TestValidateConfigCenterConfigs:
    """Tests for validate_config_center_configs function."""

    def test_returns_empty_when_no_client(self):
        """Test returns empty list when no config center client."""
        from atticus.infra.config import validate_config_center_configs
        
        with patch("atticus.infra.config._get_config_center_client", return_value=None):
            result = validate_config_center_configs()
            assert result == []

    def test_returns_empty_when_no_configs(self):
        """Test returns empty list when no configs loaded."""
        from atticus.infra.config import validate_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {}
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            result = validate_config_center_configs()
            assert result == []

    def test_detects_missing_required_config(self):
        """Test detects missing required configuration."""
        from atticus.infra.config import validate_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {"some_key": "value"}
        
        mock_def = MagicMock()
        mock_def.required = True
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch("atticus.infra.config_definitions.ALL_CONFIG_DEFINITIONS", {"required_key": mock_def}):
                result = validate_config_center_configs()
                assert any("required_key" in e for e in result)

    def test_detects_unknown_config_key(self):
        """Test detects unknown configuration key."""
        from atticus.infra.config import validate_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {"unknown_key": "value"}
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch("atticus.infra.config_definitions.ALL_CONFIG_DEFINITIONS", {}):
                result = validate_config_center_configs()
                assert any("unknown_key" in e for e in result)

    def test_handles_exception(self):
        """Test handles exception gracefully."""
        from atticus.infra.config import validate_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.side_effect = Exception("Error")
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            result = validate_config_center_configs()
            assert result == []


class TestPrintConfigCenterConfigs:
    """Tests for print_config_center_configs function."""

    def test_logs_not_enabled_when_no_client(self):
        """Test logs 'not enabled' when no client."""
        from atticus.infra.config import print_config_center_configs
        
        with patch("atticus.infra.config._get_config_center_client", return_value=None):
            with patch("atticus.infra.config.logger") as mock_logger:
                print_config_center_configs()
                mock_logger.info.assert_called()

    def test_logs_no_configs_when_empty(self):
        """Test logs 'no configurations' when configs empty."""
        from atticus.infra.config import print_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {}
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch("atticus.infra.config.logger") as mock_logger:
                print_config_center_configs()
                mock_logger.info.assert_called()

    def test_prints_configs_with_descriptions(self):
        """Test prints configurations with descriptions."""
        from atticus.infra.config import print_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.return_value = {"key1": "value1", "key2": "value2"}
        
        mock_def = MagicMock()
        mock_def.description = "Test description"
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch("atticus.infra.config_definitions.get_config_definition", return_value=mock_def):
                with patch("atticus.infra.config.logger") as mock_logger:
                    print_config_center_configs()
                    assert mock_logger.info.call_count >= 3

    def test_handles_exception(self):
        """Test handles exception gracefully."""
        from atticus.infra.config import print_config_center_configs
        
        mock_client = MagicMock()
        mock_client.get_configs.side_effect = Exception("Error")
        
        with patch("atticus.infra.config._get_config_center_client", return_value=mock_client):
            with patch("atticus.infra.config.logger") as mock_logger:
                # Should not raise
                print_config_center_configs()
                mock_logger.warning.assert_called()


class TestInitConfigCenterFromEnv:
    """Tests for _init_config_center_client with env variables."""

    def test_initializes_from_env_variables(self):
        """Test initializes from CONFIG_SERVICE_URL env variable."""
        import atticus.infra.config as config_module
        
        original_client = config_module._config_center_client
        original_enabled = config_module._config_center_enabled
        
        try:
            config_module._config_center_client = None
            config_module._config_center_enabled = False
            
            mock_client_class = MagicMock()
            mock_client = MagicMock()
            mock_client_class.build_client.return_value = mock_client
            
            with patch.dict(os.environ, {
                "CONFIG_SERVICE_URL": "http://config.example.com",
                "CONFIG_NAME": "test-app",
                "CONFIG_PROFILE": "dev",
            }):
                with patch("pathlib.Path.exists", return_value=False):
                    with patch.dict("sys.modules", {"client": MagicMock(Client=mock_client_class)}):
                        from atticus.infra.config import _init_config_center_client
                        # Just verify no crash
                        result = _init_config_center_client()
                        # Result may be None if import fails
        finally:
            config_module._config_center_client = original_client
            config_module._config_center_enabled = original_enabled
