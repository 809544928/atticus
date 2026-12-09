"""Auto-inspection API routes.

- GET  /atticus/inspection/tasks           — 任务列表（分页、可选 enabled 筛选）
- GET  /atticus/inspection/tasks/{id}      — 单任务详情
- POST /atticus/inspection/tasks           — 创建任务
- PUT  /atticus/inspection/tasks/{id}      — 更新任务
- DELETE /atticus/inspection/tasks/{id}    — 删除任务
- POST /atticus/inspection/tasks/{id}/pause   — 关闭
- POST /atticus/inspection/tasks/{id}/resume  — 开启
- POST /atticus/inspection/tasks/{id}/trigger — 立即执行一次
- POST /atticus/inspection/tasks/burst     — 批量触发持续触发
- GET  /atticus/inspection/model-options   — 当前用户可选巡检模型列表（来自配置）
- GET  /atticus/inspection/history         — 巡检执行历史（查 request_logs, source=inspection）
- GET  /atticus/inspection/history/{trace_id} — 单条执行详情
- POST /atticus/inspection/reports/{report_id}/adopt — 采纳/取消采纳报告
- POST /atticus/inspection/reports/batch-adopt    — 批量采纳（一键采纳落地页用）
"""

import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Path, Query, Request

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.config import get_config_value
from atticus.infra.database import RequestLogStore
from atticus.infra.inspection_store import InspectionTaskStore
from atticus.infra.report_store import ReportStore
from atticus.infra.timezone import *
from atticus.infra.yjob_client import (
    delete_inspection_job,
    get_yjob_job_url,
    pause_inspection_job,
    resume_inspection_job,
)
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.inspection_schemas import (
    AutoAdoptionMetaItem,
    BatchAdoptBody,
    BatchAdoptResponse,
    BatchAdoptResponseBody,
    BatchAdoptResultItem,
    BurstConfigItem,
    BurstStateItem,
    CreateTaskBody,
    CreateTaskResponse,
    InspectionDryRunBody,
    InspectionDryRunResponse,
    InspectionDryRunResponseBody,
    InspectionHistoryDetailResponse,
    InspectionHistoryItem,
    InspectionHistoryListBody,
    InspectionHistoryListItem,
    InspectionHistoryListResponse,
    InspectionModelOptionItem,
    InspectionModelOptionsBody,
    InspectionModelOptionsResponse,
    InspectionTaskDetailResponse,
    InspectionTaskItem,
    InspectionTaskListBody,
    InspectionTaskListResponse,
    MigrateCronJitterBody,
    MigrateCronJitterResponse,
    MigrateCronJitterResponseBody,
    MigrateCronJitterResultItem,
    ReportFeedbackBody,
    ReportFeedbackResponse,
    TriggerBurstBody,
    TriggerBurstResponse,
    UpdateTaskBody,
)
from atticus.services.alert_analysis_service import fetch_employee_list
from atticus.services.inspection_model_options import get_inspection_model_options_for_user
from atticus.services.inspection_service import create_inspection_task, update_inspection_task

logger = logging.getLogger(__name__)

# 与 alert_analysis 一致：解析上游 Cookie 用于拉取员工列表
HEADER_PROD_ADMIN_COOKIE = "X-Prod-Admin-Cookie"


def _upstream_cookie(request: Request) -> Optional[str]:
    manual = request.headers.get(HEADER_PROD_ADMIN_COOKIE)
    if manual and (manual := manual.strip()):
        return manual
    return request.headers.get("cookie") or request.headers.get("Cookie")


async def _resolve_notify_persons_to_emails(request: Request, person_ids: list[str]) -> list[str]:
    """将前端传的通知人 id 解析为邮箱，供 inspection_tasks.notify_persons 存储及 sendWechatToSingle 使用。"""
    if not person_ids:
        return []
    cookie = _upstream_cookie(request)
    items, _ = await fetch_employee_list(cookie)
    # id -> mail；无法解析或已是邮箱的 value 原样保留
    id_to_mail = {e.id: e.mail for e in items if e.mail}
    return [id_to_mail.get(p, p) for p in person_ids if p]


