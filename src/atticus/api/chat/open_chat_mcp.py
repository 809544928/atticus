"""MCP-friendly chat endpoints.

提供两个面向外部 AI / 服务的同步接口：

- ``POST /atticus/chat/open-send-mcp``：与 ``/open-send`` 共享 ``ChatAgent`` 链路，
  但同步返回最终答案；服务端硬上限 120s，超时不 cancel 后台任务，返回 processing
  兜底文案让调用方稍后用 ``GET /session/detail`` 兜底查询。
- ``GET /atticus/chat/open-agents``：让 AI 调用方在不确定 ``agentName`` 时先发现可选项；
  排除 ``langfuse-analyst`` 等专用 endpoint 的 agent_type。

业务态错误（风控 / 锁 / 超时 / agent 不存在）统一通过 ``answer`` 字段写人话原因 +
``blockedReason`` 枚举，``status.code`` 仍为 0；只有 transport 层错才让 status 变非 0。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import re
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query

from atticus.api.chat.chat import _resolve_chat_model
from atticus.api.chat.open_chat import (
    OpenChatCoreResult,
    _run_open_chat_sync,
)
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT, AgentConfigStore
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.config import dynamic_settings
from atticus.infra.conversation_lock import (
    send_lock_key,
    try_acquire_send_lock,
)
from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import PRIORITY_CHAT, get_task_pool
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.models.chat_schemas import (
    BlockedReason,
    OpenAgentItem,
    OpenAgentsBody,
    OpenAgentsResponse,
    OpenChatMcpBody,
    OpenChatMcpRequest,
    OpenChatMcpResponse,
)
from atticus.models.common_schemas import StatusInfo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/chat", tags=["chat-open-mcp"])

_OPEN_CHAT_MCP_SOURCE = "open_chat_mcp"

# 服务端硬上限；不开放给调用方调参，单测里 monkeypatch 即可。
_MCP_TIMEOUT_SECONDS: float = 120.0

# blocked_reason → user-facing answer 的映射；正常分支（None）不在此处理。
_PROCESSING_ANSWER_TEMPLATE = (
    "LLM 仍在处理中（超过 {timeout:.0f}s）。请稍后用 get_atticus_chat_session 工具，"
    "传入 sessionId={sid} 查询结果。当返回 messages 中最后一条 role=assistant 时即为最终答案。"
)
_AGENT_NOT_FOUND_ANSWER_TEMPLATE = (
    "agentName={name} 不存在，可调用 list_atticus_agents 查看可用列表。"
)
_CONVERSATION_IN_PROGRESS_ANSWER = (
    "该 sessionId 上一轮仍在处理中。如需新会话请不传 sessionId；"
    "如需继续等结果请用 get_atticus_chat_session 查询。"
)
_PARAM_ERROR_EMPTY_QUESTION = "question 或图片至少填写一项"

# /open-agents 黑名单：专用 endpoint 类型不能跑 chat 链路，从发现接口里排除。
_NON_CHAT_AGENT_TYPES: frozenset[str] = frozenset({"langfuse-analyst"})

# 图片入参约束：MCP 调用方未走 /upload-image 的服务端校验，必须在入口再做一次。
_MCP_IMAGE_MAX_COUNT = 5
_MCP_IMAGE_MAX_BYTES = 10 * 1024 * 1024  # 单图解码后 10 MB
_MCP_IMAGE_ALLOWED_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_DATA_URI_PATTERN = re.compile(
    r"^data:(?P<mime>image/(?:jpeg|png|gif|webp));base64,(?P<b64>.+)$",
    re.IGNORECASE | re.DOTALL,
)


def _is_oss_url(url: str) -> bool:
    """是否为 Atticus OSS 预签名 URL（域名白名单）。

    白名单来源：``oss.aliyun.domain``（CDN 自定义域）+ ``oss.aliyun.endpoint``（aliyuncs）。
    任意公网 URL 不予接受，避免 SSRF。
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()

    candidates: list[str] = []
    custom_domain = dynamic_settings["oss.aliyun.domain"] or ""
    if custom_domain:
        if "://" in custom_domain:
            cd = urlparse(custom_domain).hostname
        else:
            cd = custom_domain.split("/", 1)[0]
        if cd:
            candidates.append(cd.lower())
    endpoint = dynamic_settings["oss.aliyun.endpoint"] or ""
    bucket = dynamic_settings["oss.aliyun.bucket"] or ""
    if endpoint:
        ep_host = endpoint.split("://", 1)[-1].split("/", 1)[0].lower()
        candidates.append(ep_host)
        if bucket:
            candidates.append(f"{bucket.lower()}.{ep_host}")

    return any(host == c or host.endswith("." + c) for c in candidates if c)


