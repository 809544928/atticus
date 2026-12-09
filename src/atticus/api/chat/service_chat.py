"""API routes for the service-to-service chat endpoint.

``POST /atticus/chat/service-send`` 面向内部业务系统（首个使用方：rag 企微机器人）：

- **不再做** endpoint 层的 token 鉴权：``chat_service_tokens`` / ``model_allow``
  / ``X-Atticus-Chat-Token`` header 全部已下线。若未来需要限制访问面，请在网关
  或反代层做粗粒度访问控制；本 endpoint 只关心业务字段。
- 业务方按外部用户维度拆分对话，通过 ``externalUserId`` 传入；atticus 内部
  **原样**将其作为 ``user_id`` 传给 ChatAgent / freeze_user / 会话锁 / 请求日志，
  不做前缀拼接——运营在管理后台冻结用户时输入什么就是什么（如企微 userid），
  观感直白。
- 请求体 **不接受** ``imageUrls``：service-to-service 场景下调用方直接把 URL 落
  到 atticus 异步下载会产生 SSRF 面；如未来需要图像输入，走上传接口 → 引用
  upload id 的路径。
- 请求体 **不接受** ``source`` / ``ticketId`` 等绕路由字段。
- 请求体 **接受可选** ``model`` 字段（对应 llm_model_config 里的 key），不做
  白名单校验；未传则按 ``chat_model_routing`` 走 source 默认。
- 立即返回 ``traceId`` + ``sessionId``；调用方轮询
  ``GET /atticus/chat/session/pendingTrace`` 拿事件流，同 open-send。

流水控制说明：
- 并发拦截靠 ``send_lock_key`` 按 ``(user_id, session_id)`` 加锁 + trace lifecycle
  的 ``agent_max_concurrent`` per-agent 上限；本 endpoint **不做** per-caller 限流。
- 冻结拦截靠 ``check_user_frozen(user_id)``；运营在管理后台冻结 rag 用户时
  直接以外部原始 id（如 ``wechat_userid_001``）为主键，与调用方 body 里传的
  ``externalUserId`` 完全一致。
- 由于 endpoint 无 token 身份，多个调用方若用同一个 externalUserId namespace
  打过来会共享同一把会话锁 —— 这在业务上等价于"同一个真实用户"，符合直觉。

代码结构：
- 本模块只保留 endpoint 特有的**前置校验**（显式 ``agentName`` 存在性预检、
  ``externalUserId`` / ``question`` 空值判定），剩余的"trace/session/锁/lifecycle/
  log/submit"流水**完全**复用 ``open_chat._submit_open_chat_send``；``/open-send``
  与 ``/service-send`` 的异步内核与提交骨架共享一份实现，避免重复代码。
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from atticus.api.chat.chat import _resolve_chat_model
from atticus.api.chat.open_chat import _submit_open_chat_send
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT, AgentConfigStore
from atticus.models.chat_schemas import SendMessageResponse
from atticus.models.common_schemas import BizCode, StatusInfo

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/atticus/chat", tags=["chat-service"])


SERVICE_CHAT_SOURCE = "service_chat"


class ServiceChatRequest(BaseModel):
    """服务鉴权对话入口的请求体。

    - 显式**不暴露** ``imageUrls`` / ``source`` / ``ticketId``——
      业务方无法通过传参改写路由或注入图片下载。
    - ``model`` 可选，由业务方按 llm_model_config key 传入；本 endpoint 不做
      白名单校验，直接透传给下游 ``create_llm_with_model`` 处理。
    - ``externalUserId`` 必填；service_chat endpoint **原样**把它作为下游 ``user_id``
      交给 ChatAgent / freeze_user / 会话锁，不做前缀拼接。
    """

    externalUserId: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description=(
            "调用方系统里的用户唯一标识（如企微 userid）。"
            "atticus 原样将其作为 user_id 交给下游，不做任何前缀拼接。"
        ),
    )
    sessionId: Optional[str] = Field(None, description="会话 ID；不传则后端生成")
    question: str = Field("", description="用户问题；本 endpoint 不支持纯图片")
    agentName: Optional[str] = Field(
        None,
        description=(
            "业务方 agent 标识；不传则落到 AGENT_NAME_DEFAULT。"
            "非法/不存在的 agent 会被 agent 存在性预检拦下。"
        ),
    )
    model: Optional[str] = Field(
        None,
        max_length=128,
        description=(
            "可选：指定 llm_model_config 里的模型 key，覆盖 chat_model_routing 的默认。"
            "本 endpoint 不做白名单校验，直接透传给下游。"
        ),
    )


@router.post("/service-send", response_model=SendMessageResponse)
async def service_send_message(
    req: ServiceChatRequest,
) -> SendMessageResponse:
    """服务鉴权对话入口。立即返回 traceId + sessionId，事件走 pendingTrace 轮询。

    本 handler 只做 endpoint **特有的前置校验**（``externalUserId`` / ``question``
    空值判定、显式 ``agentName`` 存在性预检），随后把 fire-and-forget 骨架
    （trace/session/锁/lifecycle/log/task_pool submit）整体委托给
    ``open_chat._submit_open_chat_send``，与 ``/open-send`` 共享一份实现。
    """
    external_user_id = (req.externalUserId or "").strip()
    if not external_user_id:
        return SendMessageResponse(
            status=StatusInfo.error("externalUserId 不能为空", BizCode.PARAM_ERROR),
        )

    question = (req.question or "").strip()
    if not question:
        return SendMessageResponse(
            status=StatusInfo.error("question 不能为空", BizCode.PARAM_ERROR),
        )

    explicit_agent = (req.agentName or "").strip()
    agent_name = explicit_agent or AGENT_NAME_DEFAULT

    requested_model = (req.model or "").strip() or None

    # explicit agentName 预检：显式传值时强校验存在性；隐式默认值不触发，
    # 让 chat_router 在 fallback 阶段兜底。对齐 /open-send-mcp。
    if explicit_agent:
        store = AgentConfigStore()
        if store.db is not None:
            cfg = await store.get_config(explicit_agent)
            if cfg is None:
                return SendMessageResponse(
                    status=StatusInfo.error(
                        f"agent '{explicit_agent}' 不存在",
                        BizCode.PARAM_ERROR,
                    ),
                )

    model_name = requested_model or _resolve_chat_model(SERVICE_CHAT_SOURCE)

    # image_urls 在 service-send 场景下永远为 None（SSRF 安全策略）；
    # log_metadata 不再带 service 字段——endpoint 已无 token 身份，观测维度靠
    # source="service_chat" 区分即可。
    return await _submit_open_chat_send(
        source=SERVICE_CHAT_SOURCE,
        question=question,
        agent_name=agent_name,
        user_id=external_user_id,
        session_id=req.sessionId,
        image_urls=None,
        model_name=model_name,
    )
