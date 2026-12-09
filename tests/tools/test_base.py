"""Tests for atticus.tools.base foundation types."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, Field

from atticus.tools.base import MCPServerDef, ToolDef


class SampleInput(BaseModel):
    """Sample input schema for testing."""

    query: str = Field(description="Test query")
    limit: int = Field(default=10, description="Result limit")


async def sample_handler(query: str, limit: int = 10) -> str:
    """Sample async handler for testing."""
    return f"Query: {query}, Limit: {limit}"


class TestToolDef:
    """Tests for ToolDef dataclass."""

    def test_tool_def_creation(self):
        """Test basic ToolDef creation."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        assert tool.name == "test_tool"
        assert tool.description == "A test tool"
        assert tool.parameters == SampleInput
        assert tool.handler == sample_handler
        assert tool.sync_handler is not None
        assert tool.metadata == {}

    def test_tool_def_with_metadata(self):
        """Test ToolDef.with_metadata() returns new instance."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        tool_with_meta = tool.with_metadata(foo="bar", baz=123)

        # Original should be unchanged
        assert tool.metadata == {}

        # New instance should have metadata
        assert tool_with_meta.metadata == {"foo": "bar", "baz": 123}
        assert tool_with_meta.name == tool.name

    def test_tool_def_empty_name_raises(self):
        """Test that empty name raises ValueError."""
        with pytest.raises(ValueError, match="name cannot be empty"):
            ToolDef(
                name="",
                description="A test tool",
                parameters=SampleInput,
                handler=sample_handler,
            )

    def test_tool_def_empty_description_raises(self):
        """Test that empty description raises ValueError."""
        with pytest.raises(ValueError, match="description cannot be empty"):
            ToolDef(
                name="test_tool",
                description="",
                parameters=SampleInput,
                handler=sample_handler,
            )

    def test_default_sync_handler_raises(self):
        """Test that default sync handler raises NotImplementedError."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )

        with pytest.raises(NotImplementedError):
            tool.sync_handler(query="test")

    def test_default_concurrency_hint_is_empty(self):
        """Test concurrency_hint defaults to empty string."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )
        assert tool.concurrency_hint == ""

    def test_concurrency_hint_can_be_set(self):
        """Test concurrency_hint can be set."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
            concurrency_hint="read-only, safe to parallelize",
        )
        assert tool.concurrency_hint == "read-only, safe to parallelize"

    def test_default_requires_confirmation_is_false(self):
        """Test requires_confirmation defaults to False."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )
        assert tool.requires_confirmation is False

    def test_requires_confirmation_can_be_set(self):
        """Test requires_confirmation can be set."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
            requires_confirmation=True,
            confirmation_message="This will execute a dangerous action",
        )
        assert tool.requires_confirmation is True
        assert tool.confirmation_message == "This will execute a dangerous action"

    def test_default_max_result_size(self):
        """Test max_result_size defaults to 50000."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
        )
        assert tool.max_result_size == 50_000

    def test_max_result_size_can_be_zero_for_unlimited(self):
        """Test max_result_size=0 means unlimited."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
            max_result_size=0,
        )
        assert tool.max_result_size == 0

    def test_with_metadata_preserves_new_fields(self):
        """Test with_metadata preserves the new fields."""
        tool = ToolDef(
            name="test_tool",
            description="A test tool",
            parameters=SampleInput,
            handler=sample_handler,
            concurrency_hint="read-only",
            requires_confirmation=True,
            confirmation_message="Confirm this",
            max_result_size=10000,
        )
        new_tool = tool.with_metadata(custom_key="custom_value")

        assert new_tool.concurrency_hint == "read-only"
        assert new_tool.requires_confirmation is True
        assert new_tool.confirmation_message == "Confirm this"
        assert new_tool.max_result_size == 10000
        assert new_tool.metadata["custom_key"] == "custom_value"


class TestMCPServerDef:
    """Tests for MCPServerDef dataclass."""

    def test_mcp_server_def_stdio(self):
        """Test MCPServerDef with stdio transport."""
        server = MCPServerDef(
            name="test_server",
            transport="stdio",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-memory"],
        )

        assert server.name == "test_server"
        assert server.transport == "stdio"
        assert server.command == "npx"
        assert server.args == ["-y", "@modelcontextprotocol/server-memory"]

    def test_mcp_server_def_http(self):
        """Test MCPServerDef with http transport."""
        server = MCPServerDef(
            name="test_server",
            transport="http",
            url="http://localhost:8080/mcp",
        )

        assert server.name == "test_server"
        assert server.transport == "http"
        assert server.url == "http://localhost:8080/mcp"

    def test_mcp_server_def_streamable_http(self):
        """Test MCPServerDef with streamable-http transport."""
        server = MCPServerDef(
            name="test_server",
            transport="streamable-http",
            url="http://localhost:8080/mcp",
        )

        assert server.transport == "streamable-http"

    def test_mcp_server_def_stdio_requires_command(self):
        """Test that stdio transport requires command."""
        with pytest.raises(ValueError, match="requires 'command'"):
            MCPServerDef(
                name="test_server",
                transport="stdio",
            )

    def test_mcp_server_def_http_requires_url(self):
        """Test that http transport requires url."""
        with pytest.raises(ValueError, match="requires 'url'"):
            MCPServerDef(
                name="test_server",
                transport="http",
            )

    def test_mcp_server_def_empty_name_raises(self):
        """Test that empty name raises ValueError."""
        with pytest.raises(ValueError, match="name cannot be empty"):
            MCPServerDef(
                name="",
                transport="stdio",
                command="npx",
            )

    def test_to_mcp_client_config_stdio(self):
        """Test to_mcp_client_config for stdio transport."""
        server = MCPServerDef(
            name="test_server",
            transport="stdio",
            command="npx",
            args=["-y", "server"],
            env={"FOO": "bar"},
        )

        config = server.to_mcp_client_config()

        assert config == {
            "transport": "stdio",
            "command": "npx",
            "args": ["-y", "server"],
            "env": {"FOO": "bar"},
        }

    def test_to_mcp_client_config_http(self):
        """Test to_mcp_client_config for http transport."""
        server = MCPServerDef(
            name="test_server",
            transport="http",
            url="http://localhost:8080/mcp",
        )

        config = server.to_mcp_client_config()

        assert config == {
            "transport": "http",
            "url": "http://localhost:8080/mcp",
        }
