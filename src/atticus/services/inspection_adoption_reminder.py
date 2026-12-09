"""巡检任务冻结提醒：扫描自动反馈关闭且仍在运行的任务，逐个判断是否满足通知条件。

流程：
1. 从 DB 捞出所有 auto_adoption_enabled=False 且仍在运行（定时或 burst 开着）的任务
2. 逐个判断：
   a. 关闭是否超过 N 天
   b. 提醒次数是否已达上限（收集到 exhausted 列表）
   c. 关闭以来定时执行次数是否达到阈值
3. 满足条件的逐任务通知（通知组 + 通知人 + 创建人）
4. 已达提醒上限的汇总推送给 escalation_notify_users（兜底通知人）

幂等保护通过 ``freeze_reminder_count`` / ``freeze_reminder_last_sent_at`` 控制。
用户重新开启自动反馈时会重置这两个字段。
"""

import logging
from typing import Any, Optional

from atticus.infra.database import RequestLogStore
from atticus.infra.inspection_store import InspectionTaskStore
from atticus.infra.report_store import ReportStore
from atticus.infra.timezone import now_utc
from atticus.services.inspection_notify import (
    _app_public_base,
    send_inspection_notify,
)

logger = logging.getLogger(__name__)

_DEFAULT_THRESHOLD_DAYS = 3
_DEFAULT_MAX_REMINDERS = 3
_DEFAULT_MIN_SCHEDULED_RUNS = 3
_DEFAULT_MIN_FEEDBACK_RATE = 0.5
_DEFAULT_REMINDER_INTERVAL_DAYS = 3

WEWORK_LINK = "[{text}]({url})"