def _get_system_editor_ids() -> list[str]:
    raw = get_config_value("agent_config_system_editors", "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _is_system_editor(user: CurrentUser) -> bool:
    eid = (user.employee_number or "").strip()
    return bool(eid) and eid in _get_system_editor_ids()


def _effective_operators(doc: dict) -> list[str]:
    """Return operators list with created_by always included."""
    operators = list(doc.get("operators") or [])
    created_by = (doc.get("created_by") or "").strip()
    if created_by and created_by not in operators:
        operators.append(created_by)
    return operators


def _can_operate(doc: dict, current_user: CurrentUser) -> bool:
    """Check if user can operate. system_editors bypass; created_by always included."""
    if _is_system_editor(current_user):
        return True
    return (current_user.mail or "").strip() in _effective_operators(doc)


router = APIRouter(prefix="/atticus/inspection", tags=["inspection"])


@router.get("/model-options", response_model=InspectionModelOptionsResponse)
async def list_inspection_model_options(
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionModelOptionsResponse:
    """当前用户可选巡检模型列表"""
    raw = get_inspection_model_options_for_user(current_user)
    items = [InspectionModelOptionItem(model=m) for m in raw]
    return InspectionModelOptionsResponse(
        status=StatusInfo.success(),
        body=InspectionModelOptionsBody(data=items),
    )


def _doc_to_task_item(doc: Optional[dict[str, Any]]) -> Optional[InspectionTaskItem]:
    if not doc:
        return None
    yjob_job_id = doc.get("yjob_job_id")
    job_name = f"atticus-{str(doc['_id'])}"
    yjob_job_url = get_yjob_job_url(job_name) if yjob_job_id is not None else None
    raw_meta = doc.get("auto_adoption_meta") or {}
    if not isinstance(raw_meta, dict):
        raw_meta = {}
    auto_adoption_meta = AutoAdoptionMetaItem(
        operatedAt=utc_to_shanghai(raw_meta.get("operated_at")),
        operatedBy=raw_meta.get("operated_by"),
    )

    raw_bc = doc.get("burst_config") or {}
    burst_config_item = None
    if isinstance(raw_bc, dict) and raw_bc:
        burst_config_item = BurstConfigItem(
            enabled=raw_bc.get("enabled", False),
            intervalMinutes=raw_bc.get("interval_minutes"),
            durationMinutes=raw_bc.get("duration_minutes"),
            cron=raw_bc.get("cron"),
            yjobJobId=raw_bc.get("yjob_job_id"),
        )

    raw_burst = doc.get("burst_state") or {}
    burst_state_item = None
    if isinstance(raw_burst, dict) and raw_burst:
        burst_state_item = BurstStateItem(
            active=raw_burst.get("active", False),
            startedAt=utc_to_shanghai(raw_burst.get("started_at")),
            expiresAt=utc_to_shanghai(raw_burst.get("expires_at")),
            triggeredBy=raw_burst.get("triggered_by"),
            executedCount=raw_burst.get("executed_count", 0),
        )

    return InspectionTaskItem(
        id=str(doc["_id"]),
        name=doc.get("name") or "",
        instruction=doc.get("instruction") or "",
        agentName=doc.get("agent_name") or "",
        model=doc.get("model") or None,
        notifyGroup=doc.get("notify_group") or "",
        notifyPersons=doc.get("notify_persons") or [],
        notifyWebhooks=doc.get("notify_webhooks") or [],
        cron=doc.get("cron") or "",
        enabled=doc.get("enabled", doc.get("enabled", True)),
        feishuOutputWikiLink=doc.get("feishu_output_wiki_link"),
        operators=_effective_operators(doc),
        autoAdoptionEnabled=doc.get("auto_adoption_enabled", True),
        autoAdoptionMeta=auto_adoption_meta,
        burstConfig=burst_config_item,
        burstState=burst_state_item,
        yjobJobId=yjob_job_id,
        yjobJobUrl=yjob_job_url,
        createdAt=utc_to_shanghai(doc.get("created_at")),
        updatedAt=utc_to_shanghai(doc.get("updated_at")),
        createdBy=doc.get("created_by"),
        updatedBy=doc.get("updated_by"),
    )


def _latest_inspection_report_by_ticket(
    report_docs: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Per ticket_id, return the latest inspection report doc (by created_at).

    Used by history **list** only — avoids building per-report version indices.
    """
    from collections import defaultdict

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in report_docs:
        tid = r.get("ticket_id") or ""
        if tid:
            groups[tid].append(r)
    result: dict[str, dict[str, Any]] = {}
    for tid, docs in groups.items():
        docs.sort(key=lambda d: d.get("created_at") or d.get("_id"))
        result[tid] = docs[-1]
    return result


def _build_report_version_map(
    report_docs: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Build per-ticket version info from a batch of report docs.

    Expects docs sorted by (ticket_id ASC, created_at ASC) — the order
    returned by ``ReportStore.get_reports_by_ticket_ids``.

    Returns ``{ticket_id: {"latest": <report_doc>, "total": N, "versions": {report_id: version_number}}}``
    """
    from collections import defaultdict

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in report_docs:
        groups[r.get("ticket_id", "")].append(r)

    result: dict[str, dict[str, Any]] = {}
    for tid, docs in groups.items():
        docs.sort(key=lambda d: d.get("created_at") or d.get("_id"))
        versions = {d.get("report_id", ""): idx + 1 for idx, d in enumerate(docs)}
        any_fb = next(
            (
                d.get("report_feedback")
                for d in reversed(docs)
                if d.get("report_feedback") in ("useful", "not_useful")
            ),
            None,
        )
        result[tid] = {
            "latest": docs[-1],
            "total": len(docs),
            "versions": versions,
            "any_feedback": any_fb,
        }
    return result


def _extract_run_mode(doc: dict[str, Any]) -> str:
    """Legacy logs without ``metadata.run_mode`` were all Yjob runs → ``scheduled``."""
    raw = (doc.get("metadata") or {}).get("run_mode")
    if isinstance(raw, str) and raw:
        return raw
    return "scheduled"


def _extract_duration_ms(doc: dict[str, Any]) -> Optional[int]:
    """Prefer stored ``metadata.duration_ms``; fall back to
    ``updated_at - timestamp`` for legacy logs. Returns ``None`` for
    in-progress runs (no ``answer``) or when fields are missing/invalid.
    """
    raw = (doc.get("metadata") or {}).get("duration_ms")
    if isinstance(raw, (int, float)) and raw >= 0:
        return int(raw)
    if not doc.get("answer"):
        return None
    start = doc.get("timestamp")
    end = doc.get("updated_at")
    if not start or not end:
        return None
    try:
        diff = (end - start).total_seconds() * 1000
        return int(diff) if diff >= 0 else None
    except Exception:
        return None


def _doc_to_history_list_item(
    doc: Optional[dict[str, Any]],
    task_name: str = "",
    report_info: Optional[dict[str, Any]] = None,
) -> Optional[InspectionHistoryListItem]:
    """List row: merge latest report content + any_feedback across versions."""
    if not doc:
        return None
    answer = doc.get("answer") or ""
    task_id = doc.get("metadata", {}).get("task_id") or doc.get("ticket_id") or ""
    report_feedback: Optional[str] = None
    adoption_source: Optional[str] = None
    if report_info:
        report_feedback = report_info.get("any_feedback")
        latest = report_info.get("latest", {})
        if latest.get("content"):
            answer = latest["content"]
        adoption_source = latest.get("adoption_source")
    return InspectionHistoryListItem(
        traceId=doc.get("trace_id") or "",
        taskId=task_id,
        taskName=task_name or doc.get("metadata", {}).get("inspection_task_name", ""),
        query=doc.get("query") or "",
        answer=answer,
        agentName=doc.get("agent_name") or "",
        sessionId=doc.get("session_id") or "",
        timestamp=utc_to_shanghai(doc.get("timestamp")),
        updatedAt=utc_to_shanghai(doc.get("updated_at")),
        feedback=doc.get("feedback"),
        reportFeedback=report_feedback,
        runMode=_extract_run_mode(doc),
        durationMs=_extract_duration_ms(doc),
        adoptionSource=adoption_source,
    )


def _doc_to_history_item(
    doc: Optional[dict[str, Any]],
    task_name: str = "",
    report_info: Optional[dict[str, Any]] = None,
) -> Optional[InspectionHistoryItem]:
    """将 request_logs 文档转为前端历史详情项。

    ``report_info`` is the per-ticket entry from ``_build_report_version_map``
    (optional — when absent, report fields stay None).
    """
    if not doc:
        return None
    answer = doc.get("answer") or ""
    task_id = doc.get("metadata", {}).get("task_id") or doc.get("ticket_id") or ""

    report_id: Optional[str] = None
    report_version: Optional[int] = None
    total_versions: Optional[int] = None
    report_feedback: Optional[str] = None

    adoption_source: Optional[str] = None
    if report_info:
        latest = report_info.get("latest") or {}
        report_id = latest.get("report_id")
        total_versions = report_info.get("total")
        report_version = report_info["versions"].get(report_id) if report_id else None
        # 右侧的单版本详情，反馈状态应当跟随当前 reportId，而不是整个工单聚合的 any_feedback
        report_feedback = latest.get("report_feedback")
        adoption_source = latest.get("adoption_source")
        if latest.get("content"):
            answer = latest["content"]

    return InspectionHistoryItem(
        traceId=doc.get("trace_id") or "",
        taskId=task_id,
        taskName=task_name or doc.get("metadata", {}).get("inspection_task_name", ""),
        query=doc.get("query") or "",
        answer=answer,
        agentName=doc.get("agent_name") or "",
        sessionId=doc.get("session_id") or "",
        timestamp=utc_to_shanghai(doc.get("timestamp")),
        updatedAt=utc_to_shanghai(doc.get("updated_at")),
        feedback=doc.get("feedback"),
        reportId=report_id,
        reportVersion=report_version,
        totalReportVersions=total_versions,
        reportFeedback=report_feedback,
        runMode=_extract_run_mode(doc),
        durationMs=_extract_duration_ms(doc),
        adoptionSource=adoption_source,
    )


@router.get("/tasks", response_model=InspectionTaskListResponse)
async def list_tasks(
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    enabled: Optional[bool] = Query(None),
    name: Optional[str] = Query(None, description="任务名模糊搜索"),
    notifyGroup: Optional[str] = Query(None, description="通知组精确筛选"),
    agentName: Optional[str] = Query(None, description="Agent 精确筛选"),
    burstEnabled: Optional[bool] = Query(None, description="按持续触发开关筛选"),
) -> InspectionTaskListResponse:
    """巡检任务列表，按更新时间降序；支持任务名模糊搜索、通知组/Agent 筛选、分页。"""
    store = InspectionTaskStore()
    skip = (page - 1) * pageSize
    docs, total = await store.list_tasks(
        skip=skip,
        limit=pageSize,
        enabled=enabled,
        name_keyword=name,
        notify_group=notifyGroup,
        agent_name=agentName,
        burst_enabled=burstEnabled,
    )
    items = [_doc_to_task_item(d) for d in docs]
    items = [x for x in items if x is not None]
    return InspectionTaskListResponse(
        status=StatusInfo.success(),
        body=InspectionTaskListBody(data=items, total=total, page=page, pageSize=pageSize),
    )


@router.get("/tasks/{task_id}", response_model=InspectionTaskDetailResponse)
async def get_task(
    task_id: str = Path(..., description="任务 ID"),
) -> InspectionTaskDetailResponse:
    """单任务详情。"""
    store = InspectionTaskStore()
    doc = await store.get_by_id(task_id)
    if not doc:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )
    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(doc),
    )


@router.post("/tasks", response_model=CreateTaskResponse)
async def create_task(
    request: Request,
    body: CreateTaskBody,
    current_user: CurrentUser = Depends(get_current_user),
) -> CreateTaskResponse:
    """创建巡检任务：委托 service 层完成校验、落库与 yjob 联动。notifyPersons 会解析为邮箱再存储。"""
    if body.notifyPersons:
        body = body.model_copy(
            update={
                "notifyPersons": await _resolve_notify_persons_to_emails(
                    request, body.notifyPersons
                )
            },
        )
    created_doc, error_message, error_code = await create_inspection_task(
        body, operator=current_user.mail, current_user=current_user
    )
    if error_message is not None:
        return CreateTaskResponse(
            status=StatusInfo.error(error_message, error_code or BizCode.INTERNAL_ERROR),
            body=None,
        )
    return CreateTaskResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(created_doc),
    )


