"""Tests for SLS client."""

import json
from unittest.mock import MagicMock, patch

import pytest

from aliyun.log.logexception import LogException

from atticus.tools.logs.sls_client import SLSClient, _is_logstore_not_exist_error


class TestSLSClientInit:
    """Tests for SLSClient initialization."""

    def test_initialization_defaults(self):
        """Test initialization with defaults."""
        client = SLSClient()
        assert client._region is None
        assert client._logstore is None
        assert client._timeout_seconds == 30
        assert client._client is None

    def test_initialization_with_params(self):
        """Test initialization with parameters."""
        client = SLSClient(
            region="cn",
            logstore="my-logstore",
            timeout_seconds=60,
        )
        assert client._region == "cn"
        assert client._logstore == "my-logstore"
        assert client._timeout_seconds == 60


class TestGetRegionConfig:
    """Tests for _get_region_config method."""

    def test_raises_when_config_not_set(self):
        """Test raises RuntimeError when config not set."""
        mock_settings = MagicMock()
        mock_settings.sls_region_config = None
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            with pytest.raises(RuntimeError, match="SLS not configured"):
                client._get_region_config()

    def test_parses_json_string_config(self):
        """Test parses JSON string config."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = json.dumps(config)
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            region_key, region_config = client._get_region_config("cn")
            
            assert region_key == "cn"
            assert region_config["projectName"] == "test-project"

    def test_accepts_dict_config(self):
        """Test accepts dict config directly."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            region_key, region_config = client._get_region_config("cn")
            
            assert region_key == "cn"
            assert region_config["projectName"] == "test-project"

    def test_raises_for_unknown_region(self):
        """Test raises RuntimeError for unknown region."""
        config = {"cn": {"projectName": "test"}}
        mock_settings = MagicMock()
        mock_settings.sls_region_config = json.dumps(config)
        mock_settings.sls_default_region = None
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            with pytest.raises(RuntimeError, match="not found"):
                client._get_region_config("unknown")

    def test_uses_default_region(self):
        """Test uses default region when none specified."""
        config = {
            "cn": {"projectName": "cn-project"},
            "id": {"projectName": "id-project"},
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "id"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            region_key, region_config = client._get_region_config()
            
            assert region_key == "id"
            assert region_config["projectName"] == "id-project"

    def test_raises_for_invalid_json(self):
        """Test raises RuntimeError for invalid JSON."""
        mock_settings = MagicMock()
        mock_settings.sls_region_config = "invalid json"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            with pytest.raises(RuntimeError, match="Invalid"):
                client._get_region_config()

    def test_falls_back_to_cn_region(self):
        """Test falls back to 'cn' region when no default set."""
        config = {"cn": {"projectName": "cn-project"}}
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = None
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            region_key, region_config = client._get_region_config()
            
            assert region_key == "cn"


class TestCheckConfigured:
    """Tests for check_configured method."""

    def test_returns_false_when_config_missing(self):
        """Test returns False when config is missing."""
        mock_settings = MagicMock()
        mock_settings.sls_region_config = None
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            configured, msg = client.check_configured()
            
            assert configured is False
            assert "not configured" in msg.lower()

    def test_returns_true_when_configured(self):
        """Test returns True when configured."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            configured, msg = client.check_configured("cn")
            
            assert configured is True
            assert msg == ""


class TestGetLogstore:
    """Tests for _get_logstore method."""

    def test_returns_provided_logstore(self):
        """Test returns provided logstore."""
        client = SLSClient()
        result = client._get_logstore("my-logstore")
        assert result == "my-logstore"

    def test_returns_default_logstore(self):
        """Test returns default logstore when none provided."""
        client = SLSClient(logstore="default-store")
        result = client._get_logstore()
        assert result == "default-store"

    def test_raises_when_no_logstore(self):
        """Test raises when no logstore specified."""
        client = SLSClient()
        with pytest.raises(RuntimeError, match="logstore not specified"):
            client._get_logstore()


class TestQueryLogs:
    """Tests for query_logs method."""

    def test_query_logs_method_exists(self):
        """Test query_logs method exists."""
        client = SLSClient()
        assert hasattr(client, "query_logs")
        assert callable(client.query_logs)


class TestExecuteSQL:
    """Tests for execute_sql method."""

    def test_execute_sql_method_exists(self):
        """Test execute_sql method exists."""
        client = SLSClient()
        assert hasattr(client, "execute_sql")
        assert callable(client.execute_sql)


class TestSLSClientHelperMethods:
    """Tests for SLSClient helper methods."""

    def test_get_logstore_with_explicit_value(self):
        """Test _get_logstore with explicit value."""
        client = SLSClient(logstore="default-store")
        result = client._get_logstore("explicit-store")
        assert result == "explicit-store"

    def test_get_logstore_with_none_falls_to_default(self):
        """Test _get_logstore with None falls back to default."""
        client = SLSClient(logstore="default-store")
        result = client._get_logstore(None)
        assert result == "default-store"


class TestSLSClientRegionHandling:
    """Tests for region handling in SLSClient."""

    def test_client_tracks_region(self):
        """Test client tracks which region it was built for."""
        client = SLSClient(region="cn")
        assert client._region == "cn"
        assert client._client_region is None  # Not built yet

    def test_instance_region_attribute(self):
        """Test instance region attribute."""
        client = SLSClient(region="id")
        assert client._region == "id"

    def test_timeout_seconds_default(self):
        """Test default timeout is 30 seconds."""
        client = SLSClient()
        assert client._timeout_seconds == 30

    def test_custom_timeout_seconds(self):
        """Test custom timeout seconds."""
        client = SLSClient(timeout_seconds=120)
        assert client._timeout_seconds == 120


class TestSLSClientInvalidConfigType:
    """Tests for invalid config types."""

    def test_raises_on_invalid_config_type(self):
        """Test raises error on invalid config type (not string or dict)."""
        mock_settings = MagicMock()
        mock_settings.sls_region_config = 12345  # Invalid type
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            client = SLSClient()
            with pytest.raises(ValueError, match="Invalid config type"):
                client._get_region_config()


class TestSLSClientUsesInstanceRegion:
    """Tests for region fallback logic."""

    def test_uses_instance_region_when_no_arg(self):
        """Test uses instance region when none passed to method."""
        config = {
            "cn": {"projectName": "cn-project"},
            "us": {"projectName": "us-project"},
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            # Client created with 'us' region
            client = SLSClient(region="us")
            region_key, region_config = client._get_region_config()
            
            # Should use instance region 'us', not default 'cn'
            assert region_key == "us"
            assert region_config["projectName"] == "us-project"


class TestLogstoreNotExistHelper:
    """Tests for _is_logstore_not_exist_error."""

    def test_recognizes_log_exception(self):
        exc = LogException("LogStoreNotExist", "logstore x does not exist", "req")
        assert _is_logstore_not_exist_error(exc) is True

    def test_false_for_other_codes(self):
        exc = LogException("OtherCode", "msg", "req")
        assert _is_logstore_not_exist_error(exc) is False


class TestQueryLogsErrors:
    """Tests for query_logs error handling."""

    @pytest.mark.asyncio
    async def test_query_logs_returns_error_on_client_exception(self):
        """Test query_logs returns error dict when client throws exception."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"

        # Create mock client that raises on get_logs
        mock_log_client = MagicMock()
        mock_log_client.get_logs.side_effect = Exception("Connection failed")

        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient", return_value=mock_log_client):
                with patch("aliyun.log.GetLogsRequest"):
                    client = SLSClient(logstore="test-logstore")
                    result = await client.query_logs(
                        query="*",
                        from_time_ms=1704067200000,
                        to_time_ms=1704153600000,
                    )

                    assert result["ok"] is False
                    assert "error" in result

    @pytest.mark.asyncio
    async def test_query_logs_logstore_not_exist_uses_warning_not_exception(self):
        """LogStoreNotExist should not be logged at ERROR (no logger.exception)."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"

        mock_log_client = MagicMock()
        mock_log_client.get_logs.side_effect = LogException(
            "LogStoreNotExist",
            "logstore risk-automation does not exist",
            "req",
        )

        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient", return_value=mock_log_client):
                with patch("aliyun.log.GetLogsRequest"):
                    client = SLSClient(logstore="risk-automation")
                    with patch("atticus.tools.logs.sls_client.logger") as mock_logger:
                        result = await client.query_logs(
                            query="*",
                            from_time_ms=1704067200000,
                            to_time_ms=1704153600000,
                        )

        assert result["ok"] is False
        assert "LogStoreNotExist" in result["error"]
        mock_logger.warning.assert_called_once()
        mock_logger.exception.assert_not_called()


class TestExecuteSQLErrors:
    """Tests for execute_sql error handling."""

    @pytest.mark.asyncio
    async def test_execute_sql_returns_error_on_client_exception(self):
        """Test execute_sql returns error dict when client throws exception."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"

        # Create mock client that raises on get_logs
        mock_log_client = MagicMock()
        mock_log_client.get_logs.side_effect = Exception("Connection failed")

        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient", return_value=mock_log_client):
                with patch("aliyun.log.GetLogsRequest"):
                    client = SLSClient(logstore="test-logstore")
                    result = await client.execute_sql(
                        query="* | SELECT count(*)",
                        from_time_ms=1704067200000,
                        to_time_ms=1704153600000,
                    )

                    assert result["ok"] is False
                    assert "error" in result


class TestEnsureClientErrors:
    """Tests for _ensure_client error handling."""

    def test_ensure_client_raises_without_endpoint(self):
        """Test _ensure_client raises error when endpoint missing."""
        config = {
            "cn": {
                "projectName": "test-project",
                "accessId": "test-id",
                "accessKey": "test-key",
                # endpoint missing
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient"):
                client = SLSClient()
                with pytest.raises(RuntimeError, match="missing 'endpoint'"):
                    client._ensure_client()

    def test_ensure_client_raises_without_access_id(self):
        """Test _ensure_client raises error when accessId missing."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessKey": "test-key",
                # accessId missing
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient"):
                client = SLSClient()
                with pytest.raises(RuntimeError, match="missing 'accessId'"):
                    client._ensure_client()

    def test_ensure_client_raises_without_access_key(self):
        """Test _ensure_client raises error when accessKey missing."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                # accessKey missing
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient"):
                client = SLSClient()
                with pytest.raises(RuntimeError, match="missing 'accessKey'"):
                    client._ensure_client()

    def test_ensure_client_raises_without_project(self):
        """Test _ensure_client raises error when projectName missing."""
        config = {
            "cn": {
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
                # projectName missing
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient"):
                client = SLSClient()
                with pytest.raises(RuntimeError, match="missing 'projectName'"):
                    client._ensure_client()


class TestEnsureClientCaching:
    """Tests for _ensure_client caching behavior."""

    def test_ensure_client_caches_client(self):
        """Test _ensure_client caches the client for same region."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"
        
        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            mock_log_client = MagicMock()
            with patch("aliyun.log.LogClient", return_value=mock_log_client):
                client = SLSClient()
                
                # First call should create client
                c1, p1, r1 = client._ensure_client()
                assert c1 is mock_log_client
                
                # Second call should return cached client
                c2, p2, r2 = client._ensure_client()
                assert c2 is c1


class TestQueryLogsSuccess:
    """Tests for successful query_logs calls."""

    @pytest.mark.asyncio
    async def test_query_logs_success(self):
        """Test query_logs returns logs on success."""
        config = {
            "cn": {
                "projectName": "test-project",
                "endpoint": "cn-beijing.log.aliyuncs.com",
                "accessId": "test-id",
                "accessKey": "test-key",
            }
        }
        mock_settings = MagicMock()
        mock_settings.sls_region_config = config
        mock_settings.sls_default_region = "cn"

        # Create mock log response
        mock_log = MagicMock()
        mock_log.get_contents.return_value = [("content", "test log")]
        mock_log.get_time.return_value = 1704067200

        mock_response = MagicMock()
        mock_response.get_logs.return_value = [mock_log]
        mock_response.get_count.return_value = 1
        mock_response.is_completed.return_value = True

        mock_log_client = MagicMock()
        mock_log_client.get_logs.return_value = mock_response

        with patch("atticus.tools.logs.sls_client.dynamic_settings", mock_settings):
            with patch("aliyun.log.LogClient", return_value=mock_log_client):
                with patch("aliyun.log.GetLogsRequest"):
                    client = SLSClient(logstore="test-logstore")
                    result = await client.query_logs(
                        query="*",
                        from_time_ms=1704067200000,
                        to_time_ms=1704153600000,
                    )

                    assert result["ok"] is True
                    assert "logs" in result
                    assert len(result["logs"]) == 1
