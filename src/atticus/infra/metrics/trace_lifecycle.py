"""Emit trace lifecycle and recovery metrics to InfluxDB."""

from __future__ import annotations

import logging
from collections import Counter
from typing import Iterable

from atticus.infra.influx_writer import InfluxPoint, get_influx_writer
from atticus.infra.metrics.base import (
    MEASUREMENT_AGENT_CONCURRENCY,
    MEASUREMENT_TRACE_RECOVERY,
    normalize_tag,
)

logger = logging.getLogger(__name__)


def emit_agent_concurrency_snapshot(snapshot: Iterable[dict]) -> None:
    """Emit current per-agent running counts.

    ``snapshot`` is the return value of ``trace_lifecycle.get_agent_concurrency_snapshot``.
    """
    try:
        writer = get_influx_writer()
        for item in snapshot:
            agent_name = item.get("agentName") or item.get("agent_name")
            running = int(item.get("running") or 0)
            limit = int(item.get("limit") or 0)
            usage_ratio = float(running / limit) if limit > 0 else 0.0
            writer.emit(
                InfluxPoint.now(
                    measurement=MEASUREMENT_AGENT_CONCURRENCY,
                    tags={"agent_name": normalize_tag(agent_name)},
                    fields={
                        "running": running,
                        "limit": limit,
                        "usage_ratio": usage_ratio,
                    },
                )
            )
    except Exception as exc:
        logger.exception("trace_lifecycle.emit_agent_concurrency_snapshot suppressed error: %s", exc)


def emit_trace_recovery_results(events: Iterable[dict]) -> None:
    """Emit recovery result counts grouped by agent/source/reason/action."""
    try:
        counter: Counter[tuple[str, str, str, str]] = Counter()
        for event in events:
            counter[
                (
                    normalize_tag(event.get("agent_name")),
                    normalize_tag(event.get("source")),
                    normalize_tag(event.get("reason")),
                    normalize_tag(event.get("action")),
                )
            ] += 1

        if not counter:
            return

        writer = get_influx_writer()
        for (agent_name, source, reason, action), count in counter.items():
            writer.emit(
                InfluxPoint.now(
                    measurement=MEASUREMENT_TRACE_RECOVERY,
                    tags={
                        "agent_name": agent_name,
                        "source": source,
                        "reason": reason,
                        "action": action,
                    },
                    fields={"count": int(count)},
                )
            )
    except Exception as exc:
        logger.debug("trace_lifecycle.emit_trace_recovery_results suppressed error: %s", exc)