@router.put("/tasks/{task_id}", response_model=InspectionTaskDetailResponse)
async def update_task(
    request: Request,
    task_id: str = Path(..., description="任务 ID"),
    body: UpdateTaskBody = ...,
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionTaskDetailResponse:
    """更新巡检任务。若传了 notifyPersons，会解析为邮箱再存储。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )
    if not _can_operate(existing, current_user):
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("您不在该任务的可操作成员中，无法编辑", BizCode.PARAM_ERROR),
            body=None,
        )
    if body.notifyPersons is not None:
        body = body.model_copy(
            update={
                "notifyPersons": await _resolve_notify_persons_to_emails(
                    request, body.notifyPersons
                )
            },
        )
    updated_doc, error_message, error_code = await update_inspection_task(
        task_id, body, operator=current_user.mail, current_user=current_user
    )
    if error_message is not None:
        logger.error(f"Failed to update inspection task {task_id}: {error_message}")
        return InspectionTaskDetailResponse(
            status=StatusInfo.error(error_message, error_code or BizCode.INTERNAL_ERROR),
            body=None,
        )
    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(updated_doc),
    )


@router.delete("/tasks/{task_id}", response_model=InspectionTaskDetailResponse)
async def delete_task(
    task_id: str = Path(..., description="任务 ID"),
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionTaskDetailResponse:
    """删除巡检任务：删除 Yjob 侧定时 job 和 burst job，再删库。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )
    if not _can_operate(existing, current_user):
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("您不在该任务的可操作成员中，无法删除", BizCode.PARAM_ERROR),
            body=None,
        )
    yjob_job_id = existing.get("yjob_job_id")
    if yjob_job_id is not None:
        try:
            delete_inspection_job(job_id=int(yjob_job_id))
        except Exception:
            logger.warning("delete_task: failed to delete yjob job %s", yjob_job_id, exc_info=True)
    burst_yjob_job_id = (existing.get("burst_config") or {}).get("yjob_job_id")
    if burst_yjob_job_id is not None:
        try:
            delete_inspection_job(job_id=int(burst_yjob_job_id))
        except Exception:
            logger.warning(
                "delete_task: failed to delete burst yjob job %s",
                burst_yjob_job_id,
                exc_info=True,
            )
    ok = await store.delete(task_id)
    if not ok:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("删除失败", BizCode.INTERNAL_ERROR),
            body=None,
        )
    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=None,
    )


