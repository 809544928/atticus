"""巡检执行逻辑：根据 task_id 查配置、写执行记录、同步调 agent、更新结果、通知占位。
以及巡检任务的创建等业务逻辑（供 API 层调用）。
"""

import logging
from typing import Any, Optional

from atticus.infra.auth import CurrentUser
from atticus.infra.cron_jitter import apply_cron_jitter, is_on_the_hour_cron
from atticus.infra.database import RequestLogStore
from atticus.infra.inspection_store import InspectionTaskStore
from atticus.infra.timezone import now_utc
from atticus.infra.yjob_client import (
    create_inspection_burst_job,
    create_inspection_job,
    get_yjob_config,
    pause_inspection_job,
    update_inspection_burst_job,
    update_inspection_job,
)
from atticus.models.common_schemas import BizCode
from atticus.models.inspection_schemas import CreateTaskBody, UpdateTaskBody
from atticus.services.inspection_model_options import get_inspection_model_options_for_user

logger = logging.getLogger(__name__)


def _validate_model(model: Optional[str], current_user: Optional[CurrentUser]) -> Optional[str]:
    """校验巡检任务 model ∈ 该用户可选白名单（页面下拉同源）。

    - 空值放行（返回 None）：表示用 agent 默认模型，是最常见用法，不误伤存量任务。
    - 非空但不在白名单 / 无 current_user：返回错误信息字符串，调用方据此拒绝。
    - 合法：返回 None（无错误）。
    """
    m = (model or "").strip()
    if not m:
        return None
    if current_user is None:
        return "无法校验模型：缺少用户身份"
    allowed = get_inspection_model_options_for_user(current_user)
    if m not in allowed:
        return f"模型 {m} 不在可选列表：{allowed}"
    return None


async def _sync_yjob_job(
    task_id: str,
    task_name: str,
    cron: str,
    instruction: str,
    enabled: bool,
    existing_yjob_job_id: Optional[int] = None,
    store: Optional[InspectionTaskStore] = None,
) -> Optional[int]:
    yjob_cfg = get_yjob_config()
    if not yjob_cfg:
        return None

    app_name = (yjob_cfg.get("app_name") or "").strip()
    if not app_name:
        return None

    desc = (instruction[:100]) if instruction else ""
    yjob_job_name = f"atticus-{task_id}"

    if existing_yjob_job_id is not None:
        update_inspection_job(
            job_id=int(existing_yjob_job_id),
            app_name=app_name,
            job_name=yjob_job_name,
            cron=cron,
            desc=desc,
            enabled=enabled,
        )
        return existing_yjob_job_id
    else:
        job_id = create_inspection_job(
            app_name=app_name,
            job_name=yjob_job_name,
            cron=cron,
            task_id=task_id,
            desc=desc,
            enabled=enabled,
        )
        if job_id is not None and store:
            await store.update(task_id, {"yjob_job_id": job_id})
        return job_id


def _burst_interval_to_cron(interval_minutes: int) -> str:
    """将分钟间隔转为 Quartz cron：0 */{N} * * * ?"""
    return f"0 */{interval_minutes} * * * ?"


async def _sync_burst_yjob_job(
    task_id: str,
    interval_minutes: int,
    instruction: str,
    existing_burst_job_id: int | None = None,
    store: InspectionTaskStore | None = None,
    burst_cron: str | None = None,
) -> int | None:
    yjob_cfg = get_yjob_config()
    if not yjob_cfg:
        return None
    app_name = (yjob_cfg.get("app_name") or "").strip()
    if not app_name:
        return None

    cron = burst_cron if burst_cron else _burst_interval_to_cron(interval_minutes)
    desc = f"burst: {(instruction[:80])}" if instruction else "burst"
    job_name = f"atticus-burst-{task_id}"

    if existing_burst_job_id is not None:
        update_inspection_burst_job(
            job_id=int(existing_burst_job_id),
            app_name=app_name,
            job_name=job_name,
            cron=cron,
            desc=desc,
        )
        return existing_burst_job_id
    else:
        job_id = create_inspection_burst_job(
            app_name=app_name,
            job_name=job_name,
            cron=cron,
            task_id=task_id,
            desc=desc,
        )
        if job_id is not None and store:
            await store.update(task_id, {"burst_config.yjob_job_id": job_id})
        return job_id


