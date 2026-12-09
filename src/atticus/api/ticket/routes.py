"""工单系统 API 路由：intake / 建单 / 列表 / 详情 / 状态流转 / 编辑 / 删除。"""

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Path, Query

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.intake_auth import verify_intake_token
from atticus.infra.ticket_store import TicketEventStore, TicketStore
from atticus.infra.timezone import now_utc, utc_to_shanghai
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.ticket_models import TicketEventKind
from atticus.models.ticket_schemas import (
    ActionResponse,
    AnalysisVersionItem,
    ConfirmBody,
    CreateTicketBody,
    CreateTicketResponse,
    FalsePositiveBody,
    IntakeEventBody,
    IntakeResponse,
    IntakeResponseBody,
    ManualVerifyBody,
    McpIntakeEventBody,
    ReanalyzeBody,
    SetEffectiveAnalysisBody,
    TicketDetailItem,
    TicketDetailResponse,
    TicketEventItem,
    TicketListBody,
    TicketListItem,
    TicketListResponse,
    UpdateTicketBody,
    VerifyProgress,
)
from atticus.services import ticket_service
from atticus.services.ticket_service import ATTICUS_PAGE_SOURCE, build_internal_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/ticket")


def _csv(value: Optional[str]) -> list[str]:
    if not value:
        return []
    return [x.strip() for x in value.split(",") if x.strip()]


def _build_verify_plan(
    interval_min: Optional[int], consecutive: Optional[int], max_runs: Optional[int]
) -> Optional[dict[str, Any]]:
    """把三个独立的 verify 字段折成 verify_plan dict；都为空时返回 None。"""
    vp: dict[str, Any] = {}
    if interval_min is not None:
        vp["interval_min"] = interval_min
    if consecutive is not None:
        vp["consecutive"] = consecutive
    if max_runs is not None:
        vp["max_runs"] = max_runs
    return vp or None


def _verify_progress(doc: dict[str, Any]) -> Optional[VerifyProgress]:
    vs = doc.get("verify_state")
    if not vs:
        return None
    return VerifyProgress(
        consecutivePass=int(vs.get("consecutive_pass", 0) or 0),
        consecutiveRequired=int(vs.get("consecutive_required", 3) or 3),
        runsExecuted=int(vs.get("runs_executed", 0) or 0),
        maxRuns=int(vs.get("max_runs", 12) or 12),
        nextRunAt=utc_to_shanghai(vs.get("next_run_at")),
        lastResult=vs.get("last_result"),
    )


def _to_list_item(doc: dict[str, Any], current_email: str) -> TicketListItem:
    sm = doc.get("source_meta") or {}
    notify = sm.get("notify") or {}
    owner_email = doc.get("owner_email")
    owner_is_me = bool(current_email) and owner_email == current_email
    is_mine = owner_is_me or (
        bool(current_email) and doc.get("created_by") == current_email
    )
    return TicketListItem(
        ticketId=doc.get("ticket_id") or "",
        title=doc.get("title") or "",
        description=doc.get("description") or "",
        source=doc.get("source") or "",
        priority=doc.get("priority") or "P3",
        status=doc.get("status") or "pending_analysis",
        labels=list(doc.get("labels") or []),
        ownerName=doc.get("owner_name"),
        ownerEmail=owner_email,
        isMine=is_mine,
        ownerIsMe=owner_is_me,
        notifyGroup=notify.get("group_id"),
        notifyPersons=list(notify.get("user_ids") or []),
        occurredAt=utc_to_shanghai(sm.get("occurred_at")),
        createdAt=utc_to_shanghai(doc.get("created_at")),
        updatedAt=utc_to_shanghai(doc.get("updated_at")),
        verifyState=_verify_progress(doc),
        analysisFailed=bool(doc.get("analysis_failed_at")),
        analysisFailedError=doc.get("analysis_failed_error"),
    )


