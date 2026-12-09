"""Emit per-trace data points to the ``langfuse_traces`` measurement.

Used by the Yjob-scheduled Langfuse trace collector (see
``services/langfuse_trace_collector.py``). Consumers query this
measurement to compute failure rate, latency, cost and count over
arbitrary windows via InfluxQL.
"""

from __future__ import annotations

import logging
from typing import Optional

from atticus.infra.influx_writer import InfluxPoint, get_influx_writer
from atticus.infra.metrics.base import MEASUREMENT_LANGFUSE_TRACES, normalize_tag

logger = logging.getLogger(__name__)


def emit(
    *,
    trace_id: str,
    start_time_ns: int,
    latency_ms: float,
    source: Optional[str] = None,
    agent_name: Optional[str] = None,
    model: Optional[str] = None,
    env: Optional[str] = None,
    status: str = "success",
    cost_usd: Optional[float] = None,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    observation_count: Optional[int] = None,
    is_failed: bool = False,
    is_high_cost: bool = False,
    is_long_trace: bool = False,
) -> None:
    """Emit one Langfuse trace as an InfluxDB point.

    ``trace_id`` serves as both the Langfuse UI primary key and Atticus'
    own business ``trace_id`` — ``generate_trace_id`` now emits the
    Langfuse / OTel compliant 32-char hex, so the same value threads
    through MongoDB ``request_logs.trace_id``, InfluxDB, and the
    Langfuse UI with no mapping required.

    Never raises. Never blocks. No-op when the writer isn't started.
    """
    try:
        tags = {
            "source": normalize_tag(source),
            "agent_name": normalize_tag(agent_name),
            "model": normalize_tag(model),
            "env": normalize_tag(env, default="prod"),
            "status": normalize_tag(status, default="success"),
        }
        fields: dict[str, object] = {
            "trace_id": trace_id or "",
            "latency_ms": float(latency_ms or 0.0),
            "is_failed": 1 if is_failed else 0,
            "is_high_cost": 1 if is_high_cost else 0,
            "is_long_trace": 1 if is_long_trace else 0,
        }
        if cost_usd is not None:
            fields["cost_usd"] = float(cost_usd)
        if input_tokens is not None:
            fields["input_tokens"] = int(input_tokens)
        if output_tokens is not None:
            fields["output_tokens"] = int(output_tokens)
        if observation_count is not None:
            fields["observation_count"] = int(observation_count)

        point = InfluxPoint(
            measurement=MEASUREMENT_LANGFUSE_TRACES,
            tags=tags,
            fields=fields,
            timestamp_ns=int(start_time_ns),
        )
        get_influx_writer().emit(point)
    except Exception as exc:
        logger.debug("langfuse_traces.emit suppressed error: %s", exc)
