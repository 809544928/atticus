"""按需加载 skill 的工具。

构建 Agent 时只把 skill 的名称和描述放进 system prompt，不立即读取完整正文。
当模型决定使用某个 skill 时，才调用 ``get_skill_procedure(skill_name)``，
读取对应的 Markdown 文件，并替换运行时参数后返回完整操作流程。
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
    """创建一个按 skill 名称读取操作手册的 LangChain 工具。

    ``registry`` 只保存 ``skill 名称 -> Markdown 文件路径`` 的映射，
    创建工具时不会读取文件正文。真正的文件读取发生在模型调用工具时。

    ``runtime_params`` 是可选的运行时变量。skill 文件中的
    ``{{key}}`` 占位符会被替换为对应的 value，例如：
    ``{"sop_root_wiki_link": "https://xxx.feishu.cn/wiki/abc"}``。
    """
    # 复制一份注册表，作为这个工具自己的闭包变量，避免外部继续修改原字典。
    name_to_path = dict(registry)

    # 没有传运行时参数时使用空字典；此时 _render 仍会执行，但不会替换任何内容。
    params = dict(runtime_params or {})

    def _render(text: str) -> str:
        """替换 skill 正文中的运行时占位符。

        这是定义在工厂函数内部的函数，会捕获外层的 ``params``，形成闭包。
        注意：执行 ``make_get_skill_procedure_tool`` 时这里只是定义 _render，
        不会立即执行；只有成功读取 skill 文件后，下面的 ``return _render(content)``
        才会调用它。
        """
        for key, value in params.items():
            text = text.replace("{{" + key + "}}", value)
        return text

    # @tool 等价于：先定义普通异步函数，再执行 tool(get_skill_procedure)。
    # 装饰器把这个函数包装成 LangChain/DeepAgents 能识别的工具对象。
    @tool
    async def get_skill_procedure(skill_name: str) -> str:
        """模型决定使用某个 skill 后，按名称读取并返回它的完整操作流程。"""
        # 下面的函数体不会在构建工具时执行，而是等模型真正调用该工具时执行。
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
            # 到这里才真正读取 SKILL.md；读取成功后才会调用 _render。
            content = path.read_text(encoding="utf-8")
            return _render(content)
        except Exception as e:
            logger.warning("Failed to read skill %s", path, exc_info=True)
            return f"Failed to read skill: {e}"

    # 工具名称和描述会被 Agent 框架暴露给模型，模型据此生成工具调用。
    get_skill_procedure.name = GET_SKILL_PROCEDURE_NAME
    get_skill_procedure.description = GET_SKILL_PROCEDURE_DESC

    # 返回的是已经包装好的工具对象，而不是立即读取出来的 skill 正文。
    return get_skill_procedure


def get_skill_procedure_tool_spec() -> ToolSpec:
    """返回用于生成 prompt 的 get_skill_procedure 工具摘要。"""
    return ToolSpec(name=GET_SKILL_PROCEDURE_NAME, description=GET_SKILL_PROCEDURE_DESC)
