"""Yjob handler that snapshots recent Langfuse traces into InfluxDB.

See ``services/langfuse_trace_collector.py::collect_window`` for the
actual collection logic.

**Responsibility split** (matches ``quality_risk_handler`` pattern):

- **Yjob Admin side** (external): registers the Bean with class name
  ``JOB_CLASS_NAME`` below, picks a cron schedule (recommended every
  5 min), and supplies job parameters as JSON.
- **Atticus side** (this module): preserves the class-name contract,
  reads parameters via ``ctx.get_params``, computes the time window,
  and drives collection.

**Job params** (all optional):

- ``lookback_minutes`` (int, default 10) — window length. Must be
  ``>= cron period`` to avoid missed traces; overlap is fine because
  writes are idempotent (same ``measurement + tags + timestamp`` ⇒
  replace).
- ``end_back_seconds`` (int, default 60) — how far back from *now* to
  place the window's upper bound, giving Langfuse a moment to finalize
  in-flight traces. Raise if you see systematic under-collection of the
  most recent minute.

Invocations are serialized via a process-local lock — if a previous run
is still in flight, the new invocation is logged and skipped (same
pattern as ``quality_risk_handler``).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

LANGFUSE_TRACE_COLLECT_JOB_CLASS_NAME = "com.atticus.langfuse.LangfuseTraceCollectJob"

_DEFAULT_LOOKBACK_MINUTES = 30
_DEFAULT_END_BACK_SECONDS = 60

_running = False
_lock = threading.Lock()


def register(executor) -> None:
    """Register the Langfuse trace collection handler on the executor."""
    from yjob_executor import JobContext

    @executor.handler(LANGFUSE_TRACE_COLLECT_JOB_CLASS_NAME)
    def handle_langfuse_trace_collect(ctx: JobContext) -> None:
        global _running
        with _lock:
            if _running:
                logger.info("langfuse_trace_collect: already running, skip")
                return
            _running = True
        try:
            params = ctx.get_params(dict) if hasattr(ctx, "get_params") else {}
            params = params or {}
            try:
                lookback_minutes = int(params.get("lookback_minutes", _DEFAULT_LOOKBACK_MINUTES))
            except (TypeError, ValueError):
                lookback_minutes = _DEFAULT_LOOKBACK_MINUTES
            try:
                end_back_seconds = int(params.get("end_back_seconds", _DEFAULT_END_BACK_SECONDS))
            except (TypeError, ValueError):
                end_back_seconds = _DEFAULT_END_BACK_SECONDS

            if lookback_minutes <= 0:
                lookback_minutes = _DEFAULT_LOOKBACK_MINUTES
            if end_back_seconds < 0:
                end_back_seconds = 0

            end = datetime.now(timezone.utc) - timedelta(seconds=end_back_seconds)
            start = end - timedelta(minutes=lookback_minutes)

            logger.info(
                "langfuse_trace_collect: starting window=[%s, %s) "
                "lookback_minutes=%d end_back_seconds=%d",
                start.isoformat(),
                end.isoformat(),
                lookback_minutes,
                end_back_seconds,
            )
            reset_thread_mongo()
            run_on_main_loop(_run_collection(start, end))
        except Exception:
            logger.exception("langfuse_trace_collect: failed")
        finally:
            with _lock:
                _running = False


async def _run_collection(start: datetime, end: datetime) -> None:
    from atticus.infra.observability import is_langfuse_enabled
    from atticus.services.langfuse_trace_collector import collect_window

    if not is_langfuse_enabled():
        logger.info("langfuse_trace_collect: Langfuse disabled, skip")
        return

    result = await collect_window(start, end)
    logger.info(
        "langfuse_trace_collect: done scanned=%d emitted=%d failed_traces=%d err_obs=%d skipped=%d",
        result.traces_scanned,
        result.traces_emitted,
        result.failed_trace_ids,
        result.error_observations_scanned,
        result.skipped_without_time,
    )
