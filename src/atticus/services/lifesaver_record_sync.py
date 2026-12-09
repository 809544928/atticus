"""Sync request_logs to atticus-lifesaver's datasource_records table.

Scans MongoDB ``request_logs`` for a given time window, optionally
enriches each record with Langfuse trace metrics (cost, latency), and
pushes the batch to lifesaver via ``POST /datasource-records/sync``.

Called by the Yjob handler at
``executor/handlers/lifesaver_record_sync_handler.py``.
"""

from __future__ import annotations

import enum
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Optional

import httpx

from atticus.infra.database import get_mongo_database

logger = logging.getLogger(__name__)

_BATCH_POST_SIZE = 200
_SCAN_BATCH_SIZE = 500
_REQUEST_LOGS_COLLECTION = "request_logs"
_SHANGHAI_TZ = timezone(timedelta(hours=8))


class SourceFilter(str, enum.Enum):
    """Special enum for source_filter param.

    ALL means no source filtering — sync every source.
    """

    ALL = "__ALL__"


@dataclass
class SyncParams:
    """All params previously in ``lifesaver_sync_config``, now passed via Job params."""

    lifesaver_base_url: str
    source_name: str = "atticus_langfuse_trace"
    source_filter: list[str] | str = SourceFilter.ALL
    enrich_langfuse: bool = True


@dataclass
class SyncResult:
    window_start: datetime
    window_end: datetime
    scanned: int = 0
    synced: int = 0
    inserted: int = 0
    updated: int = 0
    langfuse_enriched: int = 0
    errors: list[str] = field(default_factory=list)


# ── request_logs scanning (cursor-based batching) ────────────────────


async def _scan_request_logs_batched(
    start: datetime,
    end: datetime,
    *,
    source_filter: list[str] | str = SourceFilter.ALL,
    batch_size: int = _SCAN_BATCH_SIZE,
) -> AsyncIterator[list[dict[str, Any]]]:
    """Yield batches of request_logs documents, cursor-based.

    Filters:
    - Only documents within [start, end)
    - Only completed documents (answer is not None/empty)
    - Optionally filter by source (skipped when source_filter is ALL)
    """
    db = get_mongo_database()
    if db is None:
        raise RuntimeError("MongoDB not configured; cannot scan request_logs")

    collection = db[_REQUEST_LOGS_COLLECTION]
    query: dict[str, Any] = {
        "timestamp": {"$gte": start, "$lt": end},
        "answer": {"$ne": None, "$nin": [None, ""]},
    }

    is_all = source_filter == SourceFilter.ALL or (
        isinstance(source_filter, str) and source_filter == SourceFilter.ALL.value
    )
    if not is_all:
        if isinstance(source_filter, list) and source_filter:
            query["source"] = {"$in": source_filter}

    # dry-run 试跑落库仅供成本回填，绝不外推到 lifesaver。此排除必须**恒定生效**、
    # 且在 source_filter 赋值**之后**——否则 source_filter 为具体列表时上面的
    # $in 会覆盖掉排除，导致试跑数据泄漏。用 $nin 合并进已有 source 条件（若有）。
    _EXCLUDE_DRYRUN = ["alert_dryrun", "inspection_dryrun"]
    existing_source = query.get("source")
    if isinstance(existing_source, dict) and "$in" in existing_source:
        # 已有 $in（指定了具体 source）→ 从白名单里剔除 dryrun，二者叠加即可
        query["source"] = {"$in": [s for s in existing_source["$in"] if s not in _EXCLUDE_DRYRUN]}
    else:
        query["source"] = {"$nin": _EXCLUDE_DRYRUN}

    projection = {
        "_id": 0,
        "trace_id": 1,
        "source": 1,
        "agent_name": 1,
        "user_id": 1,
        "ticket_id": 1,
        "session_id": 1,
        "timestamp": 1,
        "updated_at": 1,
        "metadata": 1,
        "feedback": 1,
        "query": 1,
        "answer": 1,
    }

    cursor = collection.find(query, projection).sort("timestamp", 1)

    batch: list[dict[str, Any]] = []
    async for doc in cursor:
        batch.append(doc)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


# ── Langfuse enrichment (batch via list_traces + id filter) ──────────