@router.post("/tasks/{task_id}/pause", response_model=InspectionTaskDetailResponse)
async def pause_task(
    task_id: str = Path(..., description="任务 ID"),
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionTaskDetailResponse:
    """关闭任务：先调 yjob pause（若有关联），再落库 enabled=False。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )
    if not _can_operate(existing, current_user):
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("您不在该任务的可操作成员中，无法操作", BizCode.PARAM_ERROR),
            body=None,
        )
    yjob_job_id = existing.get("yjob_job_id")
    if yjob_job_id is not None:
        pause_inspection_job(job_id=int(yjob_job_id))
    ok = await store.update(task_id, {"enabled": False})
    if not ok:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("更新失败", BizCode.INTERNAL_ERROR),
            body=None,
        )
    updated = await store.get_by_id(task_id)
    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(updated),
    )


@router.post("/tasks/{task_id}/resume", response_model=InspectionTaskDetailResponse)
async def resume_task(
    task_id: str = Path(..., description="任务 ID"),
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionTaskDetailResponse:
    """开启任务：先调 yjob resume（若有关联），再落库 enabled=True。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )
    if not _can_operate(existing, current_user):
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("您不在该任务的可操作成员中，无法操作", BizCode.PARAM_ERROR),
            body=None,
        )
    yjob_job_id = existing.get("yjob_job_id")
    if yjob_job_id is not None:
        resume_inspection_job(job_id=int(yjob_job_id))
    ok = await store.update(task_id, {"enabled": True})
    if not ok:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("更新失败", BizCode.INTERNAL_ERROR),
            body=None,
        )
    updated = await store.get_by_id(task_id)
    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(updated),
    )


