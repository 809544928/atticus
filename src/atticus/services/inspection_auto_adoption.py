"""巡检"同版本默认点赞 + 劣化告警"核心 Service。

扫描近 ``lookbackMinutes`` 分钟内未反馈且未被处理过的 *正式* 巡检报告（``source=inspection``,
``run_mode=scheduled``），逐条：

1. 联查 ``request_logs`` 取 ``instruction_hash`` / ``duration_ms``；
2. 联查 ``inspection_tasks`` 取 ``auto_adoption_enabled`` / 通知配置；
3. 若任务的 ``auto_adoption_enabled=False`` 直接跳过（避免在暂停期骚扰 / 重复写）；
4. 基线样本数 < 3 → 直接 auto-adopt（新 ``instruction_hash`` 兜底）；
5. 连续 ``consecutiveCount`` 次 ``duration_ms > baseline_avg × degradationRatio``
   → 进入劣化流程：关闭任务 ``auto_adoption_enabled``、发企微通知（参数可关）；
6. 否则 → auto-adopt。

幂等：命中集要求 ``adoption_source`` 缺省；auto-adopt 写入后不再命中；劣化流程
中更新 ``auto_adoption_meta.operated_*`` 并置 ``auto_adoption_enabled=False``。
每条候选处理前实时查询任务最新状态，若已被前序候选触发暂停则自然跳过。
"""

import logging
from datetime import timedelta
from statistics import fmean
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

# ---- 默认参数 -------------------------------------------------------------

_DEFAULT_LOOKBACK_MINUTES = 30
_DEFAULT_MAX_SAMPLE_COUNT = 10
_DEFAULT_DEGRADATION_RATIO = 1.5
_DEFAULT_CONSECUTIVE_COUNT = 2
_DEFAULT_NOTIFY_ON_DEGRADATION = True

_SYSTEM_FEEDBACK_BY = "system:auto-adoption"

WEWORK_LINK = "[{text}]({url})"


# ---- URL / 通知拼装 -----------------------------------------------------


