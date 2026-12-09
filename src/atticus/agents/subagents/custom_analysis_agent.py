from __future__ import annotations

from typing import TYPE_CHECKING, Any

from atticus.infra.llm import create_subagent_llm

if TYPE_CHECKING:
    from atticus.agents.core.base import SubagentDef
    from atticus.tools.base import ToolDef

DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT = """You are a Custom Analysis subagent. Execute data queries FAST.

## CRITICAL: Complete in 1-2 LLM rounds
- Round 1: Call ALL tools IN PARALLEL (don't wait)
- Round 2: Analyze and output
- NEVER make 3+ rounds

## Round 1: Call Tools (ALL IN PARALLEL)
In FIRST message, call these TOGETHER:
- `resolve_time_range` + `list_metrics_sources` (always)
- ALL MCP/datasource queries you need (don't wait for schema discovery)

If task mentions multiple queries → call them ALL in Round 1.

## Round 2: Output (CONCISE)
```
**结论**: [1句话]
**证据**: [指标: 值, 时间范围]
**置信度**: high|medium|low
```

Example: "订单量14:00-15:00下降30%（1000→700），与支付超时相关。置信度:high"


"""


def build_custom_analysis_system_prompt(
        business_prompt: str | None,
        *,
        has_metrics_sources: bool,
        has_mcp_servers: bool,
) -> str:
    """Build the system prompt for the custom analysis subagent."""
    sections: list[str] = [DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT]

    capability_rules: list[str] = []
    if has_metrics_sources:
        capability_rules.append(
            """## Data Sources
- Call `list_metrics_sources` + `resolve_time_range` in Round 1
- Use EXACT column names from SOP/docs (don't guess or "improve" names)
- If query fails, check column names AND query dialect first

### CRITICAL: Query Dialect by Engine Type
Check datasource `type` (and `dialect` field) from list_metrics_sources, then use the CORRECT dialect:

| type | dialect | key constraints |
|---|---|---|
| mysql | SQL | Standard SQL |
| clickhouse | ClickHouse SQL | toDateTime MUST have timezone; do NOT use date_trunc |
| hive | HiveQL | Use from_unixtime/unix_timestamp; do NOT use NOW()/DATE_FORMAT |
| lindorm | Lindorm SQL | No window functions (OVER), no CTE (WITH) |
| influxdb | InfluxQL (NOT SQL!) | No CASE WHEN/JOIN/subquery/date_trunc; GROUP BY only tag columns + time() |
| prometheus | PromQL | Time via time_from/time_to params |

NEVER assume all engines accept standard SQL. Always match dialect to engine type."""
        )
    if has_mcp_servers:
        capability_rules.append(
            """## MCP Tools
- Call MCP tools IN PARALLEL with other queries in Round 1
- **Time params**: Call `resolve_time_range` first, then check each MCP tool's schema to pick the right format:
  - `_ms` (milliseconds) → APM/log tools
  - `_s` (seconds) → some MCP tools
  - `_iso` (ISO 8601 with tz) → Prometheus time_from/time_to
  - `_utc` (UTC ISO 8601 with Z) → InfluxDB WHERE
  - `_local` (yyyy-MM-dd HH:mm:ss) → MySQL/Hive/Lindorm WHERE
  - `_clickhouse` (toDateTime with tz) → ClickHouse WHERE"""
        )

    # Feishu tools are always available for reading referenced documents
    capability_rules.append(
        """## Feishu Docs
- If SOP mentions reference doc → call `feishu_read_content` in Round 1"""
    )

    if capability_rules:
        sections.append("\n".join(capability_rules))

    if business_prompt:
        sections.append(
            "Business Context / Special Requirements:\n"
            f"{business_prompt}"
        )

    return "\n\n".join(sections)


CUSTOM_ANALYSIS_SUBAGENT_CONFIG = {
    "name": "custom_analysis",
    "description": "业务自定义分析 - 指标/数据源查询与分析",
    "system_prompt": DEFAULT_CUSTOM_ANALYSIS_SYSTEM_PROMPT,
}


def build_subagent_def(
        tool_defs: list["ToolDef"],
        prompt: str | None = None,
        *,
        has_metrics_sources: bool = False,
        has_mcp_servers: bool = False,
        fast: bool = False,
) -> "SubagentDef":
    """Build Custom Analysis subagent as a SubagentDef.

    Args:
        tool_defs: List of ToolDef instances for this subagent.
        prompt: Optional business-specific prompt to include.
        has_metrics_sources: Whether metrics sources are configured.
        has_mcp_servers: Whether MCP servers are configured.

    Returns:
        SubagentDef instance for the Custom Analysis agent.
    """
    from atticus.agents.core.base import SubagentDef

    subagent =  SubagentDef(
        name=CUSTOM_ANALYSIS_SUBAGENT_CONFIG["name"],
        description=CUSTOM_ANALYSIS_SUBAGENT_CONFIG["description"],
        system_prompt=build_custom_analysis_system_prompt(
            prompt,
            has_metrics_sources=has_metrics_sources,
            has_mcp_servers=has_mcp_servers,
        ),
        tools=tool_defs,
    )

    subagent_model = create_subagent_llm(fast=fast)
    if subagent_model is not None:
        subagent = subagent.with_model(subagent_model)

    return subagent
