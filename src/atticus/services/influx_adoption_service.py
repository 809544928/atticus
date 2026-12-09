"""InfluxDB adoption metrics for TICKET_PROCESS_ATTICUS measurement.

Queries adoption data (adopted/not-adopted) written by the Java side via
the DatasourceService HTTP query endpoint (same as custom_metrics tools).

Available tags:  adopted, agentName, groupId, nodeId, reportVersion
Available fields: ticketId, configId, responseTimeMs, count
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

_DEFAULT_DATASOURCE_NAME = "influxdb-rhino"
_MEASUREMENT = "ticket_process_atticus"
_RETENTION_POLICY = "one_month"
_FROM = f'"{_RETENTION_POLICY}"."{_MEASUREMENT}"'


def _get_datasource_name() -> str:
    return (
        getattr(dynamic_settings, "influx_adoption_datasource_name", "") or _DEFAULT_DATASOURCE_NAME
    )


def _fmt_time(dt: datetime) -> str:
    utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _where(
    start: datetime, end: datetime, group_id: Optional[str], service_name: Optional[str]
) -> str:
    w = f"time >= '{_fmt_time(start)}' AND time < '{_fmt_time(end)}'"
    if group_id:
        w += f" AND \"groupId\" = '{group_id}'"
    if service_name:
        w += f" AND \"nodeId\" = '{service_name}'"
    return w


async def _query(statement: str) -> Any:
    from atticus.business.datasource_service import DataSourceService

    svc = DataSourceService()
    return await svc.execute_query(_get_datasource_name(), statement)


# ── Response parsing helpers ──


def _extract_single_series(raw: Any) -> list[dict[str, Any]]:
    """Parse flat response (no GROUP BY tags)."""
    if not isinstance(raw, dict):
        return []
    cols = raw.get("columns")
    rows = raw.get("rows")
    if isinstance(cols, list) and isinstance(rows, list):
        names = [c.get("name") if isinstance(c, dict) else str(c) for c in cols]
        return [dict(zip(names, r)) for r in rows]
    for res in raw.get("results") or []:
        for s in res.get("series") or []:
            cols = s.get("columns", [])
            return [dict(zip(cols, v)) for v in s.get("values", [])]
    return []


def _extract_grouped_series(raw: Any) -> list[tuple[dict[str, str], list[dict[str, Any]]]]:
    """Parse GROUP BY response into [(tags_dict, [row_dicts])]."""
    out: list[tuple[dict[str, str], list[dict[str, Any]]]] = []
    if not isinstance(raw, dict):
        return out
    for res in raw.get("results") or []:
        for s in res.get("series") or []:
            tags = s.get("tags") or {}
            cols = s.get("columns", [])
            rows = [dict(zip(cols, v)) for v in s.get("values", [])]
            out.append((tags, rows))
    if not out:
        cols = raw.get("columns")
        rows_data = raw.get("rows")
        if isinstance(cols, list) and isinstance(rows_data, list):
            names = [c.get("name") if isinstance(c, dict) else str(c) for c in cols]
            all_rows = [dict(zip(names, r)) for r in rows_data]
            _TAG_KEYS = ("agentName", "adopted", "nodeId", "groupId", "reportVersion")
            tag_map: dict[str, list[dict]] = {}
            for r in all_rows:
                key = "/".join(str(r.get(k, "")) for k in _TAG_KEYS)
                tag_map.setdefault(key, []).append(r)
            for rows in tag_map.values():
                if rows:
                    tags = {
                        k: str(rows[0].get(k, "")) for k in _TAG_KEYS if rows[0].get(k) is not None
                    }
                    out.append((tags, rows))
    return out


def _safe_int(val: Any) -> int:
    if val is None:
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        return round(float(val), 1)
    except (ValueError, TypeError):
        return None


# ── Public API ──


async def get_adoption_stats(
    start: datetime,
    end: datetime,
    *,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
) -> dict[str, Any]:
    """Ticket-level adoption metrics from InfluxDB.

    All counts are distinct ticket counts (not raw row counts).
    reportVersion='0' means no report was generated; these are excluded
    from adoption rate calculation.
    """
    w = _where(start, end, group_id, service_name)
    result: dict[str, Any] = {
        "total_tickets": 0,
        "reported_tickets": 0,
        "unreported_tickets": 0,
        "report_rate": 0.0,
        "adopted_tickets": 0,
        "adoption_rate": 0.0,
        "avg_response_time_ms": None,
        "p50_response_time_ms": None,
        "p95_response_time_ms": None,
        "by_version": [],
        "by_service": [],
    }

    w_reported = w + " AND \"reportVersion\" != '0'"

    async def _q_ticket_counts():
        q = (
            f'SELECT COUNT(DISTINCT("ticketId")) AS tkt '
            f'FROM {_FROM} WHERE {w} GROUP BY "reportVersion", "adopted"'
        )
        return await _query(q)

    async def _q_response_time():
        q = (
            f'SELECT MEAN("responseTimeMs") AS avg_resp, '
            f'PERCENTILE("responseTimeMs", 50) AS p50, '
            f'PERCENTILE("responseTimeMs", 95) AS p95 '
            f"FROM {_FROM} WHERE {w_reported} AND \"adopted\" = 'true'"
        )
        return await _query(q)

    async def _q_by_service():
        if service_name:
            return None
        q = (
            f'SELECT COUNT(DISTINCT("ticketId")) AS tkt '
            f'FROM {_FROM} WHERE {w_reported} GROUP BY "nodeId", "adopted"'
        )
        return await _query(q)

    # All three InfluxDB queries in parallel
    ticket_raw, resp_raw, svc_raw = await asyncio.gather(
        _q_ticket_counts(),
        _q_response_time(),
        _q_by_service(),
        return_exceptions=True,
    )

    # 1. Ticket counts
    if not isinstance(ticket_raw, BaseException):
        try:
            total = 0
            unreported = 0
            adopted = 0
            version_map: dict[str, dict[str, int]] = {}

            for tags, rows in _extract_grouped_series(ticket_raw):
                if not rows:
                    continue
                cnt = _safe_int(rows[0].get("tkt"))
                rv = tags.get("reportVersion", "0")
                adopted_flag = tags.get("adopted", "false")
                total += cnt

                if rv not in version_map:
                    version_map[rv] = {"adopted": 0, "not_adopted": 0}

                if rv == "0":
                    unreported += cnt
                    version_map[rv]["not_adopted"] += cnt
                elif adopted_flag == "true":
                    adopted += cnt
                    version_map[rv]["adopted"] += cnt
                else:
                    version_map[rv]["not_adopted"] += cnt

            reported = total - unreported
            result["total_tickets"] = total
            result["reported_tickets"] = reported
            result["unreported_tickets"] = unreported
            result["report_rate"] = round(reported / total, 4) if total > 0 else 0.0
            result["adopted_tickets"] = adopted
            result["adoption_rate"] = round(adopted / reported, 4) if reported > 0 else 0.0

            merged: dict[str, dict[str, int]] = {}
            for rv, d in version_map.items():
                bucket = rv if rv == "0" or _safe_int(rv) <= 2 else "3+"
                if bucket not in merged:
                    merged[bucket] = {"adopted": 0, "not_adopted": 0}
                merged[bucket]["adopted"] += d["adopted"]
                merged[bucket]["not_adopted"] += d["not_adopted"]

            def _sort_key(k: str) -> int:
                if k == "0":
                    return 0
                if k == "3+":
                    return 3
                return _safe_int(k)

            by_version = []
            for rv in sorted(merged.keys(), key=_sort_key):
                d = merged[rv]
                rv_total = d["adopted"] + d["not_adopted"]
                if rv_total == 0:
                    continue
                if rv == "0":
                    label = "未出报告"
                elif rv == "3+":
                    label = "第 3+ 版"
                else:
                    label = f"第 {rv} 版"
                by_version.append(
                    {
                        "version": rv,
                        "label": label,
                        "total": rv_total,
                        "adopted": d["adopted"],
                        "adoption_rate": round(d["adopted"] / rv_total, 4) if rv_total > 0 else 0.0,
                        "adopt_share": round(d["adopted"] / adopted, 4) if adopted > 0 else 0.0,
                    }
                )
            result["by_version"] = by_version
        except Exception:
            logger.warning("Failed to parse adoption totals", exc_info=True)
    else:
        logger.warning("InfluxDB ticket counts query failed: %s", ticket_raw)

    # 2. Response time stats
    if not isinstance(resp_raw, BaseException):
        try:
            rows = _extract_single_series(resp_raw)
            if rows:
                r = rows[0]
                result["avg_response_time_ms"] = _safe_float(r.get("avg_resp"))
                result["p50_response_time_ms"] = _safe_float(r.get("p50"))
                result["p95_response_time_ms"] = _safe_float(r.get("p95"))
        except Exception:
            logger.warning("Failed to parse response time stats", exc_info=True)
    else:
        logger.warning("InfluxDB response time query failed: %s", resp_raw)

    # 3. By service
    if svc_raw is not None and not isinstance(svc_raw, BaseException):
        try:
            result["by_service"] = _aggregate_by_tag(svc_raw, "nodeId", include_resp=False)
        except Exception:
            logger.warning("Failed to parse adoption by service", exc_info=True)

    return result


async def get_adoption_by_config(
    start: datetime,
    end: datetime,
    *,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
    config_ids: Optional[list[str]] = None,
) -> dict[str, dict[str, Any]]:
    """Per-configId adoption counts from InfluxDB.

    Returns {configId: {"adopted": N, "first_adopted": N,
    "all_report_keys": set[(tid, ver)], "adopted_report_keys": set[(tid, ver)]}}
    where adopted/first_adopted are distinct ticket counts.
    Rate calculation is left to the caller.

    If config_ids is provided, only those configIds are included in the
    result (filtered in Python since configId is a field, not a tag).
    """
    w = _where(start, end, group_id, service_name)
    w_reported = w + " AND \"reportVersion\" != '0'"

    try:
        q = (
            f'SELECT "ticketId", "configId", "adopted", "reportVersion" '
            f"FROM {_FROM} WHERE {w_reported} LIMIT 5000"
        )
        raw = await _query(q)
        rows = _extract_single_series(raw)
    except Exception:
        logger.warning("Failed to query adoption by config", exc_info=True)
        return {}

    id_set = set(config_ids) if config_ids else None
    config_map: dict[str, dict[str, set]] = {}
    for r in rows:
        cid_raw = r.get("configId")
        tid = r.get("ticketId")
        if not cid_raw or not tid:
            continue
        cid = str(int(cid_raw)) if isinstance(cid_raw, (int, float)) else str(cid_raw)
        if id_set and cid not in id_set:
            continue
        tid_key = str(int(tid)) if isinstance(tid, (int, float)) else str(tid)
        if cid not in config_map:
            config_map[cid] = {
                "adopted": set(),
                "first_adopted": set(),
                "all_report_keys": set(),
                "adopted_report_keys": set(),
            }
        adopted_flag = str(r.get("adopted", "false")).lower()
        rv = str(r.get("reportVersion", "0"))
        rv_int = _safe_int(rv)
        if rv_int > 0:
            report_key = (tid_key, rv_int)
            config_map[cid]["all_report_keys"].add(report_key)
            if adopted_flag == "true":
                config_map[cid]["adopted_report_keys"].add(report_key)
        if adopted_flag == "true":
            config_map[cid]["adopted"].add(tid_key)
            if rv == "1":
                config_map[cid]["first_adopted"].add(tid_key)

    return {
        cid: {
            "adopted": len(sets["adopted"]),
            "first_adopted": len(sets["first_adopted"]),
            "all_report_keys": sets["all_report_keys"],
            "adopted_report_keys": sets["adopted_report_keys"],
        }
        for cid, sets in config_map.items()
    }


async def get_adopted_ticket_ids(
    start: datetime,
    end: datetime,
    *,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
) -> set[str]:
    """Return ticket ids that have at least one adopted report."""
    w = _where(start, end, group_id, service_name)
    w_reported = w + " AND \"reportVersion\" != '0'"

    try:
        q = f'SELECT "ticketId", "adopted" FROM {_FROM} WHERE {w_reported} LIMIT 5000'
        raw = await _query(q)
        rows = _extract_single_series(raw)
    except Exception:
        logger.warning("Failed to query adopted ticket ids", exc_info=True)
        return set()

    adopted_ids: set[str] = set()
    for r in rows:
        adopted_flag = str(r.get("adopted", "false")).lower() == "true"
        if not adopted_flag:
            continue
        tid_raw = r.get("ticketId")
        if tid_raw is None:
            continue
        tid = str(int(tid_raw)) if isinstance(tid_raw, (int, float)) else str(tid_raw)
        adopted_ids.add(tid)
    return adopted_ids


async def get_all_processed_report_keys(
    start: datetime,
    end: datetime,
    *,
    group_id: Optional[str] = None,
    service_name: Optional[str] = None,
) -> tuple[set[tuple[str, int]], set[tuple[str, int]]]:
    """Return (all_report_keys, adopted_report_keys) from InfluxDB.

    Each key is a (ticketId, reportVersion) tuple representing one report.
    all_report_keys: reports with reportVersion != '0' (processed by business).
    adopted_report_keys: subset where adopted = 'true'.
    """
    w = _where(start, end, group_id, service_name)
    w_reported = w + " AND \"reportVersion\" != '0'"

    try:
        q = (
            f'SELECT "ticketId", "adopted", "reportVersion" '
            f"FROM {_FROM} WHERE {w_reported} LIMIT 5000"
        )
        raw = await _query(q)
        rows = _extract_single_series(raw)
    except Exception:
        logger.warning("Failed to query all processed report keys", exc_info=True)
        return set(), set()

    all_keys: set[tuple[str, int]] = set()
    adopted_keys: set[tuple[str, int]] = set()
    for r in rows:
        tid_raw = r.get("ticketId")
        rv_raw = r.get("reportVersion")
        if tid_raw is None or rv_raw is None:
            continue
        tid = str(int(tid_raw)) if isinstance(tid_raw, (int, float)) else str(tid_raw)
        rv = _safe_int(rv_raw)
        if rv == 0:
            continue
        key = (tid, rv)
        all_keys.add(key)
        if str(r.get("adopted", "false")).lower() == "true":
            adopted_keys.add(key)
    return all_keys, adopted_keys


def _aggregate_by_tag(
    raw: Any,
    tag_name: str,
    include_resp: bool = True,
) -> list[dict[str, Any]]:
    """Aggregate GROUP BY tag, adopted into per-tag ticket stats."""
    tag_map: dict[str, dict[str, Any]] = {}

    for tags, rows in _extract_grouped_series(raw):
        if not rows:
            continue
        r = rows[0]
        name = tags.get(tag_name) or "unknown"
        adopted_flag = tags.get("adopted", "false")
        cnt = _safe_int(r.get("tkt"))

        if name not in tag_map:
            tag_map[name] = {"adopted": 0, "not_adopted": 0, "avg_resp_adopted": None}
        if adopted_flag == "true":
            tag_map[name]["adopted"] += cnt
            if include_resp:
                tag_map[name]["avg_resp_adopted"] = _safe_float(r.get("avg_resp"))
        else:
            tag_map[name]["not_adopted"] += cnt

    out = []
    for name, d in sorted(tag_map.items(), key=lambda x: -(x[1]["adopted"] + x[1]["not_adopted"])):
        total = d["adopted"] + d["not_adopted"]
        item: dict[str, Any] = {
            "name": name,
            "total": total,
            "adopted": d["adopted"],
            "adoption_rate": round(d["adopted"] / total, 4) if total > 0 else 0.0,
        }
        if include_resp and d["avg_resp_adopted"] is not None:
            item["avg_response_time_ms"] = d["avg_resp_adopted"]
        out.append(item)
    return out
