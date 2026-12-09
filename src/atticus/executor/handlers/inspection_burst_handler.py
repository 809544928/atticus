"""Burst 巡检 handler：收到 burst Yjob 调度后执行短周期巡检。"""

import logging
from datetime import datetime, timezone

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo
from atticus.infra.inspection_store import InspectionTaskStore
from atticus.infra.yjob_client import INSPECTION_BURST_JOB_CLASS_NAME

logger = logging.getLogger(__name__)


def register(executor) -> None:
    from yjob_executor import JobContext

    @executor.handler(INSPECTION_BURST_JOB_CLASS_NAME)
    def handle_inspection_burst(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        task_id = params.get("taskId") if isinstance(params, dict) else None
        if not task_id:
            logger.warning("inspection_burst: missing task_id in params: %s", params)
            return
        logger.info(
            "inspection_burst: task_id=%s, yjob task_id=%s",
            task_id,
            getattr(ctx, "task_id", None),
        )
        reset_thread_mongo()
        run_on_main_loop(_handle_burst(task_id))


async def _handle_burst(task_id: str) -> None:
    from atticus.executor.handlers.inspection_handler import (
        RUN_MODE_BURST,
        _acquire_inspection_slot,
        _release_inspection_slot,
        _run_inspection,
    )
    from atticus.infra.yjob_client import pause_inspection_job

    task_store = InspectionTaskStore()
    task = await task_store.get_by_id(task_id)
    if not task:
        logger.warning("inspection_burst: task not found, task_id=%s", task_id)
        return

    burst_state = task.get("burst_state") or {}
    if not burst_state.get("active"):
        logger.info("inspection_burst: burst not active, skip, task_id=%s", task_id)
        return

    expires_at = burst_state.get("expires_at")
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if expires_at and now >= expires_at:
        logger.info("inspection_burst: burst expired, pausing job, task_id=%s", task_id)
        burst_yjob_job_id = (task.get("burst_config") or {}).get("yjob_job_id")
        if burst_yjob_job_id:
            try:
                pause_inspection_job(burst_yjob_job_id)
            except Exception:
                logger.warning("inspection_burst: failed to pause burst job", exc_info=True)
        await task_store.update_burst_state(
            task_id,
            {
                "active": False,
                "started_at": burst_state.get("started_at"),
                "expires_at": expires_at,
                "triggered_by": burst_state.get("triggered_by"),
                "executed_count": burst_state.get("executed_count", 0),
            },
        )
        return

    if not _acquire_inspection_slot():
        logger.warning(
            "inspection_burst: timed out waiting for concurrency slot, task_id=%s", task_id
        )
        return
    try:
        await _run_inspection(task_id, ignore_disabled=True, run_mode=RUN_MODE_BURST)
    finally:
        _release_inspection_slot()

    executed_count = burst_state.get("executed_count", 0) + 1
    await task_store.update_burst_state(
        task_id,
        {
            "active": True,
            "started_at": burst_state.get("started_at"),
            "expires_at": expires_at,
            "triggered_by": burst_state.get("triggered_by"),
            "executed_count": executed_count,
        },
    )
