"""Schemas for auto-inspection (巡检) API."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo

# ---------- 巡检任务 ----------


class AutoAdoptionMetaItem(BaseModel):
    operatedAt: Optional[datetime] = Field(None, description="最近一次自动反馈状态操作时间")
    operatedBy: Optional[str] = Field(None, description="最近一次自动反馈状态操作者")


class BurstConfigItem(BaseModel):
    """持续触发 — 用户配置（静态）"""

    enabled: bool = False
    intervalMinutes: Optional[int] = Field(None, ge=1, description="执行间隔（分钟）")
    durationMinutes: Optional[int] = Field(None, ge=1, description="持续时长（分钟）")
    cron: Optional[str] = Field(None, description="自定义 Cron（优先于 intervalMinutes）")
    yjobJobId: Optional[int] = Field(None, description="burst Yjob job ID")


class BurstStateItem(BaseModel):
    """持续触发 — 运行时状态（系统写入）"""

    active: bool = False
    startedAt: Optional[datetime] = None
    expiresAt: Optional[datetime] = None
    triggeredBy: Optional[str] = None
    executedCount: int = 0


class InspectionTaskItem(BaseModel):
    """单条巡检任务（列表/详情）。"""

    id: str = ""
    name: str = ""
    instruction: str = ""
    agentName: str = ""
    model: Optional[str] = Field(
        None, description="Model name from llm_model_config; omit to use default"
    )
    notifyGroup: str = ""
    notifyPersons: List[str] = Field(default_factory=list, description="通知人邮箱列表")
    notifyWebhooks: List[str] = Field(
        default_factory=list,
        description="企微机器人 webhook URL 列表",
    )
    cron: str = ""
    enabled: bool = True
    feishuOutputWikiLink: Optional[str] = Field(
        None, description="巡检报告写入的飞书 wiki 目录链接"
    )
    operators: List[str] = Field(default_factory=list, description="可操作成员邮箱列表")
    autoAdoptionEnabled: bool = Field(
        True, description="是否启用默认点赞（同版本未劣化时系统自动点赞）"
    )
    autoAdoptionMeta: Optional["AutoAdoptionMetaItem"] = Field(
        None, description="自动反馈元信息（最近操作人与时间）"
    )
    burstConfig: Optional[BurstConfigItem] = Field(None, description="持续触发配置")
    burstState: Optional[BurstStateItem] = Field(None, description="持续触发运行时状态")
    yjobJobId: Optional[int] = None
    yjobJobUrl: Optional[str] = None
    createdAt: Optional[datetime] = None
    updatedAt: Optional[datetime] = None
    createdBy: Optional[str] = None
    updatedBy: Optional[str] = None


class InspectionTaskListBody(BaseModel):
    data: list[InspectionTaskItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 20


class InspectionTaskListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: InspectionTaskListBody = Field(default_factory=InspectionTaskListBody)


class InspectionTaskDetailResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[InspectionTaskItem] = None


class CreateTaskBody(BaseModel):
    """创建任务请求体."""

    name: str = ""
    instruction: str = ""
    agentName: str = ""
    model: Optional[str] = Field(
        None, description="Model name from llm_model_config; omit to use default"
    )
    notifyGroup: str = ""
    notifyPersons: List[str] = Field(default_factory=list, description="通知人邮箱列表")
    notifyWebhooks: List[str] = Field(
        default_factory=list,
        description="企微机器人 webhook URL 列表",
    )
    cron: str = ""
    enabled: bool = True
    feishuOutputWikiLink: Optional[str] = Field(
        None, description="巡检报告写入的飞书 wiki 目录链接"
    )
    operators: Optional[List[str]] = Field(
        None, description="可操作成员邮箱列表；不传则自动设为创建人"
    )
    burstConfig: Optional[BurstConfigItem] = Field(None, description="持续触发配置")
    cronJitterDirection: Optional[str] = Field(
        None, description="整点 cron jitter 方向：before / after；为空则不做 jitter"
    )


class UpdateTaskBody(BaseModel):
    """更新任务请求体（均可选）."""

    name: Optional[str] = None
    instruction: Optional[str] = None
    agentName: Optional[str] = None
    model: Optional[str] = None
    notifyGroup: Optional[str] = None
    notifyPersons: Optional[List[str]] = None
    notifyWebhooks: Optional[List[str]] = Field(None, description="企微机器人 webhook URL 列表")
    cron: Optional[str] = None
    enabled: Optional[bool] = None
    feishuOutputWikiLink: Optional[str] = None
    operators: Optional[List[str]] = Field(None, description="可操作成员邮箱列表")
    autoAdoptionEnabled: Optional[bool] = Field(
        None,
        description="是否启用默认点赞；由 false -> true 的过渡会触发 baseline_cutoff 标记",
    )
    burstConfig: Optional[BurstConfigItem] = Field(None, description="持续触发配置")
    cronJitterDirection: Optional[str] = Field(
        None, description="整点 cron jitter 方向：before / after；为空则不做 jitter"
    )


class CreateTaskResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[InspectionTaskItem] = None


class InspectionModelOptionItem(BaseModel):
    """单条可选模型（巡检任务创建/编辑时下拉；展示名即模型名）。"""

    model: str = ""


class InspectionModelOptionsBody(BaseModel):
    data: list[InspectionModelOptionItem] = Field(default_factory=list)


class InspectionModelOptionsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: InspectionModelOptionsBody = Field(default_factory=InspectionModelOptionsBody)


# ---------- 巡检执行历史（基于 request_logs） ----------


class InspectionHistoryItem(BaseModel):
    """单条巡检执行详情（request_logs + reports 合并，含报告版本信息）。"""

    traceId: str = ""
    taskId: str = ""
    taskName: str = ""
    query: str = ""
    answer: str = ""
    agentName: str = ""
    sessionId: str = ""
    timestamp: Optional[datetime] = None
    updatedAt: Optional[datetime] = None
    feedback: Optional[str] = None
    reportId: Optional[str] = Field(None, description="当前展示的报告 report_id")
    reportVersion: Optional[int] = Field(None, description="当前展示的报告版本号（1-based）")
    totalReportVersions: Optional[int] = Field(None, description="该 ticket 下共有几版报告")
    reportFeedback: Optional[str] = Field(None, description="报告反馈：useful / not_useful / null")
    runMode: Optional[str] = Field(None, description="运行模式：scheduled(正式) / manual(试跑)")
    durationMs: Optional[int] = Field(
        None, description="执行耗时（毫秒）。执行中/无法计算时为 null"
    )
    adoptionSource: Optional[str] = Field(
        None,
        description="报告反馈来源：auto(系统自动) / manual(人工)，仅在 reportFeedback 存在时有值",
    )


class InspectionHistoryListItem(BaseModel):
    """巡检历史列表项：仅含列表展示所需字段（不返回报告版本等详情专用数据）。"""

    traceId: str = ""
    taskId: str = ""
    taskName: str = ""
    query: str = ""
    answer: str = ""
    agentName: str = ""
    sessionId: str = ""
    timestamp: Optional[datetime] = None
    updatedAt: Optional[datetime] = None
    feedback: Optional[str] = None
    reportFeedback: Optional[str] = Field(
        None, description="最新巡检报告反馈：useful / not_useful / null"
    )
    runMode: Optional[str] = Field(None, description="运行模式：scheduled(正式) / manual(试跑)")
    durationMs: Optional[int] = Field(
        None, description="执行耗时（毫秒），执行中/无法计算时为 null"
    )
    adoptionSource: Optional[str] = Field(
        None,
        description="最新报告的反馈来源：auto(系统自动) / manual(人工)；未反馈时为 null",
    )


class InspectionHistoryListBody(BaseModel):
    data: list[InspectionHistoryListItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    pageSize: int = 20


class InspectionHistoryListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: InspectionHistoryListBody = Field(default_factory=InspectionHistoryListBody)


class InspectionHistoryDetailResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[InspectionHistoryItem] = None


# ---------- 巡检报告反馈（定义已迁移到 report_schemas，此处保留 re-export 兼容） ----------

from atticus.models.report_schemas import (
    ReportFeedbackBody as ReportFeedbackBody,  # noqa: E402, F401
)
from atticus.models.report_schemas import (
    ReportFeedbackResponse as ReportFeedbackResponse,  # noqa: E402, F401
)

# 兼容旧接口
AdoptReportBody = ReportFeedbackBody
AdoptReportResponse = ReportFeedbackResponse


# ---------- 批量采纳（一键采纳落地页用） ----------


class BatchAdoptBody(BaseModel):
    """批量采纳请求体（按 ticket_id 采纳最新报告）。"""

    ticket_ids: List[str] = Field(..., description="ticket_id 列表")


class BatchAdoptResultItem(BaseModel):
    ticket_id: str = ""
    report_id: Optional[str] = None
    task_name: Optional[str] = None
    status: str = Field("", description="success / already_adopted / no_report / error")
    message: str = ""


class BatchAdoptResponseBody(BaseModel):
    results: List[BatchAdoptResultItem] = Field(default_factory=list)
    total: int = 0
    success_count: int = 0
    already_adopted_count: int = 0
    failed_count: int = 0


class BatchAdoptResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: BatchAdoptResponseBody = Field(default_factory=BatchAdoptResponseBody)


# ---------- Cron Jitter 迁移 ----------


class MigrateCronJitterBody(BaseModel):
    """批量迁移整点 cron 的请求体。"""

    direction: str = Field("auto", description="before / after / auto（交替分配）")
    taskIds: Optional[List[str]] = Field(None, description="指定任务 ID；不传则全量扫描")
    dryRun: bool = Field(True, description="预览模式，不实际写入")


class MigrateCronJitterResultItem(BaseModel):
    taskId: str = ""
    taskName: str = ""
    oldCron: str = ""
    newCron: str = ""
    direction: str = ""


class MigrateCronJitterResponseBody(BaseModel):
    affected: List[MigrateCronJitterResultItem] = Field(default_factory=list)
    total: int = 0
    dryRun: bool = True


class MigrateCronJitterResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: MigrateCronJitterResponseBody = Field(default_factory=MigrateCronJitterResponseBody)


class TriggerBurstBody(BaseModel):
    taskIds: List[str] = Field(..., description="要触发持续触发的任务 ID 列表")
    triggeredBy: Optional[str] = Field(
        None, description="触发来源标识，如 deploy:service-user-v2.3.1"
    )


class TriggerBurstResultItem(BaseModel):
    taskId: str = ""
    status: str = Field(
        "", description="success / already_active / not_enabled / no_job / not_found / error"
    )
    message: str = ""
    burstState: Optional[BurstStateItem] = None


class TriggerBurstResponseBody(BaseModel):
    results: List[TriggerBurstResultItem] = Field(default_factory=list)
    total: int = 0
    successCount: int = 0
    failedCount: int = 0


class TriggerBurstResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: TriggerBurstResponseBody = Field(default_factory=TriggerBurstResponseBody)


# ---------- 巡检指令 dry-run 试跑（sop-harness verify）----------


class InspectionDryRunBody(BaseModel):
    """POST /tasks/{id}/dry-run 请求体：用任务配置跑一份待验证的自定义指令。"""

    instruction: str = Field(..., description="待验证的巡检指令新稿（作为 query 执行）")


class InspectionDryRunResponseBody(BaseModel):
    answer: str = ""
    toolCalls: List[dict] = Field(default_factory=list)


class InspectionDryRunResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[InspectionDryRunResponseBody] = None
