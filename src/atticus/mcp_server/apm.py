"""Register APM tools with an MCP server."""

from __future__ import annotations

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from atticus.tools.apm.change_events import RhinoChangeEventsTool
from atticus.tools.apm.golden_metrics import RhinoGoldenMetricsTool
from atticus.tools.apm.jvm_metrics import RhinoJvmMetricsTool
from atticus.tools.apm.pod_rank import APMRankPodsTool
from atticus.tools.apm.overview import APMOverviewTool
from atticus.tools.apm.runtime_metrics import RhinoRuntimeMetricsTool


def _escape_percent_for_cursor(s: str) -> str:
    """将 % 转为 %%，避免 Cursor 展示时 % 格式化报错。"""
    return s.replace("%", "%%")


# Lazy singletons (APM clients may need config/env)
_change_events: Optional[RhinoChangeEventsTool] = None
_golden_metrics: Optional[RhinoGoldenMetricsTool] = None
_pod_rank: Optional[APMRankPodsTool] = None
_jvm_metrics: Optional[RhinoJvmMetricsTool] = None
_runtime_metrics: Optional[RhinoRuntimeMetricsTool] = None
_overview: Optional[APMOverviewTool] = None


def _get_change_events() -> RhinoChangeEventsTool:
    global _change_events
    if _change_events is None:
        _change_events = RhinoChangeEventsTool()
    return _change_events


def _get_golden_metrics() -> RhinoGoldenMetricsTool:
    global _golden_metrics
    if _golden_metrics is None:
        _golden_metrics = RhinoGoldenMetricsTool()
    return _golden_metrics


def _get_pod_rank() -> APMRankPodsTool:
    global _pod_rank
    if _pod_rank is None:
        _pod_rank = APMRankPodsTool()
    return _pod_rank


def _get_jvm_metrics() -> RhinoJvmMetricsTool:
    global _jvm_metrics
    if _jvm_metrics is None:
        _jvm_metrics = RhinoJvmMetricsTool()
    return _jvm_metrics


def _get_runtime_metrics() -> RhinoRuntimeMetricsTool:
    global _runtime_metrics
    if _runtime_metrics is None:
        _runtime_metrics = RhinoRuntimeMetricsTool()
    return _runtime_metrics


def _get_overview() -> APMOverviewTool:
    global _overview
    if _overview is None:
        _overview = APMOverviewTool()
    return _overview


def register(mcp: FastMCP) -> None:
    """Register APM tools on the given FastMCP instance."""

    @mcp.tool()
    async def apm_query_change_events(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        app_list: Optional[list[str]] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> str:
        """Query change events (deploy/config). Region auto-resolved. start_time_ms/end_time_ms in epoch ms."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
            "page": page,
            "page_size": page_size,
        }
        if app_list is not None:
            kwargs["app_list"] = app_list
        result = await _get_change_events()._run(**kwargs)
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def apm_query_golden_metrics(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        pod: Optional[str] = None,
        include_overview: bool = True,
        series: Optional[list[str]] = None,
    ) -> str:
        """Query golden metrics (overview + timeseries). Returns JSON: meta/overview/timeseries/errors. series: sla/qps/latency_p99_ms/upstream_error_qps/downstream_error_qps/gc/cpu/mem etc."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
            "include_overview": include_overview,
        }
        if pod is not None:
            kwargs["pod"] = pod
        if series is not None:
            kwargs["series"] = series
        result = await _get_golden_metrics()._run(**kwargs)
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def apm_rank_pods(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        scope: str,
        order_by: Optional[str] = None,
        order: str = "desc",
        top_n: int = 10,
    ) -> str:
        """Rank pods by runtime or JVM metrics. scope=runtime: cpuUsage/memUsage/restartCount/unhealthyCount. scope=jvm: gcCount/gcCost/heapUsage/nonHeapUsed (Java only). order: asc/desc."""
        result = await _get_pod_rank()._run(
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            app_name=app_name,
            scope=scope,
            order_by=order_by,
            order=order,
            top_n=top_n,
        )
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def apm_query_jvm_metrics(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        pod: str,
        container: Optional[str] = None,
        metrics: Optional[list[str]] = None,
        max_concurrency: int = 3,
    ) -> str:
        """Query JVM timeseries for a pod. metrics: threads/classes/heap/memPool/gcCount/gcCost. Default: ["threads"]."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
            "pod": pod,
            "max_concurrency": max_concurrency,
        }
        if container is not None:
            kwargs["container"] = container
        if metrics is not None:
            kwargs["metrics"] = metrics
        result = await _get_jvm_metrics()._run(**kwargs)
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def apm_query_runtime_metrics(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        pod: str,
        container: Optional[str] = None,
        metrics: Optional[list[str]] = None,
        max_concurrency: int = 3,
    ) -> str:
        """Query runtime timeseries for a pod. metrics: cpu/mem/podNet/podIn/podOut/podCnt/cpuThrottled/file. Default: ["cpu"]."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
            "pod": pod,
            "max_concurrency": max_concurrency,
        }
        if container is not None:
            kwargs["container"] = container
        if metrics is not None:
            kwargs["metrics"] = metrics
        result = await _get_runtime_metrics()._run(**kwargs)
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def apm_overview(
        start_time_ms: int,
        end_time_ms: int,
        app_name: str,
        latency_p99_threshold_ms: Optional[float] = None,
        error_rate_threshold: Optional[float] = None,
        sla_threshold: Optional[float] = None,
    ) -> str:
        """One-shot APM overview: golden metrics + change events + anomaly detection. Optionally pass thresholds (latency_p99_threshold_ms, error_rate_threshold 0-1, sla_threshold 0-1)."""
        kwargs: dict[str, Any] = {
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "app_name": app_name,
        }
        if latency_p99_threshold_ms is not None:
            kwargs["latency_p99_threshold_ms"] = latency_p99_threshold_ms
        if error_rate_threshold is not None:
            kwargs["error_rate_threshold"] = error_rate_threshold
        if sla_threshold is not None:
            kwargs["sla_threshold"] = sla_threshold
        result = await _get_overview()._run(**kwargs)
        return _escape_percent_for_cursor(result)