@router.post("/tasks/{task_id}/trigger", response_model=InspectionTaskDetailResponse)
async def trigger_task(
    task_id: str = Path(..., description="任务 ID"),
) -> InspectionTaskDetailResponse:
    """立即执行一次：直接在本地执行巡检任务逻辑。"""
    store = InspectionTaskStore()
    existing = await store.get_by_id(task_id)
    if not existing:
        return InspectionTaskDetailResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
            body=None,
        )

    import asyncio

    from atticus.executor.handlers.inspection_handler import RUN_MODE_MANUAL, _run_inspection

    async def run_task():
        try:
            # 试跑 / 手动触发：
            # - 允许在任务关闭 / auto_adoption_enabled=false 时仍执行一次
            # - run_mode=manual 表明这条记录不参与 baseline/auto-adoption
            await _run_inspection(task_id, ignore_disabled=True, run_mode=RUN_MODE_MANUAL)
        except Exception as e:
            logger.exception(f"trigger_task: failed to run inspection task {task_id}: {e}")

    asyncio.create_task(run_task())

    return InspectionTaskDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_task_item(existing),
    )


@router.post("/tasks/{task_id}/dry-run", response_model=InspectionDryRunResponse)
async def dry_run_task(
    task_id: str,
    body: InspectionDryRunBody,
    current_user: CurrentUser = Depends(get_current_user),
) -> InspectionDryRunResponse:
    """试跑一份自定义巡检指令（sop-harness verify）——同步，人工触发强制登录。

    用任务的 agent_name/model 跑 body.instruction（待验证的新稿），走巡检 patrol
    模板真实执行，返回完整结果 + 工具调用序列。reports 不落（write_report 靠 dry_run
    短路）；但会落一条 request_log（source=inspection_dryrun）供离线成本回填归属，
    并走 per-agent 并发闸。现有 trigger 只跑存量 instruction，故另开此端点。
    """
    instruction = (body.instruction or "").strip()
    if not instruction:
        return InspectionDryRunResponse(
            status=StatusInfo.error("instruction is required", BizCode.PARAM_ERROR),
        )

    store = InspectionTaskStore()
    task = await store.get_by_id(task_id)
    if not task:
        return InspectionDryRunResponse(
            status=StatusInfo.error("任务不存在", BizCode.PARAM_ERROR),
        )

    agent_name = (task.get("agent_name") or "").strip() or "default"
    model_name = (task.get("model") or "").strip() or None

    from atticus.agents.core.backend import cleanup_session_artifacts
    from atticus.agents.routing.static_router import get_agent_for_request
    from atticus.api.agent._dry_run import answer_from_run_result, extract_tool_calls
    from atticus.infra.agent_risk_control import check_agent_disabled
    from atticus.infra.risk_control_cache import is_restricted
    from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
    from atticus.infra.trace_lifecycle import register_trace, unregister_trace
    from atticus.services import build_agent_run_context

    trace_id = generate_trace_id()
    session_id = generate_session_id()

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=None,
        request_from=None,
        ticket_id=None,
        source="inspection_dryrun",
    )
    # patrol 模板由 investigation_context.source == "inspection" 触发；dry_run 挡写库。
    # 顶层 source 用专属值 inspection_dryrun（recovery 免重跑 / 下游可按 source 过滤 /
    # 成本归 other），此处 investigation_context 仍保持 "inspection" 才选得到 patrol 模板。
    context["investigation_context"] = {"source": "inspection"}
    context["dry_run"] = True

    # 风控：被禁用的任务 / agent 不允许 dry-run 真跑（与正式 _run_inspection 一致）。
    if await is_restricted("disable_inspection", task_id):
        logger.info("inspection dry-run: task restricted by risk control (task_id=%s)", task_id)
        return InspectionDryRunResponse(
            status=StatusInfo.error("task disabled by risk control", BizCode.PARAM_ERROR),
        )
    blocked, agent_id, blocked_msg = await check_agent_disabled(agent_name)
    if blocked:
        logger.info(
            "inspection dry-run: agent disabled by risk control (task_id=%s, agent_id=%s)",
            task_id, agent_id,
        )
        return InspectionDryRunResponse(
            status=StatusInfo.error(blocked_msg or "agent disabled", BizCode.PARAM_ERROR),
        )

    # 并发闸与正式路径共用 per-agent 额度，避免试跑把真实 agent 打爆。
    # source=inspection_dryrun 不在 _RETRYABLE_SOURCES → pod 崩溃只 mark_failed、不重跑。
    acquired, _count, _limit = await register_trace(
        trace_id, agent_name, "inspection_dryrun", enforce_limit=True
    )
    if not acquired:
        return InspectionDryRunResponse(
            status=StatusInfo.error("agent 并发已达上限，请稍后重试", BizCode.RATE_LIMITED),
        )

    try:
        agent, effective_name = await get_agent_for_request(agent_name)
        result = await agent.run(
            query=instruction,
            agent_name=effective_name or None,
            context=context,
            user_id=current_user.mail,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name,
            pool_name=None,
        )
    except Exception as e:
        logger.exception("inspection dry-run failed (task_id=%s)", task_id)
        return InspectionDryRunResponse(
            status=StatusInfo.error(f"dry-run failed: {e}", BizCode.INTERNAL_ERROR),
        )
    finally:
        # 无条件释放并发额度（两个 except 都不 re-raise，finally 覆盖全部出口）。
        await unregister_trace(trace_id)
        # 清理失败不应覆盖前面的返回/异常（否则把正常响应冲成 500）——吞掉并留痕
        try:
            cleanup_session_artifacts(session_id)
        except Exception:  # noqa: BLE001
            logger.warning("cleanup_session_artifacts failed (session_id=%s)", session_id, exc_info=True)

    answer = answer_from_run_result(result) or "No response generated"
    # 落一条 request_log（source=inspection_dryrun）供离线成本回填归属到试跑及触发人。
    # 不写 metadata.run_mode / 正式 task_id → 不进 baseline，不被 auto-adoption 消费。
    await RequestLogStore().log_request(
        trace_id=trace_id,
        query=instruction,
        agent_name=agent_name,
        user_id=current_user.mail,
        session_id=session_id,
        ticket_id=None,
        source="inspection_dryrun",
        answer=answer,
    )
    return InspectionDryRunResponse(
        status=StatusInfo.success(),
        body=InspectionDryRunResponseBody(answer=answer, toolCalls=extract_tool_calls(result)),
    )