_LANGFUSE_BATCH_SIZE = 10
_LANGFUSE_TIME_BUFFER_SECONDS = 120


def _compute_langfuse_time_range(
    docs: list[dict[str, Any]],
) -> tuple[datetime, datetime]:
    """Compute Langfuse query time range from a batch of request_logs docs.

    - start = min(timestamp) - 2min buffer
    - end = max(updated_at or timestamp) + 2min buffer

    MongoDB stores datetimes as naive UTC. We attach UTC tzinfo before
    passing to Langfuse (which expects ISO-8601 with timezone).
    """
    buffer = timedelta(seconds=_LANGFUSE_TIME_BUFFER_SECONDS)

    timestamps: list[datetime] = []
    end_times: list[datetime] = []
    for doc in docs:
        ts = doc.get("timestamp")
        if isinstance(ts, datetime):
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            timestamps.append(ts)
        ua = doc.get("updated_at")
        if isinstance(ua, datetime):
            if ua.tzinfo is None:
                ua = ua.replace(tzinfo=timezone.utc)
            end_times.append(ua)
        elif isinstance(ts, datetime):
            end_times.append(ts)

    if not timestamps:
        now = datetime.now(timezone.utc)
        return now - timedelta(hours=1), now

    return min(timestamps) - buffer, max(end_times) + buffer


