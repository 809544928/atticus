"""Shared report API routes.

- GET  /atticus/reports/versions              — list all versions for a ticket + report type
- GET  /atticus/reports/{report_id}           — get a single report by report_id
- POST /atticus/reports/{report_id}/feedback  — submit feedback for a report
"""

import logging
from typing import Optional

from fastapi import APIRouter, Path, Query

from atticus.infra.database import RequestLogStore
from atticus.infra.report_store import ReportStore
from atticus.infra.timezone import utc_to_shanghai
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.report_schemas import (
    ReportDetailBody,
    ReportDetailResponse,
    ReportFeedbackBody,
    ReportFeedbackResponse,
    ReportVersionItem,
    ReportVersionListBody,
    ReportVersionListResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/reports", tags=["reports"])

_TICKET_REPORT_TYPES = ("ticket_analysis", "ticket_verify")


@router.get("/versions", response_model=ReportVersionListResponse)
async def list_report_versions(
    ticketId: str = Query(..., description="Ticket ID"),
    reportType: str = Query(
        ..., description="Report type: alert_report / inspection / quality_risk"
    ),
) -> ReportVersionListResponse:
    """List all report versions for a ticket, ordered by creation time."""
    tid = ticketId.strip()
    rt = reportType.strip()
    if not tid or not rt:
        return ReportVersionListResponse(
            status=StatusInfo.error("ticketId and reportType are required", BizCode.PARAM_ERROR),
        )

    store = ReportStore()
    docs = await store.list_versions(tid, report_type=[rt])

    items = [
        ReportVersionItem(
            reportId=doc.get("report_id", ""),
            version=idx + 1,
            createdAt=utc_to_shanghai(doc.get("created_at")),
            createdBy=doc.get("created_by"),
            agentName=doc.get("agent_name", ""),
            reportFeedback=doc.get("report_feedback"),
        )
        for idx, doc in enumerate(docs)
    ]

    return ReportVersionListResponse(
        status=StatusInfo.success(),
        body=ReportVersionListBody(data=items, ticketId=tid, reportType=rt),
    )


@router.get("/{report_id}", response_model=ReportDetailResponse)
async def get_report_detail(
    report_id: str = Path(..., description="Report ID"),
) -> ReportDetailResponse:
    """Get a single report's full content by report_id."""
    rid = report_id.strip()
    if not rid:
        return ReportDetailResponse(
            status=StatusInfo.error("report_id is required", BizCode.PARAM_ERROR),
        )

    store = ReportStore()
    doc = await store.get_report_by_id(rid)
    if not doc:
        return ReportDetailResponse(
            status=StatusInfo.error("报告不存在", BizCode.PARAM_ERROR),
        )

    # Compute version number (1-based position among all reports for this ticket + type)
    version: Optional[int] = None
    ticket_id = doc.get("ticket_id", "")
    report_type = doc.get("report_type", "")
    if ticket_id and report_type:
        all_versions = await store.list_versions(ticket_id, report_type=[report_type])
        for idx, v in enumerate(all_versions):
            if v.get("report_id") == rid:
                version = idx + 1
                break

    # 本版本对应操作的耗时：按该报告的 trace_id 回查 request_logs，复用统一口径。
    # 分析版本(alert_analysis/alert_reanalyze)读显式 metadata.duration_ms；
    # 讨论版本(alert_discuss)无显式字段，回退 updated_at - timestamp = 对话往返耗时。
    trace_id = doc.get("trace_id", "")
    duration_ms: Optional[int] = None
    if trace_id:
        from atticus.services.alert_analysis_service import extract_duration_ms

        source_log = await RequestLogStore().get_log_by_trace_id(trace_id)
        duration_ms = extract_duration_ms(source_log)

    return ReportDetailResponse(
        status=StatusInfo.success(),
        body=ReportDetailBody(
            reportId=rid,
            ticketId=ticket_id,
            reportType=report_type,
            content=doc.get("content", ""),
            version=version,
            createdAt=utc_to_shanghai(doc.get("created_at")),
            createdBy=doc.get("created_by"),
            agentName=doc.get("agent_name", ""),
            traceId=trace_id,
            sessionId=doc.get("session_id", ""),
            reportFeedback=doc.get("report_feedback"),
            durationMs=duration_ms,
        ),
    )


@router.post("/{report_id}/feedback", response_model=ReportFeedbackResponse)
async def report_feedback(
    report_id: str = Path(..., description="报告 report_id"),
    body: ReportFeedbackBody = ...,
) -> ReportFeedbackResponse:
    """对报告做反馈：useful(有用) / not_useful(待改进) / none(取消)。

    适用于所有报告类型。内部按 ``report_type`` 派发数据源：
    - ``ticket_*`` → 写 ``request_logs.feedback``（按 trace_id），便于 dashboard 全局
      feedback_rate 统计；
    - 其他 → 写 ``reports.report_feedback``。
    feedbackBy 由前端传入，无需走 Chidori 认证。
    """
    if body.feedback not in ("useful", "not_useful", "none"):
        return ReportFeedbackResponse(
            status=StatusInfo.error(
                "feedback 必须为 useful / not_useful / none", BizCode.PARAM_ERROR
            ),
        )

    store = ReportStore()
    report_doc = await store.get_report_by_id(report_id)
    if not report_doc:
        return ReportFeedbackResponse(
            status=StatusInfo.error("报告不存在", BizCode.INTERNAL_ERROR)
        )

    if report_doc.get("report_type") in _TICKET_REPORT_TYPES:
        trace_id = (report_doc.get("trace_id") or "").strip()
        if not trace_id:
            return ReportFeedbackResponse(
                status=StatusInfo.error("报告缺少 trace_id，无法写入反馈", BizCode.INTERNAL_ERROR)
            )
        ok = await RequestLogStore().update_feedback(trace_id, body.feedback)
    else:
        ok = await store.feedback_report(
            report_id,
            feedback=body.feedback,
            feedback_by=body.feedbackBy,
        )

    if not ok:
        return ReportFeedbackResponse(
            status=StatusInfo.error("反馈写入失败", BizCode.INTERNAL_ERROR)
        )

    return ReportFeedbackResponse(status=StatusInfo.success())