async def create_inspection_task(
    body: CreateTaskBody,
    *,
    operator: str | None = None,
    current_user: CurrentUser | None = None,
) -> tuple[None, str, int] | tuple[dict[str, Any], None, None]:
    if not (body.name or "").strip():
        return None, "任务名为必填", BizCode.PARAM_ERROR
    if not (body.instruction or "").strip():
        return None, "巡检指令为必填", BizCode.PARAM_ERROR
    model_err = _validate_model(body.model, current_user)
    if model_err:
        return None, model_err, BizCode.PARAM_ERROR

    store = InspectionTaskStore()
    feishu_link = (body.feishuOutputWikiLink or "").strip() or None
    creator = (operator or "").strip() or None
    operators = list(body.operators) if body.operators else [creator] if creator else []
    burst_cfg = body.burstConfig
    burst_config_doc: dict[str, Any] = {"enabled": False}
    if burst_cfg:
        burst_config_doc = {
            "enabled": burst_cfg.enabled,
            "interval_minutes": burst_cfg.intervalMinutes,
            "duration_minutes": burst_cfg.durationMinutes,
            "cron": burst_cfg.cron,
            "yjob_job_id": None,
        }

    cron = (body.cron or "").strip()
    jitter_dir = (body.cronJitterDirection or "").strip().lower() or None
    if jitter_dir in ("before", "after") and is_on_the_hour_cron(cron):
        cron = apply_cron_jitter(cron, direction=jitter_dir)

    doc: dict[str, Any] = {
        "name": body.name.strip(),
        "instruction": (body.instruction or "").strip(),
        "agent_name": (body.agentName or "").strip(),
        "model": (body.model or "").strip() or None,
        "notify_group": (body.notifyGroup or "").strip(),
        "notify_persons": list(body.notifyPersons) if body.notifyPersons else [],
        "notify_webhooks": [u.strip() for u in (body.notifyWebhooks or []) if u.strip()],
        "cron": cron,
        "enabled": body.enabled,
        "feishu_output_wiki_link": feishu_link,
        "operators": operators,
        "created_by": creator,
        "burst_config": burst_config_doc,
    }

    task_id = await store.create(doc)
    if not task_id:
        return None, "创建失败", BizCode.INTERNAL_ERROR

    await _sync_yjob_job(
        task_id=task_id,
        task_name=doc["name"],
        cron=doc["cron"],
        instruction=doc["instruction"],
        enabled=body.enabled,
        existing_yjob_job_id=None,
        store=store,
    )

    if burst_config_doc.get("enabled"):
        await _sync_burst_yjob_job(
            task_id=task_id,
            interval_minutes=burst_config_doc.get("interval_minutes") or 5,
            instruction=doc["instruction"],
            existing_burst_job_id=None,
            store=store,
            burst_cron=burst_config_doc.get("cron"),
        )

    created = await store.get_by_id(task_id)
    if not created:
        return None, "创建失败", BizCode.INTERNAL_ERROR
    return created, None, None