@router.post("/tasks/burst", response_model=TriggerBurstResponse)
async def trigger_burst(
    body: TriggerBurstBody,
) -> TriggerBurstResponse:
    """批量触发持续触发：对每个 task_id 校验并激活 burst。"""
    from atticus.models.inspection_schemas import TriggerBurstResponseBody, TriggerBurstResultItem

    if not body.taskIds:
        return TriggerBurstResponse(
            status=StatusInfo.error("taskIds 不能为空", BizCode.PARAM_ERROR),
        )

    store = InspectionTaskStore()
    triggered_by = (body.triggeredBy or "").strip() or None
    results: list[TriggerBurstResultItem] = []

    for task_id in body.taskIds:
        tid = (task_id or "").strip()
        if not tid:
            continue

        existing = await store.get_by_id(tid)
        if not existing:
            results.append(
                TriggerBurstResultItem(taskId=tid, status="not_found", message="任务不存在")
            )
            continue

        bc = existing.get("burst_config") or {}
        if not bc.get("enabled"):
            results.append(
                TriggerBurstResultItem(taskId=tid, status="not_enabled", message="未启用持续触发")
            )
            continue

        burst_state = existing.get("burst_state") or {}
        if burst_state.get("active"):
            results.append(
                TriggerBurstResultItem(
                    taskId=tid, status="already_active", message="持续触发已在进行中"
                )
            )
            continue

        burst_yjob_job_id = bc.get("yjob_job_id")
        if burst_yjob_job_id is None:
            results.append(
                TriggerBurstResultItem(taskId=tid, status="no_job", message="burst Yjob job 未创建")
            )
            continue

        try:
            duration_minutes = bc.get("duration_minutes") or 60
            now = now_utc()
            new_burst_state = {
                "active": True,
                "started_at": now,
                "expires_at": now + timedelta(minutes=duration_minutes),
                "triggered_by": triggered_by,
                "executed_count": 0,
            }
            resume_inspection_job(job_id=int(burst_yjob_job_id))
            db_ok = await store.update_burst_state(tid, new_burst_state)
            if not db_ok:
                logger.error(
                    "trigger_burst: update_burst_state returned False for task_id=%s, "
                    "pausing yjob to compensate",
                    tid,
                )
                try:
                    pause_inspection_job(job_id=int(burst_yjob_job_id))
                except Exception:
                    logger.warning(
                        "trigger_burst: compensating pause also failed for task_id=%s",
                        tid,
                        exc_info=True,
                    )
                results.append(
                    TriggerBurstResultItem(taskId=tid, status="error", message="状态落库失败")
                )
                continue

            burst_item = BurstStateItem(
                active=True,
                startedAt=utc_to_shanghai(new_burst_state["started_at"]),
                expiresAt=utc_to_shanghai(new_burst_state["expires_at"]),
                triggeredBy=triggered_by,
                executedCount=0,
            )
            results.append(
                TriggerBurstResultItem(
                    taskId=tid, status="success", message="触发成功", burstState=burst_item
                )
            )
        except Exception:
            logger.warning("trigger_burst: failed for task_id=%s", tid, exc_info=True)
            try:
                pause_inspection_job(job_id=int(burst_yjob_job_id))
            except Exception:
                logger.warning(
                    "trigger_burst: compensating pause failed for task_id=%s",
                    tid,
                    exc_info=True,
                )
            results.append(TriggerBurstResultItem(taskId=tid, status="error", message="触发失败"))

    success_count = sum(1 for r in results if r.status == "success")
    return TriggerBurstResponse(
        status=StatusInfo.success(),
        body=TriggerBurstResponseBody(
            results=results,
            total=len(results),
            successCount=success_count,
            failedCount=len(results) - success_count,
        ),
    )


