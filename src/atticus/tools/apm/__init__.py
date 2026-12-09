"""APM tools package.

This package contains APM-related tools and clients (e.g., Rhino APM).
Each tool should live in its own module and expose a class that can be
instantiated with business-specific context (e.g. app_name).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from langchain_core.tools import StructuredTool

from atticus.tools.apm.change_events import APMChangeEventsInput, RhinoChangeEventsTool
from atticus.tools.apm.golden_metrics import APMGoldenMetricsInput, RhinoGoldenMetricsTool
from atticus.tools.apm.jvm_metrics import APMJvmMetricsInput, RhinoJvmMetricsTool
from atticus.tools.apm.pod_rank import APMRankPodsInput, APMRankPodsTool
from atticus.tools.apm.runtime_metrics import APMRuntimeMetricsInput, RhinoRuntimeMetricsTool
from atticus.tools.apm.overview import APMOverviewInput, APMOverviewTool

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

__all__ = [
    "get_apm_tools",
    "APMOverviewTool",
    "get_tool_defs",
    "RhinoChangeEventsTool",
    "RhinoGoldenMetricsTool",
    "APMRankPodsTool",
    "RhinoJvmMetricsTool",
    "RhinoRuntimeMetricsTool",
]


def get_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for APM tools.

    This returns ToolDef instances that can be converted to various formats.
    Includes time tools, APM tools, and log tools.

    Note: app_name is now a required parameter in each tool's input schema,
    allowing the LLM to specify which service to query (supports multi-service analysis).

    Returns:
        List of ToolDef instances.
    """
    from atticus.tools.base import ToolDef
    from atticus.tools.logs import get_tool_defs as get_log_tool_defs
    from atticus.tools.time_range import get_tool_defs as get_time_tool_defs

    tool_defs: list[ToolDef] = []

    # Time tools
    tool_defs.extend(get_time_tool_defs())

    # APM tools - create instances to get handlers
    change_events = RhinoChangeEventsTool()
    golden_metrics = RhinoGoldenMetricsTool()
    pod_rank = APMRankPodsTool()
    jvm_metrics = RhinoJvmMetricsTool()
    runtime_metrics = RhinoRuntimeMetricsTool()
    overview = APMOverviewTool()

    tool_defs.extend([
        ToolDef(
            name="apm_query_change_events",
            description="Query change events (deploy/config). Region auto-resolved.",
            parameters=APMChangeEventsInput,
            handler=change_events._run,
        ),
        ToolDef(
            name="apm_query_golden_metrics",
            description=(
                "Query golden metrics from Rhino APM (overview + timeseries). "
                "Returns JSON with meta/overview/timeseries/errors."
            ),
            parameters=APMGoldenMetricsInput,
            handler=golden_metrics._run,
        ),
        ToolDef(
            name="apm_rank_pods",
            description=(
                "Rank pods by runtime or JVM metrics. "
                "scope=runtime: cpuUsage/memUsage/restartCount/unhealthyCount. "
                "scope=jvm: gcCount/gcCost/heapUsage/nonHeapUsed (Java only)."
            ),
            parameters=APMRankPodsInput,
            handler=pod_rank._run,
        ),
        ToolDef(
            name="apm_query_jvm_metrics",
            description="Query JVM metrics for a specific pod.",
            parameters=APMJvmMetricsInput,
            handler=jvm_metrics._run,
        ),
        ToolDef(
            name="apm_query_runtime_metrics",
            description=(
                "Query runtime metrics (CPU, memory, GC, threads) for service or pod. "
                "Use metrics=[cpu,mem,gcCost,gcCount,threadCount]."
            ),
            parameters=APMRuntimeMetricsInput,
            handler=runtime_metrics._run,
        ),
        ToolDef(
            name="apm_overview",
            description="One-shot APM overview: fetches golden metrics + change events + anomaly detection. ",
            parameters=APMOverviewInput,
            handler=overview._run,
        )
    ])

    # SLS Log tools
    tool_defs.extend(get_log_tool_defs())

    return tool_defs


def get_apm_tools() -> list[StructuredTool]:
    """Factory to build APM tools.

    Note: app_name is now a required parameter in each tool's input schema,
    allowing the LLM to specify which service to query.
    """
    from atticus.tools.adapters.langchain import to_langchain_list

    tools: list[StructuredTool] = []

    # Convert ToolDef-based tools
    tools.extend(to_langchain_list(get_tool_defs()))

    return tools
