"""Schemas for dashboard statistics API."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo

# ---------- Overview ----------


class OverviewMetrics(BaseModel):
    total_requests: int = 0
    unique_users: int = 0
    feedback_useful: int = 0
    feedback_rate: float = 0.0
    avg_latency_ms: Optional[float] = None
    total_tokens: int = 0
    total_cost: float = 0.0


class OverviewResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[OverviewMetrics] = None


# ---------- Trends ----------


class TrendPoint(BaseModel):
    time_bucket: datetime
    source: str = ""
    source_label: str = ""
    request_count: int = 0
    unique_users: int = 0


class TrendsBody(BaseModel):
    bucket_minutes: int = 60
    data: list[TrendPoint] = Field(default_factory=list)


class TrendsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[TrendsBody] = None


# ---------- Source distribution ----------


class SourceDistItem(BaseModel):
    source: str = ""
    source_label: str = ""
    count: int = 0


class SourceDistBody(BaseModel):
    data: list[SourceDistItem] = Field(default_factory=list)


class SourceDistResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[SourceDistBody] = None


# ---------- Agent stats ----------


class AgentRankItem(BaseModel):
    agent_name: str = ""
    request_count: int = 0
    unique_users: int = 0
    avg_duration_ms: Optional[float] = None
    feedback_rate: float = 0.0


class UserRankItem(BaseModel):
    user_id: str = ""
    request_count: int = 0


class AgentStatsBody(BaseModel):
    agent_ranking: list[AgentRankItem] = Field(default_factory=list)
    user_ranking: list[UserRankItem] = Field(default_factory=list)
    feedback_useful: int = 0
    feedback_rate: float = 0.0


class AgentStatsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AgentStatsBody] = None


# ---------- Alert stats ----------


class AlertReportUpdateStats(BaseModel):
    total_tickets: int = 0
    avg_reports: float = 0.0
    max_reports: int = 0
    distribution: list[dict] = Field(default_factory=list)


class AlertStatsMetrics(BaseModel):
    total_analyses: int = 0
    analyze_count: int = 0
    reanalyze_count: int = 0
    unique_tickets: int = 0
    discuss_count: int = 0
    discussed_unadopted_count: int = 0
    avg_duration_ms: Optional[float] = None
    report_update_stats: Optional[AlertReportUpdateStats] = None


class AlertReportFeedbackByVersionItem(BaseModel):
    version: int = 0
    count: int = 0
    label: str = Field("", description="展示用，如「第 1 版」")
    adoption_rate: float = Field(0.0, description="该版本有用数 / 同期总产出报告数")
    adopt_share: float = Field(0.0, description="该版本有用数 / 总有用报告数")


class AlertReportFeedbackStats(BaseModel):
    total_reports: int = Field(0, description="时间窗内产出的告警报告数")
    feedback_reports: int = Field(
        0,
        description="总反馈数：MongoDB report_feedback in (useful, not_useful) 的报告 "
        "∪ InfluxDB reportVersion!='0' 的记录，按 (ticket_id, version) 去重",
    )
    adopted_reports: int = Field(
        0,
        description="反馈有用数：MongoDB report_feedback=useful 的报告 "
        "∪ InfluxDB adopted=true 的记录，按 (ticket_id, version) 去重",
    )
    adopted_ticket_count: int = Field(0, description="至少一条 useful 报告的去重 ticket_id 数")
    adoption_rate: float = Field(0.0, description="adopted_reports / total_reports (有用反馈率)")
    feedback_rate: float = Field(0.0, description="feedback_reports / total_reports (反馈率)")
    by_version: list[AlertReportFeedbackByVersionItem] = Field(default_factory=list)


class AlertTrendPoint(BaseModel):
    time_bucket: datetime
    analyze_count: int = 0
    reanalyze_count: int = 0
    discuss_count: int = 0


class AlertAgentRankItem(BaseModel):
    agent_name: str = ""
    analyze_count: int = 0
    avg_duration_ms: Optional[float] = None


class AlertRuleRankItem(BaseModel):
    config_id: str = ""
    config_name: str = ""
    group_id: Optional[str] = None
    app_name: Optional[str] = None
    analyze_count: int = 0
    unique_tickets: int = 0
    feedback_rate: float = 0.0
    useful_feedback_rate: float = 0.0
    adoption_rate: float = 0.0
    first_adoption_rate: float = 0.0
    avg_duration_ms: Optional[float] = None


class AlertDiscussUnadoptedItem(BaseModel):
    ticket_id: str = ""
    report_trace_id: Optional[str] = None
    discuss_users: list[str] = Field(default_factory=list)
    discuss_count: int = 0
    last_discuss_at: Optional[datetime] = None
    app_name: Optional[str] = None
    group_id: Optional[str] = None
    config_name: Optional[str] = None


class AlertAppFeedbackRankItem(BaseModel):
    app_name: str = ""
    total: int = 0
    feedback: int = 0
    useful: int = 0
    feedback_rate: float = 0.0
    useful_rate: float = 0.0


class AlertStatsBody(BaseModel):
    metrics: AlertStatsMetrics = Field(default_factory=AlertStatsMetrics)
    report_feedback: Optional[AlertReportFeedbackStats] = None
    trend: list[AlertTrendPoint] = Field(default_factory=list)
    agent_ranking: list[AlertAgentRankItem] = Field(default_factory=list)
    app_feedback_ranking: list[AlertAppFeedbackRankItem] = Field(default_factory=list)
    rule_ranking: list[AlertRuleRankItem] = Field(default_factory=list)
    discussed_unadopted_details: list[AlertDiscussUnadoptedItem] = Field(default_factory=list)


class AlertStatsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[AlertStatsBody] = None


# ---------- Inspection stats ----------


class InspectionTaskRankItem(BaseModel):
    task_id: str = ""
    task_name: str = ""
    agent_name: str = ""
    run_count: int = 0
    scheduled_run_count: int = 0
    manual_run_count: int = 0
    success_count: int = 0
    error_count: int = 0
    success_rate: float = 0.0
    avg_duration_ms: Optional[float] = None
    p50_duration_ms: Optional[float] = None
    p95_duration_ms: Optional[float] = None
    max_duration_ms: Optional[float] = None
    last_run: Optional[datetime] = None
    # 定时巡检反馈率（feedback_report_count / scheduled_report_count），与
    # adoption_task_ranking.feedback_rate 同口径。仅 task_ranking_extended 的 item 会填，
    # 供 skill 按任务取反馈率而不受 adoption 榜 Top10 截断影响；分母 0 → None。
    feedback_rate: Optional[float] = None


class InspectionTrendPoint(BaseModel):
    time_bucket: datetime
    run_count: int = 0
    scheduled_run_count: int = 0
    manual_run_count: int = 0
    success_count: int = 0
    error_count: int = 0


class InspectionDiscussStats(BaseModel):
    total_discuss: int = 0
    unique_users: int = 0
    unique_reports: int = 0


class InspectionModelItem(BaseModel):
    model: str = ""
    run_count: int = 0
    unique_tasks: int = 0


class InspectionAgentItem(BaseModel):
    agent_name: str = ""
    run_count: int = 0
    success_count: int = 0
    error_count: int = 0


class InspectionAdoptionByVersionItem(BaseModel):
    version: int = 0
    count: int = 0
    label: str = Field("", description="展示用，如「第 1 版」")
    adoption_rate: float = Field(0.0, description="该版本采纳数 / 同期总产出报告数")
    adopt_share: float = Field(0.0, description="该版本采纳数 / 总采纳报告数")


class InspectionAdoptionStats(BaseModel):
    total_reports: int = Field(0, description="时间窗内产出的巡检报告数（reports.created_at）")
    adopted_reports: int = Field(0, description="上述产出中 report_feedback=useful 的报告数")
    adoption_count: int = Field(0, description="同 adopted_reports，兼容旧字段")
    adopted_ticket_count: int = Field(
        0, description="产出窗口内至少有一条 report_feedback=useful 报告的去重 ticket_id 数"
    )
    adoption_rate: float = Field(0.0, description="adopted_reports / total_reports")
    feedback_reports: int = Field(0, description="已反馈的定时报告数（useful+not_useful）")
    auto_feedback_reports: int = Field(0, description="自动反馈数（adoption_source=auto）")
    manual_feedback_reports: int = Field(0, description="手动反馈数（有反馈但非auto）")
    unfeedback_reports: int = Field(0, description="未反馈报告数")
    avg_adopted_version: Optional[float] = Field(None, description="已采纳报告的平均版本号")
    feedback_rate: float = Field(0.0, description="feedback_reports / total_reports")
    by_version: list[InspectionAdoptionByVersionItem] = Field(
        default_factory=list,
        description="按全局版本号（ticket 内 created_at 序）的已采纳分布",
    )


class InspectionTaskAdoptionRankItem(BaseModel):
    """巡检任务采纳排行（与执行次数 Top 任务对齐，补充报告采纳维度）。"""

    task_id: str = ""
    task_name: str = ""
    run_count: int = 0
    success_count: int = 0
    manual_run_count: int = 0
    scheduled_run_count: int = 0
    report_count: int = Field(0, description="时间窗内该任务产出的巡检报告数")
    scheduled_report_count: int = Field(0, description="定时巡检报告产出数")
    adopted_report_count: int = 0
    adoption_rate: float = Field(
        0.0, description="仅定时巡检 adopted_report_count / scheduled_report_count"
    )
    feedback_rate: float = Field(
        0.0, description="仅定时巡检 有反馈（useful+not_useful）的报告数 / scheduled_report_count"
    )
    manual_feedback_rate: float = Field(0.0, description="手动反馈数/定时报告产出")
    first_adoption_rate: float = Field(
        0.0,
        description="仅定时巡检 该任务窗口内涉及的 ticket 中，全局首条报告被采纳的比例",
    )
    avg_duration_ms: Optional[float] = None
    scheduled_avg_duration_ms: Optional[float] = None


class InspectionStatsMetrics(BaseModel):
    total_runs: int = 0
    scheduled_runs: int = 0
    manual_runs: int = 0
    success_count: int = 0
    error_count: int = 0
    unique_tasks: int = 0
    enabled_tasks: int = 0
    disabled_tasks: int = 0
    avg_duration_ms: Optional[float] = None
    scheduled_avg_duration_ms: Optional[float] = None
    success_rate: float = 0.0
    task_ranking: list[InspectionTaskRankItem] = Field(default_factory=list)
    task_ranking_extended: list[InspectionTaskRankItem] = Field(
        default_factory=list,
        description=(
            "执行次数 Top200 任务（含 agent_name，供按业务线归属的下钻/统计用）。"
            "task_ranking 仅 Top10，做业务线筛选时会漏掉排名靠后的任务，故额外暴露此更全列表。"
        ),
    )
    duration_ranking: list[InspectionTaskRankItem] = Field(
        default_factory=list, description="Tasks sorted by avg duration desc"
    )
    trend: list[InspectionTrendPoint] = Field(default_factory=list)
    discuss: InspectionDiscussStats = Field(default_factory=InspectionDiscussStats)
    model_distribution: list[InspectionModelItem] = Field(default_factory=list)
    agent_ranking: list[InspectionAgentItem] = Field(default_factory=list)
    adoption: InspectionAdoptionStats = Field(default_factory=InspectionAdoptionStats)
    adoption_task_ranking: list[InspectionTaskAdoptionRankItem] = Field(
        default_factory=list,
        description="执行次数 Top10 任务 + 采纳率 + 首版采纳率 + 平均耗时",
    )


class InspectionStatsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[InspectionStatsMetrics] = None


# ---------- Langfuse metrics ----------


class LangfuseModelItem(BaseModel):
    model: str = ""
    count: int = 0
    tokens: int = 0


class LangfuseMetricsBody(BaseModel):
    enabled: bool = False
    trace_count: int = 0
    total_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_cost: float = 0.0
    avg_latency_ms: Optional[float] = None
    model_distribution: list[LangfuseModelItem] = Field(default_factory=list)
    daily_usage: list[dict] = Field(default_factory=list)


class LangfuseMetricsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[LangfuseMetricsBody] = None


# ---------- Cost breakdown（花费下钻：值班组 / 巡检任务 / Agent） ----------


class CostByAgentItem(BaseModel):
    agent_name: str = ""
    cost: float = 0.0


class CostByAlertGroupItem(BaseModel):
    group_id: str = Field("", description="值班组 ID；空串表示告警记录未带 groupId")
    group_name: str = Field("", description="值班组名（route 内 join group-tags 得到，可空）")
    cost: float = 0.0
    trace_count: int = Field(0, description="贡献花费的 trace 条数")


class CostByInspectionTaskItem(BaseModel):
    task_id: str = Field("", description="巡检任务 ID；空串表示未带 task_id")
    task_name: str = Field("", description="巡检任务名（route 内 join task_ranking 得到，可空）")
    cost: float = 0.0
    trace_count: int = 0


class CostBySourceCategory(BaseModel):
    alert: float = Field(0.0, description="告警分析+重分析花费（不含 discuss）")
    inspection: float = Field(0.0, description="巡检花费")
    conversation: float = Field(0.0, description="对话花费")
    other: float = Field(0.0, description="其他 source 花费")


class CostBreakdownBody(BaseModel):
    total_cost: float = 0.0
    by_source: CostBySourceCategory = Field(default_factory=CostBySourceCategory)
    by_agent: list[CostByAgentItem] = Field(default_factory=list)
    by_alert_group: list[CostByAlertGroupItem] = Field(default_factory=list)
    by_inspection_task: list[CostByInspectionTaskItem] = Field(default_factory=list)


class CostBreakdownResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[CostBreakdownBody] = None
