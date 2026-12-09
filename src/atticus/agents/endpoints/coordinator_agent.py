"""Coordinator Agent - 通用场景的多子智能体 debug 协调器。

做通用场景的问题排查与定位。
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from atticus.agents.core.base import SubagentDef
from atticus.agents.core.coordinator_base import CoordinatorBaseAgent
from atticus.agents.prompt_template.config import EndpointPromptConfig, SubAgentSpec, ToolSpec
from atticus.agents.prompt_template.skill_loader import make_get_skill_procedure_tool
from atticus.agents.prompt_template.skills.registry import (
    build_skills_registry_dict,
    get_skill_specs_for_agent,
)
from atticus.agents.prompt_template.tool_assembly import BIZ_BASED_TOOL_SOURCES
from atticus.agents.subagents import (
    get_explore_subagent_def,
)

logger = logging.getLogger(__name__)


class CoordinatorAgent(CoordinatorBaseAgent):
    name = "coordinator-agent"
    description = "通用 debug Agent"
    endpoint_name = "common-debug"

    async def _build_subagents(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
    ) -> Sequence[SubagentDef]:
        tools, _ = await self._assemble_biz_tools(
            BIZ_BASED_TOOL_SOURCES, agent_name=agent_name, context=context,
        )

        explore = get_explore_subagent_def(tools=tools)

        subagents: list[SubagentDef] = [explore]

        return subagents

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
        role_description = (
            "你是一个 debug 分析工具，负责帮助排查和定位问题。\n"
            "组织下挂子智能体一起分析当前问题，并给出清晰、可执行的建议。"
        )

        prompt_config = await self.load_agent_prompt_config(agent_name, context)
        skill_specs = get_skill_specs_for_agent(self.endpoint_name, path_must_exist=True)
        external_skill_specs = await self._build_external_skill_specs(agent_name, context)

        return EndpointPromptConfig(
            agent_name=self.name,
            endpoint_name=self.endpoint_name,
            endpoint_description="通用 debug Agent",
            role_description=role_description,
            mode="coordinator",
            tools=tool_specs,
            subagents=subagent_specs,
            skills=skill_specs or None,
            external_skills=external_skill_specs or None,
            analysis_guidelines=prompt_config.analysis_guidelines,
            domain_knowledge=prompt_config.domain_knowledge
        )


_coordinator_agent: CoordinatorAgent | None = None


def get_coordinator_agent() -> CoordinatorAgent:
    """模块级单例，供路由层调用。"""
    global _coordinator_agent
    if _coordinator_agent is None:
        _coordinator_agent = CoordinatorAgent()
    return _coordinator_agent
