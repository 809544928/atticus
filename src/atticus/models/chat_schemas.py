"""Schemas for chat history API services."""

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import AliasChoices, BaseModel, Field

from atticus.models.common_schemas import StatusInfo
from atticus.models.share_schemas import ForkedFromInfo

HarnessMode = Literal["sop", "inspection"]
AgentHarnessMode = Literal["generate", "regenerate", "field_refine"]
ExperimentHarnessMode = Literal["generate", "edit"]


# ---------- Session List ----------


class SessionSummary(BaseModel):
    """A single session summary in the list."""

    sessionId: str = ""
    question: str = ""
    agentName: Optional[str] = None
    startTime: Optional[datetime] = None
    latestTime: Optional[datetime] = None
    answered: bool = True


class ListSessionsBody(BaseModel):
    data: list[SessionSummary] = Field(default_factory=list)


class ListSessionsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListSessionsBody = Field(default_factory=ListSessionsBody)


# ---------- Session Detail ----------


class ChatMessage(BaseModel):
    """A single message in a conversation."""

    role: Literal["user", "assistant"] = "user"
    content: str = ""
    timestamp: Optional[datetime] = None
    traceId: Optional[str] = None
    feedback: Optional[str] = None
    forkedFrom: Optional[ForkedFromInfo] = None
    imageUrls: Optional[list[str]] = None
    isSystemNotification: Optional[bool] = None

    @classmethod
    def from_log_list(cls, logs: list[dict[str, Any]]) -> list["ChatMessage"]:
        """Convert request_log documents into a flat user/assistant message list.

        Each log produces:
        - 1 user message (query + timestamp + traceId) — skipped when query
          is empty (e.g. report-context pseudo-logs)
        - 1 assistant message (answer + updated_at + traceId + feedback) — only if answer exists

        Logs with ``metadata.is_version_update_notification`` are emitted as
        a single assistant message flagged ``isSystemNotification=True``.
        """
        messages: list[ChatMessage] = []

        for log in logs:
            trace_id = log.get("trace_id")
            metadata = log.get("metadata") or {}

            is_notification = metadata.get("is_version_update_notification", False)
            if is_notification:
                answer = log.get("answer", "")
                if answer:
                    messages.append(
                        cls(
                            role="assistant",
                            content=answer,
                            timestamp=log.get("timestamp") or log.get("updated_at"),
                            traceId=trace_id,
                            isSystemNotification=True,
                        )
                    )
                continue

            forked_from = None
            if "forked_from" in metadata:
                ff = metadata["forked_from"]
                forked_from = ForkedFromInfo(
                    shareId=ff.get("share_id", ""),
                    originalUserId=ff.get("original_user_id", ""),
                    originalUserName=ff.get("original_user_name", ""),
                )

            query = log.get("query", "")
            image_urls = log.get("image_urls") or None
            if query or image_urls:
                messages.append(
                    cls(
                        role="user",
                        content=query,
                        timestamp=log.get("timestamp"),
                        traceId=trace_id,
                        forkedFrom=forked_from,
                        imageUrls=image_urls,
                    )
                )

            answer = log.get("answer")
            if answer:
                messages.append(
                    cls(
                        role="assistant",
                        content=answer,
                        timestamp=log.get("updated_at"),
                        traceId=trace_id,
                        feedback=log.get("feedback"),
                        forkedFrom=forked_from,
                    )
                )

        return messages


class SessionDetailBody(BaseModel):
    sessionId: str = ""
    messages: list[ChatMessage] = Field(default_factory=list)


class SessionDetailResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: SessionDetailBody = Field(default_factory=SessionDetailBody)


# ---------- Agent Run (async, non-streaming) ----------


class AgentRunRequest(BaseModel):
    """Request body for POST /atticus/agent/{agent_name}/run."""

    query: str = Field(..., description="User query / task description")
    sessionId: Optional[str] = Field(None, description="Optional session ID for grouping")
    payload: Optional[dict[str, Any]] = Field(None, description="Generic payload (e.g. ticket_id)")
    request_from: Optional[str] = Field(
        None,
        description="Request source, e.g. alert_center; stored in metadata as 'from'",
        validation_alias=AliasChoices("from", "request_from"),
    )
    model: Optional[str] = Field(
        None, description="Model name from llm_model_config (e.g. 'gpt-4o'); omit to use default"
    )


