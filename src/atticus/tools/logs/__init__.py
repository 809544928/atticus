"""SLS Log tools package.

This package contains log-related tools backed by Aliyun SLS (Log Service).
Includes application log tools (log_stats/log_search/log_trace),
Istio sidecar access log tool (istio_access_log), and
K8s event query tool (k8s_event_query).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from langchain_core.tools import StructuredTool

    from atticus.tools.base import ToolDef

__all__ = [
    "get_log_tools",
    "get_tool_defs",
]


def get_tool_defs() -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for SLS log tools.

    Includes application log tools, Istio access log tool, and K8s event tool.

    Returns:
        List of ToolDef instances that can be converted to various formats.
    """
    from atticus.tools.logs.istio_tools import get_istio_tool_defs
    from atticus.tools.logs.k8s_event_tools import get_k8s_event_tool_defs
    from atticus.tools.logs.tools import get_tool_defs as _get_tool_defs

    defs = _get_tool_defs()
    defs.extend(get_istio_tool_defs())
    defs.extend(get_k8s_event_tool_defs())
    return defs


def get_log_tools() -> list["StructuredTool"]:
    """Factory to build SLS log tools.

    Returns a list of tools:
    - log_stats: Error trend, classification, pattern detection
    - log_search: Log sampling and clustering
    - log_trace: Trace-based log query and context
    - istio_access_log: Istio sidecar access log analysis
    - k8s_event_query: Kubernetes cluster event query
    """
    from atticus.tools.adapters.langchain import to_langchain_list

    return to_langchain_list(get_tool_defs())
