"""APM Analysis 子智能体 - 使用统一模版渲染 system prompt。

职责：性能/SLA/流量根因分析，侧重延迟与黄金指标。
Prompt 通过 template.jinja2 mode=specialist 注入。
"""

from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

from atticus.agents.prompt_template.config import EndpointPromptConfig
from atticus.agents.prompt_template.domain_knowledge_loader import load_domain_knowledge
from atticus.agents.prompt_template.renderer import build_system_prompt
from atticus.agents.prompt_template.tool_assembly import tools_to_specs
from atticus.infra.llm import create_llm_for_agent
from atticus.tools.apm import get_tool_defs

if TYPE_CHECKING:
    from atticus.agents.core.base import SubagentDef

logger = logging.getLogger(__name__)

NAME = "apm_analysis"

ANALYSIS_GUIDELINES = """
分析优先级（按顺序检查）：
1. **错误率** — 是否有新增异常类型或错误率突增？
2. **延迟分布** — P50/P99 差距是否异常？是全量变慢还是长尾恶化？
3. **流量** — 是否有流量突增导致容量不足？
4. **饱和度** — CPU/内存/连接池是否接近上限？
5. **依赖项** — 下游服务是否出现异常？追踪调用链。

执行约定：
- **第 1 步**：从任务描述中提取 app_name，调用 resolve_time_range(text=用户提到的时间表达式) 获取 start_time_ms/end_time_ms。若用户未提时间，传 text="" 使用默认范围。
- **第 2 步**：用获得的 start_time_ms、end_time_ms、app_name 并行调用所需的分析工具（golden_metrics、log_stats 等）。每个工具调用都必须包含这三个参数。
- **第 3 步**：根据结果输出结论。
"""

DOMAIN_KNOWLEDGE_FILES = ("apm-metrics-reference.md",)


def _build_prompt_config(tools: list[Any], endpoint_name: str) -> EndpointPromptConfig:
    tool_specs = tools_to_specs(tools)
    domain_knowledge = load_domain_knowledge(*DOMAIN_KNOWLEDGE_FILES)

    return EndpointPromptConfig(
        agent_name="APM分析智能体",
        endpoint_name=endpoint_name,
        endpoint_description="分析APM指标定位性能异常",
        role_description="查询 APM 指标，分析延迟、错误率和流量的异常模式",
        mode="specialist",
        tools=tool_specs,
        analysis_guidelines=ANALYSIS_GUIDELINES.strip(),
        domain_knowledge=domain_knowledge,
    )


def get_subagent_def(
        *,
        endpoint_name: str | None = None,
) -> "SubagentDef":
    """返回 APM Analysis 子智能体定义，system_prompt 由统一模版渲染。"""
    from atticus.agents.core.base import SubagentDef

    tools = get_tool_defs()
    config = _build_prompt_config(tools, endpoint_name)
    system_prompt = build_system_prompt(config)

    subagent = SubagentDef(
        name=NAME,
        description="APM Analysis - 性能/SLA/流量/日志根因分析",
        system_prompt=system_prompt,
        tools=tools,
        tool_summary="黄金指标、变更事件、Pod 排行、JVM/运行时指标、日志统计、一键诊断（需 start_time_ms/end_time_ms/app_name）",
        use_cases="性能或 SLA 异常、流量突增/骤降、需查延迟/错误率/日志根因时，委托本子智能体。",
    )

    model = create_llm_for_agent(NAME)
    if model is not None:
        subagent = subagent.with_model(model)

    return subagent
