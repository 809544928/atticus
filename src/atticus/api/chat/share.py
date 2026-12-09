"""API routes for conversation sharing (create, view, fork)."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.chat_history_store import ChatHistoryStore
from atticus.infra.checkpointing import copy_checkpoint_to_thread
from atticus.infra.database import RequestLogStore
from atticus.infra.oss_storage import refresh_presigned_urls
from atticus.infra.share_store import ShareStore
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.timezone import now_utc
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.share_schemas import (
    CreateShareBody,
    CreateShareRequest,
    CreateShareResponse,
    ForkShareBody,
    ForkShareResponse,
    GetShareBody,
    GetShareResponse,
    ShareInfo,
    ShareMessageSnapshot,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/chat", tags=["share"])


def _extract_title(messages: list[dict[str, Any]], max_len: int = 50) -> str:
    """Take the first user message content as the share title."""
    for msg in messages:
        if msg.get("role") == "user":
            content = (msg.get("content") or "").strip()
            if content:
                return content[:max_len] + ("…" if len(content) > max_len else "")
    return "分享的对话"


def _logs_to_snapshot(logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert request_log documents to snapshot message dicts."""
    messages: list[dict[str, Any]] = []
    for log in logs:
        query = log.get("query", "")
        image_urls = log.get("image_urls") or None
        if query or image_urls:
            msg: dict[str, Any] = {
                "role": "user",
                "content": query,
                "timestamp": log.get("timestamp"),
            }
            if image_urls:
                msg["image_urls"] = image_urls
            messages.append(msg)
        answer = log.get("answer")
        if answer:
            messages.append({
                "role": "assistant",
                "content": answer,
                "timestamp": log.get("updated_at"),
            })
    return messages


def _extract_session_id(logs: list[dict[str, Any]]) -> str:
    """Extract session_id from logs, skipping injected report context entries."""
    for log in logs:
        if log.get("_is_report_context"):
            continue
        sid = log.get("session_id") or ""
        if sid:
            return sid
    return ""


def _extract_agent_name(logs: list[dict[str, Any]]) -> str:
    """Extract agent_name from the first log that has one."""
    for log in logs:
        agent_name = log.get("agent_name") or ""
        if agent_name:
            return agent_name
    return ""