async def _to_detail_item(doc: dict[str, Any], current_email: str) -> TicketDetailItem:
    base = _to_list_item(doc, current_email)
    ticket_id = doc.get("ticket_id") or ""
    event_store = TicketEventStore()
    events = await event_store.list_by_ticket(ticket_id)

    # 报告全文从 reports 集合取（按 trace_id 索引）；feedback 走 request_logs.feedback
    # 单一数据源 → dashboard 全局 feedback_rate 自动包含工单
    from atticus.infra.database import RequestLogStore
    from atticus.infra.report_store import ReportStore

    reports = await ReportStore().get_reports_by_ticket_ids(
        [ticket_id], report_type=["ticket_analysis", "ticket_verify"]
    )
    trace_to_report: dict[str, dict[str, Any]] = {
        (r.get("trace_id") or ""): r for r in reports if r.get("trace_id")
    }
    trace_to_feedback = await RequestLogStore().get_feedbacks_by_trace_ids(
        list(trace_to_report.keys())
    )

    def _report_for(event_doc: dict[str, Any]) -> tuple[Optional[str], Optional[str], str]:
        """根据 event.payload.trace_id 反查 (report_id, feedback, content)。"""
        trace_id = ((event_doc.get("payload") or {}).get("trace_id") or "").strip()
        rep = trace_to_report.get(trace_id) if trace_id else None
        if not rep:
            return None, None, ""
        return rep.get("report_id"), trace_to_feedback.get(trace_id), rep.get("content") or ""

    event_items: list[TicketEventItem] = []
    report_kinds = (TicketEventKind.ANALYSIS.value, TicketEventKind.VERIFY.value)
    for e in events:
        kind = e.get("kind") or ""
        rid, rfb, content = _report_for(e) if kind in report_kinds else (None, None, "")
        event_items.append(
            TicketEventItem(
                eventId=e.get("event_id") or "",
                kind=kind,
                actor=e.get("actor") or "",
                payload=e.get("payload") or {},
                createdAt=utc_to_shanghai(e.get("created_at")),
                reportId=rid,
                reportFeedback=rfb,
                reportContent=content or None,
            )
        )

    # 分析版本（按时间升序，v1=最早）
    analysis_versions: list[AnalysisVersionItem] = []
    for e in events:
        if e.get("kind") != TicketEventKind.ANALYSIS.value:
            continue
        payload = e.get("payload") or {}
        rid, rfb, content = _report_for(e)
        analysis_versions.append(
            AnalysisVersionItem(
                eventId=e.get("event_id") or "",
                report=content,
                meta={
                    "traceId": payload.get("trace_id"),
                    "agent": payload.get("agent"),
                    "durationMs": payload.get("duration_ms"),
                },
                createdAt=utc_to_shanghai(e.get("created_at")),
                reportId=rid,
                reportFeedback=rfb,
            )
        )

    vs = doc.get("verify_state") or {}
    effective_event_id = vs.get("analysis_event_id") or None

    cfg = doc.get("config") or {}
    sm = doc.get("source_meta") or {}
    sp = sm.get("source_payload") or {}
    return TicketDetailItem(
        **base.model_dump(),
        sop=cfg.get("sop"),
        sourceMeta=sm,
        events=event_items,
        analysisVersions=analysis_versions,
        effectiveAnalysisEventId=effective_event_id,
        verifyPlan=dict(cfg.get("verify_plan") or {}),
        agentName=cfg.get("agent_name"),
        occurredEndAt=utc_to_shanghai(sp.get("occurred_end_at")),
    )


# ======================= 接入 / 建单 =======================


