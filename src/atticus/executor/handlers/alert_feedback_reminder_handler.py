"""告警分析反馈率提醒 job handler：按值班组统计反馈率，向低反馈率组推送提醒。"""

import logging
from typing import Any

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

ALERT_FEEDBACK_REMINDER_JOB_CLASS_NAME = "com.atticus.alert.AlertFeedbackReminderJob"


def register(executor) -> None:
    """Register the alert feedback reminder handler on the yjob executor."""
    from yjob_executor import JobContext

    @executor.handler(ALERT_FEEDBACK_REMINDER_JOB_CLASS_NAME)
    def handle_alert_feedback_reminder(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        logger.info("alert_feedback_reminder: job triggered, params=%s", params)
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
    from atticus.services.alert_feedback_reminder import run_alert_feedback_reminder

    min_analysis_count = _parse_int_param(params.get("minAnalysisCount"))
    top_n = _parse_int_param(params.get("topN"))
    min_feedback_rate = _parse_float_param(params.get("minFeedbackRate"))
    notify_users = _parse_str_list_param(params.get("notifyUsers"))
    dry_run = _parse_bool_param(params.get("dryRun", False))

    try:
        result = await run_alert_feedback_reminder(
            min_analysis_count=min_analysis_count,
            top_n=top_n,
            min_feedback_rate=min_feedback_rate,
            notify_users=notify_users,
            dry_run=dry_run,
        )
        logger.info("alert_feedback_reminder: completed, result=%s", result)
    except Exception:
        logger.exception("alert_feedback_reminder: failed")
