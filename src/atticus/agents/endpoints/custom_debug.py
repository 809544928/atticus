"""Custom Debug Agent

- multi/coordinator 类型的 agent，负责调度多个子智能体。
- 支持从外部配置中注入一段自定义调试说明（如按业务/场景区分），
  这段说明会注入到统一模板的 analysis_guidelines 中。
- 目前内置两个子智能体：
  - Explore：偏探索式理解上下文、梳理问题现象。
  - General-purpose：偏通用推理与总结。

"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from atticus.agents.core.base import SubagentDef
from atticus.agents.core.coordinator_base import CoordinatorBaseAgent
from atticus.agents.prompt_template.config import (
    EndpointPromptConfig,
    SubAgentSpec,
    ToolSpec,
)
from atticus.agents.prompt_template.skill_loader import make_get_skill_procedure_tool
from atticus.agents.prompt_template.skills.registry import (
    build_skills_registry_dict,
    get_skill_specs_for_agent,
)
from atticus.agents.prompt_template.tool_assembly import BIZ_BASED_TOOL_SOURCES
from atticus.agents.subagents import get_explore_subagent_def

logger = logging.getLogger(__name__)


class CustomDebugAgent(CoordinatorBaseAgent):
    name = "custom-debug-agent"
    description = "业务自定义的debug Agent"
    endpoint_name = "custom-debug-agent"

    # ------------------------------------------------------------------
    # Subagent & tool 构造
    # ------------------------------------------------------------------

    async def _build_subagents(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
    ) -> Sequence[SubagentDef]:
        """挂两个固定子智能体：Explore 和 General-purpose。"""

        tools, _ = await self._assemble_biz_tools(
            BIZ_BASED_TOOL_SOURCES, agent_name=agent_name, context=context,
        )

        # Explore subagent
        explore = get_explore_subagent_def(tools=tools)

        # # General-purpose 子智能体：通用推理与总结
        # general = get_general_purpose_subagent_def(tools=tools, model=self._get_llm())

        return [explore]

    async def _build_coordinator_tools(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
    ) -> list[Any]:
        tools, _ = await self._assemble_biz_tools(
            BIZ_BASED_TOOL_SOURCES, agent_name=agent_name, context=context,
        )

        skill_specs = get_skill_specs_for_agent(self.endpoint_name, path_must_exist=True)
        if skill_specs:
            tools.append(make_get_skill_procedure_tool(build_skills_registry_dict(skill_specs)))
        external_skill_specs = await self._build_external_skill_specs(agent_name, context)
        self._maybe_append_external_skill_tool(tools, external_skill_specs)

        return tools

    async def _build_prompt_config(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
            tool_specs: list[ToolSpec],
            subagent_specs: list[SubAgentSpec],
    ) -> EndpointPromptConfig:
        # Load agent prompt config using the shared helper method
        prompt_config = await self.load_agent_prompt_config(agent_name, context)
        context["prompt_config"] = prompt_config

        skill_specs = get_skill_specs_for_agent(self.endpoint_name, path_must_exist=True)
        skills = skill_specs if skill_specs else None
        external_skill_specs = await self._build_external_skill_specs(agent_name, context)

        role_description = (
            "你是一个debug分析工具，负责帮助排查和定位问题。\n"
            "你可以参考 analysis_guidelines 中给出的调试提示，组织下挂子智能体"
            "（Explore / General-purpose）一起分析当前问题，并给出清晰、可执行的建议。"
        )

        return EndpointPromptConfig(
            agent_name=self.name,
            endpoint_name=self.endpoint_name,
            endpoint_description="业务定义分析debug Agent",
            role_description=role_description,
            mode="coordinator",
            tools=tool_specs,
            subagents=subagent_specs,
            skills=skills,
            external_skills=external_skill_specs or None,
            analysis_guidelines=prompt_config.analysis_guidelines,
            domain_knowledge=prompt_config.domain_knowledge,
        )

    def _build_prompt_variables(
            self,
            *,
            context: dict[str, Any],
    ) -> dict[str, Any] | None:
        """在 Investigation Context 中注入业务 Feishu SOP 根目录。"""
        base_vars = super()._build_prompt_variables(context=context) or {}

        prompt_config = context.get("prompt_config")
        if not prompt_config or not prompt_config.feishu_root_node:
            return base_vars

        investigation_context = dict(base_vars.get("investigation_context") or {})

        feishu_root = prompt_config.feishu_root_node
        investigation_context.setdefault("sop_link", feishu_root)

        existing_additional = investigation_context.get("additional_context") or ""
        sop_hint = (
            f"业务 SOP 根目录：{feishu_root}\n"
            f"⚠️ 该链接是目录/根节点，请调用 skill「寻找最匹配的 SOP 文档」在其下定位具体 SOP。"
        )
        if existing_additional:
            additional_context = f"{sop_hint}\n\n{existing_additional}"
        else:
            additional_context = sop_hint

        investigation_context["additional_context"] = additional_context
        base_vars["investigation_context"] = investigation_context
        return base_vars


_custom_debug_agent: CustomDebugAgent | None = None


def get_custom_debug_agent() -> CustomDebugAgent:
    """模块级单例，供路由层调用。"""
    global _custom_debug_agent
    if _custom_debug_agent is None:
        _custom_debug_agent = CustomDebugAgent()
    return _custom_debug_agent
