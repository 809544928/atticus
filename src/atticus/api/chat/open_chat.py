"""API routes for the main-menu open chat endpoint.

POST /atticus/chat/open-send 是主菜单对话与对外业务方共用的开放式对话入口：

- 请求体（``OpenChatRequest``）只暴露 ``question`` / ``sessionId`` / ``agentName`` /
  ``imageUrls``；显式不接受 ``source`` / ``ticketId`` / ``harnessMode`` /
  ``inspectionInstruction`` / ``sopLink`` / ``model``——业务方无法通过传参把请求路由
  到其他 endpoint。
- 路由固定走 ``chat_router.get_chat_agent_for_request``，恒定使用 ``ChatAgent``。
- ``source`` 写死 ``"open_chat"``；模型名走 ``_resolve_chat_model("open_chat")``。
- 锁、trace heartbeat、``RequestLogStore``、``ChatStreamStore`` 与老接口完全一致，
  调用方继续轮询 ``GET /atticus/chat/session/pendingTrace``。

后台处理拆为四层，其中「异步 fire-and-forget」这一层是本模块对外开放的**共享
骨架**，``service_chat.py``（rag 企微机器人等 service-token 入口）直接复用：

- ``_run_open_chat_core``：纯核心流程（风控 → stream → Mongo/Redis 落库），
  不释放锁/心跳、不抛异常（所有 ``Exception`` 内部捕获并转 ``internal_error``）；
  返回 ``OpenChatCoreResult`` 给上层决策。
- ``_process_chat_in_background``：**参数化 source** 的 fire-and-forget wrapper，
  ``/open-send`` 与 ``/service-send`` 共用；丢弃返回值，仅负责锁/心跳释放。
- ``_submit_open_chat_send``：**公共提交骨架**，把「生成 trace/session_id → 加发送
  锁 → lifecycle_register → RequestLogStore.log_request → task_pool.submit → 返回
  SendMessageResponse」这条流水抽成公共入口，让 ``/open-send`` 与 ``/service-send``
  共享。endpoint 只保留各自特有的鉴权、参数校验、log metadata 组装。
- ``_run_open_chat_sync``：``/open-send-mcp`` 同步 wrapper，返回 ``CoreResult`` 给
  MCP endpoint 决定 ``blockedReason``，同样负责锁/心跳释放。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from atticus.agents.routing.chat_router import get_chat_agent_for_request
from atticus.api.chat.chat import _resolve_chat_model, _resolve_image_urls
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT
from atticus.infra.agent_risk_control import (
    check_agent_disabled,
    check_user_frozen,
)
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.chat_stream_store import ChatStreamStore
from atticus.infra.conversation_lock import (
    release_send_lock,
    send_lock_key,
    try_acquire_send_lock,
)
from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import PRIORITY_CHAT, get_task_pool
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.infra.trace_lifecycle import (
    unregister_trace as lifecycle_unregister,
)
from atticus.models.chat_schemas import SendMessageBody, SendMessageResponse
from atticus.models.common_schemas import BizCode, StatusInfo

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/atticus/chat", tags=["chat-open"])


_OPEN_CHAT_SOURCE = "open_chat"


# blocked_reason 字符串常量；与 BlockedReason schema 一致，但 core 本身不依赖
# schema 层，避免循环引用。
_BLOCKED_USER_FROZEN = "user_frozen"
_BLOCKED_AGENT_DISABLED = "agent_disabled"
_BLOCKED_INTERNAL_ERROR = "internal_error"


@dataclass
class OpenChatCoreResult:
    """``_run_open_chat_core`` 的返回结果。

    - ``final_content``：写入 Mongo 的最终文本；风控/异常路径下为人话兜底文案。
    - ``blocked_reason``：``None`` 表示正常出答案；其它枚举对应风控/异常分支，
      由上层 wrapper 直接透传给 MCP 调用方。
    """

    trace_id: str
    session_id: str
    final_content: str
    blocked_reason: Optional[str]


class OpenChatRequest(BaseModel):
    """主菜单 / 业务方开放对话接口的请求体。

    刻意只暴露最小字段集合；不接受 ``source`` / ``ticketId`` / ``harnessMode`` /
    ``inspectionInstruction`` / ``sopLink`` / ``model`` 等可绕过路由或挑模型的字段。
    """

    sessionId: Optional[str] = Field(None, description="会话 ID；不传则后端生成")
    question: str = Field("", description="用户问题")
    agentName: Optional[str] = Field(
        None,
        description="业务方 agent 标识；用于拉 agent_config 个性化字段，不影响 endpoint 类型",
    )
    imageUrls: Optional[list[str]] = Field(
        None,
        description="用户上传的图片 URL 列表，支持纯图片、纯文字、图文混合三种模式",
    )


async def _run_open_chat_core(
    *,
    trace_id: str,
    query: str,
    agent_name: str,
    user_id: str,
    session_id: str,
    image_urls: list[str] | None,
    model_name: str | None,
    source: str = _OPEN_CHAT_SOURCE,
) -> OpenChatCoreResult:
    """ChatAgent 流式推理核心；事件写 Redis，最终答案写 Mongo。

    职责：
    - 风控（``check_user_frozen`` / ``check_agent_disabled``）。
    - 拉 agent + ``agent.stream``。
    - 累积 ``content_delta`` + 取 ``message`` 事件最终文本，落 Mongo。
    - Redis ``mark_done``。

    **不负责**释放发送锁与 trace 心跳，由上层 wrapper 处理；
    **不抛** ``Exception``，所有异常转为 ``internal_error`` + 兜底文案落库后返回。
    ``CancelledError`` / 其它 ``BaseException`` 透传给上层。
    """
    stream_store = ChatStreamStore()
    final_content = ""
    accumulated_content = ""

    context: dict = {
        "session_id": session_id,
        "trace_id": trace_id,
        "user_id": user_id,
        "source": source,
    }

    async def _handle_blocked(message: str, *, reason: str) -> None:
        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=message)
        await stream_store.push_event(trace_id, {"type": "message", "content": message})
        await stream_store.mark_done(trace_id)
        logger.info("open_chat: blocked by risk control (%s, trace_id=%s)", reason, trace_id)

    try:
        blocked_user, freeze_msg = await check_user_frozen(user_id)
        if blocked_user:
            await _handle_blocked(freeze_msg, reason=f"user_frozen user_id={user_id}")
            return OpenChatCoreResult(
                trace_id=trace_id,
                session_id=session_id,
                final_content=freeze_msg,
                blocked_reason=_BLOCKED_USER_FROZEN,
            )

        blocked_agent, agent_id, blocked_msg = await check_agent_disabled(agent_name)
        if blocked_agent:
            await _handle_blocked(blocked_msg, reason=f"agent_disabled agent_id={agent_id}")
            return OpenChatCoreResult(
                trace_id=trace_id,
                session_id=session_id,
                final_content=blocked_msg,
                blocked_reason=_BLOCKED_AGENT_DISABLED,
            )

        resolved_image_urls = await _resolve_image_urls(image_urls)
        agent, effective_name = await get_chat_agent_for_request(agent_name)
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
                await stream_store.push_event(trace_id, event)

            elif event_type == "content_delta":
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

        if not final_content:
            final_content = accumulated_content or "No response generated"
            logger.warning(
                "open_chat: final_content fallback used (trace_id=%s, has_accumulated=%s, result=%s)",
                trace_id,
                bool(accumulated_content),
                "accumulated" if accumulated_content else "no_response",
            )

        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=final_content)

        await stream_store.mark_done(trace_id)
        logger.info("open_chat: background processing done (trace_id=%s)", trace_id)
        return OpenChatCoreResult(
            trace_id=trace_id,
            session_id=session_id,
            final_content=final_content,
            blocked_reason=None,
        )

    except Exception:
        logger.error(
            "open_chat: background agent processing failed (trace_id=%s)",
            trace_id,
            exc_info=True,
        )
        error_msg = "抱歉，处理过程中出现错误，请稍后重试。"
        try:
            await stream_store.mark_done(trace_id)
        except Exception:
            logger.debug("Failed to mark done in Redis (trace_id=%s)", trace_id, exc_info=True)
        try:
            store = RequestLogStore()
            await store.update_answer(trace_id=trace_id, answer=error_msg)
        except Exception:
            logger.error("Failed to persist error answer (trace_id=%s)", trace_id, exc_info=True)
        return OpenChatCoreResult(
            trace_id=trace_id,
            session_id=session_id,
            final_content=error_msg,
            blocked_reason=_BLOCKED_INTERNAL_ERROR,
        )


async def _process_chat_in_background(
    *,
    trace_id: str,
    query: str,
    agent_name: str,
    user_id: str,
    session_id: str,
    send_lock_key_arg: str,
    image_urls: list[str] | None,
    model_name: str | None,
    source: str,
) -> None:
    """``/open-send`` 与 ``/service-send`` 共用的 fire-and-forget wrapper。

    与重构前 ``_process_open_chat_in_background`` 等价的锁/心跳释放语义：核心正常
    返回（含内部捕获后的 internal_error）→ 解注册 trace；被 ``CancelledError`` 中
    断 → 不解注册 trace；无论哪种情况，发送锁都必须释放。``source`` 由调用方指定
    （open-send / service-send / 未来新入口），核心逻辑不区分。
    """
    try:
        await _run_open_chat_core(
            trace_id=trace_id,
            query=query,
            agent_name=agent_name,
            user_id=user_id,
            session_id=session_id,
            image_urls=image_urls,
            model_name=model_name,
            source=source,
        )
        await lifecycle_unregister(trace_id)
    finally:
        if send_lock_key_arg:
            await release_send_lock(send_lock_key_arg)


async def _submit_open_chat_send(
    *,
    source: str,
    question: str,
    agent_name: str,
    user_id: str,
    session_id: str | None,
    image_urls: list[str] | None,
    model_name: str | None,
    log_metadata: Mapping[str, Any] | None = None,
) -> SendMessageResponse:
    """`/open-send` 与 `/service-send` 复用的公共提交骨架。

    职责（**只做流水，不做业务前置校验**）：
    - 生成 ``trace_id``、必要时生成 ``session_id``；
    - 按 ``(user_id, session_id)`` 加发送锁；锁被占 → ``CONVERSATION_IN_PROGRESS``；
    - ``lifecycle_register`` 检查 per-agent 并发上限；超限 → ``RATE_LIMITED``（并释放锁）；
    - 拼 metadata（默认写入 ``model``）→ ``RequestLogStore.log_request``；
    - 通过 ``task_pool`` 提交 ``_process_chat_in_background``（fire-and-forget）；
    - 返回 ``SendMessageResponse(traceId, sessionId)``。

    参数意图：
    - ``source``：``"open_chat"`` / ``"service_chat"`` / 未来新入口标识；透传给 core
      与日志，agent 侧靠它区分 endpoint 行为（如 chat_agent 跳过范围判定段）。
    - ``question`` / ``agent_name`` / ``user_id`` / ``session_id``：调用方已完成
      strip / 默认值 fallback / 身份计算后的最终值。
    - ``image_urls``：调用方已 ``_resolve_image_urls`` 展开的 URL 列表；service-send
      走 SSRF 安全策略始终传 ``None``。
    - ``model_name``：已解析出的最终 model key，或 ``None`` 表示走 endpoint 默认。
    - ``log_metadata``：endpoint 特有的日志字段（如 ``{"service": ...}``）；本函数
      会在其上补 ``model``，不覆盖调用方已写入的值。

    endpoint 特有逻辑（cookie 用户 / service token、model 白名单、agent 存在性
    预检、``question``/``imageUrls`` 空值判定等）**必须**在调用方完成，不进公共骨架。
    """
    trace_id = generate_trace_id()
    effective_session_id = session_id if session_id else generate_session_id()

    lock_key = send_lock_key(user_id, effective_session_id)
    acquired = await try_acquire_send_lock(lock_key, trace_id)
    if not acquired:
        return SendMessageResponse(
            status=StatusInfo.error("请等待当前对话完成后再发送", BizCode.CONVERSATION_IN_PROGRESS),
        )

    acquired_lifecycle, _count, _limit = await lifecycle_register(
        trace_id,
        agent_name,
        source=source,
        enforce_limit=True,
    )
    if not acquired_lifecycle:
        await release_send_lock(lock_key)
        return SendMessageResponse(
            status=StatusInfo.error("当前 agent 并发已达上限，请稍后再试", BizCode.RATE_LIMITED),
        )

    # 进入"已加锁 + 已占用 lifecycle 配额"临界区：直到 task_pool.submit 成功把
    # fire-and-forget 任务收下之前，任何一步抛异常都必须**同时**释放 send lock
    # 与解注册 lifecycle，否则会给该 (user, session) 留下永久残锁 / 让 agent
    # 的并发计数长期占用（直到 heartbeat TTL 自然过期）。这段回滚只覆盖
    # submit 之前 / submit 本身失败的窗口；submit 成功后锁/lifecycle 的释放
    # 全权交给 `_process_chat_in_background`。
    try:
        metadata: dict[str, Any] = dict(log_metadata) if log_metadata else {}
        if model_name:
            metadata.setdefault("model", model_name)

        request_log_store = RequestLogStore()
        await request_log_store.log_request(
            trace_id=trace_id,
            query=question,
            agent_name=agent_name,
            user_id=user_id,
            session_id=effective_session_id,
            ticket_id=None,
            source=source,
            image_urls=image_urls,
            metadata=metadata or None,
        )

        await get_task_pool().submit(
            trace_id=trace_id,
            coro_factory=lambda: _process_chat_in_background(
                trace_id=trace_id,
                query=question,
                agent_name=agent_name,
                user_id=user_id,
                session_id=effective_session_id,
                send_lock_key_arg=lock_key,
                image_urls=image_urls,
                model_name=model_name,
                source=source,
            ),
            priority=PRIORITY_CHAT,
        )
    except Exception:
        logger.exception(
            "submit chat task failed after lifecycle_register; releasing lock+lifecycle "
            "(trace_id=%s user=%s session=%s source=%s)",
            trace_id,
            user_id,
            effective_session_id,
            source,
        )
        try:
            await lifecycle_unregister(trace_id)
        except Exception:
            logger.exception(
                "lifecycle_unregister failed during submit rollback (trace_id=%s)", trace_id
            )
        try:
            await release_send_lock(lock_key)
        except Exception:
            logger.exception(
                "release_send_lock failed during submit rollback (trace_id=%s)", trace_id
            )
        return SendMessageResponse(
            status=StatusInfo.error(
                "会话提交失败，请稍后重试",
                BizCode.INTERNAL_ERROR,
            ),
        )

    return SendMessageResponse(
        status=StatusInfo.success(),
        body=SendMessageBody(traceId=trace_id, sessionId=effective_session_id),
    )


async def _run_open_chat_sync(
    *,
    trace_id: str,
    query: str,
    agent_name: str,
    user_id: str,
    session_id: str,
    send_lock_key_arg: str,
    image_urls: list[str] | None,
    model_name: str | None,
    source: str = _OPEN_CHAT_SOURCE,
) -> OpenChatCoreResult:
    """``/open-send-mcp`` 同步 wrapper。

    返回 ``OpenChatCoreResult`` 给 MCP endpoint 决定 ``blockedReason``；
    锁/心跳释放语义与 ``_process_chat_in_background`` 一致。
    """
    try:
        result = await _run_open_chat_core(
            trace_id=trace_id,
            query=query,
            agent_name=agent_name,
            user_id=user_id,
            session_id=session_id,
            image_urls=image_urls,
            model_name=model_name,
            source=source,
        )
        await lifecycle_unregister(trace_id)
        return result
    finally:
        if send_lock_key_arg:
            await release_send_lock(send_lock_key_arg)


@router.post("/open-send", response_model=SendMessageResponse)
async def open_send_message(
    req: OpenChatRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> SendMessageResponse:
    """主菜单 / 业务方对外的统一对话入口。

    立即返回 ``traceId`` + ``sessionId``，后续事件通过
    ``GET /atticus/chat/session/pendingTrace`` 轮询。

    endpoint 特有的前置逻辑仅剩：cookie 鉴权（``current_user.mail`` 作为 user_id）、
    ``question`` / ``imageUrls`` 至少一项非空、按 endpoint 常量解析默认 model。
    其余流水由 ``_submit_open_chat_send`` 与 ``/service-send`` 共享。
    """
    has_question = bool((req.question or "").strip())
    has_images = bool(req.imageUrls)
    if not has_question and not has_images:
        return SendMessageResponse(
            status=StatusInfo.error("question 或图片至少填写一项", BizCode.PARAM_ERROR),
        )

    agent_name = (req.agentName or AGENT_NAME_DEFAULT).strip() or AGENT_NAME_DEFAULT
    question = (req.question or "").strip()
    image_urls = req.imageUrls or None
    model_name = _resolve_chat_model(_OPEN_CHAT_SOURCE)

    return await _submit_open_chat_send(
        source=_OPEN_CHAT_SOURCE,
        question=question,
        agent_name=agent_name,
        user_id=current_user.mail,
        session_id=req.sessionId,
        image_urls=image_urls,
        model_name=model_name,
    )
