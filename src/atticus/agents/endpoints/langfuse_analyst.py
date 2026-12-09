"""Langfuse Analyst Agent — dedicated agent for the quality-risk pipeline.

Drives the three-stage analysis prompt over a pre-computed list of candidate
cases (produced by ``services.quality_risk_service.collect_candidates``):

- **Stage A — 内部 Triage**: Agent internally ranks candidates, decides which to
  investigate and which to drop; then calls ``record_triage_result`` exactly
  once to leave an auditable entry in the request_log.
- **Stage B — Deep Analysis**: For each worthy case, the Agent pulls trace
  skeletons via ``langfuse_get_trace``, drills down on suspicious observations
  via ``langfuse_get_observation``, and forms conclusions per case.
- **Stage C — Report Generation**: Agent consolidates findings into a single
  Markdown report and saves it via ``write_report``.

Tools mounted (nothing else):
- ``langfuse_get_trace`` / ``langfuse_get_observation``
- ``record_triage_result``
- ``write_report``

No subagents — the Agent coordinates its own three stages in a single graph.

The full three-stage protocol lives in
``prompt_template/templates/langfuse_analyst.jinja2`` — this module only wires
up tools / config, keeping behaviour editable by prompt engineers without
touching Python code.
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from atticus.agents.core.base import SubagentDef
from atticus.agents.core.coordinator_base import CoordinatorBaseAgent
from atticus.agents.prompt_template.config import EndpointPromptConfig, SubAgentSpec, ToolSpec
from atticus.tools.langfuse_query import get_langfuse_query_tools
from atticus.tools.report import get_report_tools

logger = logging.getLogger(__name__)

LANGFUSE_ANALYST_ROLE = (
    "拿到一批已经由规则扫描筛出的异常候选 case，按固定的三阶段流程（内部 Triage / 深度分析 / 综合报告）"
    "输出一份高质量的分析报告，所有结论必须基于 Langfuse 工具返回的真实数据。"
)

LANGFUSE_DISCUSS_ROLE = (
    "基于 Langfuse 数据，帮助用户对指定 trace / session 进行深度分析，"
    "回答质量相关的追问，所有结论必须基于 Langfuse 工具返回的真实数据。"
)

_LANGFUSE_ANALYST_TEMPLATE = "langfuse_analyst.jinja2"

_DISCUSS_SOURCES = frozenset({"quality_risk_discuss"})


class LangfuseAnalystAgent(CoordinatorBaseAgent):
    """Dedicated agent for the Quality-Risk scan pipeline."""

    name = "langfuse-analyst-agent"
    description = "Langfuse 质量风控分析专用 Agent（Triage + Deep Analysis + Report）"
    endpoint_name = "langfuse-analyst"

    async def _build_subagents(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
    ) -> Sequence[SubagentDef]:
        # No subagents — the Analyst runs the three stages itself.
        del agent_name, context
        return []

    def _is_discuss(self, context: dict[str, Any]) -> bool:
        return (context.get("source") or "") in _DISCUSS_SOURCES

    async def _build_coordinator_tools(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
    ) -> list[Any]:
        del agent_name, context
        tools: list[Any] = []
        tools.extend(get_langfuse_query_tools())
        tools.extend(get_report_tools())
        return tools

    def _build_prompt_variables(self, *, context: dict[str, Any]) -> dict[str, Any]:
        base = dict(context or {})
        base["mode"] = "discuss" if self._is_discuss(context) else "scan"
        return base

    async def _build_prompt_config(
            self,
            *,
            agent_name: Optional[str],
            context: dict[str, Any],
            tool_specs: list[ToolSpec],
            subagent_specs: list[SubAgentSpec],
    ) -> EndpointPromptConfig:
        del agent_name
        discuss = self._is_discuss(context)

        return EndpointPromptConfig(
            agent_name=self.name,
            endpoint_name=self.endpoint_name,
            endpoint_description=(
                "Langfuse 质量分析 Agent"
            ),
            role_description=LANGFUSE_DISCUSS_ROLE if discuss else LANGFUSE_ANALYST_ROLE,
            mode="coordinator",
            tools=tool_specs,
            subagents=subagent_specs,
            skills=None,
            analysis_guidelines=None,
            domain_knowledge=None,
            template_name=_LANGFUSE_ANALYST_TEMPLATE,
        )


_langfuse_analyst_agent: LangfuseAnalystAgent | None = None


def get_langfuse_analyst_agent() -> LangfuseAnalystAgent:
    """Module-level singleton for the Quality-Risk scan pipeline to invoke."""
    global _langfuse_analyst_agent
    if _langfuse_analyst_agent is None:
        _langfuse_analyst_agent = LangfuseAnalystAgent()
    return _langfuse_analyst_agent
