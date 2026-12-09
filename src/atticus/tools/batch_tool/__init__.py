"""Batch tool-call executor with file output.

Provides a ``batch_tool_call`` tool that executes multiple LangChain tool
calls in a single agent turn, writing results as NDJSON to the session
filesystem. The LLM receives only a short summary + file path, keeping
context flat. The wrapped tools commonly come from MCP servers but can be
any LangChain ``StructuredTool``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import StructuredTool

from atticus.tools.batch_tool.executor import BatchToolExecutor
from atticus.tools.batch_tool.schema import BatchToolCallInput

logger = logging.getLogger(__name__)

_DESCRIPTION = (
    "Execute multiple tool calls in one batch and write all results to an NDJSON file. "
    "Use when calling the same tool many times (e.g. verifying 100+ items, fetching N hosts). "
    "Returns a short summary that already includes a `sample` of the first 1–2 rows so you can "
    "see the schema immediately — DO NOT issue a duplicate direct call to peek at the response "
    "shape, and DO NOT read_file just to learn the columns. Read the file only when you need to "
    "process all rows (code_exec, templated mode).\n\n"
    "Two modes — pick whichever needs less output from you:\n\n"
    "1) EXPLICIT — provide `calls` directly:\n"
    "   batch_tool_call(\n"
    '     calls=[{tool:"vsVerifyYaml", args:{host:"x.com"}}, ...],\n'
    '     output_file="/large_tool_results/verify-results.ndjson",\n'
    "   )\n\n"
    "2) TEMPLATED — provide `tool` + `from_file` + `args_template`; the executor reads\n"
    "   each NDJSON row from from_file and renders one call per row. Best when the row\n"
    "   list already lives in a file (e.g. produced by a previous batch_tool_call). Avoids\n"
    "   enumerating hundreds of arg dicts in your output.\n"
    "   batch_tool_call(\n"
    '     tool="vsVerifyYaml",\n'
    '     from_file="/large_tool_results/eu-test.all_rows.ndjson",\n'
    "     args_template={\n"
    '       "kube-entry-env": "test",\n'
    '       "originalVsName":      "${item.originalVsName}",\n'
    '       "originalVsNamespace": "${item.originalVsNamespace}",\n'
    "     },\n"
    '     output_file="/large_tool_results/eu-test.yamls.ndjson",\n'
    "   )\n\n"
    "Template syntax: `${field}` substitutes row[field] (type preserved when used alone).\n"
    "`${a.b.c}` walks nested dicts. CRITICAL: rows produced by `result_path` are wrapped\n"
    "as `{batch_idx, tool, args, status, item:{<business fields>}, ...}`, so to reach the\n"
    "business fields you must write `${item.foo}`, NOT `${foo}`. The `sample` field in the\n"
    "returned summary shows the exact row shape — read it before writing the template.\n"
    "Filters: `${field|split:DELIM:IDX}`, `${field|before:DELIM}`, `${field|after:DELIM}`,\n"
    "`${field|default:VALUE}`. Chain filters with `|`; separate filter args with `:`.\n\n"
    "Common params:\n"
    '- output_file: virtual path, e.g. "/large_tool_results/my-results.ndjson" '
    "(must start with /large_tool_results/; auto-generated if empty)\n"
    "- append: if true, append to existing file (default false)\n"
    '- mode: "concurrent" (default, parallel + retry) or "sequential" (one-by-one in order;\n'
    "  use for paginated APIs that forbid concurrent access)\n"
    "- result_path: dotted path on each call's result to flatten paginated wrappers.\n"
    '  Example: result_path="result.body.list" — if the value is a list, each item becomes\n'
    "  its own NDJSON row under `item`. Skips a code_exec round to unwrap nested results.\n\n"
    "Pagination example (page wrapper → flat rows in one call):\n"
    "  batch_tool_call(\n"
    '     calls=[{tool:"vsVerifyListPage", args:{pageSize:500, pageToken:"0"}}],\n'
    '     output_file="/large_tool_results/all-rows.ndjson",\n'
    '     result_path="result.body.list",\n'
    "   )"
)


def _build_handler(executor: BatchToolExecutor):
    """Build the async handler closure over the executor instance."""

    async def _handle(
        calls: list[dict] | None = None,
        output_file: str = "",
        append: bool = False,
        mode: str = "concurrent",
        tool: str | None = None,
        from_file: str | None = None,
        args_template: dict | None = None,
        result_path: str | None = None,
    ) -> str:
        try:
            parsed_input = BatchToolCallInput(
                calls=calls,
                output_file=output_file,
                append=append,
                mode=mode,
                tool=tool,
                from_file=from_file,
                args_template=args_template,
                result_path=result_path,
            )
        except Exception as e:
            return json.dumps({"error": f"input validation failed: {e}"}, ensure_ascii=False)

        if parsed_input.calls is not None:
            summary = await executor.execute_batch(
                calls=parsed_input.calls,
                output_file=parsed_input.output_file,
                append=parsed_input.append,
                mode=parsed_input.mode,
                result_path=parsed_input.result_path,
            )
        else:
            summary = await executor.execute_templated(
                tool=parsed_input.tool or "",
                from_file=parsed_input.from_file or "",
                args_template=parsed_input.args_template or {},
                output_file=parsed_input.output_file,
                append=parsed_input.append,
                mode=parsed_input.mode,
                result_path=parsed_input.result_path,
            )
        return json.dumps(summary, ensure_ascii=False)

    return _handle


def get_batch_tools(
    *,
    session_dir: str,
    available_tools: list[Any],
) -> list[StructuredTool]:
    """Create the batch_tool_call LangChain tool.

    Args:
        session_dir: Absolute path to the session artifacts directory
            (same as code_exec's workdir and the CompositeBackend root).
        available_tools: List of LangChain StructuredTool instances the
            batch tool is allowed to dispatch (typically loaded from MCP
            servers, but any StructuredTool works). Their names form the
            allowed-tools whitelist.

    Returns:
        A single-element list containing the batch_tool_call tool.
    """
    if not session_dir:
        logger.debug("batch_tool: no session_dir, skipping")
        return []

    if not available_tools:
        logger.debug("batch_tool: no tools available, skipping")
        return []

    tool_map: dict[str, Any] = {}
    for t in available_tools:
        name = getattr(t, "name", None)
        if name:
            tool_map[name] = t

    if not tool_map:
        return []

    executor = BatchToolExecutor(
        session_dir=session_dir,
        tools=tool_map,
        allowed_tools=set(tool_map.keys()),
    )

    handler = _build_handler(executor)

    tool = StructuredTool.from_function(
        name="batch_tool_call",
        description=_DESCRIPTION,
        coroutine=handler,
        args_schema=BatchToolCallInput,
    )
    return [tool]
