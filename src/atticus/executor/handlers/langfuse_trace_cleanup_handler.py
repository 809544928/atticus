"""Yjob handler that deletes Langfuse traces older than ``retention_days``.

See ``services/langfuse_trace_cleanup.py::cleanup_old_traces`` for the
actual deletion logic.

**Responsibility split** (matches ``langfuse_trace_collect_handler``):

- **Yjob Admin side** (external): registers the Bean with class name
  ``JOB_CLASS_NAME`` below, picks a cron schedule (recommended daily at
  03:00), and supplies job parameters as JSON.
- **Atticus side** (this module): preserves the class-name contract,
  reads parameters via ``ctx.get_params``, sanitises them, and drives
  cleanup.

**Job params** (all optional):

- ``retention_days`` (int, default 60) — delete traces older than this
  many days. **Hard lower bound 30** — values below 30 are clamped to
  30 and logged at WARN to protect against typos.
- ``batch_size`` (int, default 50) — how many trace IDs to send per
  ``DELETE /api/public/traces`` call. Clamped to ``[1, 100]``.
- ``max_delete_per_run`` (int, default 5000) — total traces to delete
  in this run. Large backlogs are spread across multiple cron ticks.
  Clamped to ``>= batch_size``.
- ``interval_seconds`` (float, default 1.0) — sleep between batches
  to let Langfuse's async deletion queue (BullMQ → ClickHouse) drain.
  Clamped to ``[0, 60]``.

Invocations are serialized via a process-local lock — if a previous run
is still in flight, the new invocation is logged and skipped (same
pattern as ``quality_risk_handler`` / ``langfuse_trace_collect_handler``).
"""

from __future__ import annotations

import logging
import threading

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

LANGFUSE_TRACE_CLEANUP_JOB_CLASS_NAME = "com.atticus.langfuse.LangfuseTraceCleanupJob"

_DEFAULT_RETENTION_DAYS = 60
_MIN_RETENTION_DAYS = 30
_DEFAULT_BATCH_SIZE = 50
_MIN_BATCH_SIZE = 1
_MAX_BATCH_SIZE = 100
_DEFAULT_MAX_DELETE_PER_RUN = 5000
_DEFAULT_INTERVAL_SECONDS = 1.0
_MAX_INTERVAL_SECONDS = 60.0

_running = False
_lock = threading.Lock()


def _coerce_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def sanitise_params(params: dict) -> tuple[int, int, int, float]:
    """Clamp params to safe ranges, logging WARN when user input is corrected.

    Public on purpose: this is the boundary between untrusted YJob Admin
    JSON and the deletion service, so it warrants direct test coverage.
    """
    retention_days = _coerce_int(params.get("retention_days"), _DEFAULT_RETENTION_DAYS)
    if retention_days < _MIN_RETENTION_DAYS:
        logger.warning(
            "langfuse_trace_cleanup: retention_days=%d below safe floor, raising to %d",
            retention_days,
            _MIN_RETENTION_DAYS,
        )
        retention_days = _MIN_RETENTION_DAYS

    batch_size = _coerce_int(params.get("batch_size"), _DEFAULT_BATCH_SIZE)
    if batch_size < _MIN_BATCH_SIZE:
        batch_size = _MIN_BATCH_SIZE
    elif batch_size > _MAX_BATCH_SIZE:
        batch_size = _MAX_BATCH_SIZE

    max_delete_per_run = _coerce_int(
        params.get("max_delete_per_run"), _DEFAULT_MAX_DELETE_PER_RUN
    )
    if max_delete_per_run < batch_size:
        max_delete_per_run = batch_size

    interval_seconds = _coerce_float(
        params.get("interval_seconds"), _DEFAULT_INTERVAL_SECONDS
    )
    if interval_seconds < 0:
        interval_seconds = 0.0
    elif interval_seconds > _MAX_INTERVAL_SECONDS:
        interval_seconds = _MAX_INTERVAL_SECONDS

    return retention_days, batch_size, max_delete_per_run, interval_seconds


def register(executor) -> None:
    """Register the Langfuse trace cleanup handler on the executor."""
    from yjob_executor import JobContext

    @executor.handler(LANGFUSE_TRACE_CLEANUP_JOB_CLASS_NAME)
    def handle_langfuse_trace_cleanup(ctx: JobContext) -> None:
        global _running
        with _lock:
            if _running:
                logger.info("langfuse_trace_cleanup: already running, skip")
                return
            _running = True
        try:
            params = ctx.get_params(dict) if hasattr(ctx, "get_params") else {}
            params = params or {}

            retention_days, batch_size, max_delete_per_run, interval_seconds = (
                sanitise_params(params)
            )

            logger.info(
                "langfuse_trace_cleanup: starting retention_days=%d batch_size=%d "
                "max_delete_per_run=%d interval_seconds=%.2f",
                retention_days,
                batch_size,
                max_delete_per_run,
                interval_seconds,
            )
            reset_thread_mongo()
            run_on_main_loop(
                _run_cleanup(
                    retention_days=retention_days,
                    batch_size=batch_size,
                    max_delete_per_run=max_delete_per_run,
                    interval_seconds=interval_seconds,
                )
            )
        except Exception:
            logger.exception("langfuse_trace_cleanup: failed")
        finally:
            with _lock:
                _running = False


async def _run_cleanup(
    *,
    retention_days: int,
    batch_size: int,
    max_delete_per_run: int,
    interval_seconds: float,
) -> None:
    from atticus.infra.observability import is_langfuse_enabled
    from atticus.services.langfuse_trace_cleanup import cleanup_old_traces

    if not is_langfuse_enabled():
        logger.info("langfuse_trace_cleanup: Langfuse disabled, skip")
        return

    result = await cleanup_old_traces(
        retention_days=retention_days,
        batch_size=batch_size,
        max_delete_per_run=max_delete_per_run,
        interval_seconds=interval_seconds,
    )
    logger.info(
        "langfuse_trace_cleanup: done cutoff=%s scanned=%d batches=%d deleted=%d errors=%d",
        result.cutoff.isoformat(),
        result.scanned,
        result.deleted_batches,
        result.deleted_count,
        len(result.errors),
    )
