"""Emit grammar-harness validator events to the ``atticus_query_validator``
measurement.

Every call to
:func:`atticus.tools.custom_metrics.query_validator.validate_query` should
result in exactly one metric point:

- ``event=passed`` — query cleared all applicable layers.
- ``event=rejected`` — at least one layer produced errors.

Tags (low-cardinality) are used for grouping / alerting; fields carry the
high-cardinality context we want to inspect in a specific drill-down.

Tags:
    event         : "passed" | "rejected"
    db_type       : normalized engine id (``mysql`` / ``clickhouse`` / ...)
    layer         : earliest failing layer (``safety`` | ``heuristic`` |
                    ``structure`` | ``dryrun``); ``"none"`` when passed.
    agent_name    : from RequestContext when available, else ``unknown``.

Fields:
    count             : always 1 (for aggregation ease).
    error_count       : number of errors produced by the validator.
    first_error       : first error message (truncated to keep the point
                        small), useful for at-a-glance dashboards.
    has_corrected_query : 1 if auto-correct produced a suggestion, else 0.
    datasource_name   : the target datasource name when available.

Never raises, never blocks — a metrics failure must never impact the
real query path.
"""

from __future__ import annotations

import logging
from typing import Optional

from atticus.infra.influx_writer import InfluxPoint, get_influx_writer
from atticus.infra.metrics.base import MEASUREMENT_QUERY_VALIDATOR, normalize_tag
from atticus.infra.request_context import get_request_context

logger = logging.getLogger(__name__)

_FIRST_ERROR_MAX_LEN = 200


def _truncate(msg: Optional[str], limit: int = _FIRST_ERROR_MAX_LEN) -> str:
    if not msg:
        return ""
    s = str(msg).replace("\n", " ").replace("\r", " ")
    if len(s) <= limit:
        return s
    return s[: limit - 3] + "..."


def _resolve_agent_name(explicit: Optional[str]) -> str:
    if explicit:
        return explicit
    try:
        ctx = get_request_context()
        if ctx and getattr(ctx, "agent_name", None):
            return ctx.agent_name or "unknown"
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def emit_validation_event(
    *,
    db_type: str,
    passed: bool,
    layer: Optional[str] = None,
    errors: Optional[list[str]] = None,
    corrected_query: Optional[str] = None,
    datasource_name: Optional[str] = None,
    agent_name: Optional[str] = None,
) -> None:
    """Emit one validator event. Never raises; never blocks.

    Args:
        db_type: Normalized engine id. Empty / None is tagged as ``unknown``.
        passed: Whether the validator returned ``valid=True``.
        layer: Earliest failing layer. Ignored when ``passed=True``.
        errors: Error list from the validator. Used to derive
            ``error_count`` and ``first_error``.
        corrected_query: Auto-correct suggestion if any.
        datasource_name: Target datasource name (field, not tag — it can
            be high-cardinality in clusters with many datasources).
        agent_name: Overrides the value resolved from RequestContext.
    """
    try:
        errs = errors or []
        event_tag = "passed" if passed else "rejected"
        layer_tag = "none" if passed else (layer or "unknown")
        tags = {
            "event": event_tag,
            "db_type": normalize_tag(db_type, default="unknown"),
            "layer": normalize_tag(layer_tag, default="unknown"),
            "agent_name": normalize_tag(_resolve_agent_name(agent_name)),
        }
        fields: dict[str, object] = {
            "count": 1,
            "error_count": len(errs),
            "first_error": _truncate(errs[0]) if errs else "",
            "has_corrected_query": 1 if corrected_query else 0,
            "datasource_name": datasource_name or "",
        }
        point = InfluxPoint.now(
            measurement=MEASUREMENT_QUERY_VALIDATOR,
            tags=tags,
            fields=fields,
        )
        get_influx_writer().emit(point)
    except Exception as exc:  # noqa: BLE001
        logger.debug("query_validator metrics emission suppressed: %s", exc)