@router.post("/share", response_model=CreateShareResponse)
async def create_share(
    req: CreateShareRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> CreateShareResponse:
    """Create a share link for a conversation (snapshot at current moment)."""
    share_type = req.shareType
    email = current_user.mail
    name = current_user.name

    history_store = ChatHistoryStore()

    try:
        if share_type == "chat":
            if not req.sessionId:
                return CreateShareResponse(
                    status=StatusInfo.error("sessionId is required for chat share", BizCode.PARAM_ERROR),
                )
            # 主页面对话同时覆盖管理员模式（chat_send）和普通模式（open_chat）。
            logs = await history_store.get_session_messages(
                req.sessionId, source=["chat_send", "open_chat"]
            )
            session_id = req.sessionId
            ticket_id = None

        elif share_type == "alert_discuss":
            if not req.ticketId:
                return CreateShareResponse(
                    status=StatusInfo.error("ticketId is required for alert_discuss share", BizCode.PARAM_ERROR),
                )
            logs = await history_store.get_alert_discuss_messages(user_id=email, ticket_id=req.ticketId)
            session_id = _extract_session_id(logs)
            ticket_id = req.ticketId

        elif share_type == "inspection_discuss":
            if not req.ticketId:
                return CreateShareResponse(
                    status=StatusInfo.error("ticketId is required for inspection_discuss share", BizCode.PARAM_ERROR),
                )
            logs = await history_store.get_inspection_discuss_messages(user_id=email, ticket_id=req.ticketId)
            session_id = _extract_session_id(logs)
            ticket_id = req.ticketId

        elif share_type == "quality_risk_discuss":
            if not req.ticketId:
                return CreateShareResponse(
                    status=StatusInfo.error("ticketId is required for quality_risk_discuss share", BizCode.PARAM_ERROR),
                )
            logs = await history_store.get_quality_risk_discuss_messages(user_id=email, ticket_id=req.ticketId)
            session_id = _extract_session_id(logs)
            ticket_id = req.ticketId

        elif share_type in ("sop_harness", "inspection_harness", "agent_harness"):
            if not req.sessionId:
                return CreateShareResponse(
                    status=StatusInfo.error("sessionId is required for harness share", BizCode.PARAM_ERROR),
                )
            logs = await history_store.get_session_messages(req.sessionId, source=share_type)
            session_id = req.sessionId
            ticket_id = None
        else:
            return CreateShareResponse(
                status=StatusInfo.error(f"Unknown shareType: {share_type}", BizCode.PARAM_ERROR),
            )

        if not logs:
            return CreateShareResponse(
                status=StatusInfo.error("没有可分享的对话内容", BizCode.PARAM_ERROR),
            )

        snapshot = _logs_to_snapshot(logs)
        agent_name = _extract_agent_name(logs)
        title = _extract_title(snapshot)

        share_store = ShareStore()
        share_id = await share_store.create_share(
            share_type=share_type,
            messages=snapshot,
            session_id=session_id,
            agent_name=agent_name,
            created_by=email,
            created_by_name=name,
            title=title,
            ticket_id=ticket_id,
        )

        if not share_id:
            return CreateShareResponse(
                status=StatusInfo.error("创建分享失败", BizCode.INTERNAL_ERROR),
            )

        return CreateShareResponse(
            status=StatusInfo.success(),
            body=CreateShareBody(shareId=share_id),
        )

    except Exception as e:
        logger.error("Failed to create share: %s", e, exc_info=True)
        return CreateShareResponse(status=StatusInfo.error(str(e)))


@router.get("/share/{share_id}", response_model=GetShareResponse)
async def get_share(
    share_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> GetShareResponse:
    """View a shared conversation (requires login)."""
    try:
        share_store = ShareStore()
        doc = await share_store.get_share(share_id)

        if doc is None:
            return GetShareResponse(
                status=StatusInfo.error("分享链接不存在或已过期", BizCode.PARAM_ERROR),
            )

        info = ShareInfo(
            shareId=doc["share_id"],
            title=doc.get("title", ""),
            createdBy=doc.get("created_by", ""),
            createdByName=doc.get("created_by_name", ""),
            shareType=doc.get("share_type", ""),
            createdAt=doc.get("created_at"),
            expiresAt=doc.get("expires_at"),
            allowContinue=doc.get("allow_continue", True),
        )

        messages = [
            ShareMessageSnapshot(
                role=m.get("role", "user"),
                content=m.get("content", ""),
                timestamp=m.get("timestamp"),
                imageUrls=m.get("image_urls") or None,
            )
            for m in doc.get("messages", [])
        ]

        for msg in messages:
            if msg.imageUrls:
                msg.imageUrls = refresh_presigned_urls(msg.imageUrls)

        return GetShareResponse(
            status=StatusInfo.success(),
            body=GetShareBody(shareInfo=info, messages=messages),
        )

    except Exception as e:
        logger.error("Failed to get share %s: %s", share_id, e, exc_info=True)
        return GetShareResponse(status=StatusInfo.error(str(e)))


@router.post("/share/{share_id}/fork", response_model=ForkShareResponse)
async def fork_share(
    share_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> ForkShareResponse:
    """Fork a shared conversation: copy checkpoint + snapshot messages into a new session."""
    email = current_user.mail

    try:
        share_store = ShareStore()
        doc = await share_store.get_share(share_id)

        if doc is None:
            return ForkShareResponse(
                status=StatusInfo.error("分享链接不存在或已过期", BizCode.PARAM_ERROR),
            )

        if not doc.get("allow_continue", True):
            return ForkShareResponse(
                status=StatusInfo.error("该分享不允许继续对话", BizCode.PARAM_ERROR),
            )

        source_session_id = doc.get("session_id", "")
        agent_name = doc.get("agent_name", "")
        share_title = doc.get("title", "")
        snapshot_messages = doc.get("messages", [])
        original_user_id = doc.get("created_by", "")
        original_user_name = doc.get("created_by_name", "")

        new_session_id = generate_session_id()

        # Copy LangGraph checkpoint from the original session
        if source_session_id:
            await asyncio.to_thread(copy_checkpoint_to_thread, source_session_id, new_session_id)

        # Write snapshot messages into request_logs as forked records
        log_store = RequestLogStore()
        forked_from = {
            "share_id": share_id,
            "original_user_id": original_user_id,
            "original_user_name": original_user_name,
        }

        is_first = True
        i = 0
        while i < len(snapshot_messages):
            msg = snapshot_messages[i]

            meta: dict[str, Any] = {"forked_from": forked_from}
            if is_first and share_title:
                meta["forked_title"] = share_title

            if msg.get("role") == "user":
                query = msg.get("content", "")
                image_urls = msg.get("image_urls") or None
                answer = ""
                if i + 1 < len(snapshot_messages) and snapshot_messages[i + 1].get("role") == "assistant":
                    answer = snapshot_messages[i + 1].get("content", "")
                    i += 2
                else:
                    i += 1

                trace_id = generate_trace_id()
                await log_store.log_request(
                    trace_id=trace_id,
                    query=query,
                    agent_name=agent_name,
                    user_id=email,
                    session_id=new_session_id,
                    source="chat_send",
                    metadata=meta,
                    answer=answer,
                    image_urls=image_urls,
                )
                is_first = False
            elif msg.get("role") == "assistant" and msg.get("content"):
                trace_id = generate_trace_id()
                await log_store.log_request(
                    trace_id=trace_id,
                    query="",
                    agent_name=agent_name,
                    user_id=email,
                    session_id=new_session_id,
                    source="chat_send",
                    metadata=meta,
                    answer=msg.get("content", ""),
                )
                is_first = False
                i += 1
            else:
                i += 1

        logger.info(
            "Share forked: share_id=%s, new_session=%s, by=%s",
            share_id, new_session_id, email,
        )

        return ForkShareResponse(
            status=StatusInfo.success(),
            body=ForkShareBody(
                sessionId=new_session_id,
                agentName=agent_name,
            ),
        )

    except Exception as e:
        logger.error("Failed to fork share %s: %s", share_id, e, exc_info=True)
        return ForkShareResponse(status=StatusInfo.error(str(e)))
