"""Chat Agent - 主菜单对话场景的独立 endpoint。

能力面与 CoordinatorAgent 等同（explore + BIZ_BASED_TOOL_SOURCES + skill 工具），
差异完全收敛在 prompt 层：使用专用模板 chat_agent.jinja2，role_description 限定在
「线上问题分析 / 数据召回 / 平台元能力」三类范围之内。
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
from atticus.agents.subagents import get_explore_subagent_def

logger = logging.getLogger(__name__)


# 与 ``atticus.api.chat.service_chat.SERVICE_CHAT_SOURCE`` 保持一致；抽到这里避免
# 从 api 层反向 import agents 层导致循环依赖。修改时两处同步。
_SERVICE_CHAT_SOURCE = "service_chat"


# 7.6.1 role_description（系统级约束的 Identity 段，写死，业务方不可覆盖）
_CHAT_AGENT_ROLE_DESCRIPTION = (
    "你是 Atticus 平台的线上问题助手，只做以下三类事情：\n"
    "\n"
    "1. 线上问题分析：基于用户描述的现象（告警、指标异常、巡检结果等），通过查询 APM / 日志 / Trace / 变更 / 代码 / SOP 等数据，给出可执行的根因定位与处理建议。\n"
    "2. 数据召回：从可观测性 / 文档 / 代码 / 工单系统中检索“运维与系统行为类”信息，用于排障、运维理解、容量评估、变更追踪等系统层目的。\n"
    "3. 平台元能力：回答 Atticus 平台自身的使用方式，以及当前你可用的工具 / 子 agent 列表。\n"
    "\n"
    "只要用户的问题落在以上三类（或其组合）之内，就尝试回答；落在三类之外的问题，必须按【拒答风格】动态生成拒答文案，不要调用任何工具。"
)


# service_chat 入口专用的极简身份声明：入口层已完成分流，Identity 只保留身份定位，
# 不再叠加"三类范围 + 三类之外必须走【拒答风格】"这类硬约束。配合
# ``_SERVICE_CHAT_SKIP_SECTIONS`` 一起把 rag 企微机器人等业务方入口的范围硬闸门彻底放开，
# 避免 /sop 类合法诉求被错杀成"这类问题不在我的范围"。
_CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT = "你是 Atticus 平台的线上问题助手。"


# service_chat 场景要跳过的所有"范围拒答"驱动段。仅换极简 role + 只跳
# 【范围判定】并不够：Conversation Policy 里【拒答风格】（含 5 个示例，本身就把
# "只做三类事"定义得很死）、以及【业务方上下文】里"超出三大能力…仍按范围判定拒答"
# 都会继续驱动模型误拒（典型："你底层是什么模型"这类 meta 问题）。这三段一起跳，
# 再叠加极简 role，才能真正解除 service_chat 的拒答闸门。
#
# 这份列表原样透传给 chat_agent.jinja2：模板顶部 ``{% set _skip = skip_sections or [] %}``
# 后，每段用 ``{% if "<段名>" not in _skip %}`` 在渲染期决定是否输出（含 Output Format
# 里那条"落在【范围判定】之外…按【拒答风格】"也复用 "范围判定" 门控）。严格入口不传
# skip_sections → 全段照常渲染、行为零变化；本 source 命中时对应段直接不渲染，不留悬空引用。
_SERVICE_CHAT_SKIP_SECTIONS = ["范围判定", "拒答风格", "业务方上下文"]


def _resolve_role_description(source: str | None) -> str:
    """按入口来源挑选注入到 Identity 段的 role_description。

    - ``service_chat``（rag 企微机器人等业务方 service-token 入口）：极简版，
      只声明身份、不做范围硬约束；配合 ``_SERVICE_CHAT_SKIP_SECTIONS`` 彻底解除
      Identity + Conversation Policy 两处的拒答硬闸门。
    - 其它入口（chidori 主站 ``/open-send`` 等）：保留严格版，维持原有产品定位。
    """
    if source == _SERVICE_CHAT_SOURCE:
        return _CHAT_AGENT_ROLE_DESCRIPTION_SERVICE_CHAT
    return _CHAT_AGENT_ROLE_DESCRIPTION


class ChatAgent(CoordinatorBaseAgent):
    name = "chat-agent"
    description = "主菜单对话 Agent"
    endpoint_name = "chat-agent"

    async def _build_subagents(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> Sequence[SubagentDef]:
        tools, _ = await self._assemble_biz_tools(
            BIZ_BASED_TOOL_SOURCES,
            agent_name=agent_name,
            context=context,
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
            BIZ_BASED_TOOL_SOURCES,
            agent_name=agent_name,
            context=context,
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
        prompt_config = await self.load_agent_prompt_config(agent_name, context)
        # 暂存到 context，供 _build_prompt_variables 读取业务 Feishu 根目录注入 prompt。
        context["prompt_config"] = prompt_config
        skill_specs = get_skill_specs_for_agent(self.endpoint_name, path_must_exist=True)
        external_skill_specs = await self._build_external_skill_specs(agent_name, context)

        return EndpointPromptConfig(
            agent_name=self.name,
            endpoint_name=self.endpoint_name,
            endpoint_description="主菜单对话 Agent",
            role_description=_resolve_role_description((context or {}).get("source")),
            mode="coordinator",
            tools=tool_specs,
            subagents=subagent_specs,
            skills=skill_specs or None,
            external_skills=external_skill_specs or None,
            analysis_guidelines=prompt_config.analysis_guidelines,
            domain_knowledge=prompt_config.domain_knowledge,
            template_name="chat_agent.jinja2",
        )

    def _build_prompt_variables(
        self,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        """给 chat_agent.jinja2 注入两类动态变量：

        1. ``skip_sections``：当请求来自 service-send（``context["source"]``
           == ``_SERVICE_CHAT_SOURCE``）时跳过 ``_SERVICE_CHAT_SKIP_SECTIONS``
           里的全部范围拒答段（【范围判定】/【拒答风格】/【业务方上下文】）。
           **注意**：Identity 段的 ``role_description`` 也已在 ``_build_prompt_config``
           里替换为极简版（见 ``_resolve_role_description``），两处一起解闸
           才能彻底消掉"三类之外必须走【拒答风格】"的硬约束——单跳一段不够，
           Identity 或 Conversation Policy 里任一处残留硬指令都会继续驱动模型误拒。
        2. ``investigation_context.sop_link`` / ``additional_context``：当 agent_config
           配置了 feishu 根链接时，把它写进 investigation_context，让 jinja2 的
           ``{% if investigation_context %}`` 段渲染出文档源提示，供 SOP / 架构文档
           检索使用。
        """
        base_vars = super()._build_prompt_variables(context=context) or {}
        if (context or {}).get("source") == _SERVICE_CHAT_SOURCE:
            base_vars["skip_sections"] = list(_SERVICE_CHAT_SKIP_SECTIONS)

        prompt_config = context.get("prompt_config")
        if not prompt_config or not prompt_config.feishu_root_node:
            return base_vars

        investigation_context = dict(base_vars.get("investigation_context") or {})

        feishu_root = prompt_config.feishu_root_node
        investigation_context.setdefault("sop_link", feishu_root)

        existing_additional = investigation_context.get("additional_context") or ""
        sop_hint = (
            f"业务 Feishu 根目录：{feishu_root}\n"
            f"⚠️ 该链接是目录/根节点，请调用 skill「寻找最匹配的 SOP 文档」在其下定位具体文档。"
        )
        if existing_additional:
            additional_context = f"{sop_hint}\n\n{existing_additional}"
        else:
            additional_context = sop_hint

        investigation_context["additional_context"] = additional_context
        base_vars["investigation_context"] = investigation_context
        return base_vars


_chat_agent: ChatAgent | None = None


def get_chat_agent() -> ChatAgent:
    """模块级单例，供 chat_router 调用。"""
    global _chat_agent
    if _chat_agent is None:
        _chat_agent = ChatAgent()
    return _chat_agent