async def _batch_fetch_langfuse_metrics(
    batch_docs: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Best-effort batch fetch of cost/latency from Langfuse.

    Uses ``GET /api/public/traces?filter=[{column:id, operator:any of, value:[...]}]``
    which is much lighter than the single-trace endpoint (no observations/io in
    response) and avoids the 500 risk on large traces.

    Time range is derived from the batch docs themselves:
    - start = min(timestamp) - 2min buffer
    - end = max(updated_at) + 2min buffer

    For traces not found in the batch response (e.g. Langfuse timestamp mismatch),
    falls back to single-trace ``get_trace`` to ensure completeness.

    Returns ``{trace_id: {"totalCost": ..., "latency": ..., "_trace_failed": ...}}``.
    """
    try:
        from atticus.tools.langfuse_query.client import get_langfuse_client
    except ImportError:
        return {}

    client = get_langfuse_client()
    if client is None:
        return {}

    trace_ids = [d["trace_id"] for d in batch_docs if d.get("trace_id")]
    if not trace_ids:
        return {}

    result: dict[str, dict[str, Any]] = {}

    for i in range(0, len(trace_ids), _LANGFUSE_BATCH_SIZE):
        batch_ids = trace_ids[i : i + _LANGFUSE_BATCH_SIZE]
        batch_slice = batch_docs[i : i + _LANGFUSE_BATCH_SIZE]
        start, end = _compute_langfuse_time_range(batch_slice)

        batch_succeeded = False
        try:
            data = await client.list_traces_by_ids(batch_ids, start=start, end=end)
            batch_succeeded = True
            for t in data:
                tid = (t.get("id") or "").strip()
                if not tid:
                    continue
                meta: dict[str, Any] = {}
                cost = t.get("totalCost")
                if cost is not None:
                    meta["totalCost"] = cost
                latency = t.get("latency")
                if latency is not None:
                    meta["latency"] = latency
                level = (t.get("level") or "").upper()
                meta["_trace_failed"] = level == "ERROR"
                if meta:
                    result[tid] = meta
        except Exception as e:
            logger.warning(
                "lifesaver_sync: list_traces_by_ids batch [%d:%d] failed, "
                "falling back to single-trace: %s",
                i,
                i + len(batch_ids),
                e,
            )

        missing_ids = [tid for tid in batch_ids if tid not in result]
        if missing_ids:
            if batch_succeeded:
                logger.debug(
                    "lifesaver_sync: %d/%d traces not found in batch list, "
                    "补查 via get_trace (timestamp mismatch likely)",
                    len(missing_ids),
                    len(batch_ids),
                )
            for tid in missing_ids:
                try:
                    t = await client.get_trace(tid, fields="core,metrics")
                    meta = {}
                    cost = t.get("totalCost")
                    if cost is not None:
                        meta["totalCost"] = cost
                    latency_val = t.get("latency")
                    if latency_val is not None:
                        meta["latency"] = latency_val
                    level = (t.get("level") or "").upper()
                    meta["_trace_failed"] = level == "ERROR"
                    if meta:
                        result[tid] = meta
                except Exception as inner_e:
                    logger.warning(
                        "lifesaver_sync: fallback get_trace %s also failed: %s", tid, inner_e
                    )

    return result


# ── group name resolution ─────────────────────────────────────────────


async def _batch_resolve_group_names(
    docs: list[dict[str, Any]],
) -> dict[str, str]:
    """Batch-resolve groupId → groupName for docs that have a groupId in metadata.

    Uses the same AlertApiClient.get_group_name_by_id as Langfuse tag injection.
    Returns {trace_id: group_name}.
    """
    try:
        from atticus.tools.alert_api.client import get_alert_client
    except ImportError:
        return {}

    client = get_alert_client()
    if not client:
        return {}

    result: dict[str, str] = {}
    seen_ids: dict[str, str] = {}  # group_id → resolved name (cache within batch)

    for doc in docs:
        trace_id = doc.get("trace_id")
        if not trace_id:
            continue
        meta = doc.get("metadata") or {}
        group_id = str(meta.get("groupId") or meta.get("group_id") or "").strip()
        if not group_id or group_id == "0":
            continue

        if group_id in seen_ids:
            if seen_ids[group_id]:
                result[trace_id] = seen_ids[group_id]
            continue

        try:
            name = await client.get_group_name_by_id(group_id)
            seen_ids[group_id] = name or ""
            if name:
                result[trace_id] = name
        except Exception:
            seen_ids[group_id] = ""

    return result


# ── feedback enrichment (from reports collection) ────────────────────


async def _batch_fetch_report_feedback(
    trace_ids: list[str],
) -> dict[str, str]:
    """Batch-fetch report_feedback for trace_ids from reports collection.

    Returns ``{trace_id: feedback_value}`` where feedback_value is
    'useful' or 'not_useful'. Traces without report feedback are omitted.
    """
    db = get_mongo_database()
    if db is None:
        return {}

    collection = db["reports"]
    try:
        cursor = collection.find(
            {
                "trace_id": {"$in": trace_ids},
                "report_feedback": {"$in": ["useful", "not_useful"]},
            },
            {"_id": 0, "trace_id": 1, "report_feedback": 1},
        )
        result: dict[str, str] = {}
        async for doc in cursor:
            tid = doc.get("trace_id")
            fb = doc.get("report_feedback")
            if tid and fb:
                result[tid] = fb
        return result
    except Exception as e:
        logger.warning("lifesaver_sync: batch_fetch_report_feedback failed: %s", e)
        return {}


# ── inspection task name resolution ───────────────────────────────────


async def _batch_resolve_inspection_task_names(
    docs: list[dict[str, Any]],
) -> dict[str, str]:
    """Batch-resolve task_id → task_name for inspection records.

    Collects unique task_ids from ``metadata.task_id`` (where source == "inspection"),
    queries ``inspection_tasks`` via ``InspectionTaskStore.get_by_ids``, and returns
    ``{trace_id: task_name}``.
    """
    from atticus.infra.inspection_store import InspectionTaskStore

    task_id_to_traces: dict[str, list[str]] = {}
    for doc in docs:
        if doc.get("source") != "inspection":
            continue
        trace_id = doc.get("trace_id")
        if not trace_id:
            continue
        task_id = (doc.get("metadata") or {}).get("task_id", "")
        if not task_id:
            continue
        task_id_to_traces.setdefault(task_id, []).append(trace_id)

    if not task_id_to_traces:
        return {}

    try:
        store = InspectionTaskStore()
        task_docs = await store.get_by_ids(list(task_id_to_traces.keys()))
    except Exception as e:
        logger.warning("lifesaver_sync: inspection task name resolution failed: %s", e)
        return {}

    result: dict[str, str] = {}
    for task_id, trace_ids in task_id_to_traces.items():
        task_doc = task_docs.get(task_id)
        name = (task_doc.get("name") or "") if task_doc else ""
        if name:
            for tid in trace_ids:
                result[tid] = name
    return result


# ── record assembly ──────────────────────────────────────────────────

_SOURCE_ALIASES: dict[str, str] = {
    "alert_reanalyze": "alert_analysis",
}


def _normalize_source(source: str) -> str:
    """Normalize source to match Langfuse tag convention."""
    return _SOURCE_ALIASES.get(source, source)


def _assemble_record(
    doc: dict[str, Any],
    langfuse_meta: dict[str, dict[str, Any]],
    report_feedback_map: dict[str, str] | None = None,
    group_name_map: dict[str, str] | None = None,
    inspection_task_name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Convert a request_logs document into a lifesaver sync record.

    Tags aligned with Langfuse trace tags:
    - agent_name
    - source (normalized)
    - group:{groupName} (resolved from groupId via AlertApiClient)
    - auto_inject:true/false
    """
    trace_id = doc.get("trace_id", "")
    doc_meta = doc.get("metadata") or {}

    # ── tags (aligned with Langfuse) ──
    tags: list[str] = []

    agent_name = doc.get("agent_name")
    if agent_name:
        tags.append(agent_name)

    source = doc.get("source")
    if source:
        normalized_source = _normalize_source(source)
        tags.append(normalized_source)

    if group_name_map and trace_id in group_name_map:
        tags.append(f"group:{group_name_map[trace_id]}")

    auto_inject = doc_meta.get("auto_inject")
    if auto_inject is not None:
        tags.append(f"auto_inject:{str(auto_inject).lower()}")
    else:
        alert_type = doc_meta.get("alertType") or doc_meta.get("alert_type") or ""
        alert_type_upper = str(alert_type).strip().upper()
        if alert_type_upper:
            non_auto = {"C", "CUSTOMIZE"}
            is_auto = alert_type_upper not in non_auto
            tags.append(f"auto_inject:{str(is_auto).lower()}")

    # ── metadata ──
    metadata: dict[str, Any] = {}

    ts = doc.get("timestamp")
    ts_shanghai: Optional[str] = None
    if ts is not None:
        if isinstance(ts, datetime):
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            ts_shanghai = ts.astimezone(_SHANGHAI_TZ).isoformat()
        else:
            ts_shanghai = str(ts)
    if ts_shanghai:
        metadata["start_time"] = ts_shanghai

    if doc.get("user_id"):
        metadata["userId"] = doc["user_id"]

    lf = langfuse_meta.get(trace_id, {})
    for key in ("totalCost", "latency", "_trace_failed"):
        if key in lf:
            metadata[key] = lf[key]

    # alert_config_id for alert analysis records
    if source and _normalize_source(source) == "alert_analysis":
        alert_config_id = doc_meta.get("alertConfigId") or doc_meta.get("configId") or ""
        if alert_config_id:
            metadata["alert_config_id"] = str(alert_config_id)

    # inspection task name (resolved from inspection_tasks collection via task_id)
    if inspection_task_name_map and trace_id in inspection_task_name_map:
        metadata["task_name"] = inspection_task_name_map[trace_id]

    # feedback: prefer request_logs.feedback, fallback to reports.report_feedback
    feedback = doc.get("feedback")
    if not feedback and report_feedback_map:
        feedback = report_feedback_map.get(trace_id)
    if feedback:
        metadata["feedback"] = feedback

    record: dict[str, Any] = {
        "record_id": trace_id,
        "tags": tags,
        "metadata": metadata,
        "record_start": ts_shanghai,
    }

    query_content = doc.get("query")
    if query_content is not None:
        record["input"] = query_content

    answer_content = doc.get("answer")
    if answer_content is not None:
        record["output"] = answer_content

    return record


# ── push to lifesaver ────────────────────────────────────────────────


async def _push_to_lifesaver(
    base_url: str,
    source_name: str,
    records: list[dict[str, Any]],
) -> tuple[int, int]:
    """POST records in batches. Returns (total_inserted, total_updated)."""
    total_inserted = 0
    total_updated = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        for i in range(0, len(records), _BATCH_POST_SIZE):
            batch = records[i : i + _BATCH_POST_SIZE]
            payload = {
                "source_name": source_name,
                "records": batch,
                "sync_mode": "merge",
            }
            try:
                resp = await client.post(
                    f"{base_url}/lifesaver/datasource-records/sync",
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json().get("body", {})
                total_inserted += body.get("inserted", 0)
                total_updated += body.get("updated", 0)
            except Exception as e:
                logger.error(
                    "lifesaver_sync: push batch [%d:%d] failed: %s",
                    i,
                    i + len(batch),
                    e,
                )
                raise

    return total_inserted, total_updated


# ── main entry point ─────────────────────────────────────────────────


async def sync_window(
    start: datetime,
    end: datetime,
    params: SyncParams | None = None,
) -> SyncResult:
    """Scan request_logs in ``[start, end)`` and push to lifesaver.

    All configuration is passed via ``params`` (from Job params).
    This function **never raises** on non-critical errors — problems are
    logged and reflected in ``SyncResult``.
    """
    result = SyncResult(window_start=start, window_end=end)

    if params is None:
        result.errors.append("SyncParams not provided")
        logger.warning("lifesaver_sync: %s", result.errors[-1])
        return result

    base_url = (params.lifesaver_base_url or "").rstrip("/")
    if not base_url:
        result.errors.append("lifesaver_base_url not configured")
        logger.warning("lifesaver_sync: %s", result.errors[-1])
        return result

    source_name = params.source_name or "atticus_langfuse_trace"
    source_filter = params.source_filter
    enrich_langfuse = params.enrich_langfuse

    try:
        async for batch_docs in _scan_request_logs_batched(start, end, source_filter=source_filter):
            result.scanned += len(batch_docs)

            langfuse_meta: dict[str, dict[str, Any]] = {}

            if enrich_langfuse:
                try:
                    langfuse_meta = await _batch_fetch_langfuse_metrics(batch_docs)
                    result.langfuse_enriched += len(langfuse_meta)
                except Exception as e:
                    logger.warning("lifesaver_sync: langfuse enrichment failed (non-fatal): %s", e)

            # Batch-resolve group names from groupId
            group_name_map: dict[str, str] = {}
            try:
                group_name_map = await _batch_resolve_group_names(batch_docs)
            except Exception as e:
                logger.warning("lifesaver_sync: group name resolution failed (non-fatal): %s", e)

            # Batch-fetch report feedback for traces missing request_logs.feedback
            trace_ids_need_report_fb = [
                d["trace_id"] for d in batch_docs if d.get("trace_id") and not d.get("feedback")
            ]
            report_feedback_map: dict[str, str] = {}
            if trace_ids_need_report_fb:
                try:
                    report_feedback_map = await _batch_fetch_report_feedback(
                        trace_ids_need_report_fb
                    )
                except Exception as e:
                    logger.warning(
                        "lifesaver_sync: report feedback fetch failed (non-fatal): %s", e
                    )

            # Batch-resolve inspection task names from inspection_tasks collection
            inspection_task_name_map: dict[str, str] = {}
            try:
                inspection_task_name_map = await _batch_resolve_inspection_task_names(batch_docs)
            except Exception as e:
                logger.warning(
                    "lifesaver_sync: inspection task name resolution failed (non-fatal): %s", e
                )

            records = []
            for doc in batch_docs:
                if not doc.get("trace_id"):
                    continue
                records.append(
                    _assemble_record(
                        doc,
                        langfuse_meta,
                        report_feedback_map,
                        group_name_map,
                        inspection_task_name_map,
                    )
                )

            if not records:
                continue

            try:
                inserted, updated = await _push_to_lifesaver(base_url, source_name, records)
                result.synced += len(records)
                result.inserted += inserted
                result.updated += updated
            except Exception as e:
                result.errors.append(f"push failed: {e}")
                logger.exception("lifesaver_sync: push failed")

    except Exception as e:
        result.errors.append(f"scan failed: {e}")
        logger.exception("lifesaver_sync: scan_request_logs failed")
        return result

    logger.info(
        "lifesaver_sync: window=[%s, %s) scanned=%d synced=%d "
        "inserted=%d updated=%d langfuse=%d errors=%d",
        start.isoformat(),
        end.isoformat(),
        result.scanned,
        result.synced,
        result.inserted,
        result.updated,
        result.langfuse_enriched,
        len(result.errors),
    )
    return result
