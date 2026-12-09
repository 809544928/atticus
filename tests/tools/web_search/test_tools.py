"""Tests for web search tools."""

from unittest.mock import MagicMock, patch

import pytest

from atticus.tools.web_search.tools import (
    WebSearchInput,
    _create_tavily_search,
)


class TestWebSearchInput:
    """Tests for WebSearchInput schema."""

    def test_minimal_input(self):
        """Test creating input with required fields only."""
        input_data = WebSearchInput(query="test query")
        assert input_data.query == "test query"
        assert input_data.max_results == 5

    def test_full_input(self):
        """Test creating input with all fields."""
        input_data = WebSearchInput(
            query="kubernetes pod restart",
            max_results=10,
        )
        assert input_data.query == "kubernetes pod restart"
        assert input_data.max_results == 10


class TestCreateTavilySearch:
    """Tests for _create_tavily_search function."""

    def test_returns_none_when_no_api_key(self):
        """Test returns None when API key is not configured."""
        mock_settings = MagicMock()
        mock_settings.tavily_api_key = None
        
        with patch("atticus.tools.web_search.tools.dynamic_settings", mock_settings):
            result = _create_tavily_search()
            assert result is None

    def test_returns_none_when_empty_api_key(self):
        """Test returns None when API key is empty."""
        mock_settings = MagicMock()
        mock_settings.tavily_api_key = ""
        
        with patch("atticus.tools.web_search.tools.dynamic_settings", mock_settings):
            result = _create_tavily_search()
            assert result is None

    def test_creates_tool_when_api_key_configured(self):
        """Test creates tool when API key is configured."""
        mock_settings = MagicMock()
        mock_settings.tavily_api_key = "test-api-key"
        
        mock_tavily = MagicMock()
        mock_tavily.name = "tavily_search"
        
        with patch("atticus.tools.web_search.tools.dynamic_settings", mock_settings):
            with patch("atticus.tools.web_search.tools.TavilySearch", return_value=mock_tavily):
                result = _create_tavily_search()
                assert result is not None
                assert result.name == "web_search"

    def test_handles_tavily_error(self):
        """Test handles Tavily initialization error."""
        mock_settings = MagicMock()
        mock_settings.tavily_api_key = "test-api-key"
        
        with patch("atticus.tools.web_search.tools.dynamic_settings", mock_settings):
            with patch("atticus.tools.web_search.tools.TavilySearch", side_effect=Exception("Init error")):
                result = _create_tavily_search()
                assert result is None
