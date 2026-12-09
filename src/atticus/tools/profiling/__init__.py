"""Profiling tools - loaded from component-service MCP Server with TTL cache."""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

_cache: list | None = None
_cache_ts: float = 0.0
_TTL = 300  # 5 minutes


def get_profiling_tools() -> list:
    """Return profiling StructuredTools, cached for *_TTL* seconds."""
    global _cache, _cache_ts

    if _cache is not None and (time.monotonic() - _cache_ts) < _TTL:
        return list(_cache)

    from atticus.business.custom_agent import load_mcp_tools_safe
    from atticus.business.parsers import MCPServerConfig
    from atticus.infra.config import dynamic_settings

    url = getattr(dynamic_settings, "profiling_mcp_url", "") or ""
    if not url:
        logger.debug("profiling_mcp_url not configured, skipping profiling tools")
        return []

    config = MCPServerConfig(name="component-service", type="streamable-http", url=url)
    tools = load_mcp_tools_safe([config], "profiling")

    if tools:
        _cache = tools
        _cache_ts = time.monotonic()
        logger.info("Cached %d profiling tool(s) (TTL=%ds)", len(tools), _TTL)

    return tools
