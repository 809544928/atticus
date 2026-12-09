"""工单系统 API 出入参 schemas。

约定：出参统一 camelCase；intake 兼容 camelCase/snake_case；前端表单用 camelCase。
status 枚举值、事件 kind、verify_state 字段名以 ticket_models 为准。
"""

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from atticus.models.common_schemas import StatusInfo

# ======================= 入参：机器接入 (intake) =======================


class IntakeEventBody(BaseModel):
    """告警源标准事件入参。字段与人工建单弹窗一致；额外多一个 ``externalId`` 幂等键。

    - source 由 ``X-Atticus-Token`` 决定，body 不接受
    - 兼容 camelCase / snake_case，未列字段走 dynamic config 兜底
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    external_id: Optional[str] = Field(
        default=None, alias="externalId", description="幂等键：同 externalId 重复请求命中同一工单"
    )
    title: str = ""
    description: str = ""
    priority: Optional[str] = None
    occurred_at: Optional[datetime] = Field(
        default=None, alias="occurredAt", description="发生时间起点（范围模式时为起点）"
    )
    occurred_end_at: Optional[datetime] = Field(
        default=None, alias="occurredEndAt", description="发生时间终点（范围模式才填）"
    )
    sop: Optional[str] = Field(default=None, description="SOP 链接；analysis+verify 共用同一文档")
    agent_name: Optional[str] = Field(default=None, alias="agentName")
    verify_interval_min: Optional[int] = Field(default=None, alias="verifyIntervalMin", ge=1)
    verify_consecutive: Optional[int] = Field(default=None, alias="verifyConsecutive", ge=1)
    verify_max_runs: Optional[int] = Field(default=None, alias="verifyMaxRuns", ge=1)
    notify_group: Optional[str] = Field(default=None, alias="notifyGroup")
    notify_persons: List[str] = Field(default_factory=list, alias="notifyPersons")
    owner_email: Optional[str] = Field(
        default=None, alias="ownerEmail", description="负责人邮箱；不传则进「待分配」"
    )
    owner_name: Optional[str] = Field(
        default=None, alias="ownerName", description="负责人姓名；不传用 email 兜底"
    )


# ======================= 入参：MCP 接入 (mcp-intake) =======================


class McpIntakeEventBody(BaseModel):
    """MCP 接入事件入参。基于 ``IntakeEventBody`` 调整：

    - 无 token 鉴权，改走登录校验；``ownerEmail`` / ``ownerName`` 由登录用户自动填充
    - 删除 ``notifyGroup`` / ``notifyPersons`` / ``ownerEmail`` / ``ownerName`` 四个字段
      （通知留空，负责人取登录信息）
    - 新增 ``source`` 字段：作用与原接口根据 token 匹配到的 source 一致
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    source: str = Field(..., description="工单来源标识；作用与 intake 接口按 token 匹配的 source 一致")
    external_id: Optional[str] = Field(
        default=None, alias="externalId", description="幂等键：同 externalId 重复请求命中同一工单"
    )
    title: str = ""
    description: str = ""
    priority: Optional[str] = None
    occurred_at: Optional[datetime] = Field(
        default=None, alias="occurredAt", description="发生时间起点（范围模式时为起点）"
    )
    occurred_end_at: Optional[datetime] = Field(
        default=None, alias="occurredEndAt", description="发生时间终点（范围模式才填）"
    )
    sop: Optional[str] = Field(default=None, description="SOP 链接；analysis+verify 共用同一文档")
    agent_name: Optional[str] = Field(default=None, alias="agentName")
    verify_interval_min: Optional[int] = Field(default=None, alias="verifyIntervalMin", ge=1)
    verify_consecutive: Optional[int] = Field(default=None, alias="verifyConsecutive", ge=1)
    verify_max_runs: Optional[int] = Field(default=None, alias="verifyMaxRuns", ge=1)


# ======================= 入参：前端人工建单 =======================


class CreateTicketBody(BaseModel):
    """前端人工建单（简化表单）。source 固定为 atticus.page。"""

    title: str = ""
    description: str = ""
    priority: Optional[str] = None
    occurredAt: Optional[datetime] = None
    occurredEndAt: Optional[datetime] = None
    sop: Optional[str] = None
    notifyGroup: Optional[str] = None
    notifyPersons: List[str] = Field(default_factory=list)
    labels: List[str] = Field(default_factory=list)
    agentName: Optional[str] = Field(default=None, description="处理 Agent，空走全局默认")
    verifyIntervalMin: Optional[int] = Field(default=None, ge=1)
    verifyConsecutive: Optional[int] = Field(default=None, ge=1)
    verifyMaxRuns: Optional[int] = Field(default=None, ge=1)
    ownerEmail: Optional[str] = Field(default=None, description="负责人邮箱；不传默认当前登录人")
    ownerName: Optional[str] = None


