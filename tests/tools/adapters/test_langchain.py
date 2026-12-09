"""Tests for atticus.tools.adapters.langchain."""

from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.adapters.langchain import to_langchain, to_langchain_list
from atticus.tools.base import ToolDef


class SampleInput(BaseModel):
    """Sample input schema for testing."""
    query: str = Field(description="Test query")
    limit: int = Field(default=10, description="Result limit")


async def sample_handler(query: str, limit: int = 10) -> str:
    """Sample async handler for testing."""
    return f"Query: {query}, Limit: {limit}"


class TestToLangchain:
    """Tests for to_langchain conversion."""

    def test_to_langchain_returns_structured_tool(self):
        """Test that to_langchain returns a StructuredTool."""
        tool_def = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        result = to_langchain(tool_def)

        assert isinstance(result, StructuredTool)
        assert result.name == "test_tool"
        assert result.description == "A test tool"
        assert result.args_schema == SampleInput

    def test_to_langchain_preserves_coroutine(self):
        """Test that the coroutine handler is preserved."""
        tool_def = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        result = to_langchain(tool_def)

        # The coroutine should be set
        assert result.coroutine is not None

    @pytest.mark.asyncio
    async def test_to_langchain_tool_invocable(self):
        """Test that the converted tool can be invoked."""
        tool_def = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        lc_tool = to_langchain(tool_def)

        # Use ainvoke for async tools
        result = await lc_tool.ainvoke({"query": "hello", "limit": 5})

        assert result == "Query: hello, Limit: 5"


class TestToLangchainList:
    """Tests for to_langchain_list conversion."""

    def test_to_langchain_list_empty(self):
        """Test converting empty list."""
        result = to_langchain_list([])
        assert result == []

    def test_to_langchain_list_multiple(self):
        """Test converting multiple ToolDefs."""
        tool_defs = [
            ToolDef(
                name=f"tool_{i}",
                description=f"Tool {i}",
                parameters=SampleInput,
                handler=sample_handler,
            )
            for i in range(3)
        ]

        result = to_langchain_list(tool_defs)

        assert len(result) == 3
        assert all(isinstance(t, StructuredTool) for t in result)
        assert [t.name for t in result] == ["tool_0", "tool_1", "tool_2"]
