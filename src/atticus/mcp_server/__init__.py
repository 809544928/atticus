"""MCP server exposing Atticus tools (Feishu wiki, etc.) for Cursor / Claude.

Run with stdio (default) for Cursor:
    python -m atticus.mcp_server

Or with MCP CLI:
    uv run mcp run atticus.mcp_server:mcp

Requires env for Feishu: FEISHU_APP_ID, FEISHU_APP_SECRET (and optionally
FEISHU_BASE_URL, FEISHU_DEFAULT_PARENT_NODE).
"""

from atticus.mcp_server.server import create_mcp, main

# Expose for "mcp run atticus.mcp_server:mcp"
mcp = create_mcp()

__all__ = ["create_mcp", "main", "mcp"]