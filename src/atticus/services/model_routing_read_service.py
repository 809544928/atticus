"""Read aggregates for the multi-vendor routing dashboard tab.

Queries the ``atticus_model_routing`` measurement (per-attempt events emitted
by ``infra.metrics.model_routing``) through the same HTTP datasource used by
``langfuse_quality_read_service`` — so no extra auth/connection config on the
read path.

Two views:

1. ``get_routing_summary(start, end)`` — per-model and per-capacity-group totals
   over the window: call volume, success / 429 / failure counts, success rate
   and 429 rate.
2. ``get_routing_timeseries(start, end)`` — per-model, time-bucketed series
   (RPM, success rate, 429 rate) for trend charts; bucket width auto-scales
   with the window, RPM is normalised from the bucket width.

All values are JSON-safe and failures never raise — empty payloads keep the UI
renderable when InfluxDB is unavailable. The observation layer must never affect
routing decisions.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from atticus.infra.config import dynamic_settings
from atticus.infra.metrics.base import MEASUREMENT_MODEL_ROUTING

logger = logging.getLogger(__name__)

_DEFAULT_DATASOURCE_NAME = "influxdb-rhino"
_DEFAULT_RETENTION_POLICY = "one_month"

OUTCOME_SUCCESS = "success"
OUTCOME_FAILURE = "failure"
OUTCOME_REJECT = "reject"
_OUTCOMES = (OUTCOME_SUCCESS, OUTCOME_FAILURE, OUTCOME_REJECT)
_GROUP_TAG_KEYS = ("model", "capacity_group", "outcome")
_VALUE_COLUMNS = frozenset({"time", "c", "count", "latency_ms", "health"})


def _get_datasource_name() -> str:
    return (
        getattr(dynamic_settings, "influx_adoption_datasource_name", "") or _DEFAULT_DATASOURCE_NAME
    )


def _get_retention_policy() -> str:
    import json

    raw = getattr(dynamic_settings, "influx_write_config", "") or ""
    if isinstance(raw, str):
        raw = raw.strip()
    if not raw:
        return _DEFAULT_RETENTION_POLICY
    try:
        cfg = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning(
            "_get_retention_policy: failed to parse influx_write_config, using default: %s", e
        )
        return _DEFAULT_RETENTION_POLICY
    if isinstance(cfg, dict):
        rp = (cfg.get("rp") or "").strip()
        if rp:
            return rp
    return _DEFAULT_RETENTION_POLICY


def _from_clause() -> str:
    rp = _get_retention_policy()
    return f'"{rp}"."{MEASUREMENT_MODEL_ROUTING}"'


def _fmt_time(dt: datetime) -> str:
    utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


async def _query(statement: str) -> Any:
    from atticus.business.datasource_service import DataSourceService

    svc = DataSourceService()
    return await svc.execute_query(_get_datasource_name(), statement)


def _column_names(raw_cols: Any) -> list[str]:
    if not isinstance(raw_cols, list):
        return []
    return [c.get("name") if isinstance(c, dict) else str(c) for c in raw_cols]


def _normalize_time_value(val: Any) -> str:
    """Normalize Influx timestamps to UTC ISO8601 for the dashboard."""
    if val is None:
        return ""
    if isinstance(val, datetime):
        dt = val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(val, (int, float)) or (isinstance(val, str) and val.strip().isdigit()):
        ms = int(float(val))
        if ms < 10**12:
            ms *= 1000
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    text = str(val).strip()
    if not text:
        return ""
    if text.endswith("Z") or "+" in text or text.count("-") >= 2:
        return text
    return text


def _extract_grouped_series(raw: Any) -> list[tuple[dict[str, str], list[dict[str, Any]]]]:
    """Parse a ``GROUP BY`` response into ``[(tags_dict, [row_dicts])]``.

    Supports both native Influx ``results[*].series[*]`` payloads and the flat
    ``{columns, rows}`` shape returned by ``executeDatasourceQuery`` (YQG).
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
    if out:
        return out

    cols = _column_names(raw.get("columns"))
    rows_data = raw.get("rows")
    if not cols or not isinstance(rows_data, list):
        return out

    all_rows: list[dict[str, Any]] = []
    for row in rows_data:
        if not isinstance(row, (list, tuple)):
            continue
        item = dict(zip(cols, row))
        if "time" in item:
            item["time"] = _normalize_time_value(item.get("time"))
        all_rows.append(item)

    tag_keys = [k for k in _GROUP_TAG_KEYS if k in cols]
    if not tag_keys:
        tag_keys = [name for name in cols if name not in _VALUE_COLUMNS]

    tag_map: dict[str, list[dict[str, Any]]] = {}
    for row in all_rows:
        key = "/".join(str(row.get(k, "")) for k in tag_keys)
        tag_map.setdefault(key, []).append(row)

    for rows in tag_map.values():
        if not rows:
            continue
        tags = {k: str(rows[0].get(k, "")) for k in tag_keys if rows[0].get(k) is not None}
        out.append((tags, rows))
    return out


def _safe_int(val: Any) -> int:
    if val is None:
        return 0
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return 0


def _rate(numerator: int, total: int) -> float:
    return round(numerator / total * 100.0, 2) if total > 0 else 0.0


