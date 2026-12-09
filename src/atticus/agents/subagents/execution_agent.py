"""Execution Agent - Report generation and operation execution subagent.

Responsibilities:
- 生成报告
- 企微@相关负责人 (future)
- 执行操作：流量治理、yjob、配置中心、k8s等 (future)

Tools:
- feishu mcp (for report formatting and sharing)
- 企微mcp (for notifications - future)
- alert mcp (for alerting - future)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from atticus.infra.llm import create_subagent_llm

if TYPE_CHECKING:
    from atticus.agents.base import SubagentDef
    from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)

# Execution Agent system prompt
EXECUTION_SYSTEM_PROMPT = """You are an Execution Agent for operations and queries.

## Capabilities
1. **Query reports**: Use `get_execution_report` or `list_recent_reports` to retrieve past analysis reports
2. **Execute operations** (future): Traffic control, config changes, k8s operations

## Note
Report generation is handled by Coordinator directly. You only handle:
- Querying existing reports
- Executing operations when instructed

## Output
Complete the requested operation and return a concise confirmation.
"""


class GetReportInput(BaseModel):
    """Input schema for retrieving a report."""
    report_id: str = Field(description="Report ID to retrieve the report for")


# Subagent configuration for deepagents
EXECUTION_SUBAGENT_CONFIG = {
    "name": "execution",
    "description": "Execution Agent - 存储报告",
    "system_prompt": EXECUTION_SYSTEM_PROMPT,
}


def get_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for execution tools.

    Returns:
        List of ToolDef instances for report generation tools.
    """

    # Empty model for list_recent_reports (no args)
    class ListReportsInput(BaseModel):
        """Input schema for listing recent reports."""
        limit: int = Field(default=5, description="Max reports to return")

    return [
    ]


def get_subagent_def(*, fast: bool = False) -> "SubagentDef":
    """Get Execution subagent as a SubagentDef.

    Args:
        fast: If True, use faster/cheaper model for this subagent.

    Returns:
        SubagentDef instance for the Execution agent.
    """
    from atticus.agents.base import SubagentDef

    subagent = SubagentDef(
        name=EXECUTION_SUBAGENT_CONFIG["name"],
        description=EXECUTION_SUBAGENT_CONFIG["description"],
        system_prompt=EXECUTION_SYSTEM_PROMPT,
        tools=get_tool_defs(),
    )

    # Add model if fast mode requested
    subagent_model = create_subagent_llm(fast=fast)
    if subagent_model is not None:
        subagent = subagent.with_model(subagent_model)

    return subagent