# ======================= 入参：编辑工单 =======================


class UpdateTicketBody(BaseModel):
    """编辑工单元数据。复用 CreateTicketBody 字段集；verify_plan 走合并保留语义。"""

    title: str = ""
    description: str = ""
    priority: Optional[str] = None
    occurredAt: Optional[datetime] = None
    occurredEndAt: Optional[datetime] = None
    sop: Optional[str] = None
    notifyGroup: Optional[str] = None
    notifyPersons: List[str] = Field(default_factory=list)
    agentName: Optional[str] = None
    verifyIntervalMin: Optional[int] = Field(default=None, ge=1)
    verifyConsecutive: Optional[int] = Field(default=None, ge=1)
    verifyMaxRuns: Optional[int] = Field(default=None, ge=1)
    ownerEmail: Optional[str] = None
    ownerName: Optional[str] = None


# ======================= 入参：状态流转操作 =======================


class NoteBody(BaseModel):
    """共享：仅带 note 的简单 body（reanalyze / false-positive）。"""

    note: Optional[str] = None


# 别名保持向后兼容性 / 路由处签名可读
ReanalyzeBody = NoteBody
FalsePositiveBody = NoteBody


class ConfirmBody(BaseModel):
    """确认已修复 → 待验证。可选 analysisEventId（不传走当前生效版本）。"""

    note: Optional[str] = None
    analysisEventId: Optional[str] = None


class SetEffectiveAnalysisBody(BaseModel):
    analysisEventId: str = Field(..., description="选定的 analysis 事件 id")


class ManualVerifyBody(BaseModel):
    """人工判定：pass 关闭，fail 退回待确认。"""

    result: str = Field(..., description="pass | fail")
    note: Optional[str] = None


# ======================= 出参 =======================


class VerifyProgress(BaseModel):
    consecutivePass: int = 0
    consecutiveRequired: int = 3
    runsExecuted: int = 0
    maxRuns: int = 12
    nextRunAt: Optional[datetime] = None
    lastResult: Optional[str] = None


class TicketListItem(BaseModel):
    ticketId: str = ""
    title: str = ""
    description: str = ""
    source: str = ""
    priority: str = "P3"
    status: str = "pending_analysis"
    labels: List[str] = Field(default_factory=list)
    ownerName: Optional[str] = None
    ownerEmail: Optional[str] = None
    # isMine：我=负责人或创建者（删除权限/我的工单）；ownerIsMe：仅负责人=我（头像/「我」标签）
    isMine: bool = False
    ownerIsMe: bool = False
    notifyGroup: Optional[str] = None
    notifyPersons: List[str] = Field(default_factory=list)
    occurredAt: Optional[datetime] = None
    createdAt: Optional[datetime] = None
    updatedAt: Optional[datetime] = None
    verifyState: Optional[VerifyProgress] = None
    # status 仍 pending_analysis 但分析失败：前端切「分析失败」+ 重新分析入口
    analysisFailed: bool = False
    analysisFailedError: Optional[str] = None


class TicketListBody(BaseModel):
    data: List[TicketListItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 20
    counts: dict[str, int] = Field(default_factory=dict)


class TicketListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: TicketListBody = Field(default_factory=TicketListBody)


class TicketEventItem(BaseModel):
    eventId: str = ""
    kind: str = ""
    actor: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    createdAt: Optional[datetime] = None
    # analysis / verify 事件挂上 reports 关联，供前端 /reports/{id}/feedback
    reportId: Optional[str] = None
    reportFeedback: Optional[str] = None  # useful / not_useful / None
    reportContent: Optional[str] = None  # 报告全文（按 trace_id 反查 reports）


class AnalysisVersionItem(BaseModel):
    """一次分析的报告版本（kind=analysis 的事件）。report/reportId 后端按 trace_id 反查填充。"""

    eventId: str = ""
    report: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    createdAt: Optional[datetime] = None
    reportId: Optional[str] = None
    reportFeedback: Optional[str] = None


class TicketDetailItem(TicketListItem):
    sop: Optional[str] = None
    sourceMeta: dict[str, Any] = Field(default_factory=dict)
    events: List[TicketEventItem] = Field(default_factory=list)
    analysisVersions: List[AnalysisVersionItem] = Field(default_factory=list)
    effectiveAnalysisEventId: Optional[str] = None
    # 编辑工单时前端预填（从 config 子文档展平）
    verifyPlan: dict[str, Any] = Field(default_factory=dict)
    agentName: Optional[str] = None
    occurredEndAt: Optional[datetime] = None


class TicketDetailResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TicketDetailItem] = None


class IntakeResponseBody(BaseModel):
    ticketId: str = ""
    deduped: bool = False


class IntakeResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[IntakeResponseBody] = None


class CreateTicketResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TicketDetailItem] = None


class ActionResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TicketDetailItem] = None