class AgentDryRunRequest(BaseModel):
    """Request body for POST /atticus/agent/{agent_name}/dry-run.

    Synchronous, zero-persistence run for sop-harness verify: the agent runs
    normally against real tools/data, returns the full result inline, and writes
    NOTHING (no request_logs / reports / langfuse tags / lifecycle counters).
    """

    query: str = Field(..., description="User query — SOP/instruction is injected here")
    payload: Optional[dict[str, Any]] = Field(None, description="Real alert payload (metadata)")
    request_from: Optional[str] = Field(
        None,
        description="Request source, e.g. alert_center",
        validation_alias=AliasChoices("from", "request_from"),
    )
    # 不提供 model 字段：dry-run 一律用 agent 自己配置的模型，不允许调用方指定。


class AgentDryRunBody(BaseModel):
    answer: str = ""
    toolCalls: list[dict[str, Any]] = Field(default_factory=list)


class AgentDryRunResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AgentDryRunBody] = None


# ---------- Send Message ----------


class SendMessageRequest(BaseModel):
    """Request body for sending a user message."""

    sessionId: Optional[str] = None  # None / empty = new conversation
    question: str = ""
    agentType: Optional[str] = Field(None, validation_alias=AliasChoices("agentType", "agent_type"))
    agentName: Optional[str] = Field(
        None, description="Agent name (e.g. default or custom name); used for routing"
    )
    ticketId: Optional[str] = Field(
        None, description="Ticket ID for alert_discuss source; stored in request_log"
    )
    source: Optional[str] = Field(
        None, description="Request source, e.g. alert_discuss for ticket-scoped conversation"
    )
    ticketContext: Optional[str] = Field(
        None, description="工单摘要（规则名、服务等），alert_discuss 时与报告一起作为首条消息前缀"
    )
    imageUrls: Optional[list[str]] = Field(
        None, description="用户上传的图片 URL 列表，支持纯图片、纯文字、图文混合三种模式"
    )
    model: Optional[str] = Field(
        None, description="Model name from llm_model_config (e.g. 'gpt-4o'); omit to use default"
    )
    sopLink: Optional[str] = Field(None, description="SOP Harness: 飞书 SOP 文档链接")
    fromScene: Optional[str] = Field(
        None, description="SOP Harness: 来源场景 (alert / inspection / agent_square)"
    )
    inspectionInstruction: Optional[str] = Field(None, description="SOP Harness: 自动巡检指令原文")
    harnessMode: Optional[HarnessMode] = Field(
        None,
        description="Harness 页模式：sop=SOP 优化，inspection=巡检指令；与 source=sop_harness|inspection_harness 一致",
    )
    agentHarnessMode: Optional[AgentHarnessMode] = Field(
        None,
        description="Agent Harness 模式：generate=从零生成 / regenerate=基于现有 cfg 重生成 / field_refine=单字段微调",
    )
    agentSnapshot: Optional[dict[str, Any]] = Field(
        None,
        description="Agent Harness 上下文快照：完整的当前表单 cfg（含 metrics_sources/mcp_servers 等），AI 据此判断已有内容",
    )
    agentTargetField: Optional[str] = Field(
        None,
        description="Agent Harness field_refine 模式下，要微调的字段名（description / analysis_guidelines / domain_knowledge）",
    )
    experimentHarnessMode: Optional[ExperimentHarnessMode] = Field(
        None,
        description="Experiment Harness 模式：generate=创建页从零生成 / edit=编辑页基于现有 spec 自由对话",
    )
    experimentSnapshot: Optional[dict[str, Any]] = Field(
        None,
        description="Experiment Harness 上下文快照：当前表单值（含 name / description / spec / experiment_id / is_admin），AI 据此判断已有内容",
    )


class SendMessageBody(BaseModel):
    traceId: str = ""
    sessionId: str = ""


class SendMessageResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: SendMessageBody = Field(default_factory=SendMessageBody)


class SendSyncMessageBody(BaseModel):
    """Response body for sync (non-streaming) run: traceId, sessionId, answer."""

    traceId: str = ""
    sessionId: str = ""
    answer: str = ""


class SendSyncMessageResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: SendSyncMessageBody = Field(default_factory=SendSyncMessageBody)


# ---------- Delete Sessions ----------


class DeleteSessionsRequest(BaseModel):
    """Request body for deleting (soft) one or more sessions."""

    sessionIds: list[str] = Field(default_factory=list)
    source: str = "chat_send"


class DeleteSessionsBody(BaseModel):
    deletedCount: int = 0


class DeleteSessionsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: DeleteSessionsBody = Field(default_factory=DeleteSessionsBody)


# ---------- Pending Trace ----------


