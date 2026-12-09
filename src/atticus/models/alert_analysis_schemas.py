"""Schemas for alert analysis page API."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo

# ---------- Alert Config 详情 (GET /alert-admin/alertConfig?id=xxx) ----------


class AlertConfigTimeRange(BaseModel):
    """阈值时间段."""

    startTime: int = 0
    endTime: int = 0
    groupTag: Optional[str] = None


class AlertConfigThresholdGroup(BaseModel):
    """阈值组."""

    expireTime: Optional[int] = None
    errMax: Optional[float] = None
    errMin: Optional[float] = None
    warnMax: Optional[float] = None
    warnMin: Optional[float] = None
    emptyAlert: bool = False
    tags: str = ""
    remark: Optional[str] = None
    regex: bool = False


class AlertConfigThresholdItem(BaseModel):
    """阈值项（含时间段与 groups）."""

    timeRange: AlertConfigTimeRange = Field(default_factory=AlertConfigTimeRange)
    alertThreshold: Optional[float] = None
    groups: list[AlertConfigThresholdGroup] = Field(default_factory=list)


class AlertConfigDetail(BaseModel):
    """告警规则内嵌的 alertConfig."""

    groupNotifySecond: int = 0
    clearWaitTime: int = 0
    thresholds: list[AlertConfigThresholdItem] = Field(default_factory=list)
    observerGroupIds: list[Any] = Field(default_factory=list)
    upgradeSwitch: bool = False
    upgradeConfigVO: Optional[Any] = None
    sendImage: Optional[Any] = None
    notifyTemplateId: Optional[Any] = None
    sopLink: Optional[Any] = None
    agent: Optional[Any] = None


class AlertConfigQueryItem(BaseModel):
    """查询项."""

    query: str = ""
    tag: Optional[str] = None


class AlertConfigVariable(BaseModel):
    """变量（如 startTime/endTime 脚本）."""

    name: str = ""
    script: str = ""


class AlertConfigTemplateRule(BaseModel):
    """模板规则."""

    templateType: Optional[str] = None
    subType: Optional[str] = None
    includes: Optional[Any] = None
    excludes: Optional[Any] = None
    timeWindow: Optional[str] = None


class AlertConfigQueryConfig(BaseModel):
    """告警规则内嵌的 queryConfig."""

    queries: Optional[list[AlertConfigQueryItem]] = Field(default_factory=list)
    queryTimeRanges: Optional[Any] = None
    script: Optional[Any] = None
    alertThreshold: Optional[float] = None
    thresholdType: Optional[str] = None
    variables: list[AlertConfigVariable] = Field(default_factory=list)
    templateRule: Optional[AlertConfigTemplateRule] = None


class AlertConfigBody(BaseModel):
    """GET /alert-admin/alertConfig 返回的 body 结构."""

    id: int = 0
    name: str = ""
    level: str = ""
    cronExpression: str = ""
    alertType: str = ""
    dataSourceType: str = ""
    dataSourceRegion: Optional[str] = None
    sourceType: str = ""
    clusterType: str = ""
    config: Optional[Any] = None
    notifyThreshold: int = 0
    groupId: int = 0
    enabled: bool = True
    groupKeySeparateAlarm: bool = False
    grafanaUrl: str = ""
    desc: str = ""
    nodeId: str = ""
    businessType: str = ""
    callbackUrl: str = ""
    alertConfig: Optional[AlertConfigDetail] = None
    queryConfig: Optional[AlertConfigQueryConfig] = None
    region: str = ""
    canBatchUpdate: bool = False
    modifiedManually: Optional[Any] = None
    configTags: Optional[Any] = None
    description: Optional[Any] = None


class AlertConfigResponse(BaseModel):
    """GET /alert-admin/alertConfig 完整响应（status + body）."""

    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AlertConfigBody] = None


# ---------- Alert analysis 列表与结果 ----------


class AlertAnalysisItem(BaseModel):
    """A single ticket with its latest analysis result."""

    ticketId: str = ""
    alertConfigId: str = ""
    query: str = ""
    answer: str = ""
    appName: Optional[str] = None
    updatedAt: Optional[datetime] = None
    timestamp: Optional[datetime] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    reportStatus: Optional[str] = None  # done | pending | none
    alertLevel: Optional[str] = None  # WARN | ERROR 等，列表卡片展示
    ticketProcessStatus: Optional[str] = None  # PROCESSING | FINISH


class RecentAnalysisBody(BaseModel):
    data: list[AlertAnalysisItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 20


class RecentAnalysisResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: RecentAnalysisBody = Field(default_factory=RecentAnalysisBody)


class AnalysisResultBody(BaseModel):
    ticketId: str = ""
    query: str = ""
    answer: str = ""
    reportId: Optional[str] = None
    traceId: Optional[str] = None
    agentName: Optional[str] = None
    updatedAt: Optional[datetime] = None
    timestamp: Optional[datetime] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    feedback: Optional[str] = None
    reportFeedback: Optional[str] = None
    version: int = 1
    durationMs: Optional[int] = Field(
        None, description="分析耗时（毫秒）。分析中/无法计算时为 null"
    )


class AnalysisResultResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AnalysisResultBody] = None


class AlertGroupItem(BaseModel):
    """Single alert group for dropdown."""

    id: str = ""
    name: str = ""


class AlertGroupListBody(BaseModel):
    data: list[AlertGroupItem] = Field(default_factory=list)


class AlertGroupListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AlertGroupListBody = Field(default_factory=AlertGroupListBody)


# 通知人列表（GET alert_api_base_url/alert-admin/employeeInfo/list）
class AlertEmployeeItem(BaseModel):
    """id 优先为工号；name / department 用于下拉展示；mail 用于通知与评测审核人存储。"""

    id: str = ""
    name: str = ""
    department: str = ""
    mail: str = ""


class AlertEmployeeListBody(BaseModel):
    data: list[AlertEmployeeItem] = Field(default_factory=list)


class AlertEmployeeListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AlertEmployeeListBody = Field(default_factory=AlertEmployeeListBody)


# 工单列表（来自 rhino alert-admin query）：与 AlertAnalysisItem 形状一致便于前端复用
class AlertTicketListBody(BaseModel):
    data: list[AlertAnalysisItem] = Field(default_factory=list)
    total: int = 0
    groupId: Optional[str] = None  # 从响应中提取的 groupId（如果有）


class AlertTicketListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AlertTicketListBody = Field(default_factory=AlertTicketListBody)


class ReanalyzeRequest(BaseModel):
    ticketId: str = ""
    agentName: Optional[str] = None  # 可选
    model: Optional[str] = Field(
        None, description="Model name from llm_model_config; omit to use default"
    )


class ReanalyzeBody(BaseModel):
    traceId: str = ""
    sessionId: str = ""


class ReanalyzeResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[ReanalyzeBody] = None


class TicketInfoBody(BaseModel):
    """Ticket 信息，用于加载页面."""

    ticketId: str = ""
    groupId: str = ""


class TicketInfoResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TicketInfoBody] = None


# ---------- Auto-fill（根据报告内容自动填充表单字段） ----------


class AutoFillRequest(BaseModel):
    ticketId: str = ""
    traceId: str = ""
    reportContent: str = ""
    reasonLabels: list[str] = Field(
        default_factory=list,
        description="报警原因 Labels 下拉框的可选项列表",
    )


class AutoFillBody(BaseModel):
    description: str = ""
    reasonLabel: str = ""
    reason: str = ""
    impact: str = ""
    process: str = ""
    improvement: str = ""


class AutoFillResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AutoFillBody] = None


# ---------- Ticket Operations (process, resolve, hands-off) ----------


class TapdIdVO(BaseModel):
    """TAPD ID reference."""

    id: str = ""
    workspaceId: str = ""
    url: str = ""


class ProcessTicketRequest(BaseModel):
    """Request to process/update a ticket."""

    ticketId: str = Field(..., description="Ticket ID to process")
    ticketStatus: Optional[str] = Field(None, description="ONGOING or RESOLVED")
    tags: list[str] = Field(default_factory=list, description="Ticket tags")
    reason: str = Field("", description="Root cause analysis")
    processing: str = Field("", description="Processing steps taken")
    desc: str = Field("", description="Description")
    reach: str = Field("", description="Impact assessment")
    handler: list[str] = Field(default_factory=list, description="Handler names")
    futurePlans: str = Field("", description="Future mitigation plans")
    responsibleUser: list[str] = Field(default_factory=list, description="Responsible users")
    enableNotify: bool = Field(False, description="Send notification after processing")
    # New fields matching Java ProcessTicketRequest
    relationTicketId: Optional[int] = Field(None, description="Related ticket ID")
    createBug: bool = Field(False, description="Whether to create TAPD bug")
    tapdBugTitle: str = Field("", description="Bug title for TAPD")
    overwriteBug: bool = Field(False, description="Whether to overwrite existing bug")
    bugTapd: Optional[TapdIdVO] = Field(None, description="TAPD bug info")
    storyTapds: Optional[list[TapdIdVO]] = Field(None, description="TAPD story list")
    atticusAgentName: Optional[str] = Field(None, description="Atticus agent name")
    atticusReportVersion: Optional[int] = Field(None, description="Atticus report version")
    atticusTraceId: Optional[str] = Field(None, description="Atticus trace ID")


class ResolveTicketRequest(BaseModel):
    """Request to resolve ticket(s)."""

    ticketIds: list[str] = Field(..., description="Ticket IDs to resolve")


class HandsOffTicketRequest(BaseModel):
    """Request to transfer ticket ownership."""

    ticketId: str = Field(..., description="Ticket ID to transfer")
    newOwner: str = Field(..., description="New owner email")


class TicketOperationBody(BaseModel):
    """Response body for ticket operations."""

    ticketId: str = ""
    success: bool = True
    message: str = ""


class TicketOperationResponse(BaseModel):
    """Standard response for ticket operations."""

    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TicketOperationBody] = None


# ---------- Ticket Detail (GET /alert-admin/v2/ticket/queryDetail) ----------


class TicketDetailResponse(BaseModel):
    """Proxy response for ticket detail query."""

    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[dict[str, Any]] = None


# ---------- Reason Tags (GET /alert-admin/v2/template/queryReasonTags) ----------


class ReasonTagsBody(BaseModel):
    data: list[str] = Field(default_factory=list)


class ReasonTagsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ReasonTagsBody = Field(default_factory=ReasonTagsBody)


# ---------- File Upload (POST /alert-admin/file/uploadOnCallFile) ----------


class FileUploadBody(BaseModel):
    key: str = ""
    url: str = ""


class FileUploadResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[FileUploadBody] = None


# ---------- 告警规则详情（写 SOP 复现口径用）----------


class AlertRuleBody(BaseModel):
    """精简的告警规则定义——只保留写 SOP「复现告警口径」需要的字段。"""

    configId: str = ""
    name: str = ""
    alertType: str = ""
    cronExpression: str = ""  # 检测周期
    dataSourceType: str = ""
    clusterType: str = ""
    dataSourceRegion: str = ""
    queries: list[str] = Field(default_factory=list)  # 原始查询语句(SQL/PromQL)
    thresholds: list[dict] = Field(default_factory=list)  # 分时段阈值(timeRange+warn/err)
    variables: list[dict] = Field(default_factory=list)  # startTime/endTime 等变量脚本


class AlertRuleResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AlertRuleBody] = None