def _history_url(task_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/inspection/history?taskId={quote(task_id, safe='')}"


def _task_detail_url(task_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    from urllib.parse import quote

    return f"{base}/inspection/tasks/{quote(task_id, safe='')}"


def _build_degradation_content(
    *,
    task_name: str,
    task_id: str,
    current_ms: int,
    baseline_avg_ms: float,
    consecutive_count: int,
    degradation_ratio: float,
) -> str:
    cur_min = round(current_ms / 60_000, 1)
    avg_min = round(baseline_avg_ms / 60_000, 1)
    pct = (
        int(round((current_ms - baseline_avg_ms) * 100 / baseline_avg_ms))
        if baseline_avg_ms > 0
        else 0
    )

    task_detail_url = _task_detail_url(task_id)
    detail_link = (
        f"（{WEWORK_LINK.format(text='任务详情', url=task_detail_url)}）" if task_detail_url else ""
    )
    history_url = _history_url(task_id)
    history_link = WEWORK_LINK.format(text="查看最近报告", url=history_url) if history_url else ""

    lines = [
        '[<font color="warning">Atticus</font>] **巡检耗时显著劣化**',
        "",
        f"> 任务：**{task_name}**{detail_link}",
        f"> \n该任务最近执行耗时为 **{cur_min}min**，同版本历史均值 {avg_min}min（+{pct}%）",
        f"> 劣化已连续 **{consecutive_count}** 次超过增长阈值。\n",
        "> ⚠️⚠️自动反馈已关闭。请适当优化指令，评估报告质量后可手动再次打开。",
    ]
    if history_link:
        lines.append("")
        lines.append(history_link)
    return "\n".join(lines)


# ---- Baseline 计算 ------------------------------------------------------


def _is_error_answer(answer: Any) -> bool:
    if not isinstance(answer, str):
        return False
    return answer.lstrip().startswith("[Error]")


def compute_baseline(
    logs: list[dict[str, Any]],
    *,
    max_sample_count: int,
) -> tuple[Optional[float], int, list[dict[str, Any]]]:
    """根据 ``list_baseline_logs`` 返回的日志（timestamp DESC）计算 baseline。

    - 遇到 ``metadata.baseline_cutoff=True`` 即停（该条及更旧的全部弃用）
    - 跳过 ``answer`` 以 ``[Error]`` 开头的失败执行
    - 跳过 ``metadata.degraded_adopted=True``（曾劣化但因不连续而采纳的样本）
    - 只取最多 ``max_sample_count`` 条有效 ``duration_ms``

    返回 ``(baseline_avg_ms_or_None, sample_count, used_logs)``，
    ``baseline_avg_ms`` 仅在样本数 >= 3 时非 None。
    """
    samples: list[int] = []
    used: list[dict[str, Any]] = []
    for log in logs:
        metadata = log.get("metadata") or {}
        if metadata.get("baseline_cutoff") is True:
            break
        if _is_error_answer(log.get("answer")):
            continue
        if metadata.get("degraded_adopted") is True:
            continue
        duration_ms = metadata.get("duration_ms")
        if duration_ms is None:
            continue
        try:
            dur = int(duration_ms)
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        samples.append(dur)
        used.append(log)
        if len(samples) >= max_sample_count:
            break

    if len(samples) < max_sample_count:
        logger.info(
            "compute_baseline: insufficient samples, count=%d, required=%d",
            len(samples),
            max_sample_count,
        )
        return None, len(samples), used
    return float(fmean(samples)), len(samples), used


def _count_consecutive_degraded(
    logs: list[dict[str, Any]],
    *,
    threshold_ms: float,
) -> int:
    """统计"从新到旧"连续超阈值的正式执行条数（遇到非失败的正常样本即停）。

    仅看 non-error 日志；失败日志对连续性 **不打断也不计数**（与 baseline 计算一致）。
    """
    count = 0
    for log in logs:
        metadata = log.get("metadata") or {}
        if metadata.get("baseline_cutoff") is True:
            break
        if _is_error_answer(log.get("answer")):
            continue
        duration_ms = metadata.get("duration_ms")
        if duration_ms is None:
            break  # 无耗时无法判定：保守停止
        try:
            dur = int(duration_ms)
        except (TypeError, ValueError):
            break
        if dur > threshold_ms:
            count += 1
        else:
            break
    return count


# ---- Main Entry ---------------------------------------------------------


async def run_auto_adoption(
    *,
    lookback_minutes: Optional[int] = None,
    max_sample_count: Optional[int] = None,
    degradation_ratio: Optional[float] = None,
    consecutive_count: Optional[int] = None,
    notify_on_degradation: Optional[bool] = None,
) -> dict[str, Any]:
    """扫描并处理符合条件的巡检报告，返回汇总统计。"""
    lb = lookback_minutes if lookback_minutes is not None else _DEFAULT_LOOKBACK_MINUTES
    n = max_sample_count if max_sample_count is not None else _DEFAULT_MAX_SAMPLE_COUNT
    ratio = degradation_ratio if degradation_ratio is not None else _DEFAULT_DEGRADATION_RATIO
    k = consecutive_count if consecutive_count is not None else _DEFAULT_CONSECUTIVE_COUNT
    notify_flag = (
        notify_on_degradation
        if notify_on_degradation is not None
        else _DEFAULT_NOTIFY_ON_DEGRADATION
    )

    now = now_utc()
    start = now - timedelta(minutes=max(lb, 1))
    end = now

    report_store = ReportStore()
    log_store = RequestLogStore()
    task_store = InspectionTaskStore()

    logger.info(
        "auto_adoption: scan window=[%s, %s), max_sample=%d, ratio=%.2f, consecutive=%d, notify=%s",
        start,
        end,
        n,
        ratio,
        k,
        notify_flag,
    )
    candidates = await report_store.find_auto_adoption_candidates(start=start, end=end)
    if not candidates:
        logger.info("auto_adoption: no candidates")
        return {
            "scanned": 0,
            "auto_adopted": 0,
            "degraded": 0,
            "skipped_disabled": 0,
            "skipped_missing": 0,
        }

    # task 静态信息缓存（name、notify 等不变字段），auto_adoption_enabled 每次实时查 DB
    task_info_cache: dict[str, Optional[dict[str, Any]]] = {}

    async def _get_task(tid: str) -> Optional[dict[str, Any]]:
        if tid in task_info_cache:
            cached = task_info_cache[tid]
            if cached is None:
                return None
            fresh = await task_store.get_by_id(tid)
            if fresh:
                task_info_cache[tid] = fresh
            return fresh
        task_info_cache[tid] = await task_store.get_by_id(tid)
        return task_info_cache[tid]

    stats = {
        "scanned": len(candidates),
        "auto_adopted": 0,
        "degraded": 0,
        "skipped_disabled": 0,
        "skipped_missing": 0,
    }

    for cand in candidates:
        report_id = cand.get("report_id") or ""
        trace_id = cand.get("trace_id") or ""
        task_id = cand.get("task_id") or ""
        if not report_id or not trace_id or not task_id:
            stats["skipped_missing"] += 1
            continue

        task = await _get_task(task_id)
        if not task:
            logger.info("auto_adoption: task not found, task_id=%s", task_id)
            stats["skipped_missing"] += 1
            continue
        if not task.get("auto_adoption_enabled", True):
            stats["skipped_disabled"] += 1
            continue

        log = await log_store.get_log_by_trace_id(trace_id)
        if not log:
            logger.info("auto_adoption: request_log not found, trace_id=%s", trace_id)
            stats["skipped_missing"] += 1
            continue
        log_metadata = log.get("metadata") or {}
        instruction_hash = log_metadata.get("instruction_hash") or ""
        duration_ms_raw = log_metadata.get("duration_ms")
        if not instruction_hash or duration_ms_raw is None:
            logger.info(
                "auto_adoption: missing hash/duration, auto-adopt directly, "
                "trace_id=%s, hash=%r, duration=%r",
                trace_id,
                instruction_hash,
                duration_ms_raw,
            )
            await _auto_adopt(report_store, report_id, trace_id, task_id)
            stats["auto_adopted"] += 1
            continue
        try:
            duration_ms = int(duration_ms_raw)
        except (TypeError, ValueError):
            await _auto_adopt(report_store, report_id, trace_id, task_id)
            stats["auto_adopted"] += 1
            continue

        baseline_logs = await log_store.list_baseline_logs(
            task_id=task_id,
            instruction_hash=instruction_hash,
            limit=n * 3,
        )
        baseline_logs = [lg for lg in baseline_logs if lg.get("trace_id") != trace_id]

        baseline_avg, sample_count, _ = compute_baseline(baseline_logs, max_sample_count=n)
        if baseline_avg is None:
            logger.info(
                "auto_adoption: sample insufficient (%d<3), auto-adopt, task_id=%s, trace_id=%s",
                sample_count,
                task_id,
                trace_id,
            )
            await _auto_adopt(report_store, report_id, trace_id, task_id)
            stats["auto_adopted"] += 1
            continue

        threshold = baseline_avg * ratio
        if duration_ms <= threshold:
            await _auto_adopt(report_store, report_id, trace_id, task_id)
            stats["auto_adopted"] += 1
            continue

        historical_consec = _count_consecutive_degraded(baseline_logs, threshold_ms=threshold)
        total_consec = 1 + historical_consec
        if total_consec < k:
            logger.info(
                "auto_adoption: degrade once but not enough (consec=%d<%d), "
                "still auto-adopt, task_id=%s, trace_id=%s",
                total_consec,
                k,
                task_id,
                trace_id,
            )
            await _auto_adopt(report_store, report_id, trace_id, task_id)
            await log_store.mark_degraded_adopted(trace_id)
            stats["auto_adopted"] += 1
            continue

        # 达到连续阈值：auto-adopt 本条，然后立即暂停任务
        logger.warning(
            "auto_adoption: degradation confirmed, task_id=%s, trace_id=%s, "
            "duration=%d ms, baseline_avg=%.0f ms, consec=%d",
            task_id,
            trace_id,
            duration_ms,
            baseline_avg,
            total_consec,
        )
        await _auto_adopt(report_store, report_id, trace_id, task_id)
        await log_store.mark_degraded_adopted(trace_id)
        stats["auto_adopted"] += 1

        suspended_ok = await task_store.update(
            task_id,
            {
                "auto_adoption_enabled": False,
                "auto_adoption_meta": {
                    "operated_at": now_utc(),
                    "operated_by": _SYSTEM_FEEDBACK_BY,
                },
            },
        )
        if not suspended_ok:
            logger.warning(
                "auto_adoption: failed to suspend task_id=%s (will retry next round)",
                task_id,
            )
            continue
        stats["degraded"] += 1

        if notify_flag:
            try:
                content = _build_degradation_content(
                    task_name=task.get("name") or task_id,
                    task_id=task_id,
                    current_ms=duration_ms,
                    baseline_avg_ms=baseline_avg,
                    consecutive_count=total_consec,
                    degradation_ratio=ratio,
                )
                user_ids: list[str] = []
                creator = (task.get("created_by") or "").strip()
                if creator:
                    user_ids.append(creator)
                for p in task.get("notify_persons") or []:
                    p_s = str(p).strip()
                    if p_s and p_s not in user_ids:
                        user_ids.append(p_s)
                await send_inspection_notify(
                    content,
                    group_id=(task.get("notify_group") or "").strip() or None,
                    user_ids=user_ids or None,
                )
            except Exception:
                logger.warning(
                    "auto_adoption: notify failed, task_id=%s, trace_id=%s",
                    task_id,
                    trace_id,
                    exc_info=True,
                )
        else:
            logger.warning(
                "auto_adoption: suspended silently, task_id=%s, trace_id=%s",
                task_id,
                trace_id,
            )

    logger.info("auto_adoption: done, stats=%s", stats)
    return stats


async def _auto_adopt(
    report_store: ReportStore,
    report_id: str,
    trace_id: str,
    task_id: str,
) -> None:
    """调 ``feedback_report(useful, adoption_source=auto)`` 并同步 ``request_logs.feedback``。"""
    log_store = RequestLogStore()
    try:
        await report_store.feedback_report(
            report_id=report_id,
            feedback="useful",
            feedback_by=_SYSTEM_FEEDBACK_BY,
            adoption_source="auto",
        )
    except Exception:
        logger.warning(
            "auto_adoption: feedback_report failed, report_id=%s, trace_id=%s, task_id=%s",
            report_id,
            trace_id,
            task_id,
            exc_info=True,
        )
        return
    try:
        await log_store.update_feedback(trace_id, "useful")
    except Exception:
        logger.debug(
            "auto_adoption: update_feedback on request_log failed, trace_id=%s",
            trace_id,
            exc_info=True,
        )


# ---- 参数解析（供 handler 使用） ---------------------------------------


def parse_job_params(params: Optional[dict[str, Any]]) -> dict[str, Any]:
    """从 Yjob params dict 里按规则解析；返回仅包含已显式传入的参数。

    未出现的键不写入 kwargs，让 Service 层去回退到配置 / 默认。
    """
    if not params:
        return {}

    out: dict[str, Any] = {}

    def _parse_int(k: str, out_key: str) -> None:
        if k in params and params[k] is not None:
            try:
                out[out_key] = int(params[k])
            except (TypeError, ValueError):
                pass

    def _parse_float(k: str, out_key: str) -> None:
        if k in params and params[k] is not None:
            try:
                out[out_key] = float(params[k])
            except (TypeError, ValueError):
                pass

    def _parse_bool(k: str, out_key: str) -> None:
        if k not in params or params[k] is None:
            return
        raw = params[k]
        if isinstance(raw, bool):
            out[out_key] = raw
            return
        if isinstance(raw, (int, float)):
            out[out_key] = raw != 0
            return
        if isinstance(raw, str):
            out[out_key] = raw.strip().lower() in {"true", "1", "yes", "y", "on"}

    _parse_int("lookbackMinutes", "lookback_minutes")
    _parse_int("maxSampleCount", "max_sample_count")
    _parse_float("degradationRatio", "degradation_ratio")
    _parse_int("consecutiveCount", "consecutive_count")
    _parse_bool("notifyOnDegradation", "notify_on_degradation")

    return out