def _validate_mcp_images(image_urls: list[str] | None) -> Optional[str]:
    """对 MCP 入参的图片做安全校验；返回错误文案或 ``None``。

    支持两种形态：``data:image/...;base64,...`` data URI，或 Atticus OSS 预签名 URL。
    校验 data URI 的 mime 与解码后字节大小；URL 仅校验域名白名单（实际下载交给
    下游 ``_resolve_image_urls``）。
    """
    if not image_urls:
        return None
    if len(image_urls) > _MCP_IMAGE_MAX_COUNT:
        return f"图片数量不能超过 {_MCP_IMAGE_MAX_COUNT} 张"
    for idx, url in enumerate(image_urls):
        if not isinstance(url, str) or not url.strip():
            return f"第 {idx + 1} 张图片为空"
        if url.startswith("data:"):
            m = _DATA_URI_PATTERN.match(url)
            if not m:
                return (
                    f"第 {idx + 1} 张图片 data URI 格式不合法，"
                    "需 data:image/{jpeg|png|gif|webp};base64,..."
                )
            mime = m.group("mime").lower()
            if mime not in _MCP_IMAGE_ALLOWED_MIME:
                return f"第 {idx + 1} 张图片 mime={mime} 不在白名单"
            try:
                raw = base64.b64decode(m.group("b64"), validate=True)
            except (binascii.Error, ValueError):
                return f"第 {idx + 1} 张图片 base64 解码失败"
            if len(raw) > _MCP_IMAGE_MAX_BYTES:
                return (
                    f"第 {idx + 1} 张图片解码后 {len(raw) // 1024} KB，"
                    f"超过 {_MCP_IMAGE_MAX_BYTES // 1024 // 1024} MB 限制"
                )
            continue
        if _is_oss_url(url):
            continue
        return f"第 {idx + 1} 张图片仅接受 data URI 或 Atticus OSS URL；任意公网 URL 不予接受。"
    return None


def _build_response(
    *,
    trace_id: str,
    session_id: str,
    answered: bool,
    answer: str,
    blocked_reason: Optional[str],
) -> OpenChatMcpResponse:
    """统一构造 ``OpenChatMcpResponse``，``status`` 恒为 ``success``。"""
    return OpenChatMcpResponse(
        status=StatusInfo.success(),
        body=OpenChatMcpBody(
            traceId=trace_id,
            sessionId=session_id,
            answered=answered,
            answer=answer,
            blockedReason=blocked_reason,
        ),
    )


