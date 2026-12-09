"""Quality Risk Control API routes.

- GET  /atticus/quality-risk/stats             — Dashboard tab: anomaly stats & trends
- GET  /atticus/quality-risk/reports           — List scan reports
- GET  /atticus/quality-risk/reports/:id       — Get a single report
- POST /atticus/quality-risk/scan              — Trigger manual scan
- GET  /atticus/quality-risk/actions/active    — Active restrictions (from Redis)
- GET  /atticus/quality-risk/actions           — Audit log (from MongoDB)
- POST /atticus/quality-risk/actions           — Create restriction
- POST /atticus/quality-risk/actions/revoke    — Revoke restriction by type+target
- POST /atticus/quality-risk/actions/sync      — Manual Redis sync from MongoDB

Reports are stored in the shared ``reports`` collection (report_type="quality_risk")
to reuse the discuss/update infrastructure.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Query, Request

from atticus.infra.auth import get_current_user
from atticus.infra.config import get_config_value
from atticus.infra.quality_risk_store import QualityRiskStore
from atticus.infra.risk_control_cache import (
    add_restrictions,
    get_restrictions,
    remove_restriction,
    sync_from_mongo,
)
from atticus.infra.timezone import SHANGHAI_TZ, now_utc, utc_to_shanghai
from atticus.infra.trace_id_util import generate_uuid as _gen_uuid
from atticus.models.common_schemas import StatusInfo
from atticus.models.quality_risk_schemas import (
    AnomalyStats,
    CreateRiskActionRequest,
    QualityRiskStatsBody,
    QualityRiskStatsResponse,
    RevokeRestrictionRequest,
    RiskActionListResponse,
    RiskReportListResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/quality-risk", tags=["quality-risk"])


# ──────────────────── Risk-control viewers (permission) ─────────────────────────


def _get_risk_control_viewer_ids() -> list[str]:
    raw = get_config_value("risk_control_viewers", "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


@router.get("/viewers")
async def list_risk_control_viewers():
    """Return employee numbers who can view the risk-control console."""
    ids = _get_risk_control_viewer_ids()
    return {"status": StatusInfo.success(), "body": {"userIds": ids}}


# ──────────────────── Target search (for create modal) ──────────────────────────


@router.get("/targets/inspections")
async def search_inspection_targets(
    keyword: str = Query("", description="按名称模糊搜索"),
    limit: int = Query(10, ge=1, le=50),
):
    """Search inspection tasks for the create-action modal."""
    from atticus.infra.inspection_store import InspectionTaskStore

    store = InspectionTaskStore()
    docs, _ = await store.list_tasks(skip=0, limit=limit, name_keyword=keyword or None)
    items = []
    for d in docs:
        operators = list(d.get("operators") or [])
        created_by = (d.get("created_by") or "").strip()
        if created_by and created_by not in operators:
            operators.append(created_by)
        items.append(
            {
                "id": str(d["_id"]),
                "name": d.get("name") or "",
                "notify_group": d.get("notify_group") or "",
                "notify_persons": d.get("notify_persons") or [],
                "operators": operators,
            }
        )
    return {"status": StatusInfo.success(), "body": {"items": items}}


@router.get("/targets/agents")
async def search_agent_targets(
    keyword: str = Query("", description="按名称模糊搜索"),
    limit: int = Query(10, ge=1, le=50),
):
    """Search agents for the create-action modal."""
    from atticus.infra.agent_config_store import AgentConfigStore

    agent_store = AgentConfigStore()
    if agent_store.db is None:
        return {"status": StatusInfo.success(), "body": {"items": []}}

    collection = agent_store.db[agent_store.collection_name]
    filt: dict[str, Any] = dict(agent_store._active_filter)
    if keyword and keyword.strip():
        filt["agent_name"] = {"$regex": keyword.strip(), "$options": "i"}
    try:
        cursor = collection.find(filt).sort("agent_name", 1).limit(limit)
        agent_docs = await cursor.to_list(length=limit)
    except Exception:
        logger.exception("Failed to search agent targets")
        agent_docs = []

    items = []
    for d in agent_docs:
        operators = list(d.get("operators") or [])
        created_by = (d.get("created_by") or "").strip()
        if created_by and created_by not in operators:
            operators.append(created_by)
        items.append(
            {
                "id": str(d["_id"]),
                "name": d.get("agent_name") or "",
                "description": d.get("description") or "",
                "operators": operators,
            }
        )
    return {"status": StatusInfo.success(), "body": {"items": items}}


# ──────────────────── Time parsing (reuse dashboard pattern) ────────────────────

RANGE_PRESETS: dict[str, int] = {
    "1h": 60,
    "3h": 180,
    "1d": 1440,
    "7d": 10080,
    "30d": 43200,
}


def _parse_time_range(
    start: Optional[str],
    end: Optional[str],
    range_preset: Optional[str],
) -> tuple[datetime, datetime]:
    now_sh = datetime.now(SHANGHAI_TZ)
    now_utc_dt = now_sh.astimezone(timezone.utc)

    if start and end:
        try:
            s = datetime.fromisoformat(start)
            e = datetime.fromisoformat(end)
            if s.tzinfo is None:
                s = s.replace(tzinfo=SHANGHAI_TZ)
            if e.tzinfo is None:
                e = e.replace(tzinfo=SHANGHAI_TZ)
            return s.astimezone(timezone.utc), e.astimezone(timezone.utc)
        except ValueError:
            pass

    minutes = RANGE_PRESETS.get(range_preset or "1d", 1440)
    return now_utc_dt - timedelta(minutes=minutes), now_utc_dt


def _serialize_doc(doc: dict) -> dict:
    """Make a Mongo doc JSON-serializable."""
    if doc is None:
        return {}
    doc.pop("_id", None)
    for k, v in doc.items():
        if isinstance(v, datetime):
            local = utc_to_shanghai(v)
            doc[k] = (local or v).isoformat()
    return doc


# ──────────────────── Helpers: query reports from shared collection ────────────────────


async def _list_quality_risk_reports(
    db,
    skip: int = 0,
    limit: int = 20,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> tuple[list[dict[str, Any]], int]:
    """Query the shared reports collection for quality_risk reports."""
    if db is None:
        return [], 0
    collection = db["reports"]
    filt: dict[str, Any] = {"report_type": "quality_risk"}
    if start or end:
        ts_filt: dict[str, Any] = {}
        if start:
            ts_filt["$gte"] = start
        if end:
            ts_filt["$lte"] = end
        filt["created_at"] = ts_filt
    try:
        total = await collection.count_documents(filt)
        cursor = collection.find(filt).sort("created_at", -1).skip(skip).limit(limit)
        docs = await cursor.to_list(length=limit)
        return docs, total
    except Exception as e:
        logger.error("Failed to list quality_risk reports: %s", e)
        return [], 0


def _risk_types_from_meta(meta: dict[str, Any]) -> list[str]:
    raw = meta.get("risk_types")
    if isinstance(raw, list) and raw:
        return [str(x) for x in raw]
    ann = meta.get("anomalies")
    if isinstance(ann, list):
        types: list[str] = []
        for a in ann:
            if isinstance(a, dict) and a.get("risk_type"):
                types.append(str(a["risk_type"]))
        return list(dict.fromkeys(types))
    return []


def _extract_ai_section(content: str) -> str:
    if not content:
        return ""
    ai_idx = content.find("## AI 分析")
    if ai_idx < 0:
        return content[:500] if len(content) > 10 else ""
    after = content[ai_idx + len("## AI 分析") :].strip()
    end_idx = after.find("## ")
    return after[:end_idx].strip() if end_idx > 0 else after.strip()


def _bucket_day_shanghai(dt: Any) -> str:
    if not isinstance(dt, datetime):
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = utc_to_shanghai(dt)
    if local is None:
        return dt.strftime("%Y-%m-%d")
    return local.strftime("%Y-%m-%d")


def _parse_detected_at_utc(val: Any) -> datetime | None:
    """Parse ``detected_at`` from stored anomaly item; return timezone-aware UTC or None."""
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val
    else:
        s = str(val).strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _report_row_from_doc(doc: dict[str, Any]) -> dict[str, Any]:
    meta = doc.get("metadata") or {}
    risk_types = _risk_types_from_meta(meta)
    primary = risk_types[0] if risk_types else ""
    items = meta.get("anomaly_items") or meta.get("anomalies") or []

    anomaly_details: list[dict[str, Any]] = []
    user_id = meta.get("user_id")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            anomaly_details.append(
                {
                    "risk_type": item.get("risk_type", ""),
                    "value": item.get("value"),
                    "unit": item.get("unit", ""),
                    "threshold": item.get("threshold"),
                    "detail": str(item.get("detail", ""))[:200],
                }
            )
            if not user_id and item.get("user_id"):
                user_id = item["user_id"]

    langfuse_url = meta.get("langfuse_url", "")
    if not langfuse_url and doc.get("ticket_id"):
        from atticus.services.quality_risk_scan import (
            build_langfuse_url,
            langfuse_entity_for_ticket_id,
        )

        entity, entity_id = langfuse_entity_for_ticket_id(doc["ticket_id"], risk_types)
        langfuse_url = build_langfuse_url(entity, entity_id)

    event_time: datetime | None = None
    if isinstance(items, list):
        event_utc_max: datetime | None = None
        for item in items:
            if not isinstance(item, dict):
                continue
            parsed = _parse_detected_at_utc(item.get("detected_at"))
            if parsed and (event_utc_max is None or parsed > event_utc_max):
                event_utc_max = parsed
        if event_utc_max is not None:
            # Keep timezone-aware UTC datetime; _serialize_doc will handle conversion
            event_time = event_utc_max

    return {
        "report_id": doc.get("report_id", ""),
        "ticket_id": doc.get("ticket_id", ""),
        "risk_types": risk_types,
        "risk_type": primary,
        "trace_id": meta.get("trace_id") or doc.get("ticket_id", ""),
        "session_id": meta.get("session_id"),
        "user_id": user_id,
        "langfuse_url": langfuse_url,
        "created_at": doc.get("created_at"),
        "event_time": event_time,
        "anomaly_details": anomaly_details,
    }


async def _fetch_quality_risk_reports_in_range(
    db,
    start: datetime,
    end: datetime,
    limit: int = 2000,
) -> list[dict[str, Any]]:
    if db is None:
        return []
    collection = db["reports"]
    filt: dict[str, Any] = {
        "report_type": "quality_risk",
        "created_at": {"$gte": start, "$lte": end},
    }
    try:
        cursor = collection.find(filt).sort("created_at", -1).limit(limit)
        return await cursor.to_list(length=limit)
    except Exception as e:
        logger.error("Failed to fetch quality_risk reports in range: %s", e)
        return []


# ──────────────────── Dashboard: quality risk stats ────────────────────


@router.get("/stats", response_model=QualityRiskStatsResponse)
async def quality_risk_stats(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
) -> QualityRiskStatsResponse:
    """Dashboard tab: aggregates from per-unit quality_risk reports in time range."""
    from atticus.infra.database import get_mongo_database
    from atticus.infra.observability import is_langfuse_enabled

    if not is_langfuse_enabled():
        return QualityRiskStatsResponse(
            status=StatusInfo.success(),
            body=QualityRiskStatsBody(enabled=False),
        )

    s, e = _parse_time_range(start, end, range_preset)
    db = get_mongo_database()

    docs = await _fetch_quality_risk_reports_in_range(db, s, e)

    anomaly_stats = AnomalyStats()
    rows: list[dict[str, Any]] = []
    trend_map: dict[str, dict[str, int]] = {}

    for doc in docs:
        meta = doc.get("metadata") or {}
        rtypes = set(_risk_types_from_meta(meta))

        if isinstance(meta.get("anomaly_stats"), dict):
            raw = meta["anomaly_stats"]
            try:
                lt = int(raw.get("long_traces", 0) or 0)
                ltc = int(raw.get("long_tool_calls", 0) or 0)
                hct = int(raw.get("high_cost_traces", 0) or 0)
                hcs = int(raw.get("high_cost_sessions", 0) or 0)
                anomaly_stats.long_traces += lt
                anomaly_stats.long_tool_calls += ltc
                anomaly_stats.high_cost_traces += hct
                anomaly_stats.high_cost_sessions += hcs
                anomaly_stats.total += int(raw.get("total", 0) or (lt + ltc + hct + hcs) or 1)
                day = _bucket_day_shanghai(doc.get("created_at"))
                if day and (lt or ltc or hct or hcs):
                    bucket = trend_map.setdefault(
                        day,
                        {
                            "long_trace": 0,
                            "long_tool_call": 0,
                            "high_cost_trace": 0,
                            "high_cost_session": 0,
                        },
                    )
                    bucket["long_trace"] += lt
                    bucket["long_tool_call"] += ltc
                    bucket["high_cost_trace"] += hct
                    bucket["high_cost_session"] += hcs
            except (TypeError, ValueError):
                anomaly_stats.total += 1
        elif rtypes:
            if "long_trace" in rtypes:
                anomaly_stats.long_traces += 1
            if "long_tool_call" in rtypes:
                anomaly_stats.long_tool_calls += 1
            if "high_cost_trace" in rtypes:
                anomaly_stats.high_cost_traces += 1
            if "high_cost_session" in rtypes:
                anomaly_stats.high_cost_sessions += 1
            anomaly_stats.total += 1

            day = _bucket_day_shanghai(doc.get("created_at"))
            if day:
                bucket = trend_map.setdefault(
                    day,
                    {
                        "long_trace": 0,
                        "long_tool_call": 0,
                        "high_cost_trace": 0,
                        "high_cost_session": 0,
                    },
                )
                for rt in rtypes:
                    if rt in bucket:
                        bucket[rt] += 1
        else:
            anomaly_stats.total += 1

        row = _report_row_from_doc(doc)
        rows.append(_serialize_doc(row))

    trend: list[dict[str, Any]] = []
    for day in sorted(trend_map.keys()):
        b = trend_map[day]
        trend.append(
            {
                "time_bucket": day,
                "long_traces": b["long_trace"],
                "long_tool_calls": b["long_tool_call"],
                "high_cost_traces": b["high_cost_trace"],
                "high_cost_sessions": b["high_cost_session"],
            }
        )

    body = QualityRiskStatsBody(
        enabled=True,
        anomaly_stats=anomaly_stats,
        anomalies=rows,
        trend=trend,
    )
    return QualityRiskStatsResponse(status=StatusInfo.success(), body=body)


# ──────────────────── Scan batches (revamped view) ────────────────────


def _scan_summary_from_log(doc: dict[str, Any]) -> dict[str, Any]:
    """Build a scan-batch summary from one Analyst ``request_logs`` doc."""
    meta = doc.get("metadata") or {}
    return {
        "scan_id": meta.get("scan_id") or doc.get("ticket_id") or "",
        "scan_start": meta.get("scan_start", ""),
        "scan_end": meta.get("scan_end", ""),
        "status": meta.get("status") or "unknown",
        "anomaly_stats": meta.get("anomaly_stats") or {},
        "total_traces_scanned": int(meta.get("total_traces_scanned") or 0),
        "total_observations_scanned": int(meta.get("total_observations_scanned") or 0),
        "candidates": meta.get("candidates") or [],
        "candidates_total": len(meta.get("candidates") or []),
        "dropped_by_cap": int(meta.get("dropped_by_cap") or 0),
        "triage_result": meta.get("triage_result"),
        "trace_id": doc.get("trace_id", ""),
        "created_at": doc.get("timestamp"),
        "error": meta.get("error"),
    }


@router.get("/langfuse-kpis")
async def langfuse_kpis(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
):
    """Quality-Analysis top KPIs from InfluxDB (``langfuse_traces`` measurement).

    Returns current-window metrics plus the equal-length preceding window
    for change-comparison rendering. Consumed by the Quality Risk tab's
    4 KPI cards (failure rate / avg latency / total cost / trace count).

    Never fails hard — Influx / datasource errors collapse to zeros so
    the UI stays renderable. Authorization follows the same policy as
    other ``/atticus/quality-risk/*`` endpoints.
    """
    from atticus.services.langfuse_quality_read_service import get_kpis_with_prev

    s, e = _parse_time_range(start, end, range_preset)
    try:
        body = await get_kpis_with_prev(s, e)
    except Exception as exc:
        logger.warning("langfuse_kpis: failed to read KPIs: %s", exc, exc_info=True)
        return {
            "status": StatusInfo.error(f"failed to read Influx KPIs: {exc}"),
            "body": None,
        }
    return {"status": StatusInfo.success(), "body": body}


@router.get("/agent-errors")
async def agent_errors(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
):
    """Quality-Analysis agent-error breakdown from InfluxDB
    (``atticus_agent_error`` measurement).

    Returns current-window error total + per-``error_class`` and
    per-``source`` counts, plus the equal-length preceding window's
    total for comparison. Consumed by the Quality Risk tab's error
    card + distribution tables.

    Same failure semantics as ``/langfuse-kpis`` — Influx errors
    collapse to an empty payload so the UI stays renderable.
    """
    from atticus.services.langfuse_quality_read_service import get_agent_errors_with_prev

    s, e = _parse_time_range(start, end, range_preset)
    try:
        body = await get_agent_errors_with_prev(s, e)
    except Exception as exc:
        logger.warning("agent_errors: failed to read errors: %s", exc, exc_info=True)
        return {
            "status": StatusInfo.error(f"failed to read Influx errors: {exc}"),
            "body": None,
        }
    return {"status": StatusInfo.success(), "body": body}


@router.get("/thresholds")
async def get_thresholds():
    """Return the current quality-risk threshold configuration."""
    from atticus.services.quality_risk_service import get_thresholds as _get_thr

    thr = _get_thr()
    return {
        "status": StatusInfo.success(),
        "body": {
            "trace_duration_s": thr["trace_duration_s"],
            "tool_call_duration_s": thr["tool_call_duration_s"],
            "generation_duration_s": thr["generation_duration_s"],
            "trace_cost_usd": thr["trace_cost_usd"],
            "session_cost_usd": thr["session_cost_usd"],
        },
    }


@router.get("/scans")
async def list_scans(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("7d"),
    filter_by: Optional[str] = Query("created_at", regex="^(created_at|scan_window)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    """List quality-risk scan batches (one row per Analyst run).

    ``filter_by`` controls which time field is used for filtering:
    * ``created_at`` (default) — filter by ``timestamp`` (when the scan ran).
    * ``scan_window`` — filter by ``metadata.scan_start`` / ``metadata.scan_end``
      (the Langfuse observation window).
    """
    from atticus.infra.database import get_mongo_database

    s, e = _parse_time_range(start, end, range_preset)
    db = get_mongo_database()
    if db is None:
        return {"status": StatusInfo.success(), "body": {"scans": [], "total": 0}}

    collection = db["request_logs"]
    filt: dict[str, Any]
    if filter_by == "scan_window":
        filt = {
            "source": "quality_risk",
            "metadata.scan_start": {"$lte": e.isoformat()},
            "metadata.scan_end": {"$gte": s.isoformat()},
        }
    else:
        filt = {
            "source": "quality_risk",
            "timestamp": {"$gte": s, "$lte": e},
        }
    try:
        total = await collection.count_documents(filt)
        cursor = collection.find(filt).sort("timestamp", -1).skip(skip).limit(limit)
        docs = await cursor.to_list(length=limit)
    except Exception as exc:
        logger.error("Failed to list quality_risk scans: %s", exc)
        return {"status": StatusInfo.success(), "body": {"scans": [], "total": 0}}

    # Look up the latest report per scan_id so the UI knows if a report is available.
    scan_ids = [d.get("ticket_id") for d in docs if d.get("ticket_id")]
    report_map: dict[str, dict[str, Any]] = {}
    if scan_ids:
        try:
            rep_cursor = db["reports"].find(
                {
                    "ticket_id": {"$in": scan_ids},
                    "report_type": "quality_risk",
                }
            )
            async for rep in rep_cursor:
                tid = rep.get("ticket_id")
                if tid and tid not in report_map:
                    report_map[tid] = rep
        except Exception:
            logger.debug("report lookup failed during list_scans", exc_info=True)

    scans: list[dict[str, Any]] = []
    for d in docs:
        row = _scan_summary_from_log(d)
        tid = d.get("ticket_id") or ""
        report = report_map.get(tid) if tid else None
        row["report_id"] = (report or {}).get("report_id", "") if report else ""
        scans.append(_serialize_doc(row))

    return {
        "status": StatusInfo.success(),
        "body": {"scans": scans, "total": total},
    }


@router.get("/scans/{scan_id}")
async def get_scan_detail(scan_id: str):
    """Detail view: Analyst metadata + the associated quality_risk report."""
    from atticus.infra.database import get_mongo_database
    from atticus.infra.report_store import ReportStore

    db = get_mongo_database()
    if db is None:
        return {"status": StatusInfo.error("Database not available"), "body": None}

    try:
        log_doc = await db["request_logs"].find_one(
            {"source": "quality_risk", "ticket_id": scan_id},
            sort=[("timestamp", -1)],
        )
    except Exception:
        logger.exception("get_scan_detail: failed to load request_log scan_id=%s", scan_id)
        log_doc = None

    if not log_doc:
        return {"status": StatusInfo.error("Scan not found"), "body": None}

    report = await ReportStore().get_latest_report(
        ticket_id=scan_id,
        report_type=["quality_risk"],
    )

    scan_view = _scan_summary_from_log(log_doc)

    return {
        "status": StatusInfo.success(),
        "body": {
            "scan": _serialize_doc(scan_view),
            "report": _serialize_doc(report) if report else None,
        },
    }


# ──────────────────── Reports ────────────────────


@router.get("/reports", response_model=RiskReportListResponse)
async def list_reports(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("7d"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> RiskReportListResponse:
    from atticus.infra.database import get_mongo_database

    s, e = _parse_time_range(start, end, range_preset)
    db = get_mongo_database()
    reports, total = await _list_quality_risk_reports(db, skip=skip, limit=limit, start=s, end=e)
    return RiskReportListResponse(
        status=StatusInfo.success(),
        body={"reports": [_serialize_doc(r) for r in reports], "total": total},
    )


@router.get("/reports/{report_id}")
async def get_report(report_id: str):
    from atticus.infra.report_store import ReportStore

    report = await ReportStore().get_report_by_id(report_id)
    if not report:
        return {"status": StatusInfo.error("Report not found"), "body": None}
    return {"status": StatusInfo.success(), "body": _serialize_doc(report)}


# ──────────────────── Risk Actions: active restrictions (Redis) ────────────────────


@router.get("/actions/active")
async def list_active_restrictions():
    """Return currently active restrictions from Redis, grouped by type.

    Converts start_time and expires_at from UTC to Asia/Shanghai for frontend display.
    """
    data = await get_restrictions()
    result: dict[str, list[dict]] = {}
    for atype, bucket in data.items():
        items = []
        for tid, info in bucket.items():
            start_str = info.get("start_time")
            # Convert UTC ISO string to Shanghai timezone for display
            if start_str:
                try:
                    start_utc = datetime.fromisoformat(start_str)
                    if start_utc.tzinfo is None:
                        start_utc = start_utc.replace(tzinfo=timezone.utc)
                    start_local = utc_to_shanghai(start_utc)
                    start_str = start_local.isoformat() if start_local else start_str
                except (ValueError, TypeError):
                    pass  # Keep original string if parsing fails

            exp_str = info.get("expires_at")
            # Convert UTC ISO string to Shanghai timezone for display
            if exp_str:
                try:
                    exp_utc = datetime.fromisoformat(exp_str)
                    if exp_utc.tzinfo is None:
                        exp_utc = exp_utc.replace(tzinfo=timezone.utc)
                    exp_local = utc_to_shanghai(exp_utc)
                    exp_str = exp_local.isoformat() if exp_local else exp_str
                except (ValueError, TypeError):
                    pass  # Keep original string if parsing fails

            items.append(
                {
                    "target_id": tid,
                    "target_name": info.get("target_name", tid),
                    "start_time": start_str,
                    "expires_at": exp_str,
                }
            )
        result[atype] = items
    return {"status": StatusInfo.success(), "body": result}


# ──────────────────── Risk Actions: audit log (MongoDB) ────────────────────


@router.get("/actions", response_model=RiskActionListResponse)
async def list_actions(
    action_type: Optional[str] = Query(None),
    op: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> RiskActionListResponse:
    store = QualityRiskStore()
    actions, total = await store.list_actions(
        skip=skip, limit=limit, status=op, action_type=action_type
    )
    return RiskActionListResponse(
        status=StatusInfo.success(),
        body={"actions": [_serialize_doc(a) for a in actions], "total": total},
    )


@router.post("/actions")
async def create_action(
    request: Request,
    body: CreateRiskActionRequest,
):
    """Create risk control restrictions and write an audit log."""
    user = await get_current_user(request)

    target_ids = body.target_ids
    target_names = body.target_names
    if not target_ids:
        return {"status": StatusInfo.error("target_ids is required"), "body": None}

    # Validate array length consistency to catch frontend bugs early
    if target_names and len(target_names) != len(target_ids):
        return {
            "status": StatusInfo.error(
                f"target_names length ({len(target_names)}) must match "
                f"target_ids length ({len(target_ids)})"
            ),
            "body": None,
        }

    start_time = body.start_time or now_utc()
    expires_at = None if body.permanent else body.end_time

    # Normalize to UTC for consistent storage (timezone conversion happens at display layer)
    if start_time and start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    elif start_time:
        start_time = start_time.astimezone(timezone.utc)

    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    elif expires_at:
        expires_at = expires_at.astimezone(timezone.utc)

    # Build targets list: use target_names if provided, otherwise use target_ids
    targets = []
    for idx, tid in enumerate(target_ids):
        tname = target_names[idx] if target_names else tid
        targets.append({"target_id": tid, "target_name": tname})

    await add_restrictions(body.action_type.value, targets, expires_at, start_time)

    action_doc = {
        "action_id": _gen_uuid("qr-action"),
        "action_type": body.action_type.value,
        "op": "create",
        "targets": targets,
        "reason": body.reason,
        "operator": user.mail if user else "",
        "operator_name": user.name if user else "",
        "permanent": body.permanent,
        "start_time": start_time,
        "expires_at": expires_at,
    }
    store = QualityRiskStore()
    await store.create_action(action_doc)

    notify_map = await _resolve_notify_targets(
        body.action_type.value,
        target_ids,
    )
    for t in targets:
        tid = t["target_id"]
        config = notify_map.get(tid) or {"groups": [], "persons": []}
        await _send_action_notify(
            action_type=body.action_type.value,
            target_name=t["target_name"],
            reason=body.reason,
            start_time=start_time,
            expires_at=expires_at,
            permanent=body.permanent,
            notify_groups=config.get("groups") or [],
            notify_persons=config.get("persons") or [],
        )

    return {"status": StatusInfo.success(), "body": _serialize_doc(action_doc)}


@router.post("/actions/revoke")
async def revoke_restriction(
    request: Request,
    body: RevokeRestrictionRequest,
):
    """Revoke a single restriction by action_type + target_id."""
    user = await get_current_user(request)

    restrictions = await get_restrictions()
    bucket = restrictions.get(body.action_type.value, {})
    target_info = bucket.get(body.target_id)
    if not target_info:
        return {"status": StatusInfo.error("Target not found in active restrictions"), "body": None}

    target_name = target_info.get("target_name", body.target_id)

    await remove_restriction(body.action_type.value, body.target_id)

    action_doc = {
        "action_id": _gen_uuid("qr-action"),
        "action_type": body.action_type.value,
        "op": "revoke",
        "targets": [{"target_id": body.target_id, "target_name": target_name}],
        "reason": body.reason,
        "operator": user.mail if user else "",
        "operator_name": user.name if user else "",
    }
    store = QualityRiskStore()
    await store.create_action(action_doc)

    notify_map = await _resolve_notify_targets(
        body.action_type.value,
        [body.target_id],
    )
    config = notify_map.get(body.target_id) or {"groups": [], "persons": []}
    await _send_action_notify(
        action_type=body.action_type.value,
        target_name=target_name,
        reason=f"已恢复: {body.reason}" if body.reason else "已恢复",
        expires_at=None,
        notify_groups=config.get("groups") or [],
        notify_persons=config.get("persons") or [],
        is_revoke=True,
    )

    return {"status": StatusInfo.success(), "body": _serialize_doc(action_doc)}


@router.post("/actions/sync")
async def trigger_sync():
    """Manually trigger a full sync from MongoDB to Redis."""
    total = await sync_from_mongo()
    return {"status": StatusInfo.success(), "body": {"synced": total}}


# ──────────────────── Resolve notification targets ────────────────────


async def _resolve_notify_targets(
    action_type: str,
    target_ids: list[str],
) -> dict[str, dict[str, list[str]]]:
    """Return per-target notify config to avoid cross-target leakage."""
    result: dict[str, dict[str, list[str]]] = {
        tid: {"groups": [], "persons": []} for tid in target_ids
    }

    try:
        if action_type == "disable_inspection":
            from atticus.infra.inspection_store import InspectionTaskStore

            task_store = InspectionTaskStore()
            for tid in target_ids:
                task = await task_store.get_by_id(tid)
                if not task:
                    continue
                ng = (task.get("notify_group") or "").strip()
                if ng:
                    result[tid]["groups"].append(ng)
                for op in task.get("operators") or []:
                    op_id = str(op).strip()
                    if op_id and op_id not in result[tid]["persons"]:
                        result[tid]["persons"].append(op_id)

        elif action_type == "disable_agent":
            from atticus.infra.agent_config_store import AgentConfigStore

            agent_store = AgentConfigStore()
            for tid in target_ids:
                config = await agent_store.get_config_by_id(tid)
                if not config:
                    continue
                for op in config.get("operators") or []:
                    op_id = str(op).strip()
                    if op_id and op_id not in result[tid]["persons"]:
                        result[tid]["persons"].append(op_id)

        elif action_type == "freeze_user":
            for tid in target_ids:
                uid = str(tid).strip()
                if uid:
                    result[tid]["persons"] = [uid]

    except Exception:
        logger.warning(
            "quality_risk: failed to resolve notify targets for %s", action_type, exc_info=True
        )

    return result


# ──────────────────── Notification helper ────────────────────


async def _send_action_notify(
    action_type: str,
    target_name: str,
    reason: str,
    expires_at: Optional[datetime],
    notify_groups: Optional[list[str]] = None,
    notify_persons: Optional[list[str]] = None,
    is_revoke: bool = False,
    start_time: Optional[datetime] = None,
    permanent: bool = False,
) -> None:
    groups = [g.strip() for g in (notify_groups or []) if g and g.strip()]
    if not groups and not notify_persons:
        return

    action_labels = {
        "disable_inspection": "巡检任务禁用",
        "disable_agent": "Agent 禁用",
        "freeze_user": "用户冻结",
    }
    label = action_labels.get(action_type, action_type)

    action_impact = {
        "disable_inspection": "该巡检任务禁用期内将暂停执行，相关功能暂时不可用",
        "disable_agent": "禁用期内使用到该 Agent 的功能将暂时不可用",
        "freeze_user": "冻结期内该用户会话功能将暂时不可用",
    }
    impact = action_impact.get(action_type, "")

    if is_revoke:
        title = f'[<font color="info">Atticus</font>] **{label}已恢复**'
    else:
        title = f'[<font color="warning">Atticus</font>] **{label}**'

    lines = [
        title,
        f"> **目标**: {target_name}",
        f"> **原因**: {reason or '无'}",
    ]
    if not is_revoke:
        if start_time:
            # Convert to Shanghai timezone for display
            start_local = utc_to_shanghai(start_time) or start_time
            lines.append(f"> **生效时间**: {start_local.strftime('%Y-%m-%d %H:%M')}")

        if permanent:
            lines.append("> **到期时间**: 永久")
        elif expires_at:
            # Convert to Shanghai timezone for display
            exp_local = utc_to_shanghai(expires_at) or expires_at
            lines.append(f"> **到期时间**: {exp_local.strftime('%Y-%m-%d %H:%M')}")

        if impact:
            lines.append(f"> **影响**: {impact}")

    content = "\n".join(lines)

    try:
        from atticus.services.inspection_notify import send_inspection_notify

        for gid in groups:
            await send_inspection_notify(content, group_id=gid, user_ids=None)
        if notify_persons:
            await send_inspection_notify(
                content,
                group_id=None,
                user_ids=[str(u).strip() for u in notify_persons if str(u).strip()],
            )
    except Exception:
        logger.warning("quality_risk: failed to send action notify", exc_info=True)
