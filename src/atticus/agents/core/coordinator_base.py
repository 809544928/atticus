"""CoordinatorBaseAgent - abstract base for multi-subagent coordinators.

This extends BaseAgent with a common pattern for agents that:
- use the unified prompt template in coordinator mode, and
- orchestrate multiple SubagentDef subagents via deepagents.create_deep_agent().

Concrete coordinators (e.g. latency-root-cause) should:
- implement the abstract hooks to provide tools, subagents and prompt config
- optionally override _get_llm() / _build_prompt_variables() for per-endpoint behavior
"""

from __future__ import annotations

import logging
from abc import abstractmethod
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from deepagents import create_deep_agent

from atticus.agents.core.backend import create_agent_backend
from atticus.agents.core.base import SubagentDef
from atticus.agents.core.base_agent import BaseAgent
from atticus.agents.prompt_template.config import EndpointPromptConfig, SubAgentSpec, ToolSpec
from atticus.agents.prompt_template.renderer import build_system_prompt
from atticus.agents.prompt_template.tool_assembly import assemble_tools, tools_to_specs
from atticus.business.config import get_business_config
from atticus.infra.checkpointing import get_checkpointer
from atticus.infra.llm import create_llm_for_agent, create_llm_with_model

_SOP_HARNESS_SOURCE = "sop_harness"
_INSPECTION_HARNESS_SOURCE = "inspection_harness"
_AGENT_HARNESS_SOURCE = "agent_harness"

logger = logging.getLogger(__name__)


@dataclass
class AgentPromptConfig:
    """Agent prompt configuration loaded from business registry.

    Contains feishu_root_node, analysis_guidelines merged from business config.
    """

    feishu_root_node: Optional[str] = None
    analysis_guidelines: Optional[str] = None
    domain_knowledge: Optional[str] = None


