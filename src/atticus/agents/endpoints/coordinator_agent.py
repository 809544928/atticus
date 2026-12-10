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
        # 第一步：查询当前 endpoint 可用且文件真实存在的 skill。
        # 这里拿到的是 SkillSpec 元数据列表，不会立即读取 skill 正文。
        skill_specs = get_skill_specs_for_agent(self.endpoint_name, path_must_exist=True)
        if skill_specs:
            # 第二步：把 SkillSpec 列表转换成「skill 名称 -> Markdown 路径」映射。
            skill_registry = build_skills_registry_dict(skill_specs)

            # 第三步：创建 get_skill_procedure 工具并注册到主 Agent。
            # 这里只创建工具，不读取文件；模型真正调用该工具时才会读取 skill 文件，
            # 并在读取成功后调用 skill_loader.py 中的 _render 处理正文。
            tools.append(make_get_skill_procedure_tool(skill_registry))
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
