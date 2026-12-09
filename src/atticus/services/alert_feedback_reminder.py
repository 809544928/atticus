"""告警分析反馈率提醒：按值班组维度统计反馈率，向低反馈率组推送提醒。

流程：
1. 计算时间范围（工作日看昨日，周一看周五~周日）
2. 从 reports + request_logs 按 groupId 聚合反馈率
3. 过滤：分析报告数 >= minAnalysisCount
4. 取反馈率最低的 top N 组
5. 阈值截断：反馈率 >= minFeedbackRate 的不提醒
6. 通知：给每个命中组的群发单独提醒，给运营人员发汇总
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

from atticus.infra import dynamic_settings
from atticus.infra.stats_store import StatsStore
from atticus.infra.timezone import SHANGHAI_TZ
from atticus.services.inspection_notify import send_inspection_notify

logger = logging.getLogger(__name__)

_DEFAULT_MIN_ANALYSIS_COUNT = 10
_DEFAULT_TOP_N = 5
_DEFAULT_MIN_FEEDBACK_RATE = 0.3


def _app_public_base() -> str:
    return (getattr(dynamic_settings, "atticus_admin_url", None) or "").strip().rstrip("/")


def _compute_time_range() -> tuple[datetime, datetime]:
    """工作日回溯昨日，周一回溯周五~周日。返回 UTC datetime。"""
    now_sh = datetime.now(SHANGHAI_TZ)
    today = now_sh.replace(hour=0, minute=0, second=0, microsecond=0)

    if today.weekday() == 0:  # Monday
        start = today - timedelta(days=3)
    else:
        start = today - timedelta(days=1)

    from datetime import timezone

    return start.astimezone(timezone.utc), today.astimezone(timezone.utc)


def _format_date_range(start: datetime, end: datetime) -> str:
    """格式化时间范围为可读字符串（上海时区）。"""
    s = start.astimezone(SHANGHAI_TZ)
    e = end.astimezone(SHANGHAI_TZ)
    if (e - s).days <= 1:
        return s.strftime("%m月%d日")
    return f"{s.strftime('%m月%d日')}~{(e - timedelta(seconds=1)).strftime('%m月%d日')}"


def _feedback_url(group_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/alert-analysis?groupId={quote(str(group_id), safe='')}"


async def _resolve_group_names(group_ids: list[str]) -> dict[str, str]:
    """Batch resolve group IDs to names via AlertApiClient."""
    from atticus.tools.alert_api.client import get_alert_client

    client = get_alert_client()
    if not client:
        return {}
    result: dict[str, str] = {}
    for gid in group_ids:
        try:
            name = await client.get_group_name_by_id(gid)
            if name:
                result[gid] = name
        except Exception:
            logger.debug("Failed to resolve group name for %s", gid, exc_info=True)
    return result


def _build_group_notify_content(
    group_name: str,
    total: int,
    feedback: int,
    feedback_rate: float,
    date_range_str: str,
    feedback_url: Optional[str],
) -> str:
    rate_pct = f"{feedback_rate * 100:.1f}%"
    lines = [
        '[<font color="warning">Atticus</font>] **告警分析反馈提醒**',
        "",
        f"> 值班组：**{group_name}**",
        f"> 统计周期：{date_range_str}",
        f"> 分析报告数：**{total}**",
        f'> 已反馈：**{feedback}**（反馈率 <font color="warning">{rate_pct}</font>）',
        "",
        "当前反馈率偏低，反馈有助于持续优化分析质量，请及时反馈哦~",
    ]
    if feedback_url:
        lines.append("")
        lines.append(f"[>> 前往反馈]({feedback_url})")
    return "\n".join(lines)


def _build_summary_content(
    items: list[dict[str, Any]],
    date_range_str: str,
    top_n: int,
    min_feedback_rate: float,
) -> str:
    rate_pct = f"{min_feedback_rate * 100:.0f}%"
    lines = [
        '[<font color="info">Atticus</font>] **告警分析反馈率日报**',
        "",
        f"> 统计周期：{date_range_str}",
        f'> 命中 <font color="warning">{len(items)}</font> 个低反馈率值班组（top {top_n}，阈值 {rate_pct}）',
        "",
    ]
    for i, item in enumerate(items, 1):
        name = item.get("group_name") or item.get("group_id", "?")
        total = item["total"]
        fb = item["feedback"]
        rate = item["feedback_rate"]
        rate_str = f"{rate * 100:.1f}%"
        lines.append(
            f"{i}. **{name}** — 报告 {total}，已反馈 {fb}，"
            f'反馈率 <font color="warning">{rate_str}</font>'
        )
    return "\n".join(lines)


async def run_alert_feedback_reminder(
    *,
    min_analysis_count: Optional[int] = None,
    top_n: Optional[int] = None,
    min_feedback_rate: Optional[float] = None,
    notify_users: Optional[list[str]] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """扫描各值班组告警分析反馈率，向低反馈率组推送提醒。"""
    min_count = (
        min_analysis_count if min_analysis_count is not None else _DEFAULT_MIN_ANALYSIS_COUNT
    )
    top = top_n if top_n is not None else _DEFAULT_TOP_N
    rate_threshold = (
        min_feedback_rate if min_feedback_rate is not None else _DEFAULT_MIN_FEEDBACK_RATE
    )

    start, end = _compute_time_range()
    date_range_str = _format_date_range(start, end)

    logger.info(
        "alert_feedback_reminder: start=%s, end=%s, min_count=%d, top_n=%d, "
        "min_feedback_rate=%.2f, notify_users=%s, dry_run=%s",
        start,
        end,
        min_count,
        top,
        rate_threshold,
        notify_users,
        dry_run,
    )

    store = StatsStore()
    all_groups = await store.alert_report_feedback_by_group(start, end)

    if not all_groups:
        logger.info("alert_feedback_reminder: no groups with alert reports in range")
        return {"scanned": 0, "notified": 0, "skipped": 0}

    qualified = [g for g in all_groups if g["total"] >= min_count]
    logger.info(
        "alert_feedback_reminder: %d groups total, %d qualified (min_count=%d)",
        len(all_groups),
        len(qualified),
        min_count,
    )

    if not qualified:
        return {"scanned": len(all_groups), "notified": 0, "skipped": len(all_groups)}

    qualified.sort(key=lambda g: g["feedback_rate"])
    candidates = qualified[:top]

    to_notify = [g for g in candidates if g["feedback_rate"] < rate_threshold]
    logger.info(
        "alert_feedback_reminder: top %d candidates, %d below threshold %.2f",
        len(candidates),
        len(to_notify),
        rate_threshold,
    )

    if not to_notify:
        return {"scanned": len(all_groups), "notified": 0, "skipped": len(all_groups)}

    group_ids = [g["group_id"] for g in to_notify]
    name_map = await _resolve_group_names(group_ids)
    for g in to_notify:
        g["group_name"] = name_map.get(g["group_id"], g["group_id"])

    notified = 0
    for g in to_notify:
        gid = g["group_id"]
        url = _feedback_url(gid)
        content = _build_group_notify_content(
            group_name=g["group_name"],
            total=g["total"],
            feedback=g["feedback"],
            feedback_rate=g["feedback_rate"],
            date_range_str=date_range_str,
            feedback_url=url,
        )
        if dry_run:
            logger.info(
                "alert_feedback_reminder: [DRY_RUN] would notify group %s (%s), "
                "total=%d, feedback_rate=%.4f",
                gid,
                g["group_name"],
                g["total"],
                g["feedback_rate"],
            )
            await send_inspection_notify(content, user_ids=notify_users)
            notified += 1
            continue

        try:
            await send_inspection_notify(content, group_id=gid)
            notified += 1
            logger.info("alert_feedback_reminder: notified group %s (%s)", gid, g["group_name"])
        except Exception:
            logger.warning("alert_feedback_reminder: failed to notify group %s", gid, exc_info=True)

    if notify_users:
        summary = _build_summary_content(to_notify, date_range_str, top, rate_threshold)
        try:
            await send_inspection_notify(summary, user_ids=notify_users)
            logger.info("alert_feedback_reminder: summary sent to %s", notify_users)
        except Exception:
            logger.warning("alert_feedback_reminder: failed to send summary", exc_info=True)

    skipped = len(all_groups) - notified
    logger.info(
        "alert_feedback_reminder: done. scanned=%d, notified=%d, skipped=%d",
        len(all_groups),
        notified,
        skipped,
    )
    return {"scanned": len(all_groups), "notified": notified, "skipped": skipped}
