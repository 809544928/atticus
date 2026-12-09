"""Experiment Harness Agent ─ 评测中心创建 / 编辑实验的 AI 助填 Agent。

独立 endpoint，不继承 CoordinatorBaseAgent：

- 没有 subagents（单图直答）。
- 工具集固定为 lifesaver harness 5 件套（options / try_sample / dry_run /
  list_experiments / validate），不走业务工具装配。
- Prompt 走专用模板 ``experiment_harness.jinja2``，prompt engineer 可在
  jinja2 文件内独立迭代。
- 通过 ``context['experiment_harness_mode']`` 区分 generate / edit；通过
  ``context['experiment_snapshot']`` 把当前表单状态喂给 LLM。

输出协议：``<!-- EXPERIMENT_PATCH --> ... <!-- EXPERIMENT_PATCH_END -->`` ─
前端解析增量 JSON 写回 ExperimentForm。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from deepagents import create_deep_agent

from atticus.agents.core.base_agent import BaseAgent
from atticus.agents.prompt_template.config import EndpointPromptConfig, ToolSpec
from atticus.agents.prompt_template.renderer import build_system_prompt
from atticus.agents.prompt_template.skills.registry import EXPERIMENT_HARNESS_SKILL_PATH
from atticus.infra.checkpointing import get_checkpointer
from atticus.infra.llm import create_llm_for_agent, create_llm_with_model
from atticus.tools.lifesaver import build_experiment_harness_tools

logger = logging.getLogger(__name__)


_EXPERIMENT_HARNESS_TEMPLATE = "experiment_harness.jinja2"

_EXPERIMENT_HARNESS_ROLE = (
    "通过对话引导用户产出完整的 ExperimentSpec（datasource / sampler / evaluators / "
    "calibrators / result_spec / analyzer_spec / phase_timeouts），并以 EXPERIMENT_PATCH "
    "协议把增量字段实时写回前端表单。所有结论必须基于 lifesaver 工具返回的真实可选项，"
    "不得编造 datasource / kind / model / target。"
)


def _strip_yaml_frontmatter(text: str) -> str:
    """Remove optional YAML frontmatter (``--- ... ---``) from skill markdown."""
    if not text.startswith("---"):
        return text
    end = text.find("---", 3)
    if end == -1:
        return text
    return text[end + 3 :].lstrip("\n")


def _load_skill_content() -> str:
    if EXPERIMENT_HARNESS_SKILL_PATH.is_file():
        raw = EXPERIMENT_HARNESS_SKILL_PATH.read_text(encoding="utf-8")
        return _strip_yaml_frontmatter(raw)
    logger.warning("Experiment harness skill file not found: %s", EXPERIMENT_HARNESS_SKILL_PATH)
    return ""


def _tool_specs(tools: list[Any]) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    for t in tools:
        specs.append(
            ToolSpec(
                name=getattr(t, "name", "unknown"),
                description=getattr(t, "description", "") or "",
            )
        )
    return specs


class ExperimentHarnessAgent(BaseAgent):
    """评测中心 AI 助填 Agent，独立于 coordinator 体系。"""

    name = "experiment-harness-agent"
    description = "Atticus 评测中心 Experiment 配置助手（AI 助填）"
    endpoint_name = "experiment-harness"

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
        del query, user_id, session_id, trace_id  # not used at graph build time
        del pool_name  # pool routing not used by experiment harness

        ctx = dict(context or {})
        mode = ctx.get("experiment_harness_mode") or "generate"
        snapshot = ctx.get("experiment_snapshot") or {}

        tools = await build_experiment_harness_tools()

        prompt_config = EndpointPromptConfig(
            agent_name=self.name,
            endpoint_name=self.endpoint_name,
            endpoint_description="Atticus 评测中心 Experiment 配置助手",
            role_description=_EXPERIMENT_HARNESS_ROLE,
            mode="single",
            tools=_tool_specs(tools),
            subagents=None,
            skills=None,
            analysis_guidelines=None,
            domain_knowledge=None,
            template_name=_EXPERIMENT_HARNESS_TEMPLATE,
        )

        extra_vars: dict[str, Any] = {
            "mode": mode,
            "skill_content": _load_skill_content(),
        }
        if snapshot:
            snapshot = dict(snapshot)
            validation_error = snapshot.pop("_validation_error", None)
            try:
                snapshot_json = json.dumps(snapshot, ensure_ascii=False, indent=2)
            except (TypeError, ValueError):
                snapshot_json = str(snapshot)
            extra_vars["experiment_snapshot"] = snapshot
            extra_vars["experiment_snapshot_json"] = snapshot_json
            if validation_error:
                extra_vars["validation_error"] = validation_error

        system_prompt = build_system_prompt(prompt_config, extra_vars=extra_vars)

        if model_name:
            model = create_llm_with_model(model_name, self.endpoint_name)
        else:
            model = create_llm_for_agent(self.endpoint_name)

        graph = create_deep_agent(
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            subagents=[],
            checkpointer=get_checkpointer(),
        )

        logger.info(
            "ExperimentHarnessAgent graph ready (agentName=%s, mode=%s, tools=%d, snapshot=%s)",
            agent_name,
            mode,
            len(tools),
            "yes" if snapshot else "no",
        )
        return graph


_experiment_harness_agent: ExperimentHarnessAgent | None = None


def get_experiment_harness_agent() -> ExperimentHarnessAgent:
    """模块级单例。"""
    global _experiment_harness_agent
    if _experiment_harness_agent is None:
        _experiment_harness_agent = ExperimentHarnessAgent()
    return _experiment_harness_agent
