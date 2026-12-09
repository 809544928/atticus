"""Tests for profiling tools module."""

from unittest.mock import MagicMock, patch

import pytest


class TestGetProfilingTools:
    """Tests for get_profiling_tools function."""

    def setup_method(self):
        """Reset module-level cache before each test."""
        import atticus.tools.profiling as mod
        mod._cache = None
        mod._cache_ts = 0.0

    @patch("atticus.infra.config.dynamic_settings")
    def test_returns_empty_when_url_not_configured(self, mock_settings):
        mock_settings.profiling_mcp_url = ""
        from atticus.tools.profiling import get_profiling_tools
        assert get_profiling_tools() == []

    @patch("atticus.infra.config.dynamic_settings")
    def test_returns_empty_when_url_is_none(self, mock_settings):
        mock_settings.profiling_mcp_url = None
        from atticus.tools.profiling import get_profiling_tools
        assert get_profiling_tools() == []

    @patch("atticus.business.custom_agent.load_mcp_tools_safe")
    @patch("atticus.infra.config.dynamic_settings")
    def test_calls_load_mcp_tools_safe_with_correct_config(self, mock_settings, mock_load):
        mock_settings.profiling_mcp_url = "https://example.com/profiling"
        mock_tool = MagicMock(name="prof_tool")
        mock_load.return_value = [mock_tool]

        from atticus.tools.profiling import get_profiling_tools
        result = get_profiling_tools()

        assert len(result) == 1
        mock_load.assert_called_once()
        args = mock_load.call_args
        server_config = args[0][0][0]
        assert server_config.name == "component-service"
        assert server_config.type == "streamable-http"
        assert server_config.url == "https://example.com/profiling"
        assert args[0][1] == "profiling"

    @patch("atticus.business.custom_agent.load_mcp_tools_safe")
    @patch("atticus.infra.config.dynamic_settings")
    def test_returns_empty_on_load_failure(self, mock_settings, mock_load):
        mock_settings.profiling_mcp_url = "https://example.com/profiling"
        mock_load.return_value = []

        from atticus.tools.profiling import get_profiling_tools
        result = get_profiling_tools()
        assert result == []

    @patch("atticus.business.custom_agent.load_mcp_tools_safe")
    @patch("atticus.infra.config.dynamic_settings")
    def test_cache_hit_skips_mcp_fetch(self, mock_settings, mock_load):
        mock_settings.profiling_mcp_url = "https://example.com/profiling"
        mock_tool = MagicMock(name="prof_tool")
        mock_load.return_value = [mock_tool]

        from atticus.tools.profiling import get_profiling_tools
        first = get_profiling_tools()
        second = get_profiling_tools()

        assert len(first) == 1
        assert len(second) == 1
        mock_load.assert_called_once()

    @patch("atticus.business.custom_agent.load_mcp_tools_safe")
    @patch("atticus.infra.config.dynamic_settings")
    def test_cache_expires_after_ttl(self, mock_settings, mock_load):
        import atticus.tools.profiling as mod

        mock_settings.profiling_mcp_url = "https://example.com/profiling"
        mock_tool = MagicMock(name="prof_tool")
        mock_load.return_value = [mock_tool]

        from atticus.tools.profiling import get_profiling_tools
        get_profiling_tools()

        # Simulate TTL expiry by backdating cache timestamp
        mod._cache_ts -= mod._TTL + 1
        get_profiling_tools()

        assert mock_load.call_count == 2

    @patch("atticus.business.custom_agent.load_mcp_tools_safe")
    @patch("atticus.infra.config.dynamic_settings")
    def test_cache_not_set_on_empty_result(self, mock_settings, mock_load):
        """Empty result should not populate cache, so next call retries."""
        mock_settings.profiling_mcp_url = "https://example.com/profiling"
        mock_load.return_value = []

        from atticus.tools.profiling import get_profiling_tools
        get_profiling_tools()
        get_profiling_tools()

        assert mock_load.call_count == 2
