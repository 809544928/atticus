"""Emit per-call model-routing events to ``atticus_model_routing``.

One point per pool-routed LLM call, so the dashboard can show each model/group's
success rate, 429 rate, QPS and health over time, and derive a capacity-ceiling
estimate (QPS-vs-429 knee).

``limit`` is intentionally **not** a field — it is derived at read time from the
QPS/429 time-series, not persisted (see the spec). Mirrors ``agent_error.emit``:
never raises, never blocks, no-op when the writer is unconfigured.
"""

from __future__ import annotations

import logging
from typing import Optional

from atticus.infra.influx_writer import InfluxPoint, get_influx_writer
from atticus.infra.metrics.base import MEASUREMENT_MODEL_ROUTING, normalize_tag

logger = logging.getLogger(__name__)

_VALID_OUTCOMES = {"success", "failure", "reject"}


def emit(
    *,
    model: str,
    capacity_group: str,
    outcome: str,
    latency_ms: Optional[float] = None,
    health: Optional[float] = None,
) -> None:
    """Emit one model-routing event. Never raises; never blocks.

    ``outcome`` is one of ``success`` | ``failure`` | ``reject`` (429).
    """
    try:
        if outcome not in _VALID_OUTCOMES:
            return
        tags = {
            "model": normalize_tag(model),
            "capacity_group": normalize_tag(capacity_group),
            "outcome": outcome,
        }
        fields: dict[str, object] = {"count": 1}
        if latency_ms is not None:
            fields["latency_ms"] = float(latency_ms)
        if health is not None:
            fields["health"] = float(health)
        point = InfluxPoint.now(measurement=MEASUREMENT_MODEL_ROUTING, tags=tags, fields=fields)
        get_influx_writer().emit(point)
    except Exception as exc:
        logger.debug("model_routing.emit suppressed error: %s", exc)