async def update_inspection_task(
    task_id: str,
    body: UpdateTaskBody,
    *,
    operator: str | None = None,
    current_user: CurrentUser | None = None,
) -> tuple[None, str, int] | tuple[dict[str, Any], None, None]:
    """更新巡检任务；若已有关联 yjob job 则同步更新 yjob，否则创建新的 yjob job。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return None, "任务不存在", BizCode.PARAM_ERROR

    if body.model is not None:
        model_err = _validate_model(body.model, current_user)
        if model_err:
            return None, model_err, BizCode.PARAM_ERROR

    updates: dict[str, Any] = {}
    if body.instruction is not None:
        if not (body.instruction or "").strip():
            return None, "巡检指令为必填", BizCode.PARAM_ERROR
        updates["instruction"] = body.instruction.strip()
    if body.agentName is not None:
        updates["agent_name"] = body.agentName.strip()
    if body.notifyGroup is not None:
        updates["notify_group"] = body.notifyGroup.strip()
    if body.notifyPersons is not None:
        updates["notify_persons"] = list(body.notifyPersons)
    if body.notifyWebhooks is not None:
        updates["notify_webhooks"] = [u.strip() for u in body.notifyWebhooks if u.strip()]
    if body.cron is not None:
        new_cron = body.cron.strip()
        jitter_dir = (body.cronJitterDirection or "").strip().lower() or None
        if jitter_dir in ("before", "after") and is_on_the_hour_cron(new_cron):
            new_cron = apply_cron_jitter(new_cron, direction=jitter_dir)
        updates["cron"] = new_cron
    if body.enabled is not None:
        updates["enabled"] = body.enabled
    if body.feishuOutputWikiLink is not None:
        updates["feishu_output_wiki_link"] = (body.feishuOutputWikiLink or "").strip() or None
    if body.model is not None:
        updates["model"] = body.model.strip() or None
    if body.operators is not None:
        updates["operators"] = list(body.operators)

    if body.burstConfig is not None:
        bc = body.burstConfig
        updates["burst_config.enabled"] = bc.enabled
        if bc.intervalMinutes is not None:
            updates["burst_config.interval_minutes"] = bc.intervalMinutes
        if bc.durationMinutes is not None:
            updates["burst_config.duration_minutes"] = bc.durationMinutes
        if bc.cron is not None:
            updates["burst_config.cron"] = bc.cron or None

    auto_adoption_transition_off_to_on = False
    if body.autoAdoptionEnabled is not None:
        new_val = bool(body.autoAdoptionEnabled)
        updates["auto_adoption_enabled"] = new_val
        prev_val = existing.get("auto_adoption_enabled", True)
        if new_val != prev_val:
            updates["auto_adoption_meta"] = {
                "operated_at": now_utc(),
                "operated_by": (operator or "").strip() or None,
            }
        if new_val and not prev_val:
            auto_adoption_transition_off_to_on = True
            updates["auto_adoption_meta.freeze_reminder_count"] = 0
            updates["auto_adoption_meta.freeze_reminder_last_sent_at"] = None

    if operator and operator.strip():
        updates["updated_by"] = operator.strip()

    if not updates:
        return existing, None, None

    ok = await store.update(task_id, updates)
    if not ok:
        return None, "更新失败", BizCode.INTERNAL_ERROR

    # 原子性最佳努力：auto_adoption 刚从 false 过渡到 true，打 baseline_cutoff 封住旧日志。
    # 失败不回滚任务更新本身（无历史日志场景 mark_* 会返回 False，但行为正确）
    if auto_adoption_transition_off_to_on:
        try:
            await RequestLogStore().mark_latest_scheduled_log_cutoff(task_id)
        except Exception:
            logger.warning(
                "inspection: failed to mark baseline_cutoff after auto_adoption resume, task_id=%s",
                task_id,
                exc_info=True,
            )

    updated = await store.get_by_id(task_id)
    if not updated:
        return None, "更新失败", BizCode.INTERNAL_ERROR

    # 同步 yjob job：如果存在则更新，否则创建
    yjob_job_id = updated.get("yjob_job_id")
    await _sync_yjob_job(
        task_id=task_id,
        task_name=updated.get("name") or "",
        cron=(updated.get("cron") or "") or "0 0 * * * ?",
        instruction=updated.get("instruction") or "",
        enabled=updated.get("enabled", True),
        existing_yjob_job_id=yjob_job_id,
        store=store,
    )

    if yjob_job_id is None:
        updated = await store.get_by_id(task_id)
        if not updated:
            return None, "更新失败", BizCode.INTERNAL_ERROR

    prev_bc = existing.get("burst_config") or {}
    new_bc = updated.get("burst_config") or {}
    prev_burst_enabled = prev_bc.get("enabled", False)
    new_burst_enabled = new_bc.get("enabled", False)
    burst_yjob_job_id = new_bc.get("yjob_job_id")

    if not prev_burst_enabled and new_burst_enabled:
        await _sync_burst_yjob_job(
            task_id=task_id,
            interval_minutes=new_bc.get("interval_minutes") or 5,
            instruction=updated.get("instruction") or "",
            existing_burst_job_id=int(burst_yjob_job_id) if burst_yjob_job_id is not None else None,
            store=store,
            burst_cron=new_bc.get("cron"),
        )
        updated = await store.get_by_id(task_id)
        if not updated:
            return None, "更新失败", BizCode.INTERNAL_ERROR
    elif prev_burst_enabled and not new_burst_enabled:
        if burst_yjob_job_id is not None:
            try:
                pause_inspection_job(job_id=int(burst_yjob_job_id))
            except Exception:
                logger.warning("update: failed to pause burst job", exc_info=True)
        burst_state = updated.get("burst_state") or {}
        if burst_state.get("active"):
            await store.update_burst_state(
                task_id,
                {
                    "active": False,
                    "started_at": burst_state.get("started_at"),
                    "expires_at": burst_state.get("expires_at"),
                    "triggered_by": burst_state.get("triggered_by"),
                    "executed_count": burst_state.get("executed_count", 0),
                },
            )
    elif new_burst_enabled:
        burst_state = updated.get("burst_state") or {}
        bc_body = body.burstConfig
        interval_changed = bc_body is not None and bc_body.intervalMinutes is not None
        cron_changed = bc_body is not None and bc_body.cron is not None
        duration_changed = bc_body is not None and bc_body.durationMinutes is not None

        if burst_yjob_job_id is None:
            await _sync_burst_yjob_job(
                task_id=task_id,
                interval_minutes=new_bc.get("interval_minutes") or 5,
                instruction=updated.get("instruction") or "",
                existing_burst_job_id=None,
                store=store,
                burst_cron=new_bc.get("cron"),
            )
        elif interval_changed or cron_changed:
            await _sync_burst_yjob_job(
                task_id=task_id,
                interval_minutes=new_bc.get("interval_minutes") or 5,
                instruction=updated.get("instruction") or "",
                existing_burst_job_id=int(burst_yjob_job_id),
                store=store,
                burst_cron=new_bc.get("cron"),
            )

        if duration_changed and burst_state.get("active") and burst_state.get("started_at"):
            from datetime import timedelta

            new_duration = new_bc.get("duration_minutes") or 60
            new_expires_at = burst_state["started_at"] + timedelta(minutes=new_duration)
            await store.update_burst_state(
                task_id,
                {
                    "active": True,
                    "started_at": burst_state["started_at"],
                    "expires_at": new_expires_at,
                    "triggered_by": burst_state.get("triggered_by"),
                    "executed_count": burst_state.get("executed_count", 0),
                },
            )

    return updated, None, None
