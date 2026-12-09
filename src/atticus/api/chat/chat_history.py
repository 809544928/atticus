"""API routes for chat history (session list & detail)."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.chat_history_store import ChatHistoryStore
from atticus.infra.chat_stream_store import ChatStreamStore
from atticus.infra.timezone import timestamp_ms_to_utc
from atticus.models.chat_schemas import (
    ChatMessage,
    DeleteSessionsBody,
    DeleteSessionsRequest,
    DeleteSessionsResponse,
    ListSessionsBody,
    ListSessionsResponse,
    PendingTraceBody,
    PendingTraceInfo,
    PendingTraceResponse,
    SessionDetailBody,
    SessionDetailResponse,
    SessionSummary,
    StreamEvent,
)
from atticus.models.common_schemas import BizCode, StatusInfo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/chat", tags=["chat-history"])


def _extract_discuss_session_id(logs: list[dict[str, Any]]) -> str:
    """Extract session_id from discuss logs, skipping the injected report pseudo-message."""
    for log in logs:
        if log.get("_is_report_context"):
            continue
        sid = (log.get("session_id") or "").strip()
        if sid:
            return sid
    return ""


# Maximum allowed query range: 30 days (in milliseconds)
MAX_TIME_RANGE_MS = 30 * 24 * 60 * 60 * 1000


def _expand_main_menu_source(source: str) -> str | list[str]:
    """主菜单视角下把 ``chat_send`` 自动扩展为 ``[chat_send, open_chat]``。

    背景：主菜单已切到新接口 ``/open-send``（``source=open_chat``），但前端仍以
    ``chat_send`` 作为默认查询参数；为了让用户在迁移期能看到老接口（``chat_send``）
    与新接口（``open_chat``）的合并历史，列表 / 详情 / 软删除接口在拿到默认值
    ``chat_send`` 时自动展开为 ``$in`` 列表。

    其它显式 source（``alert_discuss`` / ``inspection_discuss`` /
    ``quality_risk_discuss`` / ``sop_harness`` / ``inspection_harness`` 等）零影响。
    """
    if (source or "").strip().lower() == "chat_send":
        return ["chat_send", "open_chat"]
    return source


@router.get("/sessions", response_model=ListSessionsResponse)
async def list_sessions(
    current_user: CurrentUser = Depends(get_current_user),
    startTime: int = Query(..., description="Range start time, unix timestamp in milliseconds"),
    endTime: int = Query(..., description="Range end time, unix timestamp in milliseconds"),
    source: str = Query("chat_send", description="Message source filter"),
) -> ListSessionsResponse:
    """Query recent chat sessions for a user within a time range."""
    if endTime <= startTime:
        return ListSessionsResponse(
            status=StatusInfo.error("endTime must be greater than startTime", BizCode.PARAM_ERROR),
        )

    if endTime - startTime > MAX_TIME_RANGE_MS:
        return ListSessionsResponse(
            status=StatusInfo.error("Time range cannot exceed 30 days", BizCode.PARAM_ERROR),
        )

    email = current_user.mail
    start_dt = timestamp_ms_to_utc(startTime)
    end_dt = timestamp_ms_to_utc(endTime)

    try:
        store = ChatHistoryStore()
        results = await store.list_sessions(
            user_id=email,
            start_time=start_dt,
            end_time=end_dt,
            source=_expand_main_menu_source(source),
        )

        sessions = [SessionSummary(**item) for item in results]

        return ListSessionsResponse(
            status=StatusInfo.success(),
            body=ListSessionsBody(data=sessions),
        )
    except Exception as e:
        logger.error("Failed to list sessions: %s", e, exc_info=True)
        return ListSessionsResponse(
            status=StatusInfo.error(str(e)),
        )


@router.get("/alert-discuss/history", response_model=SessionDetailResponse)
async def get_alert_discuss_history(
    ticketId: str = Query(..., description="Ticket ID"),
    current_user: CurrentUser = Depends(get_current_user),
) -> SessionDetailResponse:
    """Query conversation history for alert_discuss: request_logs filtered by user_id, ticketId, source=alert_discuss."""
    email = current_user.mail
    logger.info("get_alert_discuss_history called: email=%s, ticketId=%s", email, ticketId)

    try:
        store = ChatHistoryStore()
        logs = await store.get_alert_discuss_messages(user_id=email, ticket_id=ticketId)
        messages = ChatMessage.from_log_list(logs)
        session_id = _extract_discuss_session_id(logs)
        return SessionDetailResponse(
            status=StatusInfo.success(),
            body=SessionDetailBody(sessionId=session_id, messages=messages),
        )
    except Exception as e:
        logger.error("Failed to get alert_discuss history: %s", e, exc_info=True)
        return SessionDetailResponse(
            status=StatusInfo.error(str(e)),
        )


@router.get("/inspection-discuss/history", response_model=SessionDetailResponse)
async def get_inspection_discuss_history(
    ticketId: str = Query(..., description="Inspection task ID (stored as ticket_id)"),
    current_user: CurrentUser = Depends(get_current_user),
) -> SessionDetailResponse:
    """Query conversation history for inspection_discuss."""
    email = current_user.mail
    logger.info("get_inspection_discuss_history called: email=%s, ticketId=%s", email, ticketId)

    try:
        store = ChatHistoryStore()
        logs = await store.get_inspection_discuss_messages(user_id=email, ticket_id=ticketId)
        messages = ChatMessage.from_log_list(logs)
        session_id = _extract_discuss_session_id(logs)
        return SessionDetailResponse(
            status=StatusInfo.success(),
            body=SessionDetailBody(sessionId=session_id, messages=messages),
        )
    except Exception as e:
        logger.error("Failed to get inspection_discuss history: %s", e, exc_info=True)
        return SessionDetailResponse(
            status=StatusInfo.error(str(e)),
        )


@router.get("/quality-risk-discuss/history", response_model=SessionDetailResponse)
async def get_quality_risk_discuss_history(
    ticketId: str = Query(..., description="Quality risk scan ticket ID"),
    current_user: CurrentUser = Depends(get_current_user),
) -> SessionDetailResponse:
    """Query conversation history for quality_risk_discuss."""
    email = current_user.mail
    logger.info("get_quality_risk_discuss_history called: email=%s, ticketId=%s", email, ticketId)

    try:
        store = ChatHistoryStore()
        logs = await store.get_quality_risk_discuss_messages(user_id=email, ticket_id=ticketId)
        messages = ChatMessage.from_log_list(logs)
        session_id = _extract_discuss_session_id(logs)
        return SessionDetailResponse(
            status=StatusInfo.success(),
            body=SessionDetailBody(sessionId=session_id, messages=messages),
        )
    except Exception as e:
        logger.error("Failed to get quality_risk_discuss history: %s", e, exc_info=True)
        return SessionDetailResponse(
            status=StatusInfo.error(str(e)),
        )


@router.get("/session/detail", response_model=SessionDetailResponse)
async def get_session_detail(
    sessionId: str = Query(..., description="Session ID"),
    source: str = Query("chat_send", description="Message source filter"),
) -> SessionDetailResponse:
    """Query full conversation messages for a specific session."""
    logger.info("get_session_detail called: sessionId=%s, source=%s", sessionId, source)

    try:
        store = ChatHistoryStore()
        logs = await store.get_session_messages(sessionId, source=_expand_main_menu_source(source))

        messages = ChatMessage.from_log_list(logs)

        return SessionDetailResponse(
            status=StatusInfo.success(),
            body=SessionDetailBody(sessionId=sessionId, messages=messages),
        )
    except Exception as e:
        logger.error("Failed to get session detail: %s", e, exc_info=True)
        return SessionDetailResponse(
            status=StatusInfo.error(str(e)),
        )


@router.get("/session/pendingTrace", response_model=PendingTraceResponse)
async def get_pending_trace(
    traceId: str = Query(..., description="Trace ID returned by /send"),
) -> PendingTraceResponse:
    """Query a specific trace's real-time progress and final answer.

    Data flow:
    1. Try Redis first — returns real-time stream (content, tool events, done flag).
    2. If Redis says done, or Redis is unavailable, fall back to MongoDB for
       the persisted answer.

    The frontend polls this endpoint to:
    - display tool call progress and partial content while ``answered=false``
    - switch to the full detail view once ``answered=true``
    """
    logger.debug("get_pending_trace called: traceId=%s", traceId)

    try:
        # --- 1. Check MongoDB first ---
        history_store = ChatHistoryStore()
        doc = await history_store.get_trace_by_id(traceId)

        mongo_answer = doc.get("answer", "") if doc else ""

        # --- 2. Already answered → return directly, skip Redis ---
        if doc and mongo_answer:
            trace = PendingTraceInfo(
                traceId=doc.get("trace_id", ""),
                query=doc.get("query", ""),
                answer=mongo_answer,
                answered=True,
                timestamp=doc.get("timestamp"),
            )
            return PendingTraceResponse(
                status=StatusInfo.success(),
                body=PendingTraceBody(traceId=traceId, trace=trace),
            )

        # --- 3. Not yet answered → read real-time stream from Redis ---
        stream_store = ChatStreamStore()
        snapshot = await stream_store.get_snapshot(traceId)

        stream_events: list[StreamEvent] = []
        stream_done: bool = False

        if snapshot is not None:
            stream_done = snapshot.done
            stream_events = [StreamEvent(**e) for e in snapshot.events]

        if doc is None:
            # trace_id not yet in MongoDB (race: /send just returned but
            # log_request hasn't committed yet).  Return stream-only data
            # if we have any, otherwise return trace=None.
            if snapshot is not None:
                trace = PendingTraceInfo(
                    traceId=traceId,
                    answered=stream_done,
                    events=stream_events,
                )
                return PendingTraceResponse(
                    status=StatusInfo.success(),
                    body=PendingTraceBody(traceId=traceId, trace=trace),
                )
            return PendingTraceResponse(
                status=StatusInfo.success(),
                body=PendingTraceBody(traceId=traceId, trace=None),
            )

        # --- 4. MongoDB doc exists but no answer yet — merge with Redis ---
        trace = PendingTraceInfo(
            traceId=doc.get("trace_id", ""),
            query=doc.get("query", ""),
            answer=None,
            answered=stream_done,
            timestamp=doc.get("timestamp"),
            events=stream_events,
        )

        return PendingTraceResponse(
            status=StatusInfo.success(),
            body=PendingTraceBody(traceId=traceId, trace=trace),
        )
    except Exception as e:
        logger.error("Failed to get pending trace: %s", e, exc_info=True)
        return PendingTraceResponse(
            status=StatusInfo.error(str(e)),
        )


@router.post("/sessions/delete", response_model=DeleteSessionsResponse)
async def delete_sessions(
    req: DeleteSessionsRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> DeleteSessionsResponse:
    """Soft-delete one or more chat sessions.

    Marks the given session IDs as deleted for the user; they will no longer
    appear in the session list but the underlying data is preserved.
    """
    if not req.sessionIds:
        return DeleteSessionsResponse(
            status=StatusInfo.error("sessionIds is required", BizCode.PARAM_ERROR),
        )

    email = current_user.mail
    logger.info(
        "delete_sessions called: email=%s, count=%d, ids=%s",
        email,
        len(req.sessionIds),
        req.sessionIds[:5],
    )

    try:
        store = ChatHistoryStore()
        deleted = await store.delete_sessions(
            user_id=email,
            session_ids=req.sessionIds,
            source=_expand_main_menu_source(req.source),
        )

        return DeleteSessionsResponse(
            status=StatusInfo.success(),
            body=DeleteSessionsBody(deletedCount=deleted),
        )
    except Exception as e:
        logger.error("Failed to delete sessions: %s", e, exc_info=True)
        return DeleteSessionsResponse(
            status=StatusInfo.error(str(e)),
        )
