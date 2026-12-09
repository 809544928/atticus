"""Emit classified runtime errors to the ``atticus_agent_error`` measurement.

Covers code-path failures that Langfuse doesn't observe (e.g. failures
before a trace is created, or wrapped in ``[Error] ...`` answers). The
``error_class`` tag normalizes raw exceptions into a small, queryable set
of categories.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from atticus.infra.influx_writer import InfluxPoint, get_influx_writer
from atticus.infra.metrics.base import (
    MEASUREMENT_AGENT_ERROR,
    normalize_tag,
)

logger = logging.getLogger(__name__)


def classify_error(exc: BaseException) -> str:
    """Map a raw exception to a small, stable set of error classes.

    Matching is best-effort; the default is ``internal``. v1 intentionally
    uses simple type + keyword checks; the classification can be refined
    in v2 without breaking the tag schema.
    """
    try:
        if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException)):
            return "timeout"
        msg = str(exc) if exc else ""
        msg_l = msg.lower()
        if "429" in msg or "rate" in msg_l and "limit" in msg_l:
            return "llm_rate_limit"
        if isinstance(exc, httpx.HTTPStatusError):
            try:
                code = exc.response.status_code
            except Exception:
                code = 0
            if code >= 500:
                return "upstream_5xx"
            if code == 403:
                return "permission_denied"
        if "permission" in msg_l or "403" in msg:
            return "permission_denied"
        if "tool" in msg_l and "fail" in msg_l:
            return "tool_call_failed"
        exc_name = type(exc).__name__.lower()
        if "tool" in exc_name:
            return "tool_call_failed"
        return "internal"
    except Exception:
        return "internal"


def emit(
    *,
    source: str,
    exc: Optional[BaseException] = None,
    error_class: Optional[str] = None,
    agent_name: Optional[str] = None,
    trace_id: Optional[str] = None,
    task_id: Optional[str] = None,
    error_msg: Optional[str] = None,
) -> None:
    """Emit one agent-error event. Never raises; never blocks.

    At least one of ``exc`` or ``error_class`` must be provided — if both
    are missing, the point is dropped silently.

    ``trace_id`` is the business / Langfuse trace ID (they are the same
    32-char hex since ``generate_trace_id`` now emits OTel-compliant
    IDs), enabling direct joins against ``request_logs`` and
    ``langfuse_traces``.
    """
    try:
        if error_class is None and exc is not None:
            error_class = classify_error(exc)
        if not error_class:
            return

        if error_msg is None and exc is not None:
            error_msg = str(exc)

        tags = {
            "source": normalize_tag(source),
            "error_class": normalize_tag(error_class, default="internal"),
        }
        fields: dict[str, object] = {
            "count": 1,
            "agent_name": agent_name or "",
            "trace_id": trace_id or "",
            "task_id": task_id or "",
        }
        point = InfluxPoint.now(
            measurement=MEASUREMENT_AGENT_ERROR,
            tags=tags,
            fields=fields,
        )
        get_influx_writer().emit(point)
    except Exception as exc2:
        logger.debug("agent_error.emit suppressed error: %s", exc2)
