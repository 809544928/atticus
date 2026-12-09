"""Langfuse query tools for the Quality-Risk Analyst Agent.

Tools:
- ``langfuse_get_trace``: tRPC-based, returns trace + observations skeleton.
- ``langfuse_get_observation``: tRPC-based, returns single observation with full I/O.
- ``langfuse_get_session``: Public API-based, returns session info + trace list.
- ``record_triage_result``: audit-only tool for Stage A triage decisions.
"""

from __future__ import annotations

from langchain_core.tools import StructuredTool

__all__ = ["get_langfuse_query_tools", "get_langfuse_analysis_tools"]


def get_langfuse_query_tools() -> list[StructuredTool]:
    """Full tool set including triage — used by the scan pipeline."""
    from atticus.tools.langfuse_query.tools import (
        langfuse_get_observation,
        langfuse_get_session,
        langfuse_get_trace,
        record_triage_result,
    )

    return [
        langfuse_get_trace,
        langfuse_get_observation,
        langfuse_get_session,
        record_triage_result,
    ]


def get_langfuse_analysis_tools() -> list[StructuredTool]:
    """Analysis-only tools (no triage) — used by the discuss scenario."""
    from atticus.tools.langfuse_query.tools import (
        langfuse_get_observation,
        langfuse_get_session,
        langfuse_get_trace,
    )

    return [langfuse_get_trace, langfuse_get_observation, langfuse_get_session]