@router.post("/intake", response_model=IntakeResponse)
async def intake(
    body: IntakeEventBody, source: str = Depends(verify_intake_token)
) -> IntakeResponse:
    """告警源接入：鉴权 + 幂等 + 建单 + 投递分析。字段集与人工建单对齐。"""
    owner_email_clean = (body.owner_email or "").strip() or None
    owner_name_clean = (body.owner_name or body.owner_email or "").strip() or None
    event = build_internal_event(
        source=source,
        title=body.title,
        description=body.description,
        external_id=body.external_id,
        priority=body.priority,
        occurred_at=body.occurred_at,
        sop=body.sop,
        verify_plan=_build_verify_plan(
            body.verify_interval_min, body.verify_consecutive, body.verify_max_runs
        ),
        agent_name=body.agent_name,
        notify_group=body.notify_group,
        notify_user_ids=body.notify_persons,
        source_payload=({"occurred_end_at": body.occurred_end_at}
                        if body.occurred_end_at is not None else None),
        actor=f"source:{source}",
        owner_email=owner_email_clean,
        owner_name=owner_name_clean,
        created_by=owner_email_clean,
    )
    ticket, deduped = await ticket_service.create_ticket(event)
    if not ticket:
        return IntakeResponse(status=StatusInfo.error("建单失败", code=BizCode.INTERNAL_ERROR))
    return IntakeResponse(
        status=StatusInfo.success(),
        body=IntakeResponseBody(ticketId=ticket.get("ticket_id") or "", deduped=deduped),
    )


@router.post("/intake-mcp", response_model=IntakeResponse)
async def intake_mcp(
    body: McpIntakeEventBody, user: CurrentUser = Depends(get_current_user)
) -> IntakeResponse:
    """MCP 接入：登录校验（取代 token）+ 幂等 + 建单 + 投递分析。

    与 ``/intake`` 区别：source 由 body 显式传入；owner 取登录用户；通知留空。
    """
    source = (body.source or "").strip()
    if not source:
        return IntakeResponse(status=StatusInfo.error("source 为必填"))
    owner_email = user.mail
    owner_name = (user.name or user.mail or "").strip() or None
    event = build_internal_event(
        source=source,
        title=body.title,
        description=body.description,
        external_id=body.external_id,
        priority=body.priority,
        occurred_at=body.occurred_at,
        sop=body.sop,
        verify_plan=_build_verify_plan(
            body.verify_interval_min, body.verify_consecutive, body.verify_max_runs
        ),
        agent_name=body.agent_name,
        notify_group=None,
        notify_user_ids=[],
        source_payload=({"occurred_end_at": body.occurred_end_at}
                        if body.occurred_end_at is not None else None),
        actor=f"mcp:{user.mail}",
        owner_email=owner_email,
        owner_name=owner_name,
        created_by=owner_email,
    )
    ticket, deduped = await ticket_service.create_ticket(event)
    if not ticket:
        return IntakeResponse(status=StatusInfo.error("建单失败", code=BizCode.INTERNAL_ERROR))
    return IntakeResponse(
        status=StatusInfo.success(),
        body=IntakeResponseBody(ticketId=ticket.get("ticket_id") or "", deduped=deduped),
    )


@router.post("/create", response_model=CreateTicketResponse)
async def create_ticket_manual(
    body: CreateTicketBody, user: CurrentUser = Depends(get_current_user)
) -> CreateTicketResponse:
    """前端人工建单：source 固定 atticus.page，owner/creator 为当前用户。"""
    if not (body.title or "").strip():
        return CreateTicketResponse(status=StatusInfo.error("工单标题为必填"))
    if not (body.description or "").strip():
        return CreateTicketResponse(status=StatusInfo.error("问题描述为必填，请补充现象与背景"))
    # 负责人：不传默认当前登录人；name 缺省按 email 兜底
    owner_email = (body.ownerEmail or "").strip() or user.mail
    owner_name = (body.ownerName or "").strip() or (
        user.name or user.mail if owner_email == user.mail else owner_email
    )
    event = build_internal_event(
        source=ATTICUS_PAGE_SOURCE,
        title=body.title,
        description=body.description,
        priority=body.priority,
        occurred_at=body.occurredAt,
        labels=body.labels,
        sop=body.sop,
        verify_plan=_build_verify_plan(
            body.verifyIntervalMin, body.verifyConsecutive, body.verifyMaxRuns
        ),
        agent_name=body.agentName,
        notify_group=body.notifyGroup,
        notify_user_ids=body.notifyPersons,
        source_payload=({"occurred_end_at": body.occurredEndAt}
                        if body.occurredEndAt is not None else None),
        actor=f"user:{user.mail}",
        owner_name=owner_name,
        owner_email=owner_email,
        created_by=user.mail,
    )
    ticket, _deduped = await ticket_service.create_ticket(event)
    if not ticket:
        return CreateTicketResponse(
            status=StatusInfo.error("建单失败", code=BizCode.INTERNAL_ERROR)
        )
    detail = await _to_detail_item(ticket, user.mail)
    return CreateTicketResponse(status=StatusInfo.success(), body=detail)


