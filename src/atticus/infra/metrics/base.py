"""Shared constants and helpers for metrics emission.

Measurement names are intentionally hard-coded here (not in config): they
are a *schema* — once historical data is written under a name, changing it
breaks queries. If renaming is ever required, prefer dual-write → migrate.
"""

from __future__ import annotations

from typing import Optional

MEASUREMENT_LANGFUSE_TRACES = "langfuse_traces"
MEASUREMENT_AGENT_ERROR = "atticus_agent_error"
MEASUREMENT_QUERY_VALIDATOR = "atticus_query_validator"
MEASUREMENT_AGENT_CONCURRENCY = "atticus_agent_concurrency"
MEASUREMENT_TRACE_RECOVERY = "atticus_trace_recovery"
MEASUREMENT_MODEL_ROUTING = "atticus_model_routing"

_MAX_ERROR_MSG_LEN = 200


def normalize_tag(value: Optional[str], default: str = "unknown") -> str:
    """Normalize a string to something safe for use as an InfluxDB tag value.

    - None / empty / whitespace → ``default``
    - Strips surrounding whitespace
    - Replaces newlines with spaces (line protocol would otherwise misparse)
    """
    if value is None:
        return default
    s = str(value).strip()
    if not s:
        return default
    return s.replace("\n", " ").replace("\r", " ")
