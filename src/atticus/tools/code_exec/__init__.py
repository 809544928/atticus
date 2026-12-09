"""code_exec MCP server - Python code execution for data processing."""

from __future__ import annotations

from typing import Optional

from langchain_core.tools import StructuredTool

from atticus.tools.code_exec.server import mcp, run_code

# Export for CLI entry point
app = mcp

_BASE_DESCRIPTION = (
    "Execute a Python code snippet for data processing. Returns stdout. "
    "Most standard library modules are available (json, datetime, re, textwrap, collections, math, statistics, etc.). "
    "BLOCKED: file access (open/os), network (socket/http/requests), shell (subprocess), code execution (exec/eval), pickle. "
    "Print concise summaries — do NOT print raw large data. Use print() to return results."
)

_FS_DESCRIPTION = (
    "Execute a Python code snippet with file access. Returns stdout. "
    "Most standard library modules are available. "
    "File I/O enabled: read/write under $CODE_EXEC_WORKDIR (use os.environ['CODE_EXEC_WORKDIR']). "
    "Pattern: data = json.load(open(os.path.join(os.environ['CODE_EXEC_WORKDIR'], 'filename.json'))); process; print(summary). "
    "BLOCKED: network (socket/http/requests), shell (subprocess), code execution (exec/eval), pickle. "
    "Print concise summaries — do NOT print raw large data. "
    "Timeout: {timeout}s. Use print() to return results."
)


def get_code_exec_tools(
    *,
    session_dir: Optional[str] = None,
    timeout: int = 10,
) -> list[StructuredTool]:
    """Get code_exec as a LangChain tool for use in agents.

    Args:
        session_dir: If provided, enables filesystem access scoped to this directory.
        timeout: Max execution time in seconds.
    """
    if session_dir:
        description = _FS_DESCRIPTION.format(timeout=timeout)

        def _code_exec_fs(code: str) -> str:
            return run_code(code, timeout=timeout, workdir=session_dir)

        func = _code_exec_fs
    else:
        description = _BASE_DESCRIPTION

        def _code_exec(code: str) -> str:
            return run_code(code, timeout=timeout)

        func = _code_exec

    tool = StructuredTool.from_function(
        name="code_exec",
        description=description,
        func=func,
    )
    return [tool]
