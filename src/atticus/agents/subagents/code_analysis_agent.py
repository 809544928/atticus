"""Code Analysis Agent - GitLab 仓库查询与解析子智能体。

职责：根据完整 GitLab 项目 URL，在仓库内查文件、列目录、搜索代码、查看 MR/commit。
Prompt 通过 code_analysis_subagent.jinja2 渲染。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from atticus.agents.prompt_template.renderer import build_subagent_system_prompt
from atticus.infra.llm import create_llm_for_agent
from atticus.tools.gitlab import get_tool_defs

if TYPE_CHECKING:
    from atticus.agents.core.base import SubagentDef

NAME = "code_analysis"


def get_subagent_def() -> "SubagentDef":
    """Return Code Analysis subagent. Tools are empty if gitlab_instances not configured."""
    from atticus.agents.core.base import SubagentDef

    tool_defs = get_tool_defs()
    system_prompt = build_subagent_system_prompt("code_analysis_subagent.jinja2", tools=tool_defs)
    subagent = SubagentDef(
        name=NAME,
        description="Code Analysis - 在 GitLab 仓库内查文件、列目录、搜索代码、查看 MR/commit",
        system_prompt=system_prompt,
        tools=tool_defs,
        tool_summary="按项目 URL 读文件、列目录、搜代码、查 MR 与 commit；搜不到时可克隆仓库后本地 grep 兜底",
        use_cases="用户提供 GitLab 项目链接并询问仓库功能、README、目录或某文件/MR/commit 时，委托本子智能体拉取并汇总。",
    )
    model = create_llm_for_agent(NAME)
    if model is not None:
        subagent = subagent.with_model(model)
    return subagent
