"""code_exec tool implementation with Python validation."""

import os
import subprocess
import sys
from typing import Annotated, Optional

from mcp.server.fastmcp import FastMCP

from atticus.tools.code_exec.validator import validate_python

mcp = FastMCP("code_exec")

DEFAULT_TIMEOUT = 10  # seconds
MAX_TIMEOUT = 600  # seconds


@mcp.tool()
def code_exec(
    code: Annotated[str, "Python code to execute. Use print() to return results."],
) -> str:
    """Execute a Python code snippet and return stdout.

    Use for data processing, calculations, and transformations.
    Standard library only: json, datetime, statistics, collections, math.
    Stateless - each call is independent.

    IMPORTANT: Only valid Python code is accepted. Shell commands, SQL, or
    other languages will be rejected.

    Example:
        data = [[1773106500000, 30335], [1773117300000, 14294]]
        total = sum(v for ts, v in data)
        print(f"Total: {total:,}")
    """
    return run_code(code)


def run_code(
    code: str,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    workdir: Optional[str] = None,
) -> str:
    """Execute Python code with configurable timeout and working directory.

    Args:
        code: Python source code to execute.
        timeout: Max execution time in seconds (capped at MAX_TIMEOUT).
        workdir: If set, enables filesystem access and sets cwd + CODE_EXEC_WORKDIR env var.
    """
    effective_timeout = min(timeout, MAX_TIMEOUT)
    allow_filesystem = workdir is not None

    validation = validate_python(code, allow_filesystem=allow_filesystem)
    if not validation.valid:
        return f"[rejected] Not valid Python: {validation.error}"

    env = os.environ.copy()
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": effective_timeout,
    }
    if workdir:
        os.makedirs(workdir, exist_ok=True)
        env["CODE_EXEC_WORKDIR"] = workdir
        kwargs["cwd"] = workdir
        kwargs["env"] = env

    try:
        result = subprocess.run(
            [sys.executable, "-c", code],
            **kwargs,
        )

        if result.returncode != 0:
            output = result.stdout
            if result.stderr:
                output += f"\n[stderr] {result.stderr}"
            output += f"\n[exit code: {result.returncode}]"
            return output

        return result.stdout or "<no output>"

    except subprocess.TimeoutExpired:
        return f"[error] Code execution timed out after {effective_timeout}s"
    except Exception as e:
        return f"[error] {type(e).__name__}: {e}"


def main():
    """Entry point for stdio server."""
    mcp.run()


if __name__ == "__main__":
    main()
