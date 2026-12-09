"""Tests for custom analysis subagent builder."""

from unittest.mock import MagicMock, patch

import pytest

from atticus.business.custom_agent import (
    load_mcp_tools_safe,
    build_metrics_tools,
    normalize_business_mcp_servers,
    build_custom_analysis_subagents,
)


class TestLoadMCPToolsSafe:
    """Tests for load_mcp_tools_safe function."""

    def test_returns_empty_list_when_no_servers(self):
        """Test returns empty list when no MCP servers."""
        result = load_mcp_tools_safe([], "test")
        assert result == []

    def test_returns_empty_list_when_none(self):
        """Test returns empty list when None."""
        result = load_mcp_tools_safe(None, "test")
        assert result == []


class TestBuildMetricsTools:
    """Tests for build_metrics_tools function."""

    def test_returns_list(self):
        """Test returns a list."""
        with patch("atticus.tools.custom_metrics.tools.generate_metrics_tools", return_value=[]):
            result = build_metrics_tools([])
            assert isinstance(result, list)


class TestNormalizeBusinessMCPServers:
    """Tests for normalize_business_mcp_servers function."""

    def test_returns_list(self):
        """Test returns a list."""
        result = normalize_business_mcp_servers([])
        assert isinstance(result, list)

    def test_normalizes_servers(self):
        """Test normalizes MCP server configs."""
        raw = [{"name": "test", "type": "sse", "url": "http://localhost"}]
        result = normalize_business_mcp_servers(raw)
        
        assert len(result) == 1
        assert result[0].name == "test"


class TestBuildCustomAnalysisSubagents:
    """Tests for build_custom_analysis_subagents function."""

    def test_returns_empty_when_no_config(self):
        """Test returns empty list when no config provided."""
        result = build_custom_analysis_subagents(
            metrics_sources=[],
            mcp_servers=[],
            prompt=None,
        )
        assert result == []

    def test_returns_subagent_with_prompt_only(self):
        """Test returns subagent when only prompt is provided."""
        result = build_custom_analysis_subagents(
            metrics_sources=[],
            mcp_servers=[],
            prompt="Custom prompt",
        )

        assert len(result) == 1
        assert result[0]["name"] == "custom_analysis"
        assert "tools" in result[0]

    def test_returns_subagent_with_metrics_sources(self):
        """Test returns subagent when metrics_sources provided."""
        with patch("atticus.tools.custom_metrics.tools.generate_metrics_tools", return_value=[]):
            result = build_custom_analysis_subagents(
                metrics_sources=[{"name": "test", "type": "prometheus"}],
                mcp_servers=[],
                prompt=None,
            )

            assert len(result) == 1
            assert result[0]["name"] == "custom_analysis"


class TestLoadMCPToolsSafeWithServers:
    """Tests for load_mcp_tools_safe with actual servers."""

    def test_handles_import_error(self):
        """Test handles ImportError gracefully."""
        with patch.dict("sys.modules", {"atticus.tools.mcp_client": None}):
            # Create mock MCP server
            mock_server = MagicMock()
            mock_server.name = "test"
            
            # This should not raise and return empty list
            result = load_mcp_tools_safe([mock_server], "test")
            assert result == []

    def test_handles_generic_exception(self):
        """Test handles generic exception gracefully."""
        mock_server = MagicMock()
        mock_server.name = "test"
        
        with patch("atticus.tools.mcp_client.load_tools_from_mcp_servers", 
                   side_effect=Exception("Connection error")):
            result = load_mcp_tools_safe([mock_server], "test")
            assert result == []


class TestBuildMetricsToolsWithSources:
    """Tests for build_metrics_tools with data sources."""

    def test_passes_data_sources_to_generator(self):
        """Test passes data_sources to generate_metrics_tools."""
        with patch("atticus.tools.custom_metrics.tools.generate_metrics_tools") as mock_gen:
            mock_gen.return_value = []
            
            data_sources = [{"name": "prometheus", "type": "prometheus"}]
            build_metrics_tools(data_sources)
            
            mock_gen.assert_called_once_with(data_sources=data_sources)


class TestNormalizeBusinessMCPServersEdgeCases:
    """Edge case tests for normalize_business_mcp_servers."""

    def test_handles_empty_list(self):
        """Test handles empty list."""
        result = normalize_business_mcp_servers([])
        assert result == []

    def test_handles_invalid_items(self):
        """Test handles invalid items gracefully."""
        # Invalid items should be filtered out
        result = normalize_business_mcp_servers([None, "invalid", 123])
        assert isinstance(result, list)