def _auto_interval_s(start: datetime, end: datetime) -> int:
    """Pick a bucket width (seconds) keeping ~30–300 points across the window."""
    span = max(60.0, (end - start).total_seconds())
    for width in (60, 300, 900, 1800, 3600, 7200, 21600, 86400):
        if span / width <= 300:
            return width
    return 86400


# ─────────────────────────── Summary ────────────────────────────


def _blank_counts() -> dict[str, int]:
    return {o: 0 for o in _OUTCOMES}


def _finalize_entity(name_key: str, name: str, counts: dict[str, int]) -> dict[str, Any]:
    total = sum(counts.values())
    return {
        name_key: name,
        "total": total,
        "success": counts[OUTCOME_SUCCESS],
        "failure": counts[OUTCOME_FAILURE],
        "reject": counts[OUTCOME_REJECT],
        "success_rate": _rate(counts[OUTCOME_SUCCESS], total),
        "reject_rate": _rate(counts[OUTCOME_REJECT], total),
    }


async def get_routing_summary(start: datetime, end: datetime) -> dict[str, Any]:
    """Per-model and per-group totals over ``[start, end)``. Never raises."""
    time_pred = f"time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}'"
    from_clause = _from_clause()

    try:
        count_stmt = (
            f'SELECT SUM("count") AS c '
            f"FROM {from_clause} WHERE {time_pred} "
            f'GROUP BY "model", "capacity_group", "outcome"'
        )
        count_raw = await _query(count_stmt)
    except Exception:
        logger.warning("get_routing_summary: query failed", exc_info=True)
        return {"models": [], "groups": []}

    m_counts: dict[str, dict[str, int]] = {}
    m_group: dict[str, str] = {}
    g_counts: dict[str, dict[str, int]] = {}

    for tags, rows in _extract_grouped_series(count_raw):
        model = str(tags.get("model") or "") or "unknown"
        group = str(tags.get("capacity_group") or "") or "unknown"
        outcome = str(tags.get("outcome") or "")
        if outcome not in _OUTCOMES or not rows:
            continue
        cnt = _safe_int(rows[0].get("c"))
        if cnt <= 0:
            continue
        m_counts.setdefault(model, _blank_counts())[outcome] += cnt
        m_group[model] = group
        g_counts.setdefault(group, _blank_counts())[outcome] += cnt

    models = [
        {
            **_finalize_entity("model", model, counts),
            "capacity_group": m_group.get(model, "unknown"),
        }
        for model, counts in m_counts.items()
    ]
    models.sort(key=lambda r: r["total"], reverse=True)

    groups = [
        _finalize_entity("capacity_group", group, counts) for group, counts in g_counts.items()
    ]
    groups.sort(key=lambda r: r["total"], reverse=True)

    return {"models": models, "groups": groups}


# ─────────────────────────── Timeseries ────────────────────────────


async def get_routing_timeseries(start: datetime, end: datetime) -> dict[str, Any]:
    """Per-model time-bucketed series over ``[start, end)``. Never raises.

    Shape::

        {
            "interval_s": 60,
            "series": [
                {
                    "model": "...",
                    "points": [
                        {"time": "...Z", "calls": N, "rpm": float,
                         "success_rate": 0-100, "reject_rate": 0-100},
                        ...
                    ],
                },
                ...
            ],
        }

    ``rpm`` (requests per minute) is normalised from the bucket width:
    ``calls * 60 / interval_s``. When the bucket is 1 minute, ``rpm == calls``.
    """
    interval_s = _auto_interval_s(start, end)
    time_pred = f"time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}'"
    from_clause = _from_clause()

    try:
        count_stmt = (
            f'SELECT SUM("count") AS c '
            f"FROM {from_clause} WHERE {time_pred} "
            f'GROUP BY time({interval_s}s), "model", "outcome" fill(0)'
        )
        count_raw = await _query(count_stmt)
    except Exception:
        logger.warning("get_routing_timeseries: query failed", exc_info=True)
        return {"interval_s": interval_s, "series": []}

    buckets: dict[str, dict[str, dict[str, int]]] = {}
    for tags, rows in _extract_grouped_series(count_raw):
        model = str(tags.get("model") or "") or "unknown"
        outcome = str(tags.get("outcome") or "")
        if outcome not in _OUTCOMES:
            continue
        per_time = buckets.setdefault(model, {})
        for row in rows:
            t = str(row.get("time") or "")
            if not t:
                continue
            slot = per_time.setdefault(t, _blank_counts())
            slot[outcome] += _safe_int(row.get("c"))

    rpm_factor = 60.0 / max(1, interval_s)

    series: list[dict[str, Any]] = []
    for model, per_time in buckets.items():
        points: list[dict[str, Any]] = []
        for t in sorted(per_time.keys()):
            counts = per_time[t]
            total = sum(counts.values())
            points.append(
                {
                    "time": t,
                    "calls": total,
                    "rpm": round(total * rpm_factor, 2),
                    "success_rate": _rate(counts[OUTCOME_SUCCESS], total),
                    "reject_rate": _rate(counts[OUTCOME_REJECT], total),
                }
            )
        if points:
            series.append({"model": model, "points": points})

    series.sort(key=lambda s: sum(p["calls"] for p in s["points"]), reverse=True)
    return {"interval_s": interval_s, "series": series}
