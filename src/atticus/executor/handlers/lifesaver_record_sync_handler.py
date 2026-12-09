"""Yjob handler — sync request_logs to atticus-lifesaver datasource_records.

**Responsibility split** (same pattern as ``langfuse_trace_collect_handler``):

- **Yjob Admin side** (external): registers the Bean with class name
  ``LIFESAVER_RECORD_SYNC_JOB_CLASS_NAME``, picks a cron schedule
  (recommended daily at 02:00), and supplies job parameters as JSON.
- **Atticus side** (this module): reads parameters, computes the time
  window, and drives the sync via ``services/lifesaver_record_sync``.

**Job params** (all optional):

- ``days_ago``  (int, default 1)
      Which day to sync. 1 = yesterday (full day), 2 = day before yesterday.
      The window is computed as [days_ago 00:00 Shanghai, days_ago+1 00:00 Shanghai),
      then converted to UTC for MongoDB queries.
- ``lifesaver_base_url``  (str, required)
      Lifesaver service URL, e.g. ``"http://atticus-lifesaver:8000"``
- ``source_name``  (str, default ``"atticus_langfuse_trace"``)
      datasource_records source_name.
- ``source_filter``  (list[str] | ``"__ALL__"``, default ``"__ALL__"``)
      Only sync these ``request_logs.source`` values. Use ``"__ALL__"``
      (or omit) to sync all sources without filtering.
- ``enrich_langfuse``  (bool, default true)
      Whether to fetch cost/latency from Langfuse per trace.

**Explicit time range** — useful for backfills and manual triggers:

- ``start_time``  (str, ISO-8601, Shanghai timezone, e.g. ``"2024-06-01T00:00:00+08:00"``)
- ``end_time``    (str, ISO-8601, Shanghai timezone)

When both ``start_time`` and ``end_time`` are present, they **override**
``days_ago``. Naive datetimes (no timezone) are treated as Asia/Shanghai.

Invocations are serialized via a process-local lock.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

LIFESAVER_RECORD_SYNC_JOB_CLASS_NAME = "com.atticus.lifesaver.LifesaverRecordSyncJob"

_DEFAULT_DAYS_AGO = 1
_SHANGHAI_TZ = timezone(timedelta(hours=8))

_running = False
_lock = threading.Lock()


def _parse_shanghai_iso(value: str | None) -> datetime | None:
    """Parse ISO-8601 string, treating naive datetimes as Asia/Shanghai."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_SHANGHAI_TZ)
        return dt
    except (ValueError, TypeError):
        return None


def _compute_daily_window(days_ago: int) -> tuple[datetime, datetime]:
    """Compute [start, end) for a full day in Shanghai timezone, converted to UTC.

    days_ago=1 means yesterday in Shanghai time.
    """
    now_shanghai = datetime.now(_SHANGHAI_TZ)
    target_date = (now_shanghai - timedelta(days=days_ago)).date()
    start_shanghai = datetime(
        target_date.year, target_date.month, target_date.day, tzinfo=_SHANGHAI_TZ
    )
    end_shanghai = start_shanghai + timedelta(days=1)
    return start_shanghai.astimezone(timezone.utc), end_shanghai.astimezone(timezone.utc)


def _build_sync_params(params: dict) -> "SyncParams":
    """Build SyncParams from job params dict."""
    from atticus.services.lifesaver_record_sync import SourceFilter, SyncParams

    source_filter_raw = params.get("source_filter", SourceFilter.ALL.value)
    if isinstance(source_filter_raw, list):
        source_filter = source_filter_raw
    else:
        source_filter = SourceFilter.ALL

    enrich_raw = params.get("enrich_langfuse", True)
    enrich = enrich_raw if isinstance(enrich_raw, bool) else True

    return SyncParams(
        lifesaver_base_url=params.get("lifesaver_base_url") or "",
        source_name=params.get("source_name") or "atticus_langfuse_trace",
        source_filter=source_filter,
        enrich_langfuse=enrich,
    )


def register(executor) -> None:
    """Register the lifesaver record-sync handler on the executor."""
    from yjob_executor import JobContext

    @executor.handler(LIFESAVER_RECORD_SYNC_JOB_CLASS_NAME)
    def handle_lifesaver_record_sync(ctx: JobContext) -> None:
        global _running
        with _lock:
            if _running:
                logger.info("lifesaver_record_sync: already running, skip")
                return
            _running = True
        try:
            params = ctx.get_params(dict) if hasattr(ctx, "get_params") else {}
            params = params or {}

            explicit_start = _parse_shanghai_iso(params.get("start_time"))
            explicit_end = _parse_shanghai_iso(params.get("end_time"))

            if explicit_start and explicit_end:
                start = explicit_start.astimezone(timezone.utc)
                end = explicit_end.astimezone(timezone.utc)
                logger.info(
                    "lifesaver_record_sync: using explicit range [%s, %s)",
                    start.isoformat(),
                    end.isoformat(),
                )
            else:
                try:
                    days_ago = int(params.get("days_ago", _DEFAULT_DAYS_AGO))
                except (TypeError, ValueError):
                    days_ago = _DEFAULT_DAYS_AGO
                if days_ago <= 0:
                    days_ago = _DEFAULT_DAYS_AGO

                start, end = _compute_daily_window(days_ago)
                logger.info(
                    "lifesaver_record_sync: daily mode days_ago=%d window [%s, %s)",
                    days_ago,
                    start.isoformat(),
                    end.isoformat(),
                )

            sync_params = _build_sync_params(params)

            reset_thread_mongo()
            run_on_main_loop(_run_sync(start, end, sync_params))
        except Exception:
            logger.exception("lifesaver_record_sync: failed")
        finally:
            with _lock:
                _running = False


async def _run_sync(start: datetime, end: datetime, sync_params: "SyncParams") -> None:
    from atticus.services.lifesaver_record_sync import sync_window

    result = await sync_window(start, end, params=sync_params)
    logger.info(
        "lifesaver_record_sync: done scanned=%d synced=%d "
        "inserted=%d updated=%d langfuse=%d errors=%d",
        result.scanned,
        result.synced,
        result.inserted,
        result.updated,
        result.langfuse_enriched,
        len(result.errors),
    )
