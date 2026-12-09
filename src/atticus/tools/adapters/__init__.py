"""Tool adapters for converting ToolDef to framework-specific formats.

This package provides adapters to convert the foundation ToolDef type
to various framework formats:

- langchain: Convert to LangChain StructuredTool
- claude (future): Convert to Claude SDK tool format

Usage:
    from atticus.tools.base import ToolDef
    from atticus.tools.adapters.langchain import to_langchain, to_langchain_list

    # Single tool
    langchain_tool = to_langchain(my_tool_def)

    # List of tools
    langchain_tools = to_langchain_list([tool1, tool2, tool3])
"""

from atticus.tools.adapters.langchain import to_langchain, to_langchain_list

__all__ = ["to_langchain", "to_langchain_list"]