@router.post("/tasks/migrate-cron-jitter", response_model=MigrateCronJitterResponse)
async def migrate_cron_jitter(
    body: MigrateCronJitterBody,
) -> MigrateCronJitterResponse:
    """批量迁移整点 cron 为 jittered cron。支持 dryRun 预览。"""
    from atticus.infra.cron_jitter import apply_cron_jitter, is_on_the_hour_cron

    direction = (body.direction or "auto").strip().lower()
    if direction not in ("before", "after", "auto"):
        return MigrateCronJitterResponse(
            status=StatusInfo.error("direction 必须为 before / after / auto", BizCode.PARAM_ERROR),
        )

    store = InspectionTaskStore()

    if body.taskIds:
        task_map = await store.get_by_ids(body.taskIds)
        all_tasks = list(task_map.values())
    else:
        all_tasks, _ = await store.list_tasks(skip=0, limit=9999)

    on_hour_tasks = [t for t in all_tasks if is_on_the_hour_cron(t.get("cron", ""))]

    results: list[MigrateCronJitterResultItem] = []
    for idx, task in enumerate(on_hour_tasks):
        task_id = str(task["_id"])
        old_cron = task.get("cron", "")

        if direction == "auto":
            d = "before" if idx % 2 == 0 else "after"
        else:
            d = direction

        new_cron = apply_cron_jitter(old_cron, direction=d)
        results.append(
            MigrateCronJitterResultItem(
                taskId=task_id,
                taskName=task.get("name", ""),
                oldCron=old_cron,
                newCron=new_cron,
                direction=d,
            )
        )

        if not body.dryRun:
            updated = await store.update(task_id, {"cron": new_cron}, touch_updated_at=False)
            if not updated:
                logger.error(
                    "migrate-cron-jitter: db update failed for task %s",
                    task_id,
                )
                results[-1] = results[-1].model_copy(update={"direction": f"FAILED(db_update):{d}"})
                continue

            yjob_job_id = task.get("yjob_job_id")
            if yjob_job_id is not None:
                try:
                    from atticus.services.inspection_service import _sync_yjob_job

                    await _sync_yjob_job(
                        task_id=task_id,
                        task_name=task.get("name", ""),
                        cron=new_cron,
                        instruction=task.get("instruction", ""),
                        enabled=task.get("enabled", True),
                        existing_yjob_job_id=yjob_job_id,
                        store=store,
                    )
                except Exception:
                    logger.warning(
                        "migrate-cron-jitter: failed to sync yjob for task %s",
                        task_id,
                        exc_info=True,
                    )

    return MigrateCronJitterResponse(
        status=StatusInfo.success(),
        body=MigrateCronJitterResponseBody(
            affected=results,
            total=len(results),
            dryRun=body.dryRun,
        ),
    )


@router.get("/history", response_model=InspectionHistoryListResponse)
async def list_history(
    taskId: Optional[str] = Query(None, description="按任务 ID 筛选"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=10),
    startTime: Optional[int] = Query(None, description="开始时间戳 ms"),
    endTime: Optional[int] = Query(None, description="结束时间戳 ms"),
    runMode: Optional[str] = Query(
        None,
        description="按运行模式筛选：scheduled(正式) / manual(试跑)；空为不限制",
    ),
) -> InspectionHistoryListResponse:
    """巡检执行历史列表（查 request_logs, source=inspection）。"""
    log_store = RequestLogStore()
    skip = (page - 1) * pageSize
    # 仅接受白名单值，其它情况退回不筛选（保持旧 URL 兼容）
    run_mode_filter = runMode if runMode in ("scheduled", "manual", "burst") else None
    docs, total = await log_store.list_inspection_logs(
        task_id=taskId,
        start_time=timestamp_ms_to_utc(startTime) if startTime is not None else None,
        end_time=timestamp_ms_to_utc(endTime) if endTime is not None else None,
        skip=skip,
        limit=pageSize,
        run_mode=run_mode_filter,
    )

    # Batch-load inspection reports to extract answer and report_feedback
    ticket_ids = [d.get("trace_id") or "" for d in docs if d.get("trace_id")]
    report_docs = await ReportStore().get_reports_by_ticket_ids(
        ticket_ids, report_type=["inspection"]
    )
    report_map = _build_report_version_map(report_docs)

    task_store = InspectionTaskStore()
    task_name_cache: dict[str, str] = {}
    items: list[InspectionHistoryListItem] = []
    for doc in docs:
        tid = doc.get("metadata", {}).get("task_id") or doc.get("ticket_id") or ""
        if tid and tid not in task_name_cache:
            task_doc = await task_store.get_by_id(tid)
            task_name_cache[tid] = (task_doc.get("name") or "") if task_doc else ""
        trace = doc.get("trace_id") or ""
        item = _doc_to_history_list_item(
            doc,
            task_name_cache.get(tid, ""),
            report_info=report_map.get(trace),
        )
        if item:
            items.append(item)

    return InspectionHistoryListResponse(
        status=StatusInfo.success(),
        body=InspectionHistoryListBody(data=items, total=total, page=page, pageSize=pageSize),
    )


@router.get("/history/{trace_id}", response_model=InspectionHistoryDetailResponse)
async def get_history_detail(
    trace_id: str = Path(..., description="trace_id"),
) -> InspectionHistoryDetailResponse:
    """单条巡检执行详情。优先从 reports 表获取最新报告内容。"""
    log_store = RequestLogStore()
    doc = await log_store.get_log_by_trace_id(trace_id)
    if not doc:
        return InspectionHistoryDetailResponse(
            status=StatusInfo.error("记录不存在", BizCode.PARAM_ERROR),
            body=None,
        )

    report_store = ReportStore()
    report_docs = await report_store.get_reports_by_ticket_ids(
        [trace_id], report_type=["inspection"]
    )

    # Auto-create report for legacy inspection logs that never called write_report
    if not report_docs and doc.get("answer") and not doc["answer"].startswith("[Error]"):
        answer_text = doc["answer"]
        await report_store.create_report(  # legacy backfill, ignore is_new
            ticket_id=trace_id,
            trace_id=trace_id,
            report_type="inspection",
            content=answer_text,
            session_id=doc.get("session_id") or "",
            agent_name=doc.get("agent_name") or "",
            task_id=doc.get("metadata", {}).get("task_id") or "",
            created_at=doc.get("timestamp") or doc.get("updated_at"),
        )
        report_docs = await report_store.get_reports_by_ticket_ids(
            [trace_id], report_type=["inspection"]
        )

    report_map = _build_report_version_map(report_docs)
    report_info = report_map.get(trace_id)

    if report_info and report_info["latest"].get("content"):
        doc["answer"] = report_info["latest"]["content"]
        if report_info["latest"].get("session_id"):
            doc["session_id"] = report_info["latest"]["session_id"]

    task_id = doc.get("metadata", {}).get("task_id") or doc.get("ticket_id") or ""
    task_name = ""
    if task_id:
        task_store = InspectionTaskStore()
        task_doc = await task_store.get_by_id(task_id)
        task_name = (task_doc.get("name") or "") if task_doc else ""
    return InspectionHistoryDetailResponse(
        status=StatusInfo.success(),
        body=_doc_to_history_item(doc, task_name, report_info=report_info),
    )


