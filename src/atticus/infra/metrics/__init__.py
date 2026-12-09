"""Metrics emission helpers.

Business code calls one of the ``emit`` functions below; these wrap
``InfluxWriter`` with safe, non-blocking semantics:

- Never await network I/O
- Never raise
- No-op when the writer is unconfigured / not started

See ``specs/langfuse-quality-metrics/sketch.md`` for the full SLA.

Note: user feedback (chat / report adoption) is **not** emitted here.
Feedback is already aggregated from MongoDB (``request_logs.feedback``,
``reports.report_feedback``) by ``stats_store`` — duplicating it into
InfluxDB would be redundant.
"""

from atticus.infra.metrics import (
    agent_error,
    langfuse_traces,
    model_routing,
    query_validator,
    trace_lifecycle,
)
from atticus.infra.metrics.base import (
    MEASUREMENT_AGENT_CONCURRENCY,
    MEASUREMENT_AGENT_ERROR,
    MEASUREMENT_LANGFUSE_TRACES,
    MEASUREMENT_MODEL_ROUTING,
    MEASUREMENT_QUERY_VALIDATOR,
    MEASUREMENT_TRACE_RECOVERY,
)

__all__ = [
    "agent_error",
    "langfuse_traces",
    "model_routing",
    "query_validator",
    "trace_lifecycle",
    "MEASUREMENT_AGENT_CONCURRENCY",
    "MEASUREMENT_AGENT_ERROR",
    "MEASUREMENT_LANGFUSE_TRACES",
    "MEASUREMENT_MODEL_ROUTING",
    "MEASUREMENT_QUERY_VALIDATOR",
    "MEASUREMENT_TRACE_RECOVERY",
]
