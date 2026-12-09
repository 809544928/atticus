"""Tests for custom analysis agent."""

from atticus.agents.subagents.custom_analysis_agent import (
    DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT,
    CUSTOM_ANALYSIS_SUBAGENT_CONFIG,
    build_custom_analysis_system_prompt,
)


class TestDefaultSystemPrompt:
    """Tests for DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT."""

    def test_prompt_contains_role(self):
        """Test prompt contains role description."""
        assert "Custom Analysis" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT

    def test_prompt_contains_core_rules(self):
        """Test prompt contains core rules."""
        assert "CRITICAL" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT
        assert "Round 1" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT

    def test_prompt_contains_output_format(self):
        """Test prompt contains output format."""
        assert "结论" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT
        assert "证据" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT
        assert "置信度" in DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT


class TestCustomAnalysisSubagentConfig:
    """Tests for CUSTOM_ANALYSIS_SUBAGENT_CONFIG."""

    def test_config_has_required_keys(self):
        """Test config has required keys."""
        assert "name" in CUSTOM_ANALYSIS_SUBAGENT_CONFIG
        assert "description" in CUSTOM_ANALYSIS_SUBAGENT_CONFIG
        assert "system_prompt" in CUSTOM_ANALYSIS_SUBAGENT_CONFIG

    def test_config_name(self):
        """Test config name is correct."""
        assert CUSTOM_ANALYSIS_SUBAGENT_CONFIG["name"] == "custom_analysis"


class TestBuildCustomAnalysisSystemPrompt:
    """Tests for build_custom_analysis_system_prompt function."""

    def test_includes_default_prompt(self):
        """Test includes default prompt."""
        result = build_custom_analysis_system_prompt(
            None, has_metrics_sources=False, has_mcp_servers=False
        )
        assert DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT in result

    def test_includes_business_prompt(self):
        """Test includes business prompt when provided."""
        result = build_custom_analysis_system_prompt(
            "Custom business context",
            has_metrics_sources=False,
            has_mcp_servers=False,
        )
        assert "Custom business context" in result

    def test_includes_data_sources_section_when_has_metrics(self):
        """Test includes data sources section when has metrics_sources."""
        result = build_custom_analysis_system_prompt(
            None, has_metrics_sources=True, has_mcp_servers=False
        )
        assert "Data Sources" in result
        assert "list_metrics_sources" in result

    def test_includes_mcp_section_when_has_mcp(self):
        """Test includes MCP section when has mcp_servers."""
        result = build_custom_analysis_system_prompt(
            None, has_metrics_sources=False, has_mcp_servers=True
        )
        assert "MCP Tools" in result

    def test_includes_both_sections(self):
        """Test includes both sections when both are provided."""
        result = build_custom_analysis_system_prompt(
            None, has_metrics_sources=True, has_mcp_servers=True
        )
        assert "Data Sources" in result
        assert "MCP Tools" in result


