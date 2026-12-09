"""Read aggregates for the Quality-Analysis dashboard tab.

Two measurement families are queried through the same HTTP datasource
endpoint used by ``influx_adoption_service`` (so no extra auth or
connection config is needed on the read path):

1. ``langfuse_traces`` — trace-level stats written by
   ``services/langfuse_trace_collector.py``. Exposed via
   ``get_kpis_with_prev(start, end)`` → failure rate, latency, cost.
2. ``atticus_agent_error`` — code-path failures emitted from
   ``infra.metrics.agent_error``. Exposed via
   ``get_agent_errors_with_prev(start, end)`` → total + breakdown
   by ``error_class`` / ``source``.

All response values are JSON-safe (``None`` for missing/invalid)
and failures never raise — returning empty payloads keeps the UI
renderable even when InfluxDB is unavailable.

Delta semantics for the KPI payload:

- ``failure_rate`` / ``avg_latency_ms`` / ``p95_latency_ms`` /
  ``avg_cost_usd`` / ``error_total`` — *higher is worse*,
  delta > 0 → regression.
- ``trace_count`` — *higher is better*; UI can interpret the sign
  accordingly.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from atticus.infra.config import dynamic_settings
from atticus.infra.metrics.base import (
    MEASUREMENT_AGENT_ERROR,
    MEASUREMENT_LANGFUSE_TRACES,
)

logger = logging.getLogger(__name__)

_DEFAULT_DATASOURCE_NAME = "influxdb-rhino"
_DEFAULT_RETENTION_POLICY = "one_month"


def _get_datasource_name() -> str:
    return (
        getattr(dynamic_settings, "influx_adoption_datasource_name", "") or _DEFAULT_DATASOURCE_NAME
    )


def _get_retention_policy() -> str:
    """Parse RP from ``influx_write_config.rp``, falling back to the default."""
    import json

    raw = getattr(dynamic_settings, "influx_write_config", "") or ""
    if isinstance(raw, str):
        raw = raw.strip()
    if not raw:
        return _DEFAULT_RETENTION_POLICY
    try:
        cfg = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return _DEFAULT_RETENTION_POLICY
    if isinstance(cfg, dict):
        rp = (cfg.get("rp") or "").strip()
        if rp:
            return rp
    return _DEFAULT_RETENTION_POLICY


def _fmt_time(dt: datetime) -> str:
    utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _from_clause() -> str:
    rp = _get_retention_policy()
    return f'"{rp}"."{MEASUREMENT_LANGFUSE_TRACES}"'


def _from_error_clause() -> str:
    rp = _get_retention_policy()
    return f'"{rp}"."{MEASUREMENT_AGENT_ERROR}"'


async def _query(statement: str) -> Any:
    from atticus.business.datasource_service import DataSourceService

    svc = DataSourceService()
    return await svc.execute_query(_get_datasource_name(), statement)


def _extract_single_row(raw: Any) -> dict[str, Any]:
    """Parse a single-row aggregate response. Returns {} on empty / error."""
    if not isinstance(raw, dict):
        return {}

    cols = raw.get("columns")
    rows = raw.get("rows")
    if isinstance(cols, list) and isinstance(rows, list) and rows:
        names = [c.get("name") if isinstance(c, dict) else str(c) for c in cols]
        return dict(zip(names, rows[0]))

    for res in raw.get("results") or []:
        for s in res.get("series") or []:
            cols = s.get("columns", [])
            values = s.get("values") or []
            if values:
                return dict(zip(cols, values[0]))
    return {}


def _extract_grouped_series(raw: Any) -> list[tuple[dict[str, str], list[dict[str, Any]]]]:
    """Parse a ``GROUP BY`` response into ``[(tags_dict, [row_dicts])]``.

    Only the Grafana-style shape returned by executeDatasourceQuery
    (``results[*].series[*].tags`` + ``columns`` + ``values``) carries
    tag values alongside rows — that's the format we need for grouped
    queries. The flat primary format (``{columns, rows}``) has no
    per-row tag metadata, so grouped queries always rely on the
    series shape below.
    """
    out: list[tuple[dict[str, str], list[dict[str, Any]]]] = []
    if not isinstance(raw, dict):
        return out
    for res in raw.get("results") or []:
        for s in res.get("series") or []:
            tags = s.get("tags") or {}
            cols = s.get("columns", [])
            rows = [dict(zip(cols, v)) for v in (s.get("values") or [])]
            out.append((tags, rows))
    return out


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _safe_int(val: Any) -> int:
    if val is None:
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


async def get_kpis(start: datetime, end: datetime) -> dict[str, Any]:
    """Return KPI aggregates for ``[start, end)``.

    Shape::

        {
            "trace_count":      int,
            "failed_count":     int,
            "failure_rate":     float,  # %, 0.0 when no traces
            "avg_latency_ms":   float | None,
            "p95_latency_ms":   float | None,
            "avg_cost_usd":     float | None,  # per-trace average (USD)
        }

    Returns zeros on empty / error (never raises).
    """
    try:
        statement = (
            "SELECT "
            'COUNT("is_failed") AS trace_count, '
            'SUM("is_failed") AS failed_count, '
            'MEAN("latency_ms") AS avg_latency_ms, '
            'PERCENTILE("latency_ms", 95) AS p95_latency_ms, '
            'MEAN("cost_usd") AS avg_cost_usd '
            f"FROM {_from_clause()} "
            f"WHERE time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}'"
        )
        raw = await _query(statement)
    except Exception:
        logger.warning("get_kpis: query failed", exc_info=True)
        return _empty_kpis()

    row = _extract_single_row(raw)
    trace_count = _safe_int(row.get("trace_count"))
    failed_count = _safe_int(row.get("failed_count"))
    failure_rate = (failed_count / trace_count * 100.0) if trace_count > 0 else 0.0

    return {
        "trace_count": trace_count,
        "failed_count": failed_count,
        "failure_rate": round(failure_rate, 2),
        "avg_latency_ms": _round(_safe_float(row.get("avg_latency_ms")), 1),
        "p95_latency_ms": _round(_safe_float(row.get("p95_latency_ms")), 1),
        "avg_cost_usd": _round(_safe_float(row.get("avg_cost_usd")), 4),
    }


async def get_cost_by_agent(start: datetime, end: datetime) -> dict[str, float]:
    """Return ``{agent_name: total_cost_usd}`` for ``[start, end)`` from MongoDB.

    数据源：``request_logs.llm_cost``，由 ``langfuse_trace_collector`` 旁路写入。
    切换自 InfluxDB ``langfuse_traces``，以摆脱 RP / Langfuse 在线依赖；接口
    签名与返回口径不变，调用方（dashboard/tag-stats、skill 等）无感知。

    Returns an empty dict on empty / error (never raises).
    """
    from atticus.infra.database import RequestLogStore

    return await RequestLogStore().aggregate_cost_by_agent(start, end)


async def _get_cost_by_agent_influx_backup(
    start: datetime, end: datetime
) -> dict[str, float]:
    """Backup: 旧的 InfluxDB ``langfuse_traces`` 实现。

    保留作为切换后的对照口径（``scripts/cost_source_diff.py`` 直接调用），并
    用于一旦 Mongo 路径出问题时一行切回主路径。观察一周稳定后可整体删除。
    """
    try:
        statement = (
            'SELECT SUM("cost_usd") AS total_cost '
            f"FROM {_from_clause()} "
            f"WHERE time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}' "
            'GROUP BY "agent_name"'
        )
        raw = await _query(statement)
    except Exception:
        logger.warning("_get_cost_by_agent_influx_backup: query failed", exc_info=True)
        return {}

    result: dict[str, float] = {}
    for tags, rows in _extract_grouped_series(raw):
        agent_name = (tags or {}).get("agent_name") or ""
        if not agent_name:
            continue
        total = 0.0
        for row in rows:
            val = _safe_float(row.get("total_cost"))
            if val is not None:
                total += val
        result[agent_name] = round(total, 6)
    return result


def _round(val: Optional[float], digits: int) -> Optional[float]:
    if val is None:
        return None
    return round(val, digits)


def _empty_kpis() -> dict[str, Any]:
    return {
        "trace_count": 0,
        "failed_count": 0,
        "failure_rate": 0.0,
        "avg_latency_ms": None,
        "p95_latency_ms": None,
        "avg_cost_usd": None,
    }


def _pct_delta(current: Optional[float], previous: Optional[float]) -> Optional[float]:
    """Return percentage change ``(current-previous)/previous * 100``.

    Returns ``None`` when either value is ``None`` or when ``previous`` is
    zero (undefined change).
    """
    if current is None or previous is None:
        return None
    try:
        prev = float(previous)
        curr = float(current)
    except (TypeError, ValueError):
        return None
    if prev == 0.0:
        return None
    return round((curr - prev) / prev * 100.0, 2)


async def get_kpis_with_prev(start: datetime, end: datetime) -> dict[str, Any]:
    """Return current-window KPIs alongside the preceding window and per-metric delta.

    The previous window has the same length and ends exactly at ``start``.
    """
    delta = end - start
    prev_start = start - delta
    prev_end = start

    current = await get_kpis(start, end)
    previous = await get_kpis(prev_start, prev_end)

    delta_pct: dict[str, Optional[float]] = {}
    for key in (
        "trace_count",
        "failed_count",
        "failure_rate",
        "avg_latency_ms",
        "p95_latency_ms",
        "avg_cost_usd",
    ):
        delta_pct[key] = _pct_delta(current.get(key), previous.get(key))

    return {
        "current": current,
        "previous": previous,
        "delta_pct": delta_pct,
        "window": {
            "start": _fmt_time(start),
            "end": _fmt_time(end),
            "prev_start": _fmt_time(prev_start),
            "prev_end": _fmt_time(prev_end),
        },
    }


# ─────────────────────────── Agent errors ────────────────────────────


def _empty_errors() -> dict[str, Any]:
    return {"total": 0, "by_class": [], "by_source": []}


async def get_agent_errors(start: datetime, end: datetime) -> dict[str, Any]:
    """Return agent-error aggregates for ``[start, end)``.

    Shape::

        {
            "total":     int,
            "by_class":  [{"error_class": "timeout",    "count": 3}, ...],
            "by_source": [{"source":      "inspection", "count": 5}, ...],
        }

    Rows are sorted by ``count`` descending. Returns zeros / empty
    lists on empty / error (never raises).
    """
    time_pred = f"time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}'"
    from_clause = _from_error_clause()

    try:
        by_class_stmt = (
            f'SELECT SUM("count") AS error_count '
            f"FROM {from_clause} WHERE {time_pred} "
            f'GROUP BY "error_class"'
        )
        by_source_stmt = (
            f'SELECT SUM("count") AS error_count '
            f"FROM {from_clause} WHERE {time_pred} "
            f'GROUP BY "source"'
        )
        by_class_raw = await _query(by_class_stmt)
        by_source_raw = await _query(by_source_stmt)
    except Exception:
        logger.warning("get_agent_errors: query failed", exc_info=True)
        return _empty_errors()

    by_class: list[dict[str, Any]] = []
    total = 0
    for tags, rows in _extract_grouped_series(by_class_raw):
        if not rows:
            continue
        cnt = _safe_int(rows[0].get("error_count"))
        if cnt <= 0:
            continue
        by_class.append(
            {
                "error_class": str(tags.get("error_class") or "") or "unknown",
                "count": cnt,
            }
        )
        total += cnt
    by_class.sort(key=lambda r: r["count"], reverse=True)

    by_source: list[dict[str, Any]] = []
    for tags, rows in _extract_grouped_series(by_source_raw):
        if not rows:
            continue
        cnt = _safe_int(rows[0].get("error_count"))
        if cnt <= 0:
            continue
        by_source.append(
            {
                "source": str(tags.get("source") or "") or "unknown",
                "count": cnt,
            }
        )
    by_source.sort(key=lambda r: r["count"], reverse=True)

    return {"total": total, "by_class": by_class, "by_source": by_source}


async def get_agent_errors_with_prev(start: datetime, end: datetime) -> dict[str, Any]:
    """Return current-window agent errors + prev-window delta.

    ``by_class`` and ``by_source`` reflect the **current** window
    only; callers compare ``total`` / ``total_prev`` for trend
    rendering. The previous window has the same length and ends
    exactly at ``start``.
    """
    delta = end - start
    prev_start = start - delta
    prev_end = start

    current = await get_agent_errors(start, end)
    previous = await get_agent_errors(prev_start, prev_end)

    return {
        "current": current,
        "previous": {"total": previous.get("total", 0)},
        "delta_pct": {
            "total": _pct_delta(current.get("total"), previous.get("total")),
        },
        "window": {
            "start": _fmt_time(start),
            "end": _fmt_time(end),
            "prev_start": _fmt_time(prev_start),
            "prev_end": _fmt_time(prev_end),
        },
    }
