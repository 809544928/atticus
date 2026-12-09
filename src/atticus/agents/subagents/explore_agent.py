"""Explore Debug Subagent.

Explore 子智能体：快速、只读的数据检索工人，不做分析/推理，只负责按要求取数并结构化返回。
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from atticus.agents.prompt_template.renderer import build_subagent_system_prompt
from atticus.infra.llm import create_llm_for_agent

if TYPE_CHECKING:
    from atticus.agents.core.base import SubagentDef


def get_subagent_def(
        *,
        tools: list[Any] | None = None,
) -> "SubagentDef":
    from atticus.agents.core.base import SubagentDef

    tools = tools or []
    system_prompt = build_subagent_system_prompt("explore_subagent.jinja2", tools=tools)

    subagent = SubagentDef(
        name="explore-subagent",
        description="Explore 子智能体：快速、只读的数据检索工人。",
        system_prompt=system_prompt,
        tools=tools,
        tool_summary="飞书 Wiki、网页搜索、时间解析等（由协调器按请求注入）",
        use_cases="需要从飞书或外网检索文档、解析时间范围并取数时，委托本子智能体；只返回结构化数据，不做分析。",
    )

    model = create_llm_for_agent(subagent.name)
    if model is not None:
        subagent = subagent.with_model(model)

    return subagent
