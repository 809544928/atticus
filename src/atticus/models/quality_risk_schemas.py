"""Schemas for quality risk control (质量分析) features.

Covers:
- Anomaly detection results from Langfuse (long traces, expensive traces, etc.)
- Risk control actions (disable inspection tasks, agents, freeze users)
- AI analysis reports
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo

# ──────────────────── Enums ────────────────────


class ScanStatus(str, Enum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    FAILED = "failed"
    NO_CANDIDATES = "no_candidates"


class RiskType(str, Enum):
    LONG_TRACE = "long_trace"
    LONG_TOOL_CALL = "long_tool_call"
    LONG_GENERATION = "long_generation"
    HIGH_COST_TRACE = "high_cost_trace"
    HIGH_COST_SESSION = "high_cost_session"
    TRACE_FAILED = "trace_failed"
    USER_BEHAVIOR = "user_behavior"


class RiskLevel(str, Enum):
    WARNING = "warning"
    CRITICAL = "critical"


class RiskActionType(str, Enum):
    DISABLE_INSPECTION = "disable_inspection"
    DISABLE_AGENT = "disable_agent"
    FREEZE_USER = "freeze_user"


# ──────────────────── Anomaly Items ────────────────────


class AnomalyItem(BaseModel):
    risk_type: RiskType
    risk_level: RiskLevel = RiskLevel.WARNING
    trace_id: Optional[str] = None
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    agent_name: Optional[str] = None
    value: float = 0
    threshold: float = 0
    unit: str = ""
    detail: str = ""
    detected_at: datetime = Field(default_factory=datetime.utcnow)


class AnomalyStats(BaseModel):
    long_traces: int = 0
    long_tool_calls: int = 0
    long_generations: int = 0
    high_cost_traces: int = 0
    high_cost_sessions: int = 0
    trace_failed: int = 0
    total: int = 0


# ──────────────────── Revamped scan flow (Phase 1 / Analyst) ────────────────────


class CaseSummary(BaseModel):
    """One candidate case produced by Phase 1 ``collect_candidates``.

    Fed into the Analyst Agent's initial query as a structured JSON block.
    """

    ticket_id: str = Field(..., description="Stable id: trace_id or session_id")
    entity: str = Field(..., description="'trace' or 'session'")
    risk_types: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.WARNING
    severity_score: float = Field(0.0, description="Composite score for ranking (higher = worse)")
    agent_name: Optional[str] = None
    user_id: Optional[str] = None
    session_id: Optional[str] = None
    langfuse_url: str = ""
    key_metrics: dict[str, Any] = Field(
        default_factory=dict,
        description="Key violation metrics, e.g. {'latency_s': 420, 'cost_usd': 12.5}",
    )
    triggered_at: Optional[datetime] = None


class ScanResult(BaseModel):
    """Output of ``collect_candidates``."""

    candidates: list[CaseSummary] = Field(default_factory=list)
    dropped_by_cap: int = Field(
        0, description="How many candidates were removed by max-cap / blacklist"
    )
    total_traces_scanned: int = 0
    total_observations_scanned: int = 0
    anomaly_stats: AnomalyStats = Field(default_factory=AnomalyStats)


class TriageCase(BaseModel):
    """Single case entry in record_triage_result tool input."""

    ticket_id: str
    category: str = Field(
        "",
        description=(
            "静态桶标签，仅作为 Stage A 的去重锚点，不是最终业务分类。"
            "取值对齐 RiskType："
            "long_trace / long_tool_call / long_generation / high_cost_trace / high_cost_session / trace_failed。"
        ),
    )
    reason: str = ""
    same_category_sample_ids: list[str] = Field(
        default_factory=list,
        description=(
            "仅用于 worthy_cases：与该 representative 同类但不再单独深入分析的其他候选 ticket_id。"
        ),
    )


class TriageResult(BaseModel):
    """Payload of the record_triage_result tool call.

    The Analyst Agent calls this at the end of Stage A to mark which
    candidates are worth deep analysis vs. dropped, for audit purposes.
    """

    worthy_cases: list[TriageCase] = Field(default_factory=list)
    dropped_cases: list[TriageCase] = Field(default_factory=list)


class QualityRiskScan(BaseModel):
    """Scan-batch view composed from Analyst request_log.metadata + reports.

    NOT a standalone collection — assembled on read by the API layer.
    """

    scan_id: str
    scan_start: datetime
    scan_end: datetime
    status: ScanStatus = ScanStatus.COMPLETED
    anomaly_stats: AnomalyStats = Field(default_factory=AnomalyStats)
    total_traces_scanned: int = 0
    candidates: list[CaseSummary] = Field(default_factory=list)
    triage_result: Optional[TriageResult] = None
    report_id: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


# ──────────────────── Risk Report ────────────────────


class RiskReport(BaseModel):
    report_id: str = ""
    scan_start: datetime = Field(default_factory=datetime.utcnow)
    scan_end: datetime = Field(default_factory=datetime.utcnow)
    anomaly_stats: AnomalyStats = Field(default_factory=AnomalyStats)
    anomalies: list[AnomalyItem] = Field(default_factory=list)
    ai_summary: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


# ──────────────────── Risk Action Log (MongoDB audit record) ────────────────────


class RiskActionTarget(BaseModel):
    target_id: str
    target_name: str = ""


class RiskActionLog(BaseModel):
    """One audit record in ``quality_risk_actions``."""

    action_id: str = ""
    action_type: RiskActionType
    op: str = "create"
    targets: list[RiskActionTarget] = Field(default_factory=list)
    reason: str = ""
    operator: str = ""
    operator_name: str = ""
    permanent: bool = False
    start_time: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


# ──────────────────── API Request / Response ────────────────────


class CreateRiskActionRequest(BaseModel):
    action_type: RiskActionType
    target_ids: list[str]
    target_names: list[str] = Field(default_factory=list)
    reason: str = Field("", max_length=200)
    permanent: bool = Field(False, description="True = no expiration")
    start_time: Optional[datetime] = Field(None, description="Absolute start time (ISO 8601)")
    end_time: Optional[datetime] = Field(
        None, description="Absolute end time (ISO 8601); null when permanent"
    )


class RevokeRestrictionRequest(BaseModel):
    action_type: RiskActionType
    target_id: str
    reason: str = ""


class QualityRiskOverview(BaseModel):
    enabled: bool = True
    latest_report: Optional[RiskReport] = None
    recent_anomaly_stats: AnomalyStats = Field(default_factory=AnomalyStats)
    active_actions: list[dict[str, Any]] = Field(default_factory=list)
    trend: list[dict[str, Any]] = Field(default_factory=list)


class QualityRiskOverviewResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[QualityRiskOverview] = None


class RiskReportListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[dict[str, Any]] = None


class RiskActionListResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[dict[str, Any]] = None


# ──────────────────── Dashboard tab data ────────────────────


class QualityRiskStatsBody(BaseModel):
    enabled: bool = True
    anomaly_stats: AnomalyStats = Field(default_factory=AnomalyStats)
    """Rows for dashboard table (one per quality_risk report in time range)."""
    anomalies: list[dict[str, Any]] = Field(default_factory=list)
    trend: list[dict[str, Any]] = Field(default_factory=list)


class QualityRiskStatsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[QualityRiskStatsBody] = None