class StreamEvent(BaseModel):
    """A single real-time event from the agent execution stream."""

    type: str = ""  # tool_start | tool_end | subagent_start | subagent_end
    tool: Optional[str] = None
    run_id: Optional[str] = None
    # Nesting: if this tool runs inside a subagent, parent_id = subagent's run_id
    parent_id: Optional[str] = None
    # tool_start / subagent_start extras
    input_summary: Optional[str] = None
    agent: Optional[str] = None
    summary: Optional[str] = None
    # tool_end / subagent_end extras
    result_preview: Optional[str] = None


class PendingTraceInfo(BaseModel):
    """Status of the latest unanswered trace in a session."""

    traceId: str = ""
    query: str = ""
    answer: Optional[str] = None
    answered: bool = False
    timestamp: Optional[datetime] = None
    # Real-time stream data (from Redis, only present while processing)
    events: list[StreamEvent] = Field(default_factory=list)


class PendingTraceBody(BaseModel):
    traceId: str = ""
    trace: Optional[PendingTraceInfo] = None


class PendingTraceResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: PendingTraceBody = Field(default_factory=PendingTraceBody)


# ---------- Agent options for frontend ----------


class AgentOption(BaseModel):
    """Single agent choice exposed to the console.

    - agentType: system | custom
    - agentName: agent_name from agent_config
    - label: display label (same as agentName)
    - copyPath: run URL, e.g. /atticus/agent/{agent_name}/run
    """

    agentType: str = ""
    agentName: str = ""
    label: str = ""
    source: str = "custom"
    copyPath: str = ""
    description: str = ""


class ListAgentsBody(BaseModel):
    data: list[AgentOption] = Field(default_factory=list)


class ListAgentsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListAgentsBody = Field(default_factory=ListAgentsBody)


# ---------- MCP-friendly Chat APIs ----------


class BlockedReason:
    """``OpenChatMcpResponse.body.blockedReason`` 字符串枚举集合。

    与 ``atticus-mcp-plan.md`` §3.1 表格一一对应；``None`` 表示正常出答案。
    """

    PARAM_ERROR = "param_error"
    CONVERSATION_IN_PROGRESS = "conversation_in_progress"
    USER_FROZEN = "user_frozen"
    AGENT_DISABLED = "agent_disabled"
    AGENT_NOT_FOUND = "agent_not_found"
    RATE_LIMITED = "rate_limited"
    PROCESSING = "processing"
    INTERNAL_ERROR = "internal_error"


class OpenChatMcpRequest(BaseModel):
    """``POST /atticus/chat/open-send-mcp`` 入参；最小字段集，禁止业务方改路由/挑模型。"""

    sessionId: Optional[str] = Field(None, description="会话 ID；不传则后端生成（新会话）")
    question: str = Field("", description="用户问题")
    agentName: Optional[str] = Field(
        None,
        description="业务方 agent 标识；用于拉 agent_config 个性化字段，不影响 endpoint 类型",
    )
    imageUrls: Optional[list[str]] = Field(
        None,
        description=(
            "图片列表，每项可为：1) ``data:image/{png|jpeg|gif|webp};base64,...`` "
            "data URI；2) Atticus OSS 预签名 URL（来自 /upload-image）。"
            "上限 5 张，单图解码后 ≤ 10 MB；任意公网 URL 不予接受以避免 SSRF。"
        ),
    )


class OpenChatMcpBody(BaseModel):
    """``OpenChatMcpResponse.body``。

    - ``answered``：``True`` 表示本次同步调用已拿到最终答案；``False`` 表示走兜底（如超时 / 风控）。
    - ``answer``：永远非空——正常即 LLM 答案，blocked/超时即人话原因文案，便于直接展示给最终用户。
    - ``blockedReason``：``None`` 即正常，其它枚举见 ``BlockedReason``。
    """

    traceId: str = ""
    sessionId: str = ""
    answered: bool = False
    answer: str = ""
    blockedReason: Optional[str] = None


class OpenChatMcpResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: OpenChatMcpBody = Field(default_factory=OpenChatMcpBody)


class OpenAgentItem(BaseModel):
    """``GET /atticus/chat/open-agents`` 返回的单个 agent 项。"""

    agentName: str = ""
    description: str = ""
    isDefault: bool = False


class OpenAgentsBody(BaseModel):
    agents: list[OpenAgentItem] = Field(default_factory=list)


class OpenAgentsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: OpenAgentsBody = Field(default_factory=OpenAgentsBody)
