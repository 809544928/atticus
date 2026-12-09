"""工单系统 MongoDB 文档模型与枚举。

集合 ``tickets``（主体）+ ``ticket_events``（事件流）。字段 snake_case 即落库值；
枚举值（status / kind）即落库值，前端 types.ts 以此为准。
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field

from atticus.infra.trace_id_util import generate_uuid


class TicketStatus(str, Enum):
    PENDING_ANALYSIS = "pending_analysis"
    PENDING_CONFIRM = "pending_confirm"
    PENDING_VERIFY = "pending_verify"
    CLOSED = "closed"


class Priority(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class TicketEventKind(str, Enum):
    CREATED = "created"
    EDITED = "edited"
    TRANSITION = "transition"
    AGENT_STARTED = "agent_started"
    AGENT_FAILED = "agent_failed"
    ANALYSIS = "analysis"
    VERIFY = "verify"
    NOTIFIED = "notified"
    WRITEBACK = "writeback"
    COMMENT = "comment"


# POST CHECK 单次判定结果
VERIFY_RESULT_PASS = "pass"
VERIFY_RESULT_FAIL = "fail"
VERIFY_RESULT_UNDECIDABLE = "undecidable"


class NotifyTarget(BaseModel):
    group_id: Optional[str] = None
    user_ids: list[str] = Field(default_factory=list)


class SourceMeta(BaseModel):
    occurred_at: Optional[datetime] = None
    evidence_links: list[str] = Field(default_factory=list)
    summary: Optional[str] = None
    source_payload: dict[str, Any] = Field(default_factory=dict)
    notify: NotifyTarget = Field(default_factory=NotifyTarget)


class VerifyPlan(BaseModel):
    """POST CHECK 验证计划（合并快照后只读）。"""

    initial_delay_min: int = 1
    interval_min: int = 1
    consecutive: int = 3
    max_runs: int = 12
    checks: list[dict[str, Any]] = Field(default_factory=list)


class TicketConfig(BaseModel):
    """配置快照：创建时合并（事件入参优先 + 全局默认兜底）后写入，后续只读。"""

    sop: Optional[str] = None
    verify_plan: VerifyPlan = Field(default_factory=VerifyPlan)
    agent_name: Optional[str] = None


class VerifyState(BaseModel):
    """POST CHECK 运行时状态。analysis_event_id 为当前生效版本，分析完成自动同步到最新；
    用户显式 lock 后 analysis_event_id_user_set=True，不再自动覆盖。"""

    next_run_at: Optional[datetime] = None
    runs_executed: int = 0
    consecutive_pass: int = 0
    consecutive_required: int = 3
    max_runs: int = 12
    interval_min: int = 1
    analysis_event_id: Optional[str] = None
    analysis_event_id_user_set: bool = False
    last_result: Optional[str] = None
    last_run_at: Optional[datetime] = None


class Ticket(BaseModel):
    ticket_id: str = Field(default_factory=lambda: generate_uuid(prefix="tic"))
    source: str = ""
    idempotency_key: str = ""
    title: str = ""
    description: str = ""
    priority: Priority = Priority.P3
    status: TicketStatus = TicketStatus.PENDING_ANALYSIS
    labels: list[str] = Field(default_factory=list)
    config: TicketConfig = Field(default_factory=TicketConfig)
    source_meta: SourceMeta = Field(default_factory=SourceMeta)
    verify_state: Optional[VerifyState] = None
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class TicketEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: generate_uuid(prefix="evt"))
    ticket_id: str = ""
    kind: TicketEventKind = TicketEventKind.CREATED
    actor: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


# 合法状态流转表（key=当前态，value=允许的目标态集合）
ALLOWED_TRANSITIONS: dict[TicketStatus, set[TicketStatus]] = {
    TicketStatus.PENDING_ANALYSIS: {TicketStatus.PENDING_CONFIRM, TicketStatus.CLOSED},
    TicketStatus.PENDING_CONFIRM: {
        TicketStatus.PENDING_VERIFY, TicketStatus.PENDING_ANALYSIS, TicketStatus.CLOSED,
    },
    TicketStatus.PENDING_VERIFY: {TicketStatus.CLOSED, TicketStatus.PENDING_CONFIRM},
    TicketStatus.CLOSED: set(),
}


def is_valid_transition(src: TicketStatus, dst: TicketStatus) -> bool:
    return dst in ALLOWED_TRANSITIONS.get(src, set())