# ======================= 列表 / 详情 =======================


@router.get("", response_model=TicketListResponse)
async def list_tickets(
    user: CurrentUser = Depends(get_current_user),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    status: Optional[str] = Query(None),
    priorities: Optional[str] = Query(None, description="csv，如 P0,P1"),
    sources: Optional[str] = Query(None, description="csv"),
    notify_groups: Optional[str] = Query(None, alias="notifyGroups", description="csv"),
    keyword: Optional[str] = Query(None),
    owners: Optional[str] = Query(None, description="csv，负责人邮箱"),
    time_range: Optional[str] = Query(None, alias="timeRange", description="如 7d / 30d"),
    sort_by: str = Query("created_at", alias="sortBy"),
    sort_desc: bool = Query(True, alias="sortDesc"),
) -> TicketListResponse:
    store = TicketStore()
    from datetime import timedelta

    prios = _csv(priorities)
    owner_emails = _csv(owners)

    created_after = None
    if time_range and time_range.endswith("d"):
        try:
            days = int(time_range[:-1])
            created_after = now_utc() - timedelta(days=days)
        except ValueError:
            created_after = None

    filter_kwargs = dict(
        priorities=prios or None,
        sources=_csv(sources) or None,
        notify_groups=_csv(notify_groups) or None,
        keyword=keyword,
        owner_emails=owner_emails or None,
        created_after=created_after,
    )
    docs, total = await store.list_tickets(
        skip=(page - 1) * page_size, limit=page_size, status=status,
        sort_by=sort_by, sort_desc=sort_desc, **filter_kwargs,
    )
    counts = await store.count_by_status(**filter_kwargs)
    items = [_to_list_item(d, user.mail) for d in docs]
    return TicketListResponse(
        status=StatusInfo.success(),
        body=TicketListBody(
            data=items, total=total, page=page, pageSize=page_size, counts=counts
        ),
    )


@router.get("/{ticket_id}", response_model=TicketDetailResponse)
async def get_ticket_detail(
    ticket_id: str = Path(...), user: CurrentUser = Depends(get_current_user)
) -> TicketDetailResponse:
    store = TicketStore()
    doc = await store.get_by_ticket_id(ticket_id)
    if not doc:
        return TicketDetailResponse(status=StatusInfo.error("工单不存在"))
    detail = await _to_detail_item(doc, user.mail)
    return TicketDetailResponse(status=StatusInfo.success(), body=detail)


# ======================= 状态流转 =======================


async def _detail_response(
    ticket: Optional[dict], err: Optional[str], user_mail: str
) -> ActionResponse:
    if err or not ticket:
        return ActionResponse(status=StatusInfo.error(err or "操作失败"))
    detail = await _to_detail_item(ticket, user_mail)
    return ActionResponse(status=StatusInfo.success(), body=detail)


