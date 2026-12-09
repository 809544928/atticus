"""Register SLS log tools with an MCP server."""

from __future__ import annotations

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from atticus.tools.logs.tools import (
    LogStatsTool,
    LogSearchTool,
    LogTraceTool,
)


def _escape_percent_for_cursor(s: str) -> str:
    """将 % 转为 %%，避免 Cursor 展示时 % 格式化报错。"""
    return s.replace("%", "%%")


_stats_tool: Optional[LogStatsTool] = None
_search_tool: Optional[LogSearchTool] = None
_trace_tool: Optional[LogTraceTool] = None


def _get_stats_tool() -> LogStatsTool:
    global _stats_tool
    if _stats_tool is None:
        _stats_tool = LogStatsTool()
    return _stats_tool


def _get_search_tool() -> LogSearchTool:
    global _search_tool
    if _search_tool is None:
        _search_tool = LogSearchTool()
    return _search_tool


def _get_trace_tool() -> LogTraceTool:
    global _trace_tool
    if _trace_tool is None:
        _trace_tool = LogTraceTool()
    return _trace_tool


def register(mcp: FastMCP) -> None:
    """Register log tools on the given FastMCP instance."""

    @mcp.tool()
    async def log_stats(
        start_time_ms: int,
        end_time_ms: int,
        analysis_type: str,
        app_name: str,
        query: Optional[str] = None,
        group_by: Optional[str] = "level",
        bucket_seconds: int = 60,
        top_n: int = 20,
        compare_periods: Optional[list[str]] = None,
    ) -> str:
        """Statistical analysis of logs. analysis_type: error_trend (time-bucketed ERROR counts with summary, spike detection, trend direction; supports compare_periods=['yesterday','last_week']), error_classify (group by field), pattern_detect (clustering). query: SLS filter, use '*' for all."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "analysis_type": analysis_type,
            "app_name": app_name,
            "group_by": group_by,
            "bucket_seconds": bucket_seconds,
            "top_n": top_n,
        }
        if query is not None:
            kwargs["query"] = query
        if compare_periods is not None:
            kwargs["compare_periods"] = compare_periods
        result = await _get_stats_tool()._run(**kwargs)
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def log_search(
        start_time_ms: int,
        end_time_ms: int,
        query: str,
        app_name: str,
        mode: str = "sample",
        limit: int = 50,
        top_n: int = 10,
    ) -> str:
        """Search logs. mode: cluster (group by pattern, top error patterns) or sample (raw logs). Best practice: cluster first then sample. query: fulltext or Boolean, avoid field:value."""
        result = await _get_search_tool()._run(
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            query=query,
            app_name=app_name,
            mode=mode,
            limit=limit,
            top_n=top_n,
        )
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def log_trace(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        trace_id: Optional[str] = None,
        request_id: Optional[str] = None,
        anchor_time_ms: Optional[int] = None,
        context_before: int = 10,
        context_after: int = 10,
    ) -> str:
        """Query logs by trace_id or request_id for request investigation. Provide anchor_time_ms for context (logs before/after)."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
            "context_before": context_before,
            "context_after": context_after,
        }
        if trace_id is not None:
            kwargs["trace_id"] = trace_id
        if request_id is not None:
            kwargs["request_id"] = request_id
        if anchor_time_ms is not None:
            kwargs["anchor_time_ms"] = anchor_time_ms
        result = await _get_trace_tool()._run(**kwargs)
        return _escape_percent_for_cursor(result)