@router.post("/reports/{report_id}/feedback", response_model=ReportFeedbackResponse)
async def report_feedback(
    report_id: str = Path(..., description="报告 report_id"),
    body: ReportFeedbackBody = ...,
) -> ReportFeedbackResponse:
    """对巡检报告做反馈：useful(有用) / not_useful(没用) / none(取消)。

    feedbackBy 由前端传入，无需走 Chidori 认证。
    """
    if body.feedback not in ("useful", "not_useful", "none"):
        return ReportFeedbackResponse(
            status=StatusInfo.error(
                "feedback 必须为 useful / not_useful / none", BizCode.PARAM_ERROR
            ),
        )
    report_store = ReportStore()
    report = await report_store.get_report_by_id(report_id)
    if not report:
        return ReportFeedbackResponse(status=StatusInfo.error("报告不存在", BizCode.PARAM_ERROR))
    if report.get("report_type") != "inspection":
        return ReportFeedbackResponse(
            status=StatusInfo.error("仅支持巡检报告反馈", BizCode.PARAM_ERROR)
        )

    ok = await report_store.feedback_report(
        report_id,
        feedback=body.feedback,
        feedback_by=body.feedbackBy,
    )

    if not ok:
        return ReportFeedbackResponse(status=StatusInfo.error("操作失败", BizCode.INTERNAL_ERROR))

    return ReportFeedbackResponse(status=StatusInfo.success())


@router.post("/reports/batch-adopt", response_model=BatchAdoptResponse)
async def batch_adopt_reports(
    body: BatchAdoptBody,
    current_user: CurrentUser = Depends(get_current_user),
) -> BatchAdoptResponse:
    """批量采纳巡检报告（按 ticket_id，取最新报告）。供一键采纳落地页使用。"""
    if not body.ticket_ids:
        return BatchAdoptResponse(
            status=StatusInfo.error("ticket_ids 不能为空", BizCode.PARAM_ERROR)
        )

    report_store = ReportStore()
    task_store = InspectionTaskStore()
    results: list[BatchAdoptResultItem] = []
    ticket_ids = [tid.strip() for tid in body.ticket_ids if tid and tid.strip()]
    latest_report_map = await report_store.get_latest_reports_by_ticket_ids(
        ticket_ids, report_type=["inspection"]
    )
    task_ids = {
        str(report.get("task_id") or "").strip()
        for report in latest_report_map.values()
        if report.get("task_id")
    }
    task_map = await task_store.get_by_ids(list(task_ids))

    for tid in ticket_ids:
        report = latest_report_map.get(tid)
        if not report:
            results.append(
                BatchAdoptResultItem(ticket_id=tid, status="no_report", message="无巡检报告")
            )
            continue

        report_id = report.get("report_id", "")
        task_id = report.get("task_id", "")
        task_doc = task_map.get(task_id) if task_id else None
        task_name = (task_doc.get("name") or "") if task_doc else None

        if not report_id:
            results.append(
                BatchAdoptResultItem(
                    ticket_id=tid,
                    task_name=task_name,
                    status="no_report",
                    message="无可采纳报告",
                )
            )
            continue

        if report.get("report_feedback") == "useful":
            results.append(
                BatchAdoptResultItem(
                    ticket_id=tid,
                    report_id=report_id,
                    task_name=task_name,
                    status="already_adopted",
                    message="已采纳",
                )
            )
            continue

        ok = await report_store.feedback_report(
            report_id, feedback="useful", feedback_by=current_user.mail or ""
        )
        if ok:
            results.append(
                BatchAdoptResultItem(
                    ticket_id=tid,
                    report_id=report_id,
                    task_name=task_name,
                    status="success",
                    message="采纳成功",
                )
            )
        else:
            results.append(
                BatchAdoptResultItem(
                    ticket_id=tid,
                    report_id=report_id,
                    task_name=task_name,
                    status="error",
                    message="操作失败",
                )
            )

    success_count = sum(1 for r in results if r.status == "success")
    already_count = sum(1 for r in results if r.status == "already_adopted")
    failed_count = len(results) - success_count - already_count

    return BatchAdoptResponse(
        status=StatusInfo.success(),
        body=BatchAdoptResponseBody(
            results=results,
            total=len(results),
            success_count=success_count,
            already_adopted_count=already_count,
            failed_count=failed_count,
        ),
    )
