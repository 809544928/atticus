"""Schemas for shared report version APIs."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo


class ReportVersionItem(BaseModel):
    """A single report version in the version list."""
    reportId: str = ""
    version: int = 1
    createdAt: Optional[datetime] = None
    createdBy: Optional[str] = None
    agentName: str = ""
    reportFeedback: Optional[str] = None


class ReportVersionListBody(BaseModel):
    data: list[ReportVersionItem] = Field(default_factory=list)
    ticketId: str = ""
    reportType: str = ""


class ReportVersionListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ReportVersionListBody = Field(default_factory=ReportVersionListBody)


class ReportDetailBody(BaseModel):
    reportId: str = ""
    ticketId: str = ""
    reportType: str = ""
    content: str = ""
    version: Optional[int] = None
    createdAt: Optional[datetime] = None
    createdBy: Optional[str] = None
    agentName: str = ""
    traceId: str = ""
    sessionId: str = ""
    reportFeedback: Optional[str] = None
    durationMs: Optional[int] = Field(
        None, description="本版本对应操作的耗时（毫秒）。分析版本=分析耗时，讨论版本=对话往返耗时；无法计算时为 null"
    )


class ReportDetailResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[ReportDetailBody] = None


class ReportFeedbackBody(BaseModel):
    """报告反馈请求体：useful=有用 / not_useful=没用 / none=取消。"""
    feedback: str = Field(..., description="useful / not_useful / none")
    feedbackBy: str = Field("", description="反馈人邮箱，由前端传入")


class ReportFeedbackResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
