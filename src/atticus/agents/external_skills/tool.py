"""``get_external_skill_procedure`` LangChain 工具工厂（设计 §6.3）。

行为：
1. 按 name 在 agent 级 registry 里查 ``(item_id, sha)``
2. 拼 OSS key ``atticus/external-skills/<item_id>/<sha>.md``
3. 读 OSS：
   - 成功 → 返回正文（**不做模板渲染**；含 ``{{var}}`` 视为字面量，v1 不支持参数化）
   - miss → 返回明确错误 + 触发报警（``logger.error`` 级别便于告警系统采样）

注意：
- 参数用 ``skill_name``，与内置 :func:`get_skill_procedure` 对齐
- LLM 调错工具（拿外部 name 调内置工具或反过来）→ 明确报错并引导改用对应工具
"""

from __future__ import annotations

import logging
from typing import Any

from langchain_core.tools import tool

from atticus.agents.prompt_template.config import ToolSpec

logger = logging.getLogger(__name__)

GET_EXTERNAL_SKILL_PROCEDURE_NAME = "get_external_skill_procedure"
GET_EXTERNAL_SKILL_PROCEDURE_DESC = (
    "Load the full procedure of a user-authorized external skill by name. "
    "Call this when you decide to use a skill listed in the **External Skills** section. "
    "These skills come from third-party authors via the ai-hub plaza and may use different "
    "conventions than built-in skills; always read the returned text carefully before acting. "
    "If you mistakenly use this tool for a built-in skill (listed under Available Skills), "
    "you will get a clear error and should switch to get_skill_procedure(skill_name)."
)


def make_get_external_skill_procedure_tool(
    registry: dict[str, tuple[str, str]],
) -> Any:
    """Build a ``get_external_skill_procedure`` LangChain tool.

    Args:
        registry: ``skill_name -> (item_id, commit_sha)``，由
            :func:`atticus.agents.external_skills.loader.build_external_skills_registry` 构建
    """
    name_to_ref = dict(registry)

    @tool
    async def get_external_skill_procedure(skill_name: str) -> str:
        """Load the full procedure of an external (user-authorized) skill by name."""
        if not name_to_ref:
            return (
                "No external skills are available in this session. "
                "Use built-in get_skill_procedure if you intended to load a built-in skill."
            )
        if skill_name not in name_to_ref:
            return (
                f"Unknown external skill: «{skill_name}». "
                f"Available external skill names: {list(name_to_ref.keys())}. "
                "Note: built-in skills (listed under '## Available Skills') must be loaded via "
                "the separate get_skill_procedure tool."
            )

        item_id, sha = name_to_ref[skill_name]
        try:
            from atticus.infra.oss_storage import read_external_skill
        except Exception as e:  # pragma: no cover - defensive
            logger.error(
                "oss_storage import failed while loading external skill: %s", e
            )
            return f"External skill backend unavailable: {e}"

        content = read_external_skill(item_id, sha)
        if content is None:
            # OSS miss → 视为严重故障，禁用该 skill + 报警 + 引导 LLM 绕开
            logger.error(
                "OSS miss for external skill '%s' (item=%s sha=%s); "
                "the skill is unavailable this session.",
                skill_name, item_id, sha,
            )
            return (
                f"External skill «{skill_name}» content is temporarily unavailable "
                f"(OSS miss for item={item_id} sha={sha}). "
                "Please complete the user's task using other available tools; "
                "the platform team has been notified."
            )
        return content

    get_external_skill_procedure.name = GET_EXTERNAL_SKILL_PROCEDURE_NAME
    get_external_skill_procedure.description = GET_EXTERNAL_SKILL_PROCEDURE_DESC
    return get_external_skill_procedure


def get_external_skill_procedure_tool_spec() -> ToolSpec:
    """ToolSpec for the get_external_skill_procedure tool (for prompt Section 3)."""
    return ToolSpec(
        name=GET_EXTERNAL_SKILL_PROCEDURE_NAME,
        description=GET_EXTERNAL_SKILL_PROCEDURE_DESC,
    )


__all__ = [
    "GET_EXTERNAL_SKILL_PROCEDURE_NAME",
    "GET_EXTERNAL_SKILL_PROCEDURE_DESC",
    "make_get_external_skill_procedure_tool",
    "get_external_skill_procedure_tool_spec",
]