@router.post("/{ticket_id}/confirm", response_model=ActionResponse)
async def confirm(
    body: ConfirmBody, ticket_id: str = Path(...), user: CurrentUser = Depends(get_current_user)
) -> ActionResponse:
    ticket, err = await ticket_service.confirm(
        ticket_id,
        actor=f"user:{user.mail}",
        note=body.note or "",
        analysis_event_id=body.analysisEventId,
    )
    return await _detail_response(ticket, err, user.mail)


@router.post("/{ticket_id}/set-effective-analysis", response_model=ActionResponse)
async def set_effective_analysis(
    body: SetEffectiveAnalysisBody,
    ticket_id: str = Path(...),
    user: CurrentUser = Depends(get_current_user),
) -> ActionResponse:
    """显式锁定生效分析版本（仅 pending_confirm 时允许，不流转状态）。"""
    ticket, err = await ticket_service.set_effective_analysis(
        ticket_id,
        body.analysisEventId,
        actor=f"user:{user.mail}",
    )
    return await _detail_response(ticket, err, user.mail)


@router.post("/{ticket_id}/reanalyze", response_model=ActionResponse)
async def reanalyze(
    body: ReanalyzeBody, ticket_id: str = Path(...), user: CurrentUser = Depends(get_current_user)
) -> ActionResponse:
    ticket, err = await ticket_service.reanalyze(
        ticket_id, actor=f"user:{user.mail}", note=body.note or ""
    )
    return await _detail_response(ticket, err, user.mail)


@router.post("/{ticket_id}/false-positive", response_model=ActionResponse)
async def false_positive(
    body: FalsePositiveBody,
    ticket_id: str = Path(...),
    user: CurrentUser = Depends(get_current_user),
) -> ActionResponse:
    ticket, err = await ticket_service.false_positive_close(
        ticket_id, actor=f"user:{user.mail}", note=body.note or ""
    )
    return await _detail_response(ticket, err, user.mail)


@router.post("/{ticket_id}/manual-verify", response_model=ActionResponse)
async def manual_verify(
    body: ManualVerifyBody,
    ticket_id: str = Path(...),
    user: CurrentUser = Depends(get_current_user),
) -> ActionResponse:
    ticket, err = await ticket_service.manual_verify(
        ticket_id, body.result, actor=f"user:{user.mail}", note=body.note or ""
    )
    return await _detail_response(ticket, err, user.mail)


@router.put("/{ticket_id}", response_model=ActionResponse)
async def update_ticket(
    body: UpdateTicketBody,
    ticket_id: str = Path(...),
    user: CurrentUser = Depends(get_current_user),
) -> ActionResponse:
    """编辑工单元数据（无权限校验，任何登录用户可编辑）。

    复用前端建单表单字段集；verify_plan 走合并语义保留原值；不重跑 agent。
    """
    updates = {
        "title": body.title,
        "description": body.description,
        "priority": body.priority,
        "occurred_at": body.occurredAt,
        "occurred_end_at": body.occurredEndAt,
        "sop": body.sop,
        "agent_name": body.agentName,
        "verify_interval_min": body.verifyIntervalMin,
        "verify_consecutive": body.verifyConsecutive,
        "verify_max_runs": body.verifyMaxRuns,
        "notify_group": body.notifyGroup,
        "notify_persons": body.notifyPersons,
        "owner_email": body.ownerEmail,
        "owner_name": body.ownerName,
    }
    ticket, err = await ticket_service.update_ticket(
        ticket_id, updates, actor_email=user.mail
    )
    return await _detail_response(ticket, err, user.mail)


@router.delete("/{ticket_id}", response_model=ActionResponse)
async def delete_ticket(
    ticket_id: str = Path(...), user: CurrentUser = Depends(get_current_user)
) -> ActionResponse:
    """删除工单（负责人或创建人）：级联删除 tickets + ticket_events。"""
    ok, err = await ticket_service.delete_ticket(ticket_id, actor_email=user.mail)
    if not ok:
        return ActionResponse(status=StatusInfo.error(err or "删除失败"))
    return ActionResponse(status=StatusInfo.success(), body=None)
