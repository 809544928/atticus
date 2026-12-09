"""Tests for APM agent."""

from atticus.agents.subagents.apm_agent import (
    APM_SYSTEM_PROMPT,
)


class TestAPMSystemPrompt:
    """Tests for APM system prompt."""

    def test_prompt_contains_role_description(self):
        """Test prompt contains role description."""
        assert "APM" in APM_SYSTEM_PROMPT
        assert "Analysis" in APM_SYSTEM_PROMPT or "analysis" in APM_SYSTEM_PROMPT

    def test_prompt_contains_core_rules(self):
        """Test prompt contains core rules."""
        assert "Rules" in APM_SYSTEM_PROMPT
        assert "Round 1" in APM_SYSTEM_PROMPT

    def test_prompt_contains_tool_guidelines(self):
        """Test prompt contains tool guidelines."""
        assert "apm_" in APM_SYSTEM_PROMPT
        assert "resolve_time_range" in APM_SYSTEM_PROMPT

    def test_prompt_mentions_apm_tools(self):
        """Test prompt mentions APM tools."""
        assert "app_name" in APM_SYSTEM_PROMPT
        assert "resolve_time_range" in APM_SYSTEM_PROMPT

    def test_prompt_contains_termination_criteria(self):
        """Test prompt contains termination criteria."""
        assert "Termination" in APM_SYSTEM_PROMPT or "Complete" in APM_SYSTEM_PROMPT


