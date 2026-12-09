"""LangChain adapter for converting ToolDef to StructuredTool.

This module provides conversion functions to transform the framework-agnostic
ToolDef into LangChain's StructuredTool format.

Usage:
    from atticus.tools.base import ToolDef
    from atticus.tools.adapters.langchain import to_langchain, to_langchain_list

    # Convert single tool
    tool_def = ToolDef(name="my_tool", ...)
    langchain_tool = to_langchain(tool_def)

    # Convert list of tools
    langchain_tools = to_langchain_list([tool_def1, tool_def2])
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Union

from langchain_core.tools import StructuredTool

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

_MCP_PREFIX_SEPARATOR = "## Original Response\n"


def _prettify_result(result: Any) -> Any:
    """Strip MCP explanatory prefix and pretty-print JSON."""
    if not isinstance(result, str):
        return result
    idx = result.find(_MCP_PREFIX_SEPARATOR)
    if idx != -1:
        result = result[idx + len(_MCP_PREFIX_SEPARATOR) :]
    try:
        parsed = json.loads(result)
        return json.dumps(parsed, indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, ValueError, TypeError):
        return result


def to_langchain(tool_def: "Union[ToolDef, StructuredTool]") -> StructuredTool:
    """Convert a ToolDef (or pass through an existing StructuredTool).

    Args:
        tool_def: The framework-agnostic tool definition, or an already
            constructed LangChain StructuredTool (in which case it is
            returned as-is).

    Returns:
        A LangChain StructuredTool instance.

    Example:
        >>> from atticus.tools.base import ToolDef
        >>> tool = ToolDef(
        ...     name="my_tool",
        ...     description="Does something",
        ...     parameters=MySchema,
        ...     handler=my_handler,
        ... )
        >>> langchain_tool = to_langchain(tool)
        >>> isinstance(langchain_tool, StructuredTool)
        True
    """
    # Some call sites may already provide a LangChain StructuredTool.
    # In that case we simply return it to avoid accessing ToolDef-only
    # attributes like `sync_handler` on a StructuredTool instance.
    if isinstance(tool_def, StructuredTool):
        return tool_def

    sync_handler = tool_def.sync_handler
    async_handler = tool_def.handler

    def _wrapped_sync(**kwargs):
        return _prettify_result(sync_handler(**kwargs))

    async def _wrapped_async(**kwargs):
        return _prettify_result(await async_handler(**kwargs))

    return StructuredTool.from_function(
        name=tool_def.name,
        description=tool_def.description,
        func=_wrapped_sync if sync_handler else None,
        coroutine=_wrapped_async if async_handler else None,
        args_schema=tool_def.parameters,
    )


def to_langchain_list(
    tool_defs: list["Union[ToolDef, StructuredTool]"],
) -> list[StructuredTool]:
    """Convert a list of tools to LangChain StructuredTools.

    Args:
        tool_defs: List of framework-agnostic tool definitions or
            already constructed StructuredTool instances.

    Returns:
        List of LangChain StructuredTool instances.

    Example:
        >>> tools = to_langchain_list([tool1, tool2, tool3])
        >>> len(tools)
        3
    """
    return [to_langchain(td) for td in tool_defs]
