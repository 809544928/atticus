"""Tests for atticus.agents.base foundation types."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, Field

from atticus.agents.core.base import SubagentDef
from atticus.tools.base import ToolDef


class SampleInput(BaseModel):
    """Sample input schema for testing."""
    query: str = Field(description="Test query")


async def sample_handler(query: str) -> str:
    """Sample async handler for testing."""
    return f"Result: {query}"


def create_sample_tool(name: str = "test_tool") -> ToolDef:
    """Create a sample ToolDef for testing."""
    return ToolDef(
        name=name,
        description=f"A {name} tool",
        parameters=SampleInput,
        handler=sample_handler,
    )


class TestSubagentDef:
    """Tests for SubagentDef dataclass."""

    def test_subagent_def_creation(self):
        """Test basic SubagentDef creation."""
        tools = [create_sample_tool("tool1"), create_sample_tool("tool2")]

        subagent = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
            tools=tools,
        )

        assert subagent.name == "test_agent"
        assert subagent.description == "A test agent"
        assert subagent.system_prompt == "You are a test agent."
        assert len(subagent.tools) == 2
        assert subagent.model is None
        assert subagent.metadata == {}

    def test_subagent_def_empty_name_raises(self):
        """Test that empty name raises ValueError."""
        with pytest.raises(ValueError, match="name cannot be empty"):
            SubagentDef(
                name="",
                description="A test agent",
                system_prompt="You are a test agent.",
            )

    def test_subagent_def_empty_description_raises(self):
        """Test that empty description raises ValueError."""
        with pytest.raises(ValueError, match="description cannot be empty"):
            SubagentDef(
                name="test_agent",
                description="",
                system_prompt="You are a test agent.",
            )

    def test_subagent_def_empty_prompt_raises(self):
        """Test that empty system_prompt raises ValueError."""
        with pytest.raises(ValueError, match="system_prompt cannot be empty"):
            SubagentDef(
                name="test_agent",
                description="A test agent",
                system_prompt="",
            )

    def test_with_tools(self):
        """Test with_tools returns new instance."""
        original = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
            tools=[create_sample_tool("original")],
        )

        new_tools = [create_sample_tool("new1"), create_sample_tool("new2")]
        updated = original.with_tools(new_tools)

        # Original unchanged
        assert len(original.tools) == 1
        assert original.tools[0].name == "original"

        # New instance has new tools
        assert len(updated.tools) == 2
        assert updated.tools[0].name == "new1"
        assert updated.name == original.name

    def test_with_model(self):
        """Test with_model returns new instance."""
        original = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
        )

        mock_model = MagicMock()
        updated = original.with_model(mock_model)

        # Original unchanged
        assert original.model is None

        # New instance has model
        assert updated.model is mock_model
        assert updated.name == original.name

    def test_with_metadata(self):
        """Test with_metadata returns new instance."""
        original = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
            metadata={"existing": "value"},
        )

        updated = original.with_metadata(new_key="new_value")

        # Original unchanged
        assert original.metadata == {"existing": "value"}

        # New instance has merged metadata
        assert updated.metadata == {"existing": "value", "new_key": "new_value"}

    def test_to_deepagents_dict(self):
        """Test conversion to DeepAgents dict format."""
        tools = [create_sample_tool("tool1"), create_sample_tool("tool2")]

        subagent = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
            tools=tools,
        )

        result = subagent.to_deepagents_dict()

        assert result["name"] == "test_agent"
        assert result["description"] == "A test agent"
        assert result["system_prompt"] == "You are a test agent."
        assert len(result["tools"]) == 2
        # Should be converted to StructuredTool
        assert all(hasattr(t, "name") for t in result["tools"])
        assert "model" not in result  # No model set

    def test_to_deepagents_dict_with_model(self):
        """Test conversion to DeepAgents dict format with model."""
        mock_model = MagicMock()

        subagent = SubagentDef(
            name="test_agent",
            description="A test agent",
            system_prompt="You are a test agent.",
            model=mock_model,
        )

        result = subagent.to_deepagents_dict()

        assert result["model"] is mock_model