@router.post("/open-send-mcp", response_model=OpenChatMcpResponse)
async def open_send_mcp(
    req: OpenChatMcpRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> OpenChatMcpResponse:
    """主问答（同步）：与 ``/open-send`` 共享 ChatAgent 链路，120s 内出答案。

    复杂问题（多轮工具调用、APM/日志/SOP 查询）可能耗时 30~120s，调用方应给用户
    "思考中..." 的预期；服务端超过 120s 未完成时返回 processing 文案 +
    ``sessionId``，调用方后续用 ``GET /atticus/chat/session/detail`` 兜底查询。
    """
    question = (req.question or "").strip()
    image_urls = req.imageUrls or None
    trace_id = generate_trace_id()
    session_id = (req.sessionId or "").strip() or generate_session_id()

    if not question and not image_urls:
        return _build_response(
            trace_id=trace_id,
            session_id=session_id,
            answered=False,
            answer=_PARAM_ERROR_EMPTY_QUESTION,
            blocked_reason=BlockedReason.PARAM_ERROR,
        )

    image_error = _validate_mcp_images(image_urls)
    if image_error:
        return _build_response(
            trace_id=trace_id,
            session_id=session_id,
            answered=False,
            answer=image_error,
            blocked_reason=BlockedReason.PARAM_ERROR,
        )

    # explicit agentName 预检：用户显式传值时强校验存在性；隐式默认值不触发，
    # 与 /open-send 一致（chat_router 找不到时也会 fallback 默认 ChatAgent）。
    explicit_agent = (req.agentName or "").strip()
    agent_name = explicit_agent or AGENT_NAME_DEFAULT
    if explicit_agent:
        store = AgentConfigStore()
        if store.db is not None:
            cfg = await store.get_config(explicit_agent)
            if cfg is None:
                return _build_response(
                    trace_id=trace_id,
                    session_id=session_id,
                    answered=False,
                    answer=_AGENT_NOT_FOUND_ANSWER_TEMPLATE.format(name=explicit_agent),
                    blocked_reason=BlockedReason.AGENT_NOT_FOUND,
                )

    lock_key = send_lock_key(current_user.mail, session_id)
    acquired = await try_acquire_send_lock(lock_key, trace_id)
    if not acquired:
        return _build_response(
            trace_id=trace_id,
            session_id=session_id,
            answered=False,
            answer=_CONVERSATION_IN_PROGRESS_ANSWER,
            blocked_reason=BlockedReason.CONVERSATION_IN_PROGRESS,
        )

    acquired_lifecycle, _count, _limit = await lifecycle_register(
        trace_id,
        agent_name,
        source=_OPEN_CHAT_MCP_SOURCE,
        enforce_limit=True,
    )
    if not acquired_lifecycle:
        await release_send_lock(lock_key)
        return _build_response(
            trace_id=trace_id,
            session_id=session_id,
            answered=False,
            answer="当前 agent 并发已达上限，请稍后再试",
            blocked_reason=BlockedReason.RATE_LIMITED,
        )

    model_name = _resolve_chat_model(_OPEN_CHAT_MCP_SOURCE)

    request_log_store = RequestLogStore()
    log_metadata: dict = {}
    if model_name:
        log_metadata["model"] = model_name
    await request_log_store.log_request(
        trace_id=trace_id,
        query=question,
        agent_name=agent_name,
        user_id=current_user.mail,
        session_id=session_id,
        ticket_id=None,
        source=_OPEN_CHAT_MCP_SOURCE,
        image_urls=image_urls,
        metadata=log_metadata or None,
    )

    loop = asyncio.get_running_loop()
    result_future: asyncio.Future[OpenChatCoreResult] = loop.create_future()

    async def _wrapper() -> None:
        try:
            r = await _run_open_chat_sync(
                trace_id=trace_id,
                query=question,
                agent_name=agent_name,
                user_id=current_user.mail,
                session_id=session_id,
                send_lock_key_arg=lock_key,
                image_urls=image_urls,
                model_name=model_name,
                source=_OPEN_CHAT_MCP_SOURCE,
            )
            if not result_future.done():
                result_future.set_result(r)
        except BaseException as e:
            if not result_future.done():
                result_future.set_exception(e)
            raise

    await get_task_pool().submit(
        trace_id=trace_id,
        coro_factory=_wrapper,
        priority=PRIORITY_CHAT,
    )

    try:
        # shield 保证：外层 wait_for 超时 raise TimeoutError 时，内层 future
        # 不会被 cancel，后台 task 继续跑完写 Mongo / Redis。
        core = await asyncio.wait_for(asyncio.shield(result_future), timeout=_MCP_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.info(
            "open_chat_mcp: timeout after %.1fs, returning processing (trace_id=%s, session_id=%s)",
            _MCP_TIMEOUT_SECONDS,
            trace_id,
            session_id,
        )
        return _build_response(
            trace_id=trace_id,
            session_id=session_id,
            answered=False,
            answer=_PROCESSING_ANSWER_TEMPLATE.format(timeout=_MCP_TIMEOUT_SECONDS, sid=session_id),
            blocked_reason=BlockedReason.PROCESSING,
        )

    # core 正常返回；blocked_reason 决定 answered / blockedReason 映射。
    return _build_response(
        trace_id=core.trace_id,
        session_id=core.session_id,
        answered=core.blocked_reason is None,
        answer=core.final_content,
        blocked_reason=core.blocked_reason,
    )


@router.get("/open-agents", response_model=OpenAgentsResponse)
async def list_open_agents(
    search: Optional[str] = Query(
        None, description="模糊匹配 agent_name 或 description（大小写不敏感）"
    ),
    limit: int = Query(50, ge=1, le=200, description="返回数量；默认 50，硬上限 200"),
) -> OpenAgentsResponse:
    """让 AI 调用方在不确定 ``agentName`` 时发现可选项。

    数据源限定为可作为 ``open-send-mcp`` 入参的 agent：排除 ``agent_type=langfuse-analyst``
    等专用 endpoint，避免把只能跑非 chat 链路的 agent 暴露给 MCP 调用方。
    """
    store = AgentConfigStore()
    if store.db is None:
        return OpenAgentsResponse(status=StatusInfo.success(), body=OpenAgentsBody(agents=[]))

    configs = await store.list_configs(skip=0, limit=limit, search=search)
    items: list[OpenAgentItem] = []
    for cfg in configs:
        atype = (cfg.get("agent_type") or "custom").strip().lower()
        if atype in _NON_CHAT_AGENT_TYPES:
            continue
        name = (cfg.get("agent_name") or "").strip()
        if not name:
            continue
        items.append(
            OpenAgentItem(
                agentName=name,
                description=cfg.get("description") or "",
                isDefault=(name == AGENT_NAME_DEFAULT),
            )
        )
    return OpenAgentsResponse(
        status=StatusInfo.success(),
        body=OpenAgentsBody(agents=items),
    )
