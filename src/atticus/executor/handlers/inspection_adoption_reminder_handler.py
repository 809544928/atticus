"""巡检任务冻结提醒 job handler：定期扫描自动反馈长期关闭的任务并推送冻结预警。"""

import logging
from typing import Any

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

INSPECTION_ADOPTION_REMINDER_JOB_CLASS_NAME = "com.atticus.inspection.InspectionAdoptionReminderJob"


def register(executor) -> None:
    """Register the freeze reminder handler on the yjob executor."""
    from yjob_executor import JobContext

    @executor.handler(INSPECTION_ADOPTION_REMINDER_JOB_CLASS_NAME)
    def handle_adoption_reminder(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        logger.info("freeze_reminder: job triggered, params=%s", params)
        reset_thread_mongo()
        run_on_main_loop(_run_reminder(params or {}))


def _parse_int_param(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _parse_float_param(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _parse_bool_param(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return raw != 0
    if isinstance(raw, str):
        return raw.strip().lower() in {"true", "1", "yes", "y", "on"}
    return False


def _parse_str_list_param(raw: Any) -> list[str] | None:
    """Parse comma-separated string or JSON array into a list of strings."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        if s.startswith("["):
            import json

            try:
                arr = json.loads(s)
                if isinstance(arr, list):
                    return [str(x).strip() for x in arr if str(x).strip()]
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        return [p.strip() for p in s.split(",") if p.strip()]
    return None


async def _run_reminder(params: dict) -> None:
    from atticus.services.inspection_adoption_reminder import run_freeze_reminder

    threshold_days = _parse_int_param(params.get("thresholdDays"))
    max_reminders = _parse_int_param(params.get("maxReminders"))
    min_scheduled_runs = _parse_int_param(params.get("minScheduledRuns"))
    min_feedback_rate = _parse_float_param(params.get("minFeedbackRate"))
    reminder_interval_days = _parse_int_param(params.get("reminderIntervalDays"))
    escalation_notify_users = _parse_str_list_param(params.get("escalationNotifyUsers"))
    dry_run = _parse_bool_param(params.get("dryRun", False))

    try:
        result = await run_freeze_reminder(
            threshold_days=threshold_days,
            max_reminders=max_reminders,
            min_scheduled_runs=min_scheduled_runs,
            min_feedback_rate=min_feedback_rate,
            reminder_interval_days=reminder_interval_days,
            escalation_notify_users=escalation_notify_users,
            dry_run=dry_run,
        )
        logger.info("freeze_reminder: completed, result=%s", result)
    except Exception:
        logger.exception("freeze_reminder: failed")
