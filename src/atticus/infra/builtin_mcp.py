"""Built-in MCP registry and conflict detection.

Defines which MCP servers are shipped with the platform and provides
helpers to detect URL-level conflicts when users configure their own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BuiltinMCPDef:
    """Metadata for a platform built-in MCP server."""

    name: str  # MCP server name, e.g. "component-service"
    description: str
    url_base_path: str  # host+path used for conflict matching (no scheme/query)
    config_key: str  # key in dynamic_settings for the actual URL
    tools_loader: str  # dotted path to the get_xxx_tools() function


BUILTIN_MCP_REGISTRY: tuple[BuiltinMCPDef, ...] = (
    BuiltinMCPDef(
        name="component-service",
        description="CPU Profiling 分析 - 查询 CPU 火焰图、热点函数等",
        url_base_path="mcp.fintopia.tech/component-service",
        config_key="profiling_mcp_url",
        tools_loader="atticus.tools.profiling.get_profiling_tools",
    ),
)


def _resolve_loader(dotted_path: str) -> Callable[[], list] | None:
    """Import and return the callable at *dotted_path*, or None on failure."""
    try:
        module_path, func_name = dotted_path.rsplit(".", 1)
        import importlib
        module = importlib.import_module(module_path)
        return getattr(module, func_name, None)
    except Exception:
        return None


def is_builtin_mcp_available(defn: BuiltinMCPDef) -> bool:
    """Check whether a built-in MCP can serve its schema (has loadable tools).

    Leverages the per-MCP TTL cache, so repeated calls within the cache window
    are essentially free.
    """
    loader = _resolve_loader(defn.tools_loader)
    if loader is None:
        return False
    try:
        tools = loader()
        return bool(tools)
    except Exception:
        logger.debug("Schema check failed for built-in MCP '%s'", defn.name, exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def extract_url_base(url: str) -> str:
    """Extract ``host/path`` from a full URL, stripping scheme and query params.

    >>> extract_url_base("https://mcp.fintopia.tech/component-service?token=abc")
    'mcp.fintopia.tech/component-service'
    """
    if not url:
        return ""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    path = (parsed.path or "").rstrip("/")
    return f"{host}{path}" if host else ""


def get_builtin_mcp_url_bases() -> set[str]:
    """Return the set of all built-in MCP ``url_base_path`` values."""
    return {d.url_base_path for d in BUILTIN_MCP_REGISTRY}


def _extract_urls_from_dict(item: dict) -> list[str]:
    """Extract all MCP URLs from a single dict item (flat or nested format)."""
    urls: list[str] = []
    if "mcpServers" in item and isinstance(item.get("mcpServers"), dict):
        for _name, cfg in item["mcpServers"].items():
            if isinstance(cfg, dict) and cfg.get("url"):
                urls.append(cfg["url"])
    elif item.get("url"):
        urls.append(item["url"])
    return urls


def _item_conflicts_with_builtin(item: dict, builtin_bases: set[str]) -> bool:
    """Return True if any URL in *item* matches a built-in MCP url_base_path."""
    return any(
        extract_url_base(url) in builtin_bases
        for url in _extract_urls_from_dict(item)
    )


def check_builtin_mcp_conflict(mcp_servers: list[Any]) -> list[str]:
    """Check whether any user-supplied MCP configs conflict with built-in ones.

    Supports both flat list format and nested ``mcpServers`` dict format.
    Returns a list of conflicting built-in MCP **names** (empty if no conflict).
    """
    builtin_bases = {d.url_base_path: d.name for d in BUILTIN_MCP_REGISTRY}
    if not builtin_bases or not mcp_servers:
        return []

    conflicts: list[str] = []
    seen: set[str] = set()
    for item in mcp_servers:
        if not isinstance(item, dict):
            continue
        for url in _extract_urls_from_dict(item):
            base = extract_url_base(url)
            if base in builtin_bases and base not in seen:
                seen.add(base)
                conflicts.append(builtin_bases[base])
    return conflicts


def filter_builtin_mcp_dicts(mcp_servers: list[dict]) -> list[dict]:
    """Remove dict-format MCP entries that clash with built-in MCPs.

    Intended for API responses — operates on raw dicts from the DB.
    """
    builtin_bases = get_builtin_mcp_url_bases()
    if not builtin_bases or not mcp_servers:
        return mcp_servers
    return [
        item for item in mcp_servers
        if not isinstance(item, dict) or not _item_conflicts_with_builtin(item, builtin_bases)
    ]


def filter_builtin_mcp_configs(mcp_configs: list[Any]) -> list[Any]:
    """Remove MCP server configs whose URL matches a built-in MCP.

    Intended as a runtime safety-net in tool assembly / subagent building.
    Operates on ``MCPServerConfig`` objects (with ``.url`` attribute).
    """
    builtin_bases = get_builtin_mcp_url_bases()
    if not builtin_bases:
        return mcp_configs

    filtered: list[Any] = []
    for cfg in mcp_configs:
        url = getattr(cfg, "url", None) or ""
        base = extract_url_base(url)
        if base in builtin_bases:
            logger.warning(
                "Skipping user MCP '%s': URL matches built-in MCP (%s)",
                getattr(cfg, "name", "?"),
                base,
            )
            continue
        filtered.append(cfg)
    return filtered
