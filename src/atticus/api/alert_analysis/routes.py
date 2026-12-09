"""Alert analysis page API routes.

- GET  /atticus/alert-analysis/result         — get latest analysis for a specific ticket
- GET  /atticus/alert-analysis/groups         — proxy to rhino alert-admin（透传 Cookie）
- GET  /atticus/alert-analysis/employees      — proxy to alert-admin/employeeInfo/list（透传 Cookie）
- GET  /atticus/alert-analysis/tickets        — proxy to rhino alert-admin v2/alert/query
- GET  /atticus/alert-analysis/ticket/detail  — proxy to alert-admin/v2/ticket/queryDetail
- GET  /atticus/alert-analysis/reason-tags    — proxy to alert-admin/v2/template/queryReasonTags
- POST /atticus/alert-analysis/file/upload    — proxy to alert-admin/file/uploadOnCallFile
- POST /atticus/alert-analysis/reanalyze      — re-trigger analysis from existing request_log
- POST /atticus/alert-analysis/auto-fill      — auto-fill form fields from report content via fast LLM
"""

import logging
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from atticus.models.alert_analysis_schemas import AlertAnalysisItem

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile

from atticus.api.agent.run_routes import _run_in_background
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT
from atticus.infra.agent_risk_control import (
    AGENT_BLOCKED_MESSAGE,
    check_agent_disabled,
    check_user_frozen,
)
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.business_lines import (
    BusinessLineValidationError,
    TagValidationError,
    validate_business_line,
    validate_tags,
)
from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import PRIORITY_ALERT_ANALYSIS, get_task_pool
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.models.alert_analysis_schemas import (
    AlertEmployeeListBody,
    AlertEmployeeListResponse,
    AlertGroupListBody,
    AlertGroupListResponse,
    AlertTicketListBody,
    AlertTicketListResponse,
    AnalysisResultResponse,
    AutoFillRequest,
    AutoFillResponse,
    FileUploadBody,
    FileUploadResponse,
    HandsOffTicketRequest,
    ProcessTicketRequest,
    ReanalyzeBody,
    ReanalyzeRequest,
    ReanalyzeResponse,
    ReasonTagsBody,
    ReasonTagsResponse,
    ResolveTicketRequest,
    TicketDetailResponse,
    TicketOperationBody,
    TicketOperationResponse,
)
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.tag_schemas import GroupTagsBody
from atticus.services.agent_run_service import REQUEST_FROM_ALERT_CENTER
from atticus.services.alert_analysis_model_routing import resolve_alert_model_and_pool
from atticus.services.alert_analysis_service import (
    auto_fill_from_report,
    doc_to_result_body,
    extract_alert_details_summary,
    extract_duration_ms,
    fetch_alert_groups,
    fetch_alert_tickets,
    fetch_employee_list,
    fetch_reason_tags,
    fetch_ticket_detail,
    fetch_ticket_detail_raw,
    hands_off_ticket,
    load_report_content,
    process_ticket,
    report_to_result_body,
    resolve_tickets,
    upload_oncall_file,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/alert-analysis", tags=["alert-analysis"])

# 测试环境：前端可传此 header，值为用户手动设置的完整 Cookie 字符串，后端原样透传
HEADER_PROD_ADMIN_COOKIE = "X-Prod-Admin-Cookie"


def _build_upstream_cookie(request: Request) -> Optional[str]:
    manual = request.headers.get(HEADER_PROD_ADMIN_COOKIE)
    if manual and manual.strip():
        return manual.strip()
    return request.headers.get("cookie") or request.headers.get("Cookie")


@router.get("/result", response_model=AnalysisResultResponse)
async def get_analysis_result(
    ticketId: str = Query(..., description="Ticket ID to look up"),
) -> AnalysisResultResponse:
    """Get the latest analysis result for a specific ticket.

    Pending state is determined from request_logs (answer is empty);
    completed report content comes from the reports collection, with
    request_logs as a fallback for historical data.
    """
    tid = ticketId.strip()
    if not tid:
        return AnalysisResultResponse(
            status=StatusInfo.error("ticketId is required", BizCode.PARAM_ERROR),
        )

    from atticus.infra.report_store import ReportStore

    report_store = ReportStore()
    store = RequestLogStore()
    log = await store.get_any_latest_by_ticket_id(tid)

    version = await report_store.count_reports(tid, report_type=["alert_report"])

    if log and not log.get("answer"):
        body = doc_to_result_body(log)
        body.version = max(version, 1)
        return AnalysisResultResponse(
            status=StatusInfo.success(),
            body=body,
        )

    report = await report_store.get_latest_report(tid, report_type=["alert_report"])
    if report and report.get("content"):
        body = report_to_result_body(report)
        body.version = max(version, 1)
        # reports 文档不含 timestamp/duration，按 trace_id 回查 request_logs
        # 复用与巡检一致的耗时口径；无数据时 durationMs 保持 None（前端不展示）。
        trace_id = report.get("trace_id")
        if trace_id:
            source_log = await store.get_log_by_trace_id(trace_id)
            body.durationMs = extract_duration_ms(source_log)
        return AnalysisResultResponse(
            status=StatusInfo.success(),
            body=body,
        )

    if log:
        body = doc_to_result_body(log)
        body.version = max(version, 1)
        return AnalysisResultResponse(
            status=StatusInfo.success(),
            body=body,
        )

    return AnalysisResultResponse(
        status=StatusInfo.success(),
        body=None,
    )


# ── Alert admin proxy (rhino) ──


@router.get("/groups", response_model=AlertGroupListResponse)
async def list_alert_groups(request: Request) -> AlertGroupListResponse:
    """告警组列表：代理 rhino alert-admin，透传 Cookie 或 X-YQG-Unite-Token（仅测试）."""
    cookie = _build_upstream_cookie(request)

    items, error = await fetch_alert_groups(cookie)
    if error:
        return AlertGroupListResponse(status=error, body=AlertGroupListBody(data=[]))
    return AlertGroupListResponse(
        status=StatusInfo.success(),
        body=AlertGroupListBody(data=items),
    )


@router.get("/employees", response_model=AlertEmployeeListResponse)
async def list_alert_employees(request: Request) -> AlertEmployeeListResponse:
    """通知人列表：代理 alert_api_base_url/alert-admin/employeeInfo/list，透传 Cookie（测试环境需手动放 cookie）。"""
    cookie = _build_upstream_cookie(request)
    items, error = await fetch_employee_list(cookie)
    if error:
        return AlertEmployeeListResponse(status=error, body=AlertEmployeeListBody(data=[]))
    return AlertEmployeeListResponse(
        status=StatusInfo.success(),
        body=AlertEmployeeListBody(data=items),
    )


async def _list_feedback_ticket_ids(start_ms: Optional[int], end_ms: Optional[int]) -> list[str]:
    """按时间窗取已反馈（report_feedback in useful/not_useful）的告警报告 ticket_id 集。"""
    from atticus.infra.report_store import ReportStore
    from atticus.infra.timezone import timestamp_ms_to_utc

    start_dt = timestamp_ms_to_utc(start_ms) if start_ms is not None else None
    end_dt = timestamp_ms_to_utc(end_ms) if end_ms is not None else None
    return await ReportStore().list_feedback_ticket_ids(
        start_time=start_dt,
        end_time=end_dt,
        report_type=["alert_report"],
    )


async def _list_analyzed_ticket_ids(start_ms: Optional[int], end_ms: Optional[int]) -> list[str]:
    """按时间窗取已产出完整告警分析报告的 ticket_id 集。"""
    from atticus.infra.report_store import ReportStore
    from atticus.infra.timezone import timestamp_ms_to_utc

    start_dt = timestamp_ms_to_utc(start_ms) if start_ms is not None else None
    end_dt = timestamp_ms_to_utc(end_ms) if end_ms is not None else None
    return await ReportStore().list_analyzed_ticket_ids(
        start_time=start_dt,
        end_time=end_dt,
        report_type=["alert_report"],
    )


@router.get("/tickets", response_model=AlertTicketListResponse)
async def list_alert_tickets(
    request: Request,
    groupId: Optional[str] = Query(None, description="告警组 ID，有 ticketIds 时可选"),
    startTime: Optional[int] = Query(None, description="开始时间（毫秒级时间戳）"),
    endTime: Optional[int] = Query(None, description="结束时间（毫秒级时间戳）"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    ticketIds: Optional[str] = Query(None, description="工单ID列表，逗号分隔"),
    feedbackFilter: str = Query("all", description="反馈状态筛选：all | feedback | no_feedback"),
    analysisFilter: str = Query(
        "all",
        description="分析状态筛选：all | analyzed | not_analyzed",
    ),
) -> AlertTicketListResponse:
    """工单列表：代理 rhino alert-admin POST /v2/alert/query，透传 Cookie."""
    # 解析 ticketIds 参数
    ticket_ids_list: Optional[list[str]] = None
    if ticketIds:
        ticket_ids_list = [tid.strip() for tid in ticketIds.split(",") if tid.strip()]

    # 如果没有 ticketIds，则 groupId 必填
    if not ticket_ids_list and (not groupId or not groupId.strip()):
        return AlertTicketListResponse(
            status=StatusInfo.error(
                "groupId is required when ticketIds is not provided", BizCode.PARAM_ERROR
            ),
        )

    # 直接使用前端传入的毫秒级时间戳，无需转换
    start_ms: Optional[int] = startTime
    end_ms: Optional[int] = endTime

    # Atticus 先合并反馈、分析状态与显式 ticketIds，再交给 Rhino 做值班组
    # 收敛和服务端分页。正向条件取交集，负向条件取并集后排除。
    positive_id_sets: list[set[str]] = []
    negative_ids: set[str] = set()
    if ticket_ids_list:
        positive_id_sets.append(set(ticket_ids_list))

    if feedbackFilter in ("feedback", "no_feedback"):
        feedback_ids = {
            str(ticket_id)
            for ticket_id in await _list_feedback_ticket_ids(start_ms, end_ms)
            if ticket_id not in (None, "")
        }
        if feedbackFilter == "feedback":
            positive_id_sets.append(feedback_ids)
        else:
            negative_ids.update(feedback_ids)

    if analysisFilter in ("analyzed", "not_analyzed"):
        analyzed_ids = {
            str(ticket_id)
            for ticket_id in await _list_analyzed_ticket_ids(start_ms, end_ms)
            if ticket_id not in (None, "")
        }
        if analysisFilter == "analyzed":
            positive_id_sets.append(analyzed_ids)
        else:
            negative_ids.update(analyzed_ids)

    exclude_ticket_ids: Optional[list[str]] = None
    if positive_id_sets:
        included_ids = set.intersection(*positive_id_sets) - negative_ids
        if not included_ids:
            return AlertTicketListResponse(
                status=StatusInfo.success(),
                body=AlertTicketListBody(data=[], total=0, groupId=groupId),
            )
        ticket_ids_list = sorted(included_ids)
    else:
        ticket_ids_list = None
        exclude_ticket_ids = sorted(negative_ids) or None

    cookie = _build_upstream_cookie(request)
    items, total, error, group_id_from_response = await fetch_alert_tickets(
        cookie=cookie,
        group_id=groupId.strip() if groupId else "",
        start_time_ms=start_ms,
        end_time_ms=end_ms,
        page_no=page,
        page_size=pageSize,
        ticket_ids=ticket_ids_list,
        exclude_ticket_ids=exclude_ticket_ids,
    )
    if error:
        return AlertTicketListResponse(status=error, body=AlertTicketListBody(data=[], total=0))

    items.sort(
        key=lambda x: (
            x.timestamp is None,
            -(x.timestamp.timestamp() if x.timestamp else 0),
        )
    )
    return AlertTicketListResponse(
        status=StatusInfo.success(),
        body=AlertTicketListBody(data=items, total=total, groupId=group_id_from_response),
    )


def _reanalyze_payload_from_doc(doc: dict) -> tuple[str, dict]:
    """从 request_log 文档组装 query 与 metadata。"""
    query = (doc.get("query") or "").strip()
    metadata = dict(doc.get("metadata") or {})
    return query, metadata


REANALYZE_QUERY_TEMPLATE = (
    "{trigger_time} 服务 {app_name} 出现告警 {config_name}\n"
    "{rule_context}"
    "{alert_details}"
    "请对当前触发告警进行根因分析。\n"
    "报告需至少包含：1）【摘要】不超过500字，严格按以下结构输出，每项独占一行——\n"
    "问题结论：一句话说明白（首句直接描述引发告警的具体事实，禁止以否定对比句式开头）\n"
    "影响范围：全量/部分/单用户/版本 + 数据佐证\n"
    "严重程度：P0/P1/P2\n"
    '处理建议：若告警为流量波动/正常业务校验/已自愈则输出"当前正常，无需介入"，否则按顺序罗列处理动作\n'
    "准确度自评：高/中/低 | 置信度百分比 | 是否建议人工复核\n"
    "关键证据请换行单独展示，仅提炼1-2条最具代表性的核心指标或报错信息，严禁罗列所有日志或包含分析过程描述；"
    "2）【根因分析】含具体指标数据、日志证据和时间线；3）【处置建议】。\n"
    "尽可能采用并行分析，保证最短时间内给出分析结果。分析完成后调用 write_report 保存完整报告。"
)

REANALYZE_QUERY_SOP_TEMPLATE = (
    "{trigger_time} 服务 {app_name} 出现告警 {config_name}\n"
    "{rule_context}"
    "{alert_details}"
    "请根据 sop:{sop_link} 对当前触发告警进行根因分析。\n"
    "报告需至少包含：1）【摘要】不超过500字，严格按以下结构输出，每项独占一行——\n"
    "问题结论：一句话说明白（首句直接描述引发告警的具体事实，禁止以否定对比句式开头）\n"
    "影响范围：全量/部分/单用户/版本 + 数据佐证\n"
    "严重程度：P0/P1/P2\n"
    '处理建议：若告警为流量波动/正常业务校验/已自愈则输出"当前正常，无需介入"，否则按顺序罗列处理动作\n'
    "准确度自评：高/中/低 | 置信度百分比 | 是否建议人工复核\n"
    "关键证据请换行单独展示，仅提炼1-2条最具代表性的核心指标或报错信息，严禁罗列所有日志或包含分析过程描述；"
    "2）【根因分析】含具体指标数据、日志证据和时间线；3）【处置建议】。\n"
    "尽可能采用并行分析，保证最短时间内给出分析结果。分析完成后调用 write_report 保存完整报告。"
)


def _reanalyze_payload_from_rhino_item(
    item: "AlertAnalysisItem",
    alert_details_text: str = "",
) -> tuple[str, dict]:
    """从 Rhino 工单项组装 query 与 metadata。无 log 时用模板生成 query；有 sopLink 时用 SOP 模板。"""
    meta = item.metadata or {}
    metadata = dict(meta)

    fmt_vars = {
        "trigger_time": meta.get("startTime") or "",
        "app_name": item.appName or meta.get("appName") or "",
        "config_name": meta.get("configName") or "",
        "rule_context": "",
        "alert_details": f"\n{alert_details_text}\n" if alert_details_text else "",
    }

    ai_desc = meta.get("aiDescription")
    if ai_desc:
        fmt_vars["rule_context"] = f"\n【告警规则详情】：{ai_desc}\n"

    if metadata.get("sopLink"):
        fmt_vars["sop_link"] = metadata["sopLink"]
        query = REANALYZE_QUERY_SOP_TEMPLATE.format(**fmt_vars)
    else:
        query = REANALYZE_QUERY_TEMPLATE.format(**fmt_vars)
    return query, metadata


@router.post("/reanalyze", response_model=ReanalyzeResponse)
async def reanalyze_ticket(
    request: Request,
    req: ReanalyzeRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> ReanalyzeResponse:
    """重新触发分析：有 request_log 则复用；无则先请求 Rhino 获取工单信息再触发。"""
    ticket_id = (req.ticketId or "").strip()
    if not ticket_id:
        return ReanalyzeResponse(
            status=StatusInfo.error("ticketId is required", BizCode.PARAM_ERROR),
        )

    agent_name = (req.agentName or AGENT_NAME_DEFAULT).strip() or AGENT_NAME_DEFAULT
    user_id = (current_user.mail or "").strip() or None

    # 风控：用户冻结检查
    blocked_user, freeze_msg = await check_user_frozen(user_id)
    if blocked_user:
        return ReanalyzeResponse(
            status=StatusInfo.error(freeze_msg, BizCode.INTERNAL_ERROR),
            body=None,
        )

    # 风控：若 Agent 已被 disable_agent 管控，直接返回错误码给前端，不写 request_logs / report。
    blocked, agent_id, blocked_msg = await check_agent_disabled(agent_name)
    if blocked:
        return ReanalyzeResponse(
            status=StatusInfo.error(
                blocked_msg or AGENT_BLOCKED_MESSAGE,
                BizCode.INTERNAL_ERROR,
            ),
            body=None,
        )

    store = RequestLogStore()
    trace_id = generate_trace_id()
    session_id = generate_session_id()

    cookie = _build_upstream_cookie(request)
    rhino_item, err = await fetch_ticket_detail(
        cookie=cookie,
        ticket_id=ticket_id,
    )

    if err:
        return ReanalyzeResponse(status=err, body=None)
    if not rhino_item:
        return ReanalyzeResponse(status=StatusInfo.error("无法获取该工单详情", BizCode.PARAM_ERROR))

    alert_details_text = ""
    try:
        detail_body, _ = await fetch_ticket_detail_raw(int(ticket_id), cookie)
        if detail_body:
            alert_details_text = extract_alert_details_summary(detail_body)
    except Exception:
        logger.warning("Failed to extract alert details for ticket %s", ticket_id, exc_info=True)

    query, metadata = _reanalyze_payload_from_rhino_item(rhino_item, alert_details_text)

    # Ensure alertConfigId is in metadata so _run_in_background can use it for pre-verification
    if rhino_item.alertConfigId:
        metadata.setdefault("alertConfigId", rhino_item.alertConfigId)

    # Explicit ``req.model`` is a single model (no pool); otherwise resolve
    # single-vs-pool here (pool → picked primary + pool name for fallback).
    model_name = (req.model or "").strip() or None
    pool_name: str | None = None
    if not model_name:
        alert_type = ""
        if rhino_item.metadata:
            alert_type = str(rhino_item.metadata.get("alertType") or "").strip()
        model_name, pool_name = await resolve_alert_model_and_pool(alert_type=alert_type)
    if model_name:
        metadata["model"] = model_name

    source = "alert_reanalyze"

    acquired, _count, _limit = await lifecycle_register(
        trace_id,
        agent_name,
        source=source,
        enforce_limit=True,
    )
    if not acquired:
        return ReanalyzeResponse(
            status=StatusInfo.error("当前 agent 并发已达上限，请稍后再试", BizCode.RATE_LIMITED),
            body=None,
        )

    await store.log_request(
        trace_id=trace_id,
        query=query,
        agent_name=agent_name,
        user_id=user_id,
        session_id=session_id,
        ticket_id=ticket_id,
        source=source,
        metadata=metadata,
    )
    payload = {"ticketId": ticket_id, **metadata}
    await get_task_pool().submit(
        trace_id=trace_id,
        coro_factory=lambda: _run_in_background(
            trace_id=trace_id,
            session_id=session_id,
            query=query,
            agent_name=agent_name,
            payload=payload,
            request_from=REQUEST_FROM_ALERT_CENTER,
            ticket_id=ticket_id,
            model_name=model_name,
            pool_name=pool_name,
            user_id=user_id,
        ),
        priority=PRIORITY_ALERT_ANALYSIS,
    )

    return ReanalyzeResponse(
        status=StatusInfo.success(),
        body=ReanalyzeBody(traceId=trace_id, sessionId=session_id),
    )


@router.post("/auto-fill", response_model=AutoFillResponse)
async def auto_fill(req: AutoFillRequest) -> AutoFillResponse:
    content = (req.reportContent or "").strip()

    if not content:
        content = await load_report_content(
            trace_id=(req.traceId or "").strip(),
            ticket_id=(req.ticketId or "").strip(),
        )
        if not content:
            return AutoFillResponse(
                status=StatusInfo.error(
                    "未找到报告内容，请提供 traceId 或 reportContent", BizCode.PARAM_ERROR
                ),
            )

    try:
        body = await auto_fill_from_report(content, req.reasonLabels)
    except Exception as e:
        logger.exception("auto-fill failed")
        return AutoFillResponse(
            status=StatusInfo.error(f"自动填充失败: {e}", BizCode.INTERNAL_ERROR),
        )

    return AutoFillResponse(status=StatusInfo.success(), body=body)


# ── Ticket Operations (proxy to yqg_alert) ──


@router.post("/ticket/process", response_model=TicketOperationResponse)
async def process_ticket_endpoint(
    request: Request,
    req: ProcessTicketRequest,
) -> TicketOperationResponse:
    """Process/update a ticket with report details, tags, and status.

    Proxies to yqg_alert /alert-admin/v2/ticket/process.
    """
    ticket_id = (req.ticketId or "").strip()
    if not ticket_id:
        return TicketOperationResponse(
            status=StatusInfo.error("ticketId is required", BizCode.PARAM_ERROR),
        )

    cookie = _build_upstream_cookie(request)

    success, message, error = await process_ticket(
        cookie=cookie,
        ticket_id=ticket_id,
        ticket_status=req.ticketStatus,
        tags=req.tags,
        reason=req.reason,
        processing=req.processing,
        desc=req.desc,
        reach=req.reach,
        handler=req.handler,
        future_plans=req.futurePlans,
        responsible_user=req.responsibleUser,
        enable_notify=req.enableNotify,
        relation_ticket_id=req.relationTicketId,
        create_bug=req.createBug,
        tapd_bug_title=req.tapdBugTitle,
        overwrite_bug=req.overwriteBug,
        bug_tapd=req.bugTapd.model_dump() if req.bugTapd else None,
        story_tapds=[s.model_dump() for s in req.storyTapds] if req.storyTapds else None,
        atticus_agent_name=req.atticusAgentName,
        atticus_report_version=req.atticusReportVersion,
        atticus_trace_id=req.atticusTraceId,
    )

    if error:
        return TicketOperationResponse(status=error)

    return TicketOperationResponse(
        status=StatusInfo.success(),
        body=TicketOperationBody(ticketId=ticket_id, success=success, message=message or ""),
    )


@router.post("/ticket/resolve", response_model=TicketOperationResponse)
async def resolve_ticket_endpoint(
    request: Request,
    req: ResolveTicketRequest,
) -> TicketOperationResponse:
    """Resolve one or more tickets.

    Proxies to yqg_alert /alert-admin/v2/ticket/resolve.
    """
    ticket_ids = [tid.strip() for tid in (req.ticketIds or []) if tid.strip()]
    if not ticket_ids:
        return TicketOperationResponse(
            status=StatusInfo.error("ticketIds is required", BizCode.PARAM_ERROR),
        )

    cookie = _build_upstream_cookie(request)

    success, message, error = await resolve_tickets(
        cookie=cookie,
        ticket_ids=ticket_ids,
    )

    if error:
        return TicketOperationResponse(status=error)

    return TicketOperationResponse(
        status=StatusInfo.success(),
        body=TicketOperationBody(
            ticketId=ticket_ids[0],
            success=success,
            message=message or "",
        ),
    )


@router.post("/ticket/hands-off", response_model=TicketOperationResponse)
async def hands_off_ticket_endpoint(
    request: Request,
    req: HandsOffTicketRequest,
) -> TicketOperationResponse:
    """Transfer ticket ownership to a new owner.

    Proxies to yqg_alert /alert-admin/v2/ticket/handsOff.
    """
    ticket_id = (req.ticketId or "").strip()
    new_owner = (req.newOwner or "").strip()

    if not ticket_id:
        return TicketOperationResponse(
            status=StatusInfo.error("ticketId is required", BizCode.PARAM_ERROR),
        )
    if not new_owner:
        return TicketOperationResponse(
            status=StatusInfo.error("newOwner is required", BizCode.PARAM_ERROR),
        )

    cookie = _build_upstream_cookie(request)

    success, message, error = await hands_off_ticket(
        cookie=cookie,
        ticket_id=ticket_id,
        new_owner=new_owner,
    )

    if error:
        return TicketOperationResponse(status=error)

    return TicketOperationResponse(
        status=StatusInfo.success(),
        body=TicketOperationBody(ticketId=ticket_id, success=success, message=message or ""),
    )


# ── Additional proxies (ticket detail, reason tags, file upload) ──


@router.get("/ticket/detail", response_model=TicketDetailResponse)
async def get_ticket_detail_endpoint(
    request: Request,
    ticketId: int = Query(..., description="Ticket ID"),
) -> TicketDetailResponse:
    """Get ticket detail.

    Proxies to yqg_alert /alert-admin/v2/ticket/queryDetail.
    """
    cookie = _build_upstream_cookie(request)
    body, error = await fetch_ticket_detail_raw(ticketId, cookie)
    if error:
        return TicketDetailResponse(status=error)
    return TicketDetailResponse(status=StatusInfo.success(), body=body)


@router.get("/reason-tags", response_model=ReasonTagsResponse)
async def get_reason_tags_endpoint(
    request: Request,
    groupIds: Optional[str] = Query(None, description="Group IDs, comma-separated"),
) -> ReasonTagsResponse:
    """Get reason tags for ticket processing.

    Proxies to yqg_alert /alert-admin/v2/template/queryReasonTags.
    """
    group_id_list: Optional[list[int]] = None
    if groupIds:
        group_id_list = [int(gid.strip()) for gid in groupIds.split(",") if gid.strip()]

    cookie = _build_upstream_cookie(request)
    tags, error = await fetch_reason_tags(group_id_list, cookie)
    if error:
        return ReasonTagsResponse(status=error, body=ReasonTagsBody(data=[]))
    return ReasonTagsResponse(status=StatusInfo.success(), body=ReasonTagsBody(data=tags))


@router.post("/file/upload", response_model=FileUploadResponse)
async def upload_file_endpoint(
    request: Request,
    file: UploadFile = File(...),
) -> FileUploadResponse:
    """Upload a file for oncall ticket (e.g., screenshot).

    Proxies to yqg_alert /alert-admin/file/uploadOnCallFile.
    """
    cookie = _build_upstream_cookie(request)
    file_bytes = await file.read()
    filename = file.filename or "upload"

    result, error = await upload_oncall_file(file_bytes, filename, cookie)
    if error:
        return FileUploadResponse(status=error)

    key, download_url = result
    return FileUploadResponse(
        status=StatusInfo.success(),
        body=FileUploadBody(key=key, url=download_url),
    )


# ── 值班组标签管理（Atticus 自有 alert_group_tags 集合） ──


async def _group_members(group_id: str, cookie: Optional[str]) -> set[str]:
    """取单组成员邮箱集合（小写）；client 不可用或失败时返回空集合。"""
    from atticus.tools.alert_api.client import get_alert_client

    client = get_alert_client()
    if client is None:
        return set()
    try:
        return await client.get_group_members(group_id, cookie)
    except Exception as e:  # noqa: BLE001
        logger.warning("fetch group members failed for %s: %s", group_id, e)
        return set()


def _is_group_member(current_user: CurrentUser, members: set[str]) -> bool:
    mail = (current_user.mail or "").strip().lower()
    return bool(mail) and mail in members


@router.get("/group-tags")
async def list_group_tags(_: CurrentUser = Depends(get_current_user)):
    """列出所有打了标签记录的值班组。"""
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore

    rows = await AlertGroupTagStore().list_all()
    return {"status": StatusInfo.success(), "body": {"data": rows}}


@router.get("/group-tags/members")
async def list_group_tags_members(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """批量返回各组「当前用户是否可编辑」标记，供前端列表禁用态。

    仅用上游 ``userIds ∪ {leaderUserId}`` 做权限判定，不读上游 groupTag。
    上游不可用时退化为全部不可编辑（前端只读，真正拦截在 PUT）。
    """
    from atticus.tools.alert_api.client import get_alert_client

    mail = (current_user.mail or "").strip().lower()
    client = get_alert_client()
    editable: dict[str, bool] = {}
    if client is not None and mail:
        cookie = _build_upstream_cookie(request)
        try:
            members_map = await client.list_group_members(cookie)
            editable = {gid: (mail in members) for gid, members in members_map.items()}
        except Exception as e:  # noqa: BLE001
            logger.warning("list group members failed: %s", e)
    return {
        "status": StatusInfo.success(),
        "body": {"current_user_mail": mail, "editable": editable},
    }


@router.get("/group-tags/{group_id}")
async def get_group_tags(group_id: str, _: CurrentUser = Depends(get_current_user)):
    """单个组的标签记录（不存在返 code != 0）。"""
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore

    doc = await AlertGroupTagStore().get(group_id)
    if doc is None:
        return {
            "status": StatusInfo.error(f"组 {group_id} 无标签记录", BizCode.PARAM_ERROR),
            "body": None,
        }
    return {"status": StatusInfo.success(), "body": doc}


@router.put("/group-tags/{group_id}")
async def put_group_tags(
    group_id: str,
    payload: GroupTagsBody,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """覆盖式更新某组业务线 + 标签（始终 upsert，``tags=[]`` 也保留记录）。

    - 仅值班组成员（``userIds ∪ {leaderUserId}``）可编辑，后端强校验。
    - ``business_line`` 业务必填且须在枚举内；``tags`` 仅格式校验（无标签池）。
    - ``group_name`` 由后端实时拿取，前端传 name 不生效。
    """
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore

    # 成员权限强校验（真正拦截点，前端禁用仅 UX）
    cookie = _build_upstream_cookie(request)
    members = await _group_members(group_id, cookie)
    if not _is_group_member(current_user, members):
        return {
            "status": StatusInfo.error(
                "您不是该值班组成员，无法编辑业务线 / 标签", BizCode.PERMISSION_DENIED
            ),
            "body": None,
        }

    try:
        business_line = validate_business_line(payload.business_line)
    except BusinessLineValidationError as e:
        return {
            "status": StatusInfo.error(str(e), BizCode.PARAM_ERROR),
            "body": None,
        }
    try:
        tags = validate_tags(payload.tags)
    except TagValidationError as e:
        return {
            "status": StatusInfo.error(str(e), BizCode.PARAM_ERROR),
            "body": None,
        }

    doc = await AlertGroupTagStore().upsert(
        group_id, tags, current_user.mail, business_line=business_line
    )
    return {"status": StatusInfo.success(), "body": doc}


@router.delete("/group-tags/{group_id}")
async def delete_group_tags(
    group_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """彻底删除某组的标签记录（少用）。

    与 ``PUT`` 一致：仅值班组成员（``userIds ∪ {leaderUserId}``）可删除，后端强校验。
    """
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore

    # 成员权限强校验（与 PUT 对齐，避免任意登录用户删任意组标签）
    cookie = _build_upstream_cookie(request)
    members = await _group_members(group_id, cookie)
    if not _is_group_member(current_user, members):
        return {
            "status": StatusInfo.error(
                "您不是该值班组成员，无法删除业务线 / 标签", BizCode.PERMISSION_DENIED
            ),
            "body": None,
        }

    deleted = await AlertGroupTagStore().delete(group_id)
    return {"status": StatusInfo.success(), "body": {"deleted": deleted}}


@router.get("/config")
async def get_alert_rule(
    request: Request,
    configId: str = Query(..., description="告警规则 config id"),
) -> dict:
    """返回告警原始规则定义（写 SOP 复现告警口径用）：原始查询语句 / 分时段阈值 / cron / 数据源。

    代理 rhino alert-admin，需透传 prod cookie（同 /tickets）。
    """
    from atticus.models.alert_analysis_schemas import AlertRuleBody, AlertRuleResponse
    from atticus.services.alert_analysis_service import fetch_alert_config

    cid = (configId or "").strip()
    if not cid:
        return AlertRuleResponse(status=StatusInfo.error("configId is required", BizCode.PARAM_ERROR)).model_dump()

    cookie = _build_upstream_cookie(request)
    cfg, err = await fetch_alert_config(alert_config_id=cid, cookie=cookie)
    if err:
        return AlertRuleResponse(status=err).model_dump()
    if not cfg:
        return AlertRuleResponse(status=StatusInfo.error("规则不存在", BizCode.PARAM_ERROR)).model_dump()

    # 原始查询语句
    queries: list[str] = []
    qc = cfg.queryConfig
    if qc and qc.queries:
        queries = [q.query for q in qc.queries if q and q.query]

    # 分时段阈值（timeRange + 各 group 的 warn/err）
    thresholds: list[dict] = []
    if cfg.alertConfig and cfg.alertConfig.thresholds:
        for th in cfg.alertConfig.thresholds:
            thresholds.append({
                "timeRange": {"startTime": th.timeRange.startTime, "endTime": th.timeRange.endTime},
                "alertThreshold": th.alertThreshold,
                "groups": [
                    {"tags": g.tags, "warnMin": g.warnMin, "warnMax": g.warnMax,
                     "errMin": g.errMin, "errMax": g.errMax, "emptyAlert": g.emptyAlert}
                    for g in th.groups
                ],
            })

    variables = [{"name": v.name, "script": v.script} for v in (qc.variables if qc else [])]

    body = AlertRuleBody(
        configId=str(cfg.id or cid),
        name=cfg.name,
        alertType=cfg.alertType,
        cronExpression=cfg.cronExpression,
        dataSourceType=cfg.dataSourceType,
        clusterType=cfg.clusterType,
        dataSourceRegion=cfg.dataSourceRegion or "",
        queries=queries,
        thresholds=thresholds,
        variables=variables,
    )
    return AlertRuleResponse(status=StatusInfo.success(), body=body).model_dump()
