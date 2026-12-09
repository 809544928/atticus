"""On-demand skill loading (progressive disclosure).

System prompt only contains skill name + description.
When the agent decides to use a skill, it calls get_skill_procedure(skill_name).
The tool reads the SKILL.md and renders runtime parameters (e.g. {{sop_root_wiki_link}})
before returning the full procedure text.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

from atticus.agents.prompt_template.config import ToolSpec

logger = logging.getLogger(__name__)

GET_SKILL_PROCEDURE_NAME = "get_skill_procedure"
GET_SKILL_PROCEDURE_DESC = (
    "Load the full procedure of an available skill by name. "
    "Call this when you decide to use a skill listed in Available Skills; "
    "the returned text already contains all runtime parameters (e.g. root directory links) — "
    "follow the loaded workflow directly."
)


def make_get_skill_procedure_tool(
        registry: dict[str, Path],
        runtime_params: dict[str, str] | None = None,
) -> Any:
    """Build a get_skill_procedure tool.

    Args:
        registry: skill_name -> path to SKILL.md
        runtime_params: key-value pairs rendered into the SKILL.md via {{key}} placeholders.
            Example: {"sop_root_wiki_link": "https://xxx.feishu.cn/wiki/abc"}
    """
    name_to_path = dict(registry)
    params = dict(runtime_params or {})

    def _render(text: str) -> str:
        for key, value in params.items():
            text = text.replace("{{" + key + "}}", value)
        return text

    @tool
    async def get_skill_procedure(skill_name: str) -> str:
        """Load the full procedure of a skill by name. Call this when you decide to use a skill listed in Available Skills."""
        if not name_to_path:
            return "No skills are available in this session."
        if skill_name not in name_to_path:
            return f"Unknown skill: «{skill_name}». Available: {list(name_to_path.keys())}."
        path = name_to_path[skill_name]
        if not isinstance(path, Path):
            path = Path(path)
        if not path.is_file():
            logger.warning("Skill file not found: %s", path)
            return f"Skill file not found: {path}"
        try:
            content = path.read_text(encoding="utf-8")
            return _render(content)
        except Exception as e:
            logger.warning("Failed to read skill %s", path, exc_info=True)
            return f"Failed to read skill: {e}"

    get_skill_procedure.name = GET_SKILL_PROCEDURE_NAME
    get_skill_procedure.description = GET_SKILL_PROCEDURE_DESC
    return get_skill_procedure


def get_skill_procedure_tool_spec() -> ToolSpec:
    """ToolSpec for the get_skill_procedure tool (for prompt Section 3)."""
    return ToolSpec(name=GET_SKILL_PROCEDURE_NAME, description=GET_SKILL_PROCEDURE_DESC)
