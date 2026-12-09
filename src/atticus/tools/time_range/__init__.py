"""Time utilities for agents.

Provides deterministic time helpers so LLMs never "guess" current time or ranges.
"""

from __future__ import annotations

from atticus.tools.time_range.tools import get_time_tools, get_tool_defs

__all__ = ["get_time_tools", "get_tool_defs"]

