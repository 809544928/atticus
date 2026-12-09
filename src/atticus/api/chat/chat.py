"""API routes for chat operations (send message, etc.)."""

import asyncio
import base64
import logging
import mimetypes
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Request, UploadFile

from atticus.agents.routing.static_router import get_agent_for_request, list_agent_options
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT
from atticus.infra.agent_risk_control import (
    check_agent_disabled,
    check_user_frozen,
)
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.chat_stream_store import ChatStreamStore
from atticus.infra.checkpointing import copy_checkpoint_to_thread
from atticus.infra.config import dynamic_settings, get_config_value
from atticus.infra.conversation_lock import release_send_lock, send_lock_key, try_acquire_send_lock
from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import PRIORITY_CHAT, get_task_pool
from atticus.infra.oss_storage import upload_image_to_oss
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.infra.trace_lifecycle import (
    unregister_trace as lifecycle_unregister,
)
from atticus.models.chat_schemas import (
    ListAgentsBody,
    ListAgentsResponse,
    SendMessageBody,
    SendMessageRequest,
    SendMessageResponse,
    SendSyncMessageBody,
    SendSyncMessageResponse,
)
from atticus.models.common_schemas import BizCode, StatusInfo

logger = logging.getLogger(__name__)


def _get_admin_mode_user_ids() -> list[str]:
    """Return employee numbers allowed to use 管理员模式 (POST /send from chat console)."""
    import json

    raw = get_config_value("admin_mode_users", "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


def build_extra_context_for_log_source(
    *,
    log_source: str,
    req: SendMessageRequest,
    request: Request,
) -> dict[str, Any]:
    """Assemble the context dict propagated into the agent graph.

    Each harness source has its own keys; unrelated sources return an
    empty dict. The dict is later attached to the LangGraph ``context``
    so coordinator_base.py can branch on ``ctx['source']``.
    """
    if log_source == "sop_harness":
        sop_ctx: dict[str, Any] = {}
        if req.sopLink:
            sop_ctx["sop_link"] = req.sopLink.strip()
        if req.fromScene:
            sop_ctx["from_scene"] = req.fromScene.strip()
        return sop_ctx
    if log_source == "inspection_harness":
        ins_ctx: dict[str, Any] = {}
        if req.fromScene:
            ins_ctx["from_scene"] = req.fromScene.strip()
        if req.inspectionInstruction:
            ins_ctx["inspection_instruction"] = req.inspectionInstruction.strip()
        return ins_ctx
    if log_source == "agent_harness":
        agent_harness_ctx: dict[str, Any] = {}
        if req.agentHarnessMode:
            agent_harness_ctx["agent_harness_mode"] = req.agentHarnessMode
        if req.agentSnapshot is not None:
            agent_harness_ctx["agent_snapshot"] = req.agentSnapshot
        if req.agentTargetField:
            agent_harness_ctx["agent_target_field"] = req.agentTargetField.strip()
        upstream_cookie = (
            request.headers.get("X-Prod-Admin-Cookie") or request.headers.get("cookie") or ""
        ).strip()
        if upstream_cookie:
            agent_harness_ctx["upstream_cookie"] = upstream_cookie
        return agent_harness_ctx
    if log_source == "experiment_harness":
        eh_ctx: dict[str, Any] = {}
        if req.experimentHarnessMode:
            eh_ctx["experiment_harness_mode"] = req.experimentHarnessMode
        if req.experimentSnapshot is not None:
            eh_ctx["experiment_snapshot"] = req.experimentSnapshot
        upstream_cookie = (
            request.headers.get("X-Prod-Admin-Cookie") or request.headers.get("cookie") or ""
        ).strip()
        if upstream_cookie:
            eh_ctx["upstream_cookie"] = upstream_cookie
        return eh_ctx
    return {}


def _resolve_chat_model(source: str) -> str | None:
    """Resolve model name from chat_model_routing by source.

    Returns an llm_model_config key, or None if unmatched.
    """
    import json

    raw = getattr(dynamic_settings, "chat_model_routing", None)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        mapping = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("chat_model_routing JSON parse error, skipping")
        return None
    if not isinstance(mapping, dict):
        return None
    val = mapping.get(source)
    if isinstance(val, str) and val.strip():
        return val.strip()
    val = mapping.get("default")
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


router = APIRouter(prefix="/atticus/chat", tags=["chat"])

_ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB


@router.post("/upload-image")
async def upload_image(
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Upload a chat image to Aliyun OSS and return a presigned access URL.

    Accepts jpg/jpeg/png/gif/webp, max 10 MB.
    """
    mime_type = file.content_type or mimetypes.guess_type(file.filename or "")[0] or ""
    if mime_type not in _ALLOWED_MIME_TYPES:
        return {
            "status": StatusInfo.error(
                f"不支持的文件类型 {mime_type}，仅支持 jpg/png/gif/webp"
            ).model_dump()
        }

    content = await file.read()
    if len(content) > _MAX_FILE_SIZE:
        return {"status": StatusInfo.error("文件大小超过 10 MB 限制").model_dump()}

    oss_url = upload_image_to_oss(content, mime_type)
    if not oss_url:
        return {"status": StatusInfo.error("图片上传失败，请检查 OSS 配置").model_dump()}

    logger.info("Image uploaded to OSS (%d KB)", len(content) // 1024)
    return {"status": StatusInfo.success().model_dump(), "body": {"imageUrl": oss_url}}


@router.get("/agents", response_model=ListAgentsResponse)
async def list_agents() -> ListAgentsResponse:
    """Return the list of logical agent options for the console (from agent_config)."""
    raw_options = await list_agent_options()

    return ListAgentsResponse(
        status=StatusInfo.success(),
        body=ListAgentsBody(data=raw_options),
    )


async def _process_in_background(
    *,
    trace_id: str,
    query: str,
    agent_name: str,
    user_id: str,
    session_id: str,
    ticket_id: str | None = None,
    source: str | None = None,
    task_id: str | None = None,
    send_lock_key_arg: str | None = None,
    image_urls: list[str] | None = None,
    model_name: str | None = None,
    extra_context: dict | None = None,
) -> None:
    """Stream the chosen agent (by agent_name), push events to Redis, and persist the final answer.

    Uses agent.stream() so every tool_start / tool_end / message event
    is written to Redis in real-time.  The frontend polls /pendingTrace to
    read these events progressively.
    """
    completed = False
    try:
        await _process_in_background_impl(
            trace_id=trace_id,
            query=query,
            agent_name=agent_name,
            user_id=user_id,
            session_id=session_id,
            ticket_id=ticket_id,
            source=source,
            task_id=task_id,
            image_urls=image_urls,
            model_name=model_name,
            extra_context=extra_context,
        )
        completed = True
    except Exception:
        raise
    finally:
        logger.info(
            "chat background finally block (trace_id=%s, completed=%s)", trace_id, completed
        )
        if completed:
            await lifecycle_unregister(trace_id)
            from atticus.agents.core.backend import cleanup_session_artifacts

            cleanup_session_artifacts(session_id)
        if send_lock_key_arg:
            await release_send_lock(send_lock_key_arg)


async def _resolve_image_urls(image_urls: list[str] | None) -> list[str] | None:
    """Download images from OSS presigned URLs and convert to base64 data URIs.

    Some LLM providers (e.g. Bedrock Converse) require inline base64 images
    rather than URL references, so we pre-fetch here.
    """
    if not image_urls:
        return None

    resolved: list[str] = []
    async with httpx.AsyncClient(timeout=30) as client:
        for url in image_urls:
            if url.startswith("data:"):
                resolved.append(url)
                continue
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "image/png").split(";")[0].strip()
                b64 = base64.b64encode(resp.content).decode("ascii")
                resolved.append(f"data:{content_type};base64,{b64}")
                logger.info(
                    "Resolved image URL to base64 data URI (%d KB)", len(resp.content) // 1024
                )
            except Exception:
                logger.warning(
                    "Failed to download image from %s, using original URL", url, exc_info=True
                )
                resolved.append(url)
    return resolved


async def _process_in_background_impl(
    *,
    trace_id: str,
    query: str,
    agent_name: str,
    user_id: str,
    session_id: str,
    ticket_id: str | None = None,
    source: str | None = None,
    task_id: str | None = None,
    image_urls: list[str] | None = None,
    model_name: str | None = None,
    extra_context: dict | None = None,
) -> None:
    stream_store = ChatStreamStore()
    final_content = ""
    accumulated_content = ""  # token-level accumulation (for MongoDB only)

    context: dict = {
        "session_id": session_id,
        "trace_id": trace_id,
        "user_id": user_id,
    }
    if ticket_id:
        context["ticket_id"] = ticket_id
    if source:
        context["source"] = source
    if task_id:
        context["task_id"] = task_id
    if extra_context:
        context.update(extra_context)

    if "_session_artifacts_dir" not in context:
        import os

        from atticus.agents.core.backend import _get_artifacts_dir

        context["_session_artifacts_dir"] = os.path.join(_get_artifacts_dir(), session_id)

    async def _handle_blocked(message: str, *, reason: str) -> None:
        """Persist blocked answer and finish the stream."""
        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=message)
        await stream_store.push_event(trace_id, {"type": "message", "content": message})
        await stream_store.mark_done(trace_id)
        logger.info("chat: blocked by risk control (%s, trace_id=%s)", reason, trace_id)

    try:
        # Risk-control: check if user is frozen or agent is disabled before executing.
        blocked_user, freeze_msg = await check_user_frozen(user_id)
        if blocked_user:
            await _handle_blocked(freeze_msg, reason=f"user_frozen user_id={user_id}")
            return

        blocked_agent, agent_id, blocked_msg = await check_agent_disabled(agent_name)
        if blocked_agent:
            await _handle_blocked(blocked_msg, reason=f"agent_disabled agent_id={agent_id}")
            return

        resolved_image_urls = await _resolve_image_urls(image_urls)
        agent, effective_name = await get_agent_for_request(agent_name, source=source)
        async for event in agent.stream(
            query=query,
            agent_name=effective_name or None,
            context=context,
            user_id=user_id,
            session_id=session_id,
            trace_id=trace_id,
            image_urls=resolved_image_urls,
            model_name=model_name,
        ):
            event_type = event.get("type")

            if event_type in ("tool_start", "tool_end", "subagent_start", "subagent_end"):
                # Push tool/subagent lifecycle events to Redis
                await stream_store.push_event(trace_id, event)

            elif event_type == "content_delta":
                # Accumulate token chunks locally (NOT written to Redis;
                # the frontend only displays events during streaming)
                delta = event.get("content", "")
                if delta:
                    if isinstance(delta, list):
                        parts = []
                        for item in delta:
                            if isinstance(item, str):
                                parts.append(item)
                            elif isinstance(item, dict) and "text" in item:
                                parts.append(item["text"])
                        delta = "".join(parts)
                    accumulated_content += delta

            elif event_type == "message":
                # Final complete answer
                content = event.get("content", "")
                if content:
                    if isinstance(content, list):
                        parts = []
                        for item in content:
                            if isinstance(item, str):
                                parts.append(item)
                            elif isinstance(item, dict) and "text" in item:
                                parts.append(item["text"])
                        final_content = "".join(parts)
                    else:
                        final_content = content

        # Use accumulated content as fallback if no message event was yielded
        if not final_content:
            final_content = accumulated_content or "No response generated"
            logger.warning(
                "chat: final_content fallback used (trace_id=%s, has_accumulated=%s, result=%s)",
                trace_id,
                bool(accumulated_content),
                "accumulated" if accumulated_content else "no_response",
            )

        # Persist final answer to MongoDB FIRST — the frontend calls
        # fetchSessionDetail as soon as it sees done=true, so MongoDB
        # must already have the answer at that point.
        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=final_content)

        # Now mark stream as done in Redis (triggers frontend reload)
        await stream_store.mark_done(trace_id)
        logger.info("Background processing done (trace_id=%s)", trace_id)

    except Exception:
        logger.error("Background agent processing failed (trace_id=%s)", trace_id, exc_info=True)
        error_msg = "抱歉，处理过程中出现错误，请稍后重试。"
        # Surface the error through Redis (done flag) and MongoDB (answer)
        try:
            await stream_store.mark_done(trace_id)
        except Exception:
            logger.debug("Failed to mark done in Redis (trace_id=%s)", trace_id, exc_info=True)
        try:
            store = RequestLogStore()
            await store.update_answer(trace_id=trace_id, answer=error_msg)
        except Exception:
            logger.error("Failed to persist error answer (trace_id=%s)", trace_id, exc_info=True)


@router.post("/send", response_model=SendMessageResponse)
async def send_message(
    req: SendMessageRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
) -> SendMessageResponse:
    """Accept a user message, log it, and kick off agent processing in the background.

    Returns immediately with traceId + sessionId so the frontend can
    poll /session/pendingTrace for the result.
    """
    # --- Param validation ---
    has_question = bool((req.question or "").strip())
    has_images = bool(req.imageUrls)
    if not has_question and not has_images:
        return SendMessageResponse(
            status=StatusInfo.error("question 或图片至少填写一项", BizCode.PARAM_ERROR),
        )

    # --- Allocate IDs & basic routing info ---
    raw_source = (req.source or "").strip().lower()

    is_alert_discuss = raw_source == "alert_discuss" and (req.ticketId or "").strip()
    is_inspection_discuss = raw_source == "inspection_discuss" and (req.ticketId or "").strip()
    is_quality_risk_discuss = raw_source == "quality_risk_discuss" and (req.ticketId or "").strip()

    if is_alert_discuss:
        log_source = "alert_discuss"
        ticket_id = req.ticketId.strip()
    elif is_inspection_discuss:
        log_source = "inspection_discuss"
        ticket_id = req.ticketId.strip()
    elif is_quality_risk_discuss:
        log_source = "quality_risk_discuss"
        ticket_id = req.ticketId.strip()
    elif raw_source == "inspection_harness":
        log_source = "inspection_harness"
        ticket_id = None
    elif raw_source == "sop_harness":
        log_source = "sop_harness"
        ticket_id = None
    elif raw_source == "agent_harness":
        log_source = "agent_harness"
        ticket_id = None
    elif raw_source == "experiment_harness":
        log_source = "experiment_harness"
        ticket_id = None
    else:
        log_source = "chat_send"
        ticket_id = None

    # 兼容仅传 source=sop_harness 但 harnessMode=inspection 的旧调用
    if getattr(req, "harnessMode", None) == "inspection" and log_source == "sop_harness":
        log_source = "inspection_harness"

    # --- 管理员模式鉴权 ---
    # 主页面（console）发起的对话 source=chat_send，需要工号在 admin_mode_users 白名单内。
    # 其他场景（alert_discuss / sop_harness 等）由各自页面的权限管控，不受此处影响。
    if log_source == "chat_send":
        allowed_ids = _get_admin_mode_user_ids()
        employee_number = str(getattr(current_user, "employee_number", "") or "").strip()
        if not employee_number or employee_number not in {str(x).strip() for x in allowed_ids}:
            logger.warning(
                "Reject /send: user %s (employee=%r) not in admin_mode_users",
                current_user.mail,
                employee_number,
            )
            return SendMessageResponse(
                status=StatusInfo.error(
                    "当前账号无权使用管理员模式，请使用普通对话入口",
                    BizCode.PERMISSION_DENIED,
                ),
            )

    trace_id = generate_trace_id()

    initial_report_id: str | None = None
    needs_session_inherit = (
        is_alert_discuss or is_inspection_discuss or is_quality_risk_discuss
    ) and not (req.sessionId or "").strip()
    if needs_session_inherit:
        from atticus.infra.report_store import ReportStore

        report_type = (
            ["inspection"]
            if is_inspection_discuss
            else ["quality_risk"]
            if is_quality_risk_discuss
            else ["alert_report"]
        )
        report = await ReportStore().get_latest_report(ticket_id, report_type=report_type)
        inherit_from = (report.get("session_id") or "").strip() if report else ""
        initial_report_id = (report.get("report_id") or "").strip() if report else None
        session_id = generate_session_id()
        if inherit_from:
            await asyncio.to_thread(copy_checkpoint_to_thread, inherit_from, session_id)
    else:
        session_id = req.sessionId if req.sessionId else generate_session_id()
    agent_name = (req.agentName or AGENT_NAME_DEFAULT).strip() or AGENT_NAME_DEFAULT
    question = (req.question or "").strip()

    # --- 对话进行中锁：上次未完成不允许发起下次 ---
    lock_key = send_lock_key(current_user.mail, session_id)
    acquired = await try_acquire_send_lock(lock_key, trace_id)
    if not acquired:
        return SendMessageResponse(
            status=StatusInfo.error("请等待当前对话完成后再发送", BizCode.CONVERSATION_IN_PROGRESS),
        )

    acquired, _count, _limit = await lifecycle_register(
        trace_id,
        agent_name,
        source=log_source,
        enforce_limit=True,
    )
    if not acquired:
        await release_send_lock(lock_key)
        return SendMessageResponse(
            status=StatusInfo.error("当前 agent 并发已达上限，请稍后再试", BizCode.RATE_LIMITED),
        )

    image_urls = req.imageUrls or None
    model_name = (req.model or "").strip() or None
    if not model_name:
        model_name = _resolve_chat_model(log_source)

    extra_context = (
        build_extra_context_for_log_source(
            log_source=log_source,
            req=req,
            request=request,
        )
        or None
    )

    request_log_store = RequestLogStore()
    log_metadata: dict = {}
    if model_name:
        log_metadata["model"] = model_name
    if initial_report_id:
        log_metadata["initial_report_id"] = initial_report_id
    await request_log_store.log_request(
        trace_id=trace_id,
        query=question,
        agent_name=agent_name,
        user_id=current_user.mail,
        session_id=session_id,
        ticket_id=ticket_id,
        source=log_source,
        image_urls=image_urls,
        metadata=log_metadata or None,
    )
    await get_task_pool().submit(
        trace_id=trace_id,
        coro_factory=lambda: _process_in_background(
            trace_id=trace_id,
            query=question,
            agent_name=agent_name,
            user_id=current_user.mail,
            session_id=session_id,
            ticket_id=ticket_id,
            source=log_source,
            send_lock_key_arg=lock_key,
            image_urls=image_urls,
            model_name=model_name,
            extra_context=extra_context,
        ),
        priority=PRIORITY_CHAT,
    )

    # --- Return immediately ---
    return SendMessageResponse(
        status=StatusInfo.success(),
        body=SendMessageBody(traceId=trace_id, sessionId=session_id),
    )


def _answer_from_run_result(result: dict) -> str:
    """Extract assistant answer text from graph.ainvoke() state (messages)."""
    messages = result.get("messages") or []
    if not messages:
        return ""
    last = messages[-1]
    content = getattr(last, "content", None)
    if content is None and isinstance(last, dict):
        content = last.get("content", "")
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, dict) and "text" in c:
                parts.append(c["text"])
        return "".join(parts)
    return str(content) if content else ""


@router.post("/send-sync", response_model=SendSyncMessageResponse)
async def send_message_sync(
    req: SendMessageRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> SendSyncMessageResponse:
    """Test endpoint: run agent in non-streaming mode (agent.run()) and return the final answer.

    Uses the same request body as /send but waits for completion and returns the answer
    in the response. Useful when the gateway does not support streaming.
    """
    if not (req.question or "").strip():
        return SendSyncMessageResponse(
            status=StatusInfo.error("question is required", BizCode.PARAM_ERROR),
        )

    session_id = req.sessionId if req.sessionId else generate_session_id()
    trace_id = generate_trace_id()
    context: dict = {
        "session_id": session_id,
        "trace_id": trace_id,
        "user_id": current_user.mail,
    }
    import os

    from atticus.agents.core.backend import _get_artifacts_dir

    context["_session_artifacts_dir"] = os.path.join(_get_artifacts_dir(), session_id)

    agent_name = (req.agentName or AGENT_NAME_DEFAULT).strip() or AGENT_NAME_DEFAULT
    query = (req.question or "").strip()
    sync_image_urls = await _resolve_image_urls(req.imageUrls or None)
    model_name = (req.model or "").strip() or None
    if not model_name:
        model_name = _resolve_chat_model("chat_send")
    sync_source = (req.source or "").strip().lower() or None
    try:
        agent, effective_name = await get_agent_for_request(agent_name, source=sync_source)
        result = await agent.run(
            query=query,
            agent_name=effective_name or None,
            context=context,
            user_id=current_user.mail,
            session_id=session_id,
            trace_id=trace_id,
            image_urls=sync_image_urls,
            model_name=model_name,
        )
        answer = _answer_from_run_result(result)
        if not answer:
            answer = "No response generated"
        return SendSyncMessageResponse(
            status=StatusInfo.success(),
            body=SendSyncMessageBody(
                traceId=trace_id,
                sessionId=session_id,
                answer=answer,
            ),
        )
    except Exception as e:
        logger.exception("send_message_sync failed (trace_id=%s)", trace_id)
        return SendSyncMessageResponse(
            status=StatusInfo.error(str(e), BizCode.INTERNAL_ERROR),
            body=SendSyncMessageBody(traceId=trace_id, sessionId=session_id, answer=""),
        )