def _task_detail_url(task_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/inspection/tasks/{quote(task_id, safe='')}"


# ---------------------------------------------------------------------------
# Notification content
# ---------------------------------------------------------------------------


def _build_freeze_reminder_content(items: list[dict[str, Any]]) -> str:
    task = items[0]
    task_name = task.get("name") or "未知任务"
    task_id = str(task.get("_id", ""))
    disabled_days = task.get("disabled_days", "?")

    detail_url = _task_detail_url(task_id)
    detail_link = WEWORK_LINK.format(text="任务详情", url=detail_url) if detail_url else ""

    lines = [
        '[<font color="warning">Atticus</font>] **巡检任务冻结预警**',
        "",
        f"> 任务：**{task_name}**（{detail_link}）" if detail_link else f"> 任务：**{task_name}**",
        f"> \n自动反馈已关闭 **{disabled_days}** 天，目前反馈率持续偏低。",
        "",
        "> ⚠️ 请提高手动反馈频次或重新开启自动反馈，否则任务将被自动冻结（不可用）。",
    ]
    return "\n".join(lines)


def _build_escalation_content(items: list[dict[str, Any]]) -> str:
    """已达提醒上限的任务汇总，发给兜底通知人。"""
    lines = [
        '[<font color="warning">Atticus</font>] **巡检冻结提醒已达上限**',
        "",
        f"> 以下 **{len(items)}** 个巡检任务已多次提醒仍未处理，请关注跟进。",
        "",
    ]

    for item in items:
        task_name = item.get("name") or "未知任务"
        task_id = str(item.get("_id", ""))
        disabled_days = item.get("disabled_days", "?")
        creator = (item.get("created_by") or "").strip() or "未知"
        detail_url = _task_detail_url(task_id)
        detail_link = f"（{WEWORK_LINK.format(text='查看', url=detail_url)}）" if detail_url else ""
        lines.append(
            f"- **{task_name}** · 创建人 {creator} · 关闭 **{disabled_days}** 天 {detail_link}"
        )

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Core: 逐个判断是否满足通知条件
# ---------------------------------------------------------------------------

_CHECK_READY = "ready"
_CHECK_EXHAUSTED = "exhausted"
_CHECK_SKIP = "skip"


async def _check_task(
    task: dict[str, Any],
    *,
    now: Any,
    threshold_days: int,
    max_reminders: int,
    min_scheduled_runs: int,
    min_feedback_rate: float,
    reminder_interval_days: int,
    log_store: RequestLogStore,
    report_store: ReportStore,
) -> tuple[str, dict[str, Any]]:
    """判断单个任务状态。

    Returns (status, enriched_task):
      - "ready": 满足通知条件
      - "exhausted": 满足天数和执行次数条件，但已达提醒上限
      - "skip": 不满足条件
    """
    tid = str(task.get("_id", ""))
    name = task.get("name", "")

    # 1) 关闭天数是否达到阈值
    meta = task.get("auto_adoption_meta") or {}
    operated_at = meta.get("operated_at")
    if operated_at and operated_at.tzinfo is None:
        from datetime import timezone

        operated_at = operated_at.replace(tzinfo=timezone.utc)
    if not operated_at:
        logger.debug("freeze_reminder: skip %s (%s), no operated_at", tid, name)
        return _CHECK_SKIP, task

    disabled_days = (now - operated_at).days
    if disabled_days < threshold_days:
        logger.debug(
            "freeze_reminder: skip %s (%s), disabled_days=%d < threshold=%d",
            tid,
            name,
            disabled_days,
            threshold_days,
        )
        return _CHECK_SKIP, task

    # 2) 关闭以来的执行次数
    _, total_runs = await log_store.list_inspection_logs(
        task_id=tid,
        start_time=operated_at,
        skip=0,
        limit=0,
    )
    if total_runs < min_scheduled_runs:
        logger.info(
            "freeze_reminder: skip %s (%s), total_runs=%d < min=%d",
            tid,
            name,
            total_runs,
            min_scheduled_runs,
        )
        return _CHECK_SKIP, task

    # 3) 反馈率（基于 reports 表）
    total_reports, feedback_count = await report_store.count_inspection_feedback_stats(
        task_id=tid,
        start_time=operated_at,
    )
    feedback_rate = feedback_count / total_reports if total_reports > 0 else 0.0
    if feedback_rate >= min_feedback_rate:
        logger.info(
            "freeze_reminder: skip %s (%s), feedback_rate=%.2f >= min=%.2f (%d/%d)",
            tid,
            name,
            feedback_rate,
            min_feedback_rate,
            feedback_count,
            total_reports,
        )
        return _CHECK_SKIP, task

    task["disabled_days"] = disabled_days
    task["scheduled_run_count"] = total_runs

    # 4) 提醒次数上限
    reminder_count = meta.get("freeze_reminder_count", 0)
    if reminder_count >= max_reminders:
        logger.debug(
            "freeze_reminder: exhausted %s (%s), reminder_count=%d >= max=%d",
            tid,
            name,
            reminder_count,
            max_reminders,
        )
        return _CHECK_EXHAUSTED, task

    # 5) 距上次通知是否满足最小间隔
    last_sent = meta.get("freeze_reminder_last_sent_at")
    if last_sent and last_sent.tzinfo is None:
        from datetime import timezone

        last_sent = last_sent.replace(tzinfo=timezone.utc)
    if last_sent and (now - last_sent).days < reminder_interval_days:
        logger.debug(
            "freeze_reminder: skip %s (%s), last_sent %s, interval %d days not met",
            tid,
            name,
            last_sent,
            reminder_interval_days,
        )
        return _CHECK_SKIP, task

    return _CHECK_READY, task


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


async def run_freeze_reminder(
    *,
    threshold_days: Optional[int] = None,
    max_reminders: Optional[int] = None,
    min_scheduled_runs: Optional[int] = None,
    min_feedback_rate: Optional[float] = None,
    reminder_interval_days: Optional[int] = None,
    escalation_notify_users: Optional[list[str]] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """扫描自动反馈长期关闭的巡检任务并推送冻结提醒。"""
    now = now_utc()
    days = threshold_days if threshold_days is not None else _DEFAULT_THRESHOLD_DAYS
    max_r = max_reminders if max_reminders is not None else _DEFAULT_MAX_REMINDERS
    min_runs = min_scheduled_runs if min_scheduled_runs is not None else _DEFAULT_MIN_SCHEDULED_RUNS
    fb_rate = min_feedback_rate if min_feedback_rate is not None else _DEFAULT_MIN_FEEDBACK_RATE
    interval = (
        reminder_interval_days
        if reminder_interval_days is not None
        else _DEFAULT_REMINDER_INTERVAL_DAYS
    )

    logger.info(
        "freeze_reminder: threshold_days=%d, max_reminders=%d, min_scheduled_runs=%d, "
        "min_feedback_rate=%.2f, reminder_interval_days=%d, "
        "escalation_notify_users=%s, dry_run=%s",
        days,
        max_r,
        min_runs,
        fb_rate,
        interval,
        escalation_notify_users,
        dry_run,
    )

    # Step 1: 捞出所有自动反馈关闭且仍在运行的任务
    task_store = InspectionTaskStore()
    candidates = await task_store.find_auto_adoption_disabled_tasks()

    if not candidates:
        logger.info("freeze_reminder: no candidates found")
        return {"scanned": 0, "notified": 0, "skipped": 0, "escalated": 0}

    logger.info(
        "freeze_reminder: scanned %d candidates",
        len(candidates),
    )

    # Step 2: 逐个判断
    log_store = RequestLogStore()
    report_store = ReportStore()
    ready: list[dict[str, Any]] = []
    exhausted: list[dict[str, Any]] = []
    for c in candidates:
        status, enriched = await _check_task(
            c,
            now=now,
            threshold_days=days,
            max_reminders=max_r,
            min_scheduled_runs=min_runs,
            min_feedback_rate=fb_rate,
            reminder_interval_days=interval,
            log_store=log_store,
            report_store=report_store,
        )
        if status == _CHECK_READY:
            ready.append(enriched)
        elif status == _CHECK_EXHAUSTED:
            exhausted.append(enriched)

    # Step 3: 逐任务发送通知给该任务的所有通知人和通知组
    notified = 0
    for task in ready:
        task_id = str(task.get("_id", ""))
        task_name = task.get("name", "")
        content = _build_freeze_reminder_content([task])

        group_id = (task.get("notify_group") or "").strip() or None
        user_ids: list[str] = []
        creator = (task.get("created_by") or "").strip()
        if creator:
            user_ids.append(creator)
        for p in task.get("notify_persons") or []:
            p_s = str(p).strip()
            if p_s and p_s not in user_ids:
                user_ids.append(p_s)

        if not group_id and not user_ids:
            logger.info(
                "freeze_reminder: skip %s (%s), no notify target",
                task_id,
                task_name,
            )
            continue

        if dry_run:
            logger.info(
                "freeze_reminder: [DRY_RUN] would notify task_id=%s (%s), "
                "group_id=%s, user_ids=%s, runs=%d",
                task_id,
                task_name,
                group_id,
                user_ids,
                task.get("scheduled_run_count", 0),
            )
            notified += 1
            continue

        try:
            await send_inspection_notify(
                content,
                group_id=group_id,
                user_ids=user_ids or None,
            )
            logger.info(
                "freeze_reminder: sent for task_id=%s, group_id=%s, user_ids=%s",
                task_id,
                group_id,
                user_ids,
            )
        except Exception:
            logger.warning(
                "freeze_reminder: failed to notify for task_id=%s",
                task_id,
                exc_info=True,
            )
            continue

        try:
            await task_store.update(
                task_id,
                {
                    "auto_adoption_meta.freeze_reminder_count": (
                        task.get("auto_adoption_meta") or {}
                    ).get("freeze_reminder_count", 0)
                    + 1,
                    "auto_adoption_meta.freeze_reminder_last_sent_at": now,
                },
            )
            notified += 1
        except Exception:
            logger.warning(
                "freeze_reminder: failed to update reminder state for task_id=%s",
                task_id,
                exc_info=True,
            )

    # Step 4: 已达上限的任务汇总推送给兜底通知人
    escalated = 0
    if exhausted and escalation_notify_users:
        logger.info(
            "freeze_reminder: %d tasks exhausted reminders, escalating to %s",
            len(exhausted),
            escalation_notify_users,
        )
        content = _build_escalation_content(exhausted)

        if dry_run:
            logger.info(
                "freeze_reminder: [DRY_RUN] would escalate %d task(s) to %s",
                len(exhausted),
                escalation_notify_users,
            )
            escalated = len(exhausted)
        else:
            try:
                await send_inspection_notify(
                    content,
                    group_id=None,
                    user_ids=escalation_notify_users,
                )
                escalated = len(exhausted)
                logger.info(
                    "freeze_reminder: escalation sent to %s, %d task(s)",
                    escalation_notify_users,
                    len(exhausted),
                )
            except Exception:
                logger.warning(
                    "freeze_reminder: escalation notify failed",
                    exc_info=True,
                )
    elif exhausted:
        logger.info(
            "freeze_reminder: %d tasks exhausted reminders but no escalation_notify_users configured",
            len(exhausted),
        )

    skipped = len(candidates) - notified - escalated
    logger.info(
        "freeze_reminder: done. scanned=%d, notified=%d, exhausted=%d, escalated=%d, skipped=%d",
        len(candidates),
        notified,
        len(exhausted),
        escalated,
        skipped,
    )
    return {
        "scanned": len(candidates),
        "notified": notified,
        "exhausted": len(exhausted),
        "escalated": escalated,
        "skipped": skipped,
    }
