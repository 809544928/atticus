"""Foundation types for framework-agnostic tool definitions.

This module provides the base abstractions for defining tools that can be
converted to different framework formats (LangChain, Claude SDK, etc.).

Usage:
    from atticus.tools.base import ToolDef, MCPServerDef

    # Define a tool
    tool = ToolDef(
        name="my_tool",
        description="Does something useful",
        parameters=MyInputSchema,
        handler=my_async_handler,
    )

    # Convert to LangChain format
    from atticus.tools.adapters.langchain import to_langchain
    langchain_tool = to_langchain(tool)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Optional, Type

from pydantic import BaseModel


@dataclass
class ToolDef:
    """Framework-agnostic tool definition.

    This is the foundation abstraction for defining tools that can be
    converted to various framework formats (LangChain, Claude SDK, etc.).

    Attributes:
        name: Unique tool name (used by LLM to invoke).
        description: Description shown to LLM for tool selection.
        parameters: Pydantic model defining input schema.
        handler: Async function implementing tool logic.
        sync_handler: Optional sync function (for frameworks that need it).
        metadata: Optional metadata for framework-specific extensions.
    """

    name: str
    description: str
    parameters: Type[BaseModel]
    handler: Callable[..., Awaitable[str]]
    sync_handler: Optional[Callable[..., str]] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # Concurrency hint for model guidance (e.g., "read-only, safe to parallelize")
    concurrency_hint: str = ""
    # Whether this tool requires user confirmation before execution
    requires_confirmation: bool = False
    # Custom message shown to user when requesting confirmation
    confirmation_message: str = ""
    # Maximum result size in chars before truncation (0 = unlimited)
    max_result_size: int = 50_000

    def __post_init__(self) -> None:
        """Validate and set defaults."""
        if not self.name:
            raise ValueError("ToolDef.name cannot be empty")
        if not self.description:
            raise ValueError("ToolDef.description cannot be empty")
        # Create a default sync handler that raises if called
        if self.sync_handler is None:
            self.sync_handler = self._default_sync_handler

    def _default_sync_handler(self, **kwargs: Any) -> str:
        """Default sync handler that raises NotImplementedError."""
        raise NotImplementedError(
            f"Tool '{self.name}' does not support synchronous execution. "
            "Use the async handler instead."
        )

    def with_metadata(self, **kwargs: Any) -> "ToolDef":
        """Return a new ToolDef with additional metadata.

        This is useful for adding framework-specific extensions without
        modifying the original definition.
        """
        new_metadata = {**self.metadata, **kwargs}
        return ToolDef(
            name=self.name,
            description=self.description,
            parameters=self.parameters,
            handler=self.handler,
            sync_handler=self.sync_handler,
            metadata=new_metadata,
            concurrency_hint=self.concurrency_hint,
            requires_confirmation=self.requires_confirmation,
            confirmation_message=self.confirmation_message,
            max_result_size=self.max_result_size,
        )


@dataclass
class MCPServerDef:
    """Framework-agnostic MCP server configuration.

    This defines an MCP server that can be connected to provide tools.
    Supports stdio, http, and streamable-http transports.

    Attributes:
        name: Unique server name for identification.
        transport: Connection transport type.
        command: Command to run for stdio transport.
        args: Command arguments for stdio transport.
        env: Environment variables for stdio transport.
        url: URL for http/streamable-http transport.
    """

    name: str
    transport: Literal["stdio", "http", "streamable-http"]
    command: Optional[str] = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: Optional[str] = None

    def __post_init__(self) -> None:
        """Validate configuration based on transport type."""
        if not self.name:
            raise ValueError("MCPServerDef.name cannot be empty")

        if self.transport == "stdio":
            if not self.command:
                raise ValueError(
                    f"MCPServerDef '{self.name}' with stdio transport requires 'command'"
                )
        elif self.transport in ("http", "streamable-http"):
            if not self.url:
                raise ValueError(
                    f"MCPServerDef '{self.name}' with {self.transport} transport requires 'url'"
                )

    def to_mcp_client_config(self) -> dict[str, Any]:
        """Convert to format expected by MultiServerMCPClient.

        Returns:
            Dict config for langchain_mcp_adapters.client.MultiServerMCPClient
        """
        if self.transport == "stdio":
            return {
                "transport": "stdio",
                "command": self.command,
                "args": self.args,
                "env": self.env,
            }
        else:
            return {
                "transport": self.transport,
                "url": self.url,
            }