class CoordinatorBaseAgent(BaseAgent):
    """Abstract base class for coordinator-style agents with subagents.

    Responsibilities:
    - define the common _get_graph() implementation for multi-subagent coordinators
    - render the unified prompt template with mode=\"coordinator\"
    - wire tools + subagents into deepagents.create_deep_agent()

    Subclasses provide three core hooks:
    - _build_subagents(): return SubagentDef list used for orchestration
    - _build_coordinator_tools(): return coordinator-level LangChain tools
    - _build_prompt_config(): return EndpointPromptConfig for build_system_prompt()
    """

    # All subclasses are coordinators by definition.
    mode: str = "coordinator"

    # ------------------------------------------------------------------
    # Abstract hooks for subclasses
    # ------------------------------------------------------------------

    @abstractmethod
    async def _build_subagents(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> Sequence[SubagentDef]:
        """Return the subagents to mount for this request."""

    @abstractmethod
    async def _build_coordinator_tools(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> list[Any]:
        """Return LangChain tools available to the coordinator itself."""

    @abstractmethod
    async def _build_prompt_config(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
        tool_specs: list[ToolSpec],
        subagent_specs: list[SubAgentSpec],
    ) -> EndpointPromptConfig:
        """Build EndpointPromptConfig for this coordinator.

        Subclasses should:
        - set mode=\"coordinator\"
        - populate agent_name / endpoint_name / endpoint_description / role_description
        - attach tool_specs and subagent_specs to tools / subagents fields
        - optionally enable events, analysis_guidelines, domain_knowledge, etc.
        """

    # ------------------------------------------------------------------
    # Optional hooks
    # ------------------------------------------------------------------

    def _get_llm(self) -> Any:
        """Return the LLM model for this coordinator.

        Default: use create_llm_for_agent(endpoint_name) so models can be
        configured via agent_llm_config. Subclasses may override for custom
        routing but should prefer the same helper to keep config centralized.
        """
        return create_llm_for_agent(self.get_name())

    def _build_subagent_specs(
        self,
        subagents: Sequence[SubagentDef],
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> list[SubAgentSpec]:
        """Build SubAgentSpec list for prompt from SubagentDef list.

        Passes through name, description, tool_summary, use_cases from each SubagentDef.
        """
        specs: list[SubAgentSpec] = []
        for s in subagents:
            specs.append(
                SubAgentSpec(
                    name=s.name,
                    description=s.description,
                    tool_summary=s.tool_summary,
                    use_cases=s.use_cases,
                )
            )
        return specs

    def _build_prompt_variables(
        self,
        *,
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        return dict(context or {})

    # ------------------------------------------------------------------
    # Tool assembly cache (per graph-build cycle)
    # ------------------------------------------------------------------

    async def _assemble_biz_tools(
        self,
        tool_sources: Sequence[Any],
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> tuple[list[Any], list[ToolSpec]]:
        """在一次构图周期内复用 ``assemble_tools`` 的结果。

        - ``_build_subagents`` 与 ``_build_coordinator_tools`` 通常使用同一组
          ``tool_sources``，若各自调用 ``assemble_tools``，会并发握手 MCP server
          两次。某些 streamable-http MCP server 不支持短时间内的二次 session，
          第二次会以 TaskGroup 异常失败，导致 coordinator 主 agent 拿不到 MCP 工具。
        - 缓存绑定在 ``context`` 字典上（同一次 ``_get_graph`` 调用共享），跨请求
          不会复用，无需 TTL 失效逻辑。
        - 返回的列表是副本，调用方可安全 ``append`` 自己的工具（如 skill tool）
          而不污染缓存。
        """
        cache: dict[tuple[str, ...], tuple[list[Any], list[ToolSpec]]] = context.setdefault(
            "_assembled_tools_cache", {}
        )
        key = tuple(str(s) for s in tool_sources)
        if key not in cache:
            cache[key] = await assemble_tools(
                list(tool_sources),
                agent_name=agent_name,
                session_dir=context.get("_session_artifacts_dir"),
            )
        cached_tools, cached_specs = cache[key]
        return list(cached_tools), list(cached_specs)

    # ------------------------------------------------------------------
    # External skill 装配（设计 §6.7 ─ 与内置 skill 对称的 5 行复用 helper）
    # ------------------------------------------------------------------

    @staticmethod
    async def _build_external_skill_specs(
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> list[Any]:
        """从 ``BusinessConfig.external_skills`` 反查版本表，得到运行期 spec 列表。

        缓存到 ``context["_external_skill_specs"]``，``_build_coordinator_tools`` 与
        ``_build_prompt_config`` 共享同一份结果（避免一次 endpoint 装配重复查库 2 次）。
        """
        cached = context.get("_external_skill_specs")
        if cached is not None:
            return list(cached)

        from atticus.agents.external_skills import get_external_skill_specs_for_agent

        biz_config = await get_business_config(agent_name) if agent_name else None
        specs = await get_external_skill_specs_for_agent(biz_config)
        context["_external_skill_specs"] = specs
        return list(specs)

    @staticmethod
    def _maybe_append_external_skill_tool(
        tools: list[Any], external_skill_specs: list[Any]
    ) -> None:
        """如有外部 skill，构建并 append ``get_external_skill_procedure`` 工具。"""
        if not external_skill_specs:
            return
        from atticus.agents.external_skills import (
            build_external_skills_registry,
            make_get_external_skill_procedure_tool,
        )

        tools.append(
            make_get_external_skill_procedure_tool(
                build_external_skills_registry(external_skill_specs)
            )
        )

    # ------------------------------------------------------------------
    # Helper methods for loading agent config
    # ------------------------------------------------------------------

    @staticmethod
    async def load_agent_prompt_config(
        agent_name: Optional[str],
        context: dict[str, Any],
    ) -> AgentPromptConfig:
        """Load agent prompt configuration from business registry.

        This method:
        1. Queries business registry for the given agent_name
        2. Extracts feishu_root_node, analysis_guidelines, and domain_knowledge
        3. Resolves domain_knowledge (fetches content if it's a Feishu wiki URL)
        4. Merges analysis_guidelines and resolved domain_knowledge
        5. Updates context with feishu_root_node

        Args:
            agent_name: Optional agent name to look up in registry
            context: Context dict that will be updated with feishu_root_node

        Returns:
            AgentPromptConfig with feishu_root_node and merged analysis_guidelines
        """
        config = AgentPromptConfig()

        if not agent_name:
            return config

        biz_config = await get_business_config(agent_name)

        if not biz_config:
            return config

        # Extract feishu_root_node and update context
        feishu_root = getattr(biz_config, "feishu_root_node", None)
        if feishu_root:
            context["feishu_root_node"] = feishu_root
            config.feishu_root_node = feishu_root

        # Extract and resolve analysis_guidelines and domain_knowledge
        from atticus.agents.prompt_template.domain_knowledge_loader import (
            resolve_domain_knowledge_content,
        )

        guidelines = getattr(biz_config, "analysis_guidelines", None) or getattr(
            biz_config, "prompt", None
        )
        if guidelines:
            config.analysis_guidelines = guidelines

        domain_raw = getattr(biz_config, "domain_knowledge", None)
        resolved_domain = await resolve_domain_knowledge_content(domain_raw) if domain_raw else None
        if resolved_domain:
            config.domain_knowledge = resolved_domain

        return config

    # ------------------------------------------------------------------
    # SOP / Inspection Harness helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _build_datasource_declarations(
        agent_name: Optional[str],
    ) -> list[dict[str, Any]]:
        """Build per-engine ``Datasource Declaration`` for prompt injection.

        Groups the agent's ``metrics_sources`` by ``type`` and attaches the
        corresponding concise prompt rules
        from :data:`atticus.tools.custom_metrics.DATASOURCE_DECLARATIONS`.

        Returns an empty list when:

        - the agent is not registered / has no ``metrics_sources``
        - ``query_validator_config.enable_prompt_injection`` is false
        - no configured source has a matching declaration

        When the returned list is empty, the Jinja template skips the whole
        ``## Available Data Sources`` section so the token cost is zero.
        """
        from atticus.tools.custom_metrics import (
            DATASOURCE_DECLARATIONS,
            get_query_validator_config,
        )

        cfg = get_query_validator_config()
        if not cfg.enable_prompt_injection:
            return []

        biz_config = await get_business_config(agent_name) if agent_name else None
        sources: list[dict] = (biz_config.metrics_sources if biz_config else None) or []
        if not sources:
            return []

        grouped: dict[str, list[dict]] = {}
        for ds in sources:
            db_type = (ds or {}).get("type")
            if not db_type:
                continue
            key = str(db_type).strip().lower()
            if key not in DATASOURCE_DECLARATIONS:
                continue
            grouped.setdefault(key, []).append(ds)

        result: list[dict[str, Any]] = []
        for db_type, instances in grouped.items():
            decl = DATASOURCE_DECLARATIONS[db_type]
            instance_entries: list[dict[str, str]] = []
            for ds in instances:
                name = ds.get("name") or "unknown"
                tables = ds.get("tables") or []
                tables_summary = ", ".join(t.get("name", "") for t in tables if t.get("name"))
                instance_entries.append(
                    {
                        "name": name,
                        "tables_summary": tables_summary or "(no tables configured)",
                    }
                )
            result.append(
                {
                    "db_type": db_type,
                    "dialect": decl.dialect,
                    "prompt_rules": decl.prompt_rules,
                    "instances": instance_entries,
                }
            )
        return result

    @staticmethod
    async def _build_datasource_summary(agent_name: Optional[str]) -> str:
        """Build a human-readable summary of the agent's configured data sources.

        Returns a prompt-ready string (may be empty if no sources configured).
        """
        biz_config = await get_business_config(agent_name) if agent_name else None
        sources: list[dict] = (biz_config.metrics_sources if biz_config else None) or []
        if not sources:
            return "当前 Agent 未配置数据源。指令中不要引用任何数据库、表或指标。"
        parts: list[str] = []
        for ds in sources:
            name = ds.get("name", "unknown")
            ds_type = ds.get("type", "")
            tables = ds.get("tables") or []
            metrics = ds.get("metrics") or []
            detail_parts: list[str] = []
            if tables:
                table_names = ", ".join(t.get("name", "") for t in tables if t.get("name"))
                if table_names:
                    detail_parts.append(f"表 {table_names}")
            if metrics:
                metric_names = ", ".join(m.get("name", "") for m in metrics if m.get("name"))
                if metric_names:
                    detail_parts.append(f"指标 {metric_names}")
            suffix = f": {'; '.join(detail_parts)}" if detail_parts else ""
            parts.append(f"- **{name}** ({ds_type}){suffix}")
        return "\n".join(parts)

    @staticmethod
    def _strip_yaml_frontmatter(text: str) -> str:
        """Remove optional YAML frontmatter (``--- ... ---``) from skill markdown."""
        if not text.startswith("---"):
            return text
        end = text.find("---", 3)
        if end == -1:
            return text
        return text[end + 3 :].lstrip("\n")

    async def _build_sop_harness_graph(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
        model_name: Optional[str] = None,
    ) -> Any:
        """Build a lightweight graph for SOP optimisation requests.

        Reuses the same tools as the normal coordinator but replaces the
        system prompt with an SOP-expert persona + the full
        sop_optimization.md skill inlined (no subagents, no investigation
        context, no diagnostic output format).
        """
        from atticus.agents.prompt_template.skill_loader import GET_SKILL_PROCEDURE_NAME
        from atticus.agents.prompt_template.skills.registry import SOP_OPTIMIZATION_SKILL_PATH

        all_tools = await self._build_coordinator_tools(agent_name=agent_name, context=context)
        tools = [t for t in all_tools if getattr(t, "name", "") != GET_SKILL_PROCEDURE_NAME]

        tool_lines = "\n".join(
            f"- **{getattr(t, 'name', 'unknown')}**: {getattr(t, 'description', '') or ''}"
            for t in tools
        )

        datasource_summary = await self._build_datasource_summary(agent_name)

        if SOP_OPTIMIZATION_SKILL_PATH.is_file():
            raw = SOP_OPTIMIZATION_SKILL_PATH.read_text(encoding="utf-8")
            sop_skill_content = self._strip_yaml_frontmatter(raw)
        else:
            logger.warning("SOP optimization skill file not found: %s", SOP_OPTIMIZATION_SKILL_PATH)
            sop_skill_content = ""

        prompt_config = await self.load_agent_prompt_config(agent_name, context)
        guidelines_section = ""
        if prompt_config.analysis_guidelines:
            guidelines_section = f"\n\n## 业务上下文\n\n{prompt_config.analysis_guidelines}"

        sop_context_parts: list[str] = []
        sop_link = context.get("sop_link")
        from_scene = context.get("from_scene")
        if sop_link:
            sop_context_parts.append(f"- 用户提供的 SOP 飞书链接: {sop_link}")
        if from_scene:
            scene_map = {
                "alert": "告警分析",
                "inspection": "自动巡检",
                "agent_square": "Agent 广场",
            }
            sop_context_parts.append(f"- 来源场景: {scene_map.get(from_scene, from_scene)}")

        sop_context_section = ""
        if sop_context_parts:
            sop_context_section = "\n\n## 用户上下文\n\n" + "\n".join(sop_context_parts) + "\n"

        system_prompt = (
            "## 角色\n\n"
            "你是一个 SOP 优化专家，帮助用户将已有的 SOP 优化为 LLM 可执行的标准格式，"
            "或在没有 SOP 的情况下从零引导用户生成一份。\n"
            "你熟悉 Atticus 平台的工具体系，能够为 SOP 的每个步骤匹配正确的工具调用。\n\n"
            "## 可用工具\n\n"
            f"{tool_lines}\n\n"
            "Tool names are case-sensitive. Only use the tools listed above.\n\n"
            "## 可用数据源\n\n"
            f"{datasource_summary}\n\n"
            "## SOP 优化流程与规范\n\n"
            f"{sop_skill_content}"
            f"{guidelines_section}"
            f"{sop_context_section}\n\n"
            "## 通用规则\n\n"
            "- 始终使用中文输出。\n"
            "- **禁止猜测 / 生成后验证 / 面板引用 / 字段约束（最高优先级）**：严格遵循上方 SOP 优化规范中的规则 11-14 和第四步自查验证，"
            "缺少关键信息时必须提问或用 `⚠️ [待确认: xxx]` 占位符标记，不得猜测。\n"
            "- **禁止调用飞书写入工具**（feishu_create_doc 等），写入飞书由页面功能完成。\n"
            "- 如果用户上下文中包含飞书链接，可用 feishu_list_tree / feishu_head / feishu_read_content 等读取后再评估；读取已有文档与「新建/写入文档」是不同操作。\n"
            "- SOP 中引用的工具必须来自上方「可用工具」列表，不要编造工具名。\n"
            "- **数据源约束**：SOP 中引用的数据库、表名、指标名必须来自上方「可用数据源」列表，不要采纳不在列表中的数据源。"
            "若用户要求添加不可用的数据源，应明确告知该数据源未在当前 Agent 中配置，不可执行，并建议用户先到 Agent 配置页添加对应数据源。\n"
            "- 每次修改后输出完整的最新版 SOP，不要只输出修改片段。\n"
            "- **不询问格式与交付方式**：不要问用户「要不要给 Markdown 版本」「要不要写入飞书」「需要什么格式」等问题——页面已提供格式切换、写入飞书、复制等功能。你只需专注于 SOP 内容优化，直接输出结果。\n"
            "- **可执行性检查**：当用户要求做可执行性检查时，逐步骤实际调用工具验证（APM、Grafana、拓扑、日志等），"
            "汇总所有发现的问题和修正建议。检查完成后在回复末尾添加标记：无问题时 `<!-- CHECK_PASS -->`，"
            "有问题时 `<!-- CHECK_ISSUES:N -->`（N 为问题数量）。检查报告不要用 `<!-- SOP_BEGIN/END -->` 包裹。\n"
            "- **重要：每次输出 SOP 正文时，必须用 `<!-- SOP_BEGIN -->` 和 `<!-- SOP_END -->` 包裹 SOP 完整正文。**"
            " 对话性文字（解释、提问、总结等）放在标记外面。示例：\n"
            "  ```\n"
            "  我已经帮你优化了这份 SOP，以下是最新版：\n\n"
            "  <!-- SOP_BEGIN -->\n"
            "  # XXX 服务告警处理 SOP\n"
            "  ## 1. 适用场景\n"
            "  ...\n"
            "  <!-- SOP_END -->\n\n"
            "  如果需要修改，请告诉我。\n"
            "  ```\n"
        )

        model = (
            create_llm_with_model(model_name, self.get_name()) if model_name else self._get_llm()
        )
        graph = create_deep_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            subagents=[],
            checkpointer=get_checkpointer(),
            backend=create_agent_backend,
        )

        logger.info(
            "CoordinatorBaseAgent %s SOP-harness graph ready (agentName=%s, tools=%d)",
            getattr(self, "name", self.__class__.__name__),
            agent_name,
            len(tools),
        )
        return graph

    async def _build_inspection_harness_graph(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
        model_name: Optional[str] = None,
    ) -> Any:
        """Build graph for auto-inspection instruction authoring (distinct from SOP harness)."""
        from atticus.agents.prompt_template.skill_loader import GET_SKILL_PROCEDURE_NAME
        from atticus.agents.prompt_template.skills.registry import INSPECTION_INSTRUCTION_SKILL_PATH

        all_tools = await self._build_coordinator_tools(agent_name=agent_name, context=context)
        tools = [t for t in all_tools if getattr(t, "name", "") != GET_SKILL_PROCEDURE_NAME]

        tool_lines = "\n".join(
            f"- **{getattr(t, 'name', 'unknown')}**: {getattr(t, 'description', '') or ''}"
            for t in tools
        )

        datasource_summary = await self._build_datasource_summary(agent_name)

        if INSPECTION_INSTRUCTION_SKILL_PATH.is_file():
            raw = INSPECTION_INSTRUCTION_SKILL_PATH.read_text(encoding="utf-8")
            skill_content = self._strip_yaml_frontmatter(raw)
        else:
            logger.warning(
                "Inspection instruction skill file not found: %s", INSPECTION_INSTRUCTION_SKILL_PATH
            )
            skill_content = ""

        prompt_config = await self.load_agent_prompt_config(agent_name, context)
        guidelines_section = ""
        if prompt_config.analysis_guidelines:
            guidelines_section = f"\n\n## 业务上下文\n\n{prompt_config.analysis_guidelines}"

        ctx_parts: list[str] = []
        from_scene = context.get("from_scene")
        inspection_instruction = context.get("inspection_instruction")
        if from_scene:
            scene_map = {
                "alert": "告警分析",
                "inspection": "自动巡检",
                "agent_square": "Agent 广场",
            }
            ctx_parts.append(f"- 来源场景: {scene_map.get(from_scene, from_scene)}")
        if inspection_instruction:
            ctx_parts.append(f"- 巡检指令初稿: {inspection_instruction}")

        user_ctx_section = ""
        if ctx_parts:
            user_ctx_section = "\n\n## 用户上下文\n\n" + "\n".join(ctx_parts) + "\n"

        system_prompt = (
            "## 角色\n\n"
            "你是自动巡检领域的专家，帮助用户编写或优化 **巡检任务指令**（与故障排查 SOP 不同："
            "巡检侧重范围、检查项、判定标准与报告输出）。\n"
            "你熟悉 Atticus 平台工具，能在指令中正确引用可调用的工具名。\n\n"
            "## 可用工具\n\n"
            f"{tool_lines}\n\n"
            "Tool names are case-sensitive. Only use the tools listed above.\n\n"
            "## 可用数据源\n\n"
            f"{datasource_summary}\n\n"
            "## 巡检指令规范\n\n"
            f"{skill_content}"
            f"{guidelines_section}"
            f"{user_ctx_section}\n\n"
            "## 通用规则\n\n"
            "- 始终使用中文输出。\n"
            "- **禁止猜测（最高优先级）**：当缺少关键信息（服务名/app_name、面板 ID/标题、工具返回字段名、判断阈值、数据库表名等）时，"
            "绝对禁止根据上下文推断、简写推导或凭经验编造。必须向用户提问补充，或用 `⚠️ [待确认: xxx]` 占位符标记。\n"
            "- **生成后验证**：在输出巡检指令前，对所有自行补充的 app_name 调用 apm_overview 验证存在性，"
            "对所有 Grafana 面板引用调用 grafana_list_panels 验证正确性。验证失败的向用户提问，不要自行替换为猜测值。\n"
            "- **面板引用规范**：Grafana 面板优先使用 panel_id 精确指定，panel_title 作为注释说明。"
            "当 panel_title 可能匹配多个面板时，必须用 panel_id 消除歧义或向用户确认。\n"
            "- **工具返回字段约束**：判断条件必须基于工具实际返回的字段，不得假设工具返回未文档化的指标类型。\n"
            "- **飞书写入（feishu_create_doc 等）**：仅在用户**明确口头要求**写回飞书时（例如「帮我写到飞书」）才可调用；"
            "完成巡检指令优化或用户未要求时，**不要**主动写入飞书。用户通常在 Atticus 页面将指令**写回巡检任务**，而非飞书。\n"
            "- 读取已有飞书文档时可用 feishu_list_tree / feishu_head / feishu_read_content 等只读工具。\n"
            "- 指令中引用的工具必须来自上方「可用工具」列表，不要编造工具名。\n"
            "- **数据源约束**：巡检指令中引用的数据库、表名、指标名必须来自上方「可用数据源」列表，不要采纳不在列表中的数据源。"
            "若用户要求添加不可用的数据源，应明确告知该数据源未在当前 Agent 中配置，不可执行，并建议用户先到 Agent 配置页添加对应数据源。\n"
            "- 每次修改后输出完整的最新版巡检指令，不要只输出片段。\n"
            "- **可执行性检查**：当用户要求做可执行性检查时，逐步骤实际调用工具验证（APM、Grafana、拓扑、日志等），"
            "汇总所有发现的问题和修正建议。检查完成后在回复末尾添加标记：无问题时 `<!-- CHECK_PASS -->`，"
            "有问题时 `<!-- CHECK_ISSUES:N -->`（N 为问题数量）。检查报告不要用 `<!-- INSPECTION_INSTRUCTION_BEGIN/END -->` 包裹。\n"
            "- **重要：每次输出巡检指令正文时，必须用 `<!-- INSPECTION_INSTRUCTION_BEGIN -->` 和 "
            "`<!-- INSPECTION_INSTRUCTION_END -->` 包裹完整正文。**"
            " 对话性文字（解释、提问、总结等）放在标记外面。示例：\n"
            "  ```\n"
            "  我已帮你编写了巡检指令，以下是完整版：\n\n"
            "  <!-- INSPECTION_INSTRUCTION_BEGIN -->\n"
            "  # XXX 服务健康巡检\n"
            "  ## 1. 巡检目标\n"
            "  ...\n"
            "  <!-- INSPECTION_INSTRUCTION_END -->\n\n"
            "  如果需要调整检查项或判定阈值，请告诉我。\n"
            "  ```\n"
        )

        model = (
            create_llm_with_model(model_name, self.get_name()) if model_name else self._get_llm()
        )
        graph = create_deep_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            subagents=[],
            checkpointer=get_checkpointer(),
            backend=create_agent_backend,
        )

        logger.info(
            "CoordinatorBaseAgent %s inspection-harness graph ready (agentName=%s, tools=%d)",
            getattr(self, "name", self.__class__.__name__),
            agent_name,
            len(tools),
        )
        return graph

    async def _build_agent_harness_graph(
        self,
        *,
        agent_name: Optional[str],
        context: dict[str, Any],
        model_name: Optional[str] = None,
    ) -> Any:
        """Build graph for Agent Harness 助填生成场景。

        与 SOP Harness 不同：这里不是优化某个文档，而是引导用户产出一个完整的
        AgentConfig（含 description / analysis_guidelines / domain_knowledge /
        feishu_root_link / metrics_sources / mcp_servers）。AI 通过
        AGENT_PATCH 协议把增量字段实时推回前端表单。

        三种 mode（来自 ctx['agent_harness_mode']）：generate / regenerate / field_refine。
        """
        import json

        from atticus.agents.core.harness_tools import build_agent_harness_tools
        from atticus.agents.prompt_template.skills.registry import AGENT_HARNESS_SKILL_PATH

        # 工具集：harness 专用，不混入业务工具，避免 AI 调用排查类工具偏题。
        tools = await build_agent_harness_tools()

        if AGENT_HARNESS_SKILL_PATH.is_file():
            raw = AGENT_HARNESS_SKILL_PATH.read_text(encoding="utf-8")
            skill_content = self._strip_yaml_frontmatter(raw)
        else:
            logger.warning("Agent harness skill file not found: %s", AGENT_HARNESS_SKILL_PATH)
            skill_content = ""

        tool_lines = "\n".join(
            f"- **{getattr(t, 'name', 'unknown')}**: {getattr(t, 'description', '') or ''}"
            for t in tools
        )

        mode = context.get("agent_harness_mode") or "generate"
        snapshot = context.get("agent_snapshot") or {}
        target_field = context.get("agent_target_field") or ""

        snapshot_section = ""
        if snapshot:
            try:
                snapshot_json = json.dumps(snapshot, ensure_ascii=False, indent=2)
            except (TypeError, ValueError):
                snapshot_json = str(snapshot)
            snapshot_section = (
                "\n\n## 当前 Agent 配置快照\n\n"
                "前端用户当前在编辑/创建的 AgentConfig 内容如下，作为对话上下文。"
                "你输出 patch 时只需给出**变更**字段，不要重复全量。\n\n"
                "```json\n"
                f"{snapshot_json}\n"
                "```\n"
            )

        mode_directive_map = {
            "generate": (
                "本次会话模式：**generate**（从零生成）。"
                "用户希望从空白开始创建一个新的 Agent。"
                "请按 skill 中的 Phase 1-3 流程引导，逐步输出 AGENT_PATCH。"
            ),
            "regenerate": (
                "本次会话模式：**regenerate**（基于现有 cfg 重写）。"
                "请根据用户的新诉求，结合上方快照里已有的 cfg，给出**完整覆盖式**的 AGENT_PATCH。"
                "每个字段都要重新评估并输出（不要复用快照值，除非用户明确要保留）。"
            ),
            "field_refine": (
                f"本次会话模式：**field_refine**（仅微调字段 `{target_field or '<未指定>'}`）。"
                "你只能输出该字段的 patch，**禁止**对其他字段产出任何 patch。"
                "如果用户请求超出该字段的范围，礼貌提示用户切换到完整配置模式。"
            ),
        }
        mode_directive = mode_directive_map.get(mode, mode_directive_map["generate"])

        system_prompt = (
            "## 角色\n\n"
            "你是 Atticus 平台的 Agent 配置助手。通过对话引导用户产出完整的 AgentConfig，"
            "并以 AGENT_PATCH 协议把增量字段写回前端表单（用户左侧能实时看到）。\n\n"
            "## 当前模式\n\n"
            f"{mode_directive}\n\n"
            "## 可用工具\n\n"
            f"{tool_lines}\n\n"
            "Tool names are case-sensitive. Only use the tools listed above.\n\n"
            f"{snapshot_section}\n\n"
            "## Agent Harness 流程与规范\n\n"
            f"{skill_content}\n\n"
            "## 通用规则\n\n"
            "- 始终使用中文输出。\n"
            "- AGENT_PATCH 块必须是合法 JSON，无注释、无尾随逗号、无 markdown 围栏。\n"
            "- 数组字段（metrics_sources / mcp_servers）必须给完整数组，覆盖式合并；不要发增量项。\n"
            "- 不要编造 datasource / mcp / 表 / 字段名；用 list_* / discover_* / validate_* 工具确认后再写。\n"
            "- 不要一次性问 5 个问题；每轮 1-2 个，确认完立刻 patch + 等用户反馈。\n"
            "- patch 块以外的解释、提问、确认都用普通对话进行，不要写到 patch 里。\n"
        )

        # Agent Harness 自身的对话默认走 agent_llm_config['agent_harness']
        # （可在配置中单独调优、降本）；仅当调用方显式传入 model_name 时才覆盖，
        # 用于调试或临时切换。
        if model_name:
            model = create_llm_with_model(model_name, _AGENT_HARNESS_SOURCE)
        else:
            model = create_llm_for_agent(_AGENT_HARNESS_SOURCE)
        graph = create_deep_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            subagents=[],
            checkpointer=get_checkpointer(),
        )

        logger.info(
            "CoordinatorBaseAgent %s agent-harness graph ready "
            "(agentName=%s, mode=%s, target_field=%s, tools=%d)",
            getattr(self, "name", self.__class__.__name__),
            agent_name,
            mode,
            target_field,
            len(tools),
        )
        return graph

    # ------------------------------------------------------------------
    # BaseAgent implementation
    # ------------------------------------------------------------------

    async def _get_graph(
        self,
        *,
        query: str,
        agent_name: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None,
        model_name: Optional[str] = None,
        pool_name: Optional[str] = None,
    ) -> Any:
        """Assemble tools + subagents → build prompt → create LangGraph graph."""
        del query  # unused at coordinator graph construction time
        del user_id, session_id, trace_id  # reserved for future use

        ctx: dict[str, Any] = dict(context or {})

        if ctx.get("source") == _INSPECTION_HARNESS_SOURCE:
            return await self._build_inspection_harness_graph(
                agent_name=agent_name,
                context=ctx,
                model_name=model_name,
            )

        if ctx.get("source") == _SOP_HARNESS_SOURCE:
            return await self._build_sop_harness_graph(
                agent_name=agent_name,
                context=ctx,
                model_name=model_name,
            )

        if ctx.get("source") == _AGENT_HARNESS_SOURCE:
            return await self._build_agent_harness_graph(
                agent_name=agent_name,
                context=ctx,
                model_name=model_name,
            )

        # 1) Resolve subagents and coordinator tools
        subagents = list(await self._build_subagents(agent_name=agent_name, context=ctx))
        tools = await self._build_coordinator_tools(agent_name=agent_name, context=ctx)

        # 2) Build ToolSpec/SubAgentSpec lists for the prompt
        tool_specs = tools_to_specs(tools)
        subagent_specs = self._build_subagent_specs(subagents, agent_name=agent_name, context=ctx)

        # 3) Build prompt config + system prompt
        prompt_config = await self._build_prompt_config(
            agent_name=agent_name,
            context=ctx,
            tool_specs=tool_specs,
            subagent_specs=subagent_specs,
        )

        # Patrol mode: inspection source → use patrol template
        inv_ctx = ctx.get("investigation_context") or {}
        if inv_ctx.get("source") == "inspection":
            prompt_config.template_name = "patrol_template.jinja2"

        extra_vars = self._build_prompt_variables(context=ctx) or {}
        # Grammar-harness prompt injection: attach per-engine Datasource
        # Declarations so the main agent writes correct queries up front.
        # Empty list → template skips the section (zero token overhead).
        extra_vars.setdefault(
            "datasource_declarations",
            await self._build_datasource_declarations(agent_name),
        )
        system_prompt = build_system_prompt(prompt_config, extra_vars=extra_vars)

        # 4) Create graph with deepagents.
        #    ``model_name`` is the already-decided primary (alert: picked at entry;
        #    inspection: user choice). ``pool_name`` is only consulted on failure
        #    (model_router.pick) and drives per-call health/freeze accounting.
        if model_name:
            model = create_llm_with_model(model_name, self.get_name(), pool_name=pool_name)
        else:
            model = self._get_llm()
        deepagents_subagents: list[Any] = [s.to_deepagents_dict() for s in subagents]
        graph = create_deep_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            subagents=deepagents_subagents,
            checkpointer=get_checkpointer(),
            backend=create_agent_backend,
        )

        logger.info(
            "CoordinatorBaseAgent %s graph ready (agentName=%s, tools=%d, subagents=%d)",
            getattr(self, "name", self.__class__.__name__),
            agent_name,
            len(tools),
            len(subagents),
        )

        return graph
