"""External skill runtime injection ─ 设计 §6 对称内置侧的独立子包。

参考工程隔离原则（设计 §1.4）：内置 skill 的 ``prompt_template/skills/`` 不动，
外部 skill 完全走本子包：
- :mod:`atticus.agents.external_skills.loader` ─ 按 agent 装配
  ``ExternalSkillSpec`` 列表 + 构建 ``get_external_skill_procedure`` registry
- :mod:`atticus.agents.external_skills.tool` ─ 工厂函数生成 LangChain 工具
"""

from atticus.agents.external_skills.loader import (
    build_external_skills_registry,
    get_external_skill_specs_for_agent,
)
from atticus.agents.external_skills.tool import (
    GET_EXTERNAL_SKILL_PROCEDURE_NAME,
    make_get_external_skill_procedure_tool,
)

__all__ = [
    "build_external_skills_registry",
    "get_external_skill_specs_for_agent",
    "make_get_external_skill_procedure_tool",
    "GET_EXTERNAL_SKILL_PROCEDURE_NAME",
]
