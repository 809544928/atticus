"""Schemas for conversation sharing API."""

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo


# ---------- Shared message snapshot ----------

class ShareMessageSnapshot(BaseModel):
    """A single message in the shared conversation snapshot."""
    role: Literal["user", "assistant"] = "user"
    content: str = ""
    timestamp: Optional[datetime] = None
    imageUrls: Optional[list[str]] = None


# ---------- ForkedFrom info ----------

class ForkedFromInfo(BaseModel):
    """Metadata attached to forked messages in request_logs."""
    shareId: str = ""
    originalUserId: str = ""
    originalUserName: str = ""


# ---------- Create share ----------

class CreateShareRequest(BaseModel):
    shareType: Literal["chat", "alert_discuss", "inspection_discuss", "quality_risk_discuss", "sop_harness", "inspection_harness", "agent_harness"]
    sessionId: Optional[str] = Field(None, description="Required for chat / sop_harness / inspection_harness / agent_harness shareType")
    ticketId: Optional[str] = Field(None, description="Required for alert_discuss / inspection_discuss / quality_risk_discuss")


class CreateShareBody(BaseModel):
    shareId: str = ""


class CreateShareResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: CreateShareBody = Field(default_factory=CreateShareBody)


# ---------- Get share ----------

class ShareInfo(BaseModel):
    shareId: str = ""
    title: str = ""
    createdBy: str = ""
    createdByName: str = ""
    shareType: str = ""
    createdAt: Optional[datetime] = None
    expiresAt: Optional[datetime] = None
    allowContinue: bool = True


class GetShareBody(BaseModel):
    shareInfo: ShareInfo = Field(default_factory=ShareInfo)
    messages: list[ShareMessageSnapshot] = Field(default_factory=list)


class GetShareResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: GetShareBody = Field(default_factory=GetShareBody)


# ---------- Fork share ----------

class ForkShareBody(BaseModel):
    sessionId: str = ""
    agentName: str = ""


class ForkShareResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ForkShareBody = Field(default_factory=ForkShareBody)
