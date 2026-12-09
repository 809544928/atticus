from __future__ import annotations

from typing import Any, TYPE_CHECKING

from atticus.agents.prompt_template.renderer import build_subagent_system_prompt
from atticus.infra.llm import create_llm_for_agent

if TYPE_CHECKING:
    from atticus.agents.core.base import SubagentDef


def get_subagent_def(
        *,
        tools: list[Any] | None = None,
        model: Any | None = None,
) -> "SubagentDef":
    """获取 General-purpose 子智能体的 SubagentDef。

    Args:
        fast: 如果为 True，则尝试使用更便宜/更快的模型（当未显式传入 model 时）。
        tools: 复用父 Agent 的工具列表，用于渲染 prompt 和实际调用。
        model: 如提供，则直接作为子智能体模型使用；否则回退到默认子模型。
    """
    from atticus.agents.core.base import SubagentDef

    tools = tools or []
    system_prompt = build_subagent_system_prompt("general_purpose_subagent.jinja2", tools=tools)

    subagent = SubagentDef(
        name="general-purpose",
        description="通用调试与分析子智能体，用于综合推理和给出建议。",
        system_prompt=system_prompt,
        tools=tools,
        tool_summary="与协调器共享工具（飞书、搜索、APM、日志等），侧重综合推理与建议",
        use_cases="需要综合多源信息做推理、写结论或给出可执行建议时，委托本子智能体。",
    )

    if model is None:
        model = create_llm_for_agent(subagent.name)
    if model is not None:
        subagent = subagent.with_model(model)

    return subagent
