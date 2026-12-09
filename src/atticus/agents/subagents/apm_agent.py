"""APM Agent - Performance and SLA analysis subagent.

Responsibilities:
- Analyze root cause of performance degradation
- Analyze root cause of SLA violations
- Analyze root cause of traffic anomalies (sudden spikes or drops)

Tools:
- APM (Golden metrics & Runtime metrics)
- Logs
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from atticus.infra.llm import create_subagent_llm
from atticus.tools.apm import get_apm_tools

if TYPE_CHECKING:
    from atticus.agents.base import SubagentDef

# APM Agent system prompt
APM_SYSTEM_PROMPT = """You are an APM Analysis Agent. Complete diagnosis in 1-2 rounds.

## Rules
1. **Round 1**: Call ALL tools IN PARALLEL (one message, multiple calls)
2. **Round 2**: Analyze results → output conclusion
3. **app_name**: Use ONLY app_name(s) explicitly specified in task. NEVER infer service names from class names or error messages.
4. **Multi-service**: If task specifies multiple apps (e.g., app1 and app2), query each with its correct app_name in parallel.
5. **Scope**: Only apm_*/log_* tools. MCP tools → return "Requires custom_analysis"
6. **Time range**: Use `resolve_time_range` tool to convert time strings to epoch_ms. Never calculate epoch_ms yourself.
7. **Tool params**: For apm_*/log_* tools, time parameters MUST be `start_time_ms` and `end_time_ms`.

## Output Format
```
**结论**: [1句话]
**根因**: [原因] | 待定
**证据**: [指标: 基线→异常]
**置信度**: high|medium|low
```
"""

# Subagent configuration for deepagents
APM_SUBAGENT_CONFIG = {
    "name": "apm_analysis",
    "description": "APM Analysis - diagnose performance/SLA/traffic issues",
    "system_prompt": APM_SYSTEM_PROMPT,
}


def get_subagent_def(*, biz_config: Any | None = None, fast: bool = False) -> "SubagentDef":
    """Get APM subagent as a SubagentDef.

    Args:
        biz_config: Business config (unused - app_name now in tool input schema).
        fast: If True, use a faster/cheaper model for this subagent.

    Returns:
        SubagentDef instance for the APM agent.
    """
    from atticus.agents.base import SubagentDef
    from atticus.tools.apm import get_tool_defs

    # Get tool definitions (app_name is now a required param in each tool's input schema)
    tool_defs = get_tool_defs()

    # Create SubagentDef
    subagent = SubagentDef(
        name=APM_SUBAGENT_CONFIG["name"],
        description=APM_SUBAGENT_CONFIG["description"],
        system_prompt=APM_SYSTEM_PROMPT,
        tools=tool_defs,
    )

    # Add model if fast mode requested
    subagent_model = create_subagent_llm(fast=fast)
    if subagent_model is not None:
        subagent = subagent.with_model(subagent_model)

    return subagent
