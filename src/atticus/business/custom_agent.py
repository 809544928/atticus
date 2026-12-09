from __future__ import annotations

import logging
from typing import Optional, Any

from atticus.business.parsers import MCPServerConfig, normalize_mcp_server_configs

logger = logging.getLogger(__name__)


def load_mcp_tools_safe(mcp_servers: list[MCPServerConfig], context: str) -> list:
    if not mcp_servers:
        return []
    try:
        from atticus.tools.mcp_client import load_tools_from_mcp_servers
        return load_tools_from_mcp_servers(mcp_servers)
    except ImportError:
        logger.warning(
            f"MCP client not available, skipping MCP tools for {context}. "
            "Install MCP client support to use MCP servers."
        )
        return []
    except Exception as e:
        logger.error(f"Failed to load MCP tools for {context}: {e}")
        return []


def build_metrics_tools(data_sources: list[dict]) -> list:
    from atticus.tools.custom_metrics.tools import generate_metrics_tools
    return generate_metrics_tools(data_sources=data_sources)


def normalize_business_mcp_servers(raw: list) -> list[MCPServerConfig]:
    return normalize_mcp_server_configs(raw)


def build_custom_analysis_subagents(
        metrics_sources: list[dict],
        mcp_servers: list[Any],
        prompt: Optional[str],
        *,
        fast: bool = False,
) -> list[dict]:
    if not (metrics_sources or mcp_servers or prompt):
        return []

    from atticus.agents.subagents.custom_analysis_agent import (
        build_subagent_def as build_custom_subagent_def,
    )

    mcp_configs = normalize_mcp_server_configs(mcp_servers)
    from atticus.infra.builtin_mcp import filter_builtin_mcp_configs
    mcp_configs = filter_builtin_mcp_configs(mcp_configs)
    metrics_tools = build_metrics_tools(metrics_sources)
    mcp_tools = load_mcp_tools_safe(mcp_configs, "custom_analysis")
    from atticus.tools.feishu_mcp import feishu_tools
    from atticus.tools.time_range import get_time_tools

    # Always include deterministic time tools so agents never guess "now"/ranges.
    tools = list(get_time_tools()) + list(metrics_tools) + list(mcp_tools) + list(feishu_tools)
    # Build SubagentDef with empty tools, then override with langchain tools
    # (Some tools like MCP tools don't have ToolDef versions)
    subagent_def = build_custom_subagent_def(
        tool_defs=[],  # Empty, we'll override with langchain tools
        prompt=prompt,
        has_metrics_sources=bool(metrics_sources),
        # 必须用 mcp_tools 判定：load_tools_from_mcp_servers 会跳过 disabled_by_dedup 的
        # MCP，若仍用 mcp_configs 判定，subagent 的 system prompt 会提示"你有 MCP
        # 工具"，但实际 tools 列表里没有，会诱发 LLM 幻觉调用不存在的 MCP。
        has_mcp_servers=bool(mcp_tools),
        fast=fast,
    )
    subagent_dict = subagent_def.to_deepagents_dict()
    subagent_dict["tools"] = tools  # Override with actual langchain tools
    return [subagent_dict]
