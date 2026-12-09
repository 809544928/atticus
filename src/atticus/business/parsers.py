from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

# 校验状态（与 mcp_verify_service 保持一致）
STATUS_PENDING = "pending"
STATUS_VERIFYING = "verifying"
STATUS_VERIFIED_NO_DUPLICATE = "verified_no_duplicate"
STATUS_DISABLED_BY_DEDUP = "disabled_by_dedup"
STATUS_VERIFY_FAILED = "verify_failed"

VERIFICATION_STATUSES: tuple[str, ...] = (
    STATUS_PENDING,
    STATUS_VERIFYING,
    STATUS_VERIFIED_NO_DUPLICATE,
    STATUS_DISABLED_BY_DEDUP,
    STATUS_VERIFY_FAILED,
)


@dataclass
class MCPServerConfig:
    """Configuration for an MCP server."""
    name: str
    type: str  # e.g., "sse", "streamableHttp", "stdio"
    url: Optional[str] = None  # For SSE type
    command: Optional[str] = None  # For stdio type
    args: list[str] = field(default_factory=list)  # For stdio type
    env: dict[str, str] = field(default_factory=dict)  # Environment variables
    headers: dict[str, str] = field(default_factory=dict)  # HTTP/SSE auth headers

    # ── LLM 去重校验相关（由后台异步任务写入；运行期只读）────────────────
    verification_status: Optional[str] = None
    verified_at: Optional[datetime] = None
    disabled_reason: Optional[str] = None
    tool_classifications: Optional[list[dict[str, Any]]] = None
    llm_verdict: Optional[str] = None
    verify_error: Optional[str] = None


def parse_mcp_server_config(data: dict) -> MCPServerConfig:
    return MCPServerConfig(
        name=data.get("name", ""),
        type=data.get("type", "sse"),
        url=data.get("url"),
        command=data.get("command"),
        args=data.get("args") or [],
        env=data.get("env") or {},
        headers=data.get("headers") or {},
        verification_status=data.get("verification_status"),
        verified_at=data.get("verified_at"),
        disabled_reason=data.get("disabled_reason"),
        tool_classifications=data.get("tool_classifications"),
        llm_verdict=data.get("llm_verdict"),
        verify_error=data.get("verify_error"),
    )


def parse_mcp_servers(raw: list[Any]) -> list[MCPServerConfig]:
    configs: list[MCPServerConfig] = []
    for item in raw:
        if isinstance(item, MCPServerConfig):
            configs.append(item)
            continue
        if isinstance(item, dict):
            configs.append(parse_mcp_server_config(item))
            continue
    return [c for c in configs if c.name]


def normalize_mcp_server_configs(raw: list[Any]) -> list[MCPServerConfig]:
    """Normalize MCP server configs from Mongo into MCPServerConfig objects."""
    configs: list[MCPServerConfig] = []
    for item in raw:
        if isinstance(item, dict) and "mcpServers" in item and isinstance(item.get("mcpServers"), dict):
            for name, cfg in item["mcpServers"].items():
                if isinstance(cfg, dict):
                    cfg = {**cfg, "name": cfg.get("name") or name}
                configs.extend(parse_mcp_servers([cfg]))
            continue
        configs.extend(parse_mcp_servers([item]))
    return [c for c in configs if c.name]
