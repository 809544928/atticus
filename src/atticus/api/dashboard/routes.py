"""Dashboard statistics API routes.

- GET /atticus/dashboard/overview          — 总览指标
- GET /atticus/dashboard/trends            — 请求量趋势（按时间 + source 分组）
- GET /atticus/dashboard/source-dist       — 请求来源分布
- GET /atticus/dashboard/agent-stats       — Agent 调用排行 + 用户排行 + 反馈统计
- GET /atticus/dashboard/alert-stats       — 告警分析统计（支持 group_id / service_name 筛选）
- GET /atticus/dashboard/alert-groups      — 告警值班组列表（代理 Rhino）
- GET /atticus/dashboard/alert-services    — 告警相关服务列表（从 request_logs metadata 提取）
- GET /atticus/dashboard/inspection-stats  — 巡检统计
- GET /atticus/dashboard/langfuse-metrics  — Langfuse LLM 指标（token 用量、模型分布、耗时）
"""

import asyncio
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Query, Request

from atticus.infra.config import get_config_value
from atticus.infra.stats_store import StatsStore, map_source_label, merge_source_key
from atticus.infra.timezone import SHANGHAI_TZ
from atticus.models.common_schemas import StatusInfo
from atticus.models.dashboard_schemas import (
    AgentRankItem,
    AgentStatsBody,
    AgentStatsResponse,
    AlertAgentRankItem,
    AlertAppFeedbackRankItem,
    AlertDiscussUnadoptedItem,
    AlertReportFeedbackByVersionItem,
    AlertReportFeedbackStats,
    AlertReportUpdateStats,
    AlertRuleRankItem,
    AlertStatsBody,
    AlertStatsMetrics,
    AlertStatsResponse,
    AlertTrendPoint,
    CostBreakdownBody,
    CostBreakdownResponse,
    CostByAgentItem,
    CostByAlertGroupItem,
    CostByInspectionTaskItem,
    CostBySourceCategory,
    InspectionAdoptionByVersionItem,
    InspectionAdoptionStats,
    InspectionAgentItem,
    InspectionDiscussStats,
    InspectionModelItem,
    InspectionStatsMetrics,
    InspectionStatsResponse,
    InspectionTaskAdoptionRankItem,
    InspectionTaskRankItem,
    InspectionTrendPoint,
    LangfuseMetricsBody,
    LangfuseMetricsResponse,
    LangfuseModelItem,
    OverviewMetrics,
    OverviewResponse,
    SourceDistBody,
    SourceDistItem,
    SourceDistResponse,
    TrendPoint,
    TrendsBody,
    TrendsResponse,
    UserRankItem,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/dashboard", tags=["dashboard"])


# ------------------------------------------------------------------
# Dashboard viewers (permission)
# ------------------------------------------------------------------


def _get_dashboard_viewer_ids() -> list[str]:
    raw = get_config_value("dashboard_viewers", "[]")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


@router.get("/viewers")
async def list_dashboard_viewers():
    """Return employee numbers who can view the dashboard page."""
    ids = _get_dashboard_viewer_ids()
    return {"status": StatusInfo.success(), "body": {"userIds": ids}}


# ------------------------------------------------------------------
# Time range presets
# ------------------------------------------------------------------

RANGE_PRESETS: dict[str, dict] = {
    "5m": {"minutes": 5, "bucket": 1},
    "30m": {"minutes": 30, "bucket": 5},
    "1h": {"minutes": 60, "bucket": 10},
    "3h": {"minutes": 180, "bucket": 30},
    "1d": {"minutes": 1440, "bucket": 60},
    "7d": {"minutes": 10080, "bucket": 360},
    "30d": {"minutes": 43200, "bucket": 1440},
}


def _parse_time_range(
    start: Optional[str],
    end: Optional[str],
    range_preset: Optional[str],
) -> tuple[datetime, datetime, int]:
    """Resolve (start_utc, end_utc, bucket_minutes) from params.

    Returns UTC datetimes suitable for querying request_logs.
    """
    now_sh = datetime.now(SHANGHAI_TZ)
    now_utc = now_sh.astimezone(timezone.utc)

    if start and end:
        try:
            s = datetime.fromisoformat(start)
            e = datetime.fromisoformat(end)
            if s.tzinfo is None:
                s = s.replace(tzinfo=SHANGHAI_TZ)
            if e.tzinfo is None:
                e = e.replace(tzinfo=SHANGHAI_TZ)
            s_utc = s.astimezone(timezone.utc)
            e_utc = e.astimezone(timezone.utc)
            span_min = max(1, int((e_utc - s_utc).total_seconds() / 60))
            bucket = _auto_bucket(span_min)
            return s_utc, e_utc, bucket
        except ValueError:
            pass

    preset = RANGE_PRESETS.get(range_preset or "1d", RANGE_PRESETS["1d"])
    s_utc = now_utc - timedelta(minutes=preset["minutes"])
    return s_utc, now_utc, preset["bucket"]


def _auto_bucket(span_minutes: int) -> int:
    """Pick a reasonable bucket size for a custom time range."""
    if span_minutes <= 10:
        return 1
    if span_minutes <= 60:
        return 5
    if span_minutes <= 180:
        return 10
    if span_minutes <= 360:
        return 30
    if span_minutes <= 1440:
        return 60
    if span_minutes <= 10080:
        return 360
    return 1440


def _merge_source_rows(rows: list[dict], count_key: str = "count") -> list[dict]:
    """Merge source rows according to SOURCE_MERGE_MAP and attach labels."""
    merged: dict[str, int] = {}
    for r in rows:
        raw = r.get("source", "_unknown")
        key = merge_source_key(raw)
        merged[key] = merged.get(key, 0) + r.get(count_key, 0)
    result = [
        {"source": k, "source_label": map_source_label(k), count_key: v}
        for k, v in sorted(merged.items(), key=lambda x: -x[1])
    ]
    return result


# ------------------------------------------------------------------
# Overview
# ------------------------------------------------------------------


@router.get("/overview", response_model=OverviewResponse)
async def dashboard_overview(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
) -> OverviewResponse:
    import time as _time

    t0 = _time.monotonic()
    s, e, _ = _parse_time_range(start, end, range_preset)
    logger.info("[overview] range=%s  start=%s  end=%s", range_preset, s, e)
    store = StatsStore()

    async def _mongo_overview() -> dict:
        _t = _time.monotonic()
        try:
            result = await asyncio.wait_for(store.realtime_overview(s, e), timeout=15.0)
            logger.info("[overview] mongo took %.0fms", (_time.monotonic() - _t) * 1000)
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "[overview] mongo timed out after %.0fms", (_time.monotonic() - _t) * 1000
            )
            return {"total_requests": 0, "unique_users": 0, "feedback_useful": 0}

    async def _langfuse() -> dict:
        _t = _time.monotonic()
        try:
            from atticus.services.langfuse_metrics_service import get_langfuse_metrics

            result = await asyncio.wait_for(get_langfuse_metrics(s, e), timeout=10.0)
            logger.info(
                "[overview] langfuse took %.0fms (enabled=%s)",
                (_time.monotonic() - _t) * 1000,
                result.get("enabled"),
            )
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "[overview] langfuse timed out after %.0fms", (_time.monotonic() - _t) * 1000
            )
            return {}
        except Exception:
            logger.warning(
                "[overview] langfuse failed after %.0fms",
                (_time.monotonic() - _t) * 1000,
                exc_info=True,
            )
            return {}

    overview, lf = await asyncio.gather(_mongo_overview(), _langfuse())
    logger.info("[overview] gather done in %.0fms", (_time.monotonic() - t0) * 1000)

    total_req = overview.get("total_requests", 0)
    feedback_useful = overview.get("feedback_useful", 0)
    feedback_rate = round(feedback_useful / total_req, 4) if total_req > 0 else 0.0

    lf_tokens = lf.get("total_tokens", 0) if lf.get("enabled") else 0
    lf_cost = lf.get("total_cost", 0.0) if lf.get("enabled") else 0.0
    lf_latency = lf.get("avg_latency_ms") if lf.get("enabled") else None

    metrics = OverviewMetrics(
        total_requests=total_req,
        unique_users=overview.get("unique_users", 0),
        feedback_useful=feedback_useful,
        feedback_rate=feedback_rate,
        avg_latency_ms=lf_latency,
        total_tokens=lf_tokens,
        total_cost=lf_cost,
    )
    logger.info("[overview] total %.0fms (requests=%d)", (_time.monotonic() - t0) * 1000, total_req)
    return OverviewResponse(status=StatusInfo.success(), body=metrics)


# ------------------------------------------------------------------
# Trends
# ------------------------------------------------------------------


@router.get("/trends", response_model=TrendsResponse)
async def dashboard_trends(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
    source: Optional[str] = Query(None),
) -> TrendsResponse:
    import time as _time

    t0 = _time.monotonic()
    s, e, bucket = _parse_time_range(start, end, range_preset)
    store = StatsStore()

    try:
        rows = await asyncio.wait_for(
            store.realtime_request_counts(s, e, bucket_minutes=bucket),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        logger.warning("[trends] mongo timed out after %.0fms", (_time.monotonic() - t0) * 1000)
        rows = []
    logger.info("[trends] mongo took %.0fms (rows=%d)", (_time.monotonic() - t0) * 1000, len(rows))

    # Merge sources and build points keyed by (time_bucket, merged_source)
    merged: dict[tuple, dict] = {}
    for r in rows:
        raw_src = r.get("source", "_unknown")
        if source and raw_src != source and merge_source_key(raw_src) != source:
            continue
        key_src = merge_source_key(raw_src)
        tb = r["time_bucket"]
        k = (tb, key_src)
        if k not in merged:
            merged[k] = {
                "time_bucket": tb,
                "source": key_src,
                "request_count": 0,
                "unique_users": 0,
            }
        merged[k]["request_count"] += r.get("request_count", 0)
        merged[k]["unique_users"] += r.get("unique_users", 0)

    points = [
        TrendPoint(
            time_bucket=v["time_bucket"],
            source=v["source"],
            source_label=map_source_label(v["source"]),
            request_count=v["request_count"],
            unique_users=v["unique_users"],
        )
        for v in sorted(merged.values(), key=lambda x: x["time_bucket"])
    ]

    return TrendsResponse(
        status=StatusInfo.success(),
        body=TrendsBody(bucket_minutes=bucket, data=points),
    )


# ------------------------------------------------------------------
# Source distribution
# ------------------------------------------------------------------


@router.get("/source-dist", response_model=SourceDistResponse)
async def dashboard_source_dist(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
) -> SourceDistResponse:
    import time as _time

    t0 = _time.monotonic()
    s, e, _ = _parse_time_range(start, end, range_preset)
    store = StatsStore()

    try:
        rows = await asyncio.wait_for(
            store.realtime_source_distribution(s, e),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "[source-dist] mongo timed out after %.0fms", (_time.monotonic() - t0) * 1000
        )
        rows = []
    logger.info(
        "[source-dist] mongo took %.0fms (rows=%d)", (_time.monotonic() - t0) * 1000, len(rows)
    )
    merged = _merge_source_rows(rows, count_key="count")
    items = [
        SourceDistItem(source=r["source"], source_label=r["source_label"], count=r["count"])
        for r in merged
    ]

    return SourceDistResponse(
        status=StatusInfo.success(),
        body=SourceDistBody(data=items),
    )


# ------------------------------------------------------------------
# Agent stats
# ------------------------------------------------------------------


@router.get("/agent-stats", response_model=AgentStatsResponse)
async def dashboard_agent_stats(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
    limit: int = Query(20, ge=1, le=100),
) -> AgentStatsResponse:
    import time as _time

    t0 = _time.monotonic()
    s, e, _ = _parse_time_range(start, end, range_preset)
    store = StatsStore()

    try:
        agent_ranking_raw, user_ranking_raw, overview = await asyncio.wait_for(
            asyncio.gather(
                store.realtime_agent_ranking(s, e, limit=limit),
                store.realtime_user_ranking(s, e, limit=limit),
                store.realtime_overview(s, e),
            ),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "[agent-stats] gather timed out after %.0fms", (_time.monotonic() - t0) * 1000
        )
        agent_ranking_raw, user_ranking_raw, overview = [], [], {}
    logger.info("[agent-stats] gather took %.0fms", (_time.monotonic() - t0) * 1000)

    total_req = overview.get("total_requests", 0)
    feedback_useful = overview.get("feedback_useful", 0)
    feedback_rate = round(feedback_useful / total_req, 4) if total_req > 0 else 0.0

    agent_ranking = [
        AgentRankItem(
            agent_name=r["agent_name"],
            request_count=r["request_count"],
            unique_users=r.get("unique_users", 0),
            avg_duration_ms=round(r["avg_duration_ms"], 1) if r.get("avg_duration_ms") else None,
            feedback_rate=r.get("feedback_rate", 0.0),
        )
        for r in agent_ranking_raw
    ]
    user_ranking = [
        UserRankItem(user_id=r["user_id"], request_count=r["request_count"])
        for r in user_ranking_raw
    ]

    return AgentStatsResponse(
        status=StatusInfo.success(),
        body=AgentStatsBody(
            agent_ranking=agent_ranking,
            user_ranking=user_ranking,
            feedback_useful=feedback_useful,
            feedback_rate=feedback_rate,
        ),
    )


# ------------------------------------------------------------------
# Alert helpers
# ------------------------------------------------------------------


def _build_rule_item(r: dict, adopt: dict | None) -> AlertRuleRankItem:
    """Build an AlertRuleRankItem from a raw MongoDB rule doc + optional adoption data."""
    reported = r.get("unique_tickets", 0)
    adopted = adopt["adopted"] if adopt else 0
    first_adopted = adopt["first_adopted"] if adopt else 0
    return AlertRuleRankItem(
        config_id=str(r.get("config_id", "")),
        config_name=r.get("config_name", ""),
        group_id=r.get("group_id"),
        app_name=r.get("app_name"),
        analyze_count=r.get("analyze_count", 0),
        unique_tickets=reported,
        adoption_rate=round(min(adopted / reported, 1.0), 4) if adopt and reported > 0 else 0.0,
        first_adoption_rate=round(min(first_adopted / reported, 1.0), 4)
        if adopt and reported > 0
        else 0.0,
        avg_duration_ms=round(r["avg_duration_ms"], 1) if r.get("avg_duration_ms") else None,
    )


_RULE_SORTABLE_FIELDS = frozenset(
    {
        "analyze_count",
        "unique_tickets",
        "feedback_rate",
        "useful_feedback_rate",
        "adoption_rate",
        "first_adoption_rate",
        "avg_duration_ms",
    }
)

_RULE_MONGO_NATIVE_SORT_FIELDS = frozenset(
    {
        "analyze_count",
        "unique_tickets",
    }
)


def _sort_rule_items(
    items: list[AlertRuleRankItem],
    sort_by: str,
    desc: bool,
    limit: int,
) -> list[AlertRuleRankItem]:
    """Sort rule ranking items with null-last semantics matching the frontend."""

    def _key(item: AlertRuleRankItem):
        val = getattr(item, sort_by, None)
        is_null = val is None or (isinstance(val, float) and math.isnan(val))
        if is_null:
            return (1, 0, item.config_id or "")
        return (0, -val if desc else val, item.config_id or "")

    return sorted(items, key=_key)[:limit]


# ------------------------------------------------------------------
# Alert stats
# ------------------------------------------------------------------


@router.get("/alert-stats", response_model=AlertStatsResponse)
async def dashboard_alert_stats(
    request: Request,
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
    group_id: Optional[str] = Query(None),
    service_name: Optional[str] = Query(None),
) -> AlertStatsResponse:
    s, e, bucket = _parse_time_range(start, end, range_preset)
    store = StatsStore()
    filter_kw = {}
    if group_id:
        filter_kw["group_id"] = group_id
    if service_name:
        filter_kw["service_name"] = service_name

    # ── Wave 1: ALL independent data sources in parallel ──
    from atticus.services.alert_analysis_service import fetch_alert_tickets

    cookie_header = request.headers.get("cookie") or ""
    prod_cookie = request.headers.get("X-Prod-Admin-Cookie")
    cookie = prod_cookie or cookie_header
    start_ms = int(s.timestamp() * 1000)
    end_ms = int(e.timestamp() * 1000)

    async def _safe_rhino() -> tuple:
        try:
            return await fetch_alert_tickets(
                cookie=cookie,
                group_id=group_id or "",
                start_time_ms=start_ms,
                end_time_ms=end_ms,
                page_no=1,
                page_size=1,
            )
        except Exception:
            logger.warning("Failed to fetch rhino tickets", exc_info=True)
            return ([], 0, True, None)

    (
        raw,
        trend_raw,
        agent_raw,
        report_raw,
        rhino_result,
        reported_ticket_ids,
        feedback_raw,
        feedback_adopted_tickets,
        app_fb_raw,
    ) = await asyncio.gather(
        store.realtime_alert_stats(s, e, **filter_kw),
        store.realtime_alert_trend(s, e, bucket_minutes=bucket, **filter_kw),
        store.realtime_alert_agent_ranking(s, e, **filter_kw),
        store.realtime_alert_report_stats(s, e, **filter_kw),
        _safe_rhino(),
        store.alert_reported_ticket_ids(s, e, group_id=group_id, service_name=service_name),
        store.realtime_alert_report_feedback(s, e, **filter_kw),
        store.alert_report_feedback_adopted_tickets(s, e, **filter_kw),
        store.alert_app_feedback_ranking(s, e, **filter_kw),
    )

    adopted_set = set(feedback_adopted_tickets or set())
    unadopted_ticket_ids = [tid for tid in (reported_ticket_ids or []) if tid not in adopted_set]

    discussed_unadopted_rows = await store.alert_discussed_ticket_details(
        s,
        e,
        ticket_ids=unadopted_ticket_ids,
        group_id=group_id,
        service_name=service_name,
        limit=200,
    )
    discussed_unadopted_details = [
        AlertDiscussUnadoptedItem(
            ticket_id=row.get("ticket_id", ""),
            report_trace_id=row.get("report_trace_id"),
            discuss_users=row.get("discuss_users", []),
            discuss_count=row.get("discuss_count", 0),
            last_discuss_at=row.get("last_discuss_at"),
            app_name=row.get("app_name"),
            group_id=row.get("group_id"),
            config_name=row.get("config_name"),
        )
        for row in discussed_unadopted_rows
    ]

    total = raw.get("total_analyses", 0)
    avg_dur = raw.get("avg_duration_ms")

    report_stats = None
    if report_raw.get("total_tickets", 0) > 0:
        report_stats = AlertReportUpdateStats(
            total_tickets=report_raw["total_tickets"],
            avg_reports=report_raw.get("avg_reports", 0),
            max_reports=report_raw.get("max_reports", 0),
            distribution=report_raw.get("distribution", []),
        )

    metrics = AlertStatsMetrics(
        total_analyses=total,
        analyze_count=raw.get("analyze_count", 0),
        reanalyze_count=raw.get("reanalyze_count", 0),
        unique_tickets=raw.get("unique_tickets", 0),
        discuss_count=raw.get("discuss_count", 0),
        discussed_unadopted_count=len(discussed_unadopted_details),
        avg_duration_ms=round(avg_dur, 1) if avg_dur else None,
        report_update_stats=report_stats,
    )

    trend_points = [
        AlertTrendPoint(
            time_bucket=r["time_bucket"],
            analyze_count=r.get("analyze_count", 0),
            reanalyze_count=r.get("reanalyze_count", 0),
            discuss_count=r.get("discuss_count", 0),
        )
        for r in trend_raw
    ]

    agent_ranking = [
        AlertAgentRankItem(
            agent_name=r["agent_name"],
            analyze_count=r.get("analyze_count", 0),
            avg_duration_ms=round(r["avg_duration_ms"], 1) if r.get("avg_duration_ms") else None,
        )
        for r in agent_raw
    ]

    # ── Rule ranking (default top 10 by analyze_count for backward compat) ──
    rule_ranking: list[AlertRuleRankItem] = []
    try:
        from atticus.services.influx_adoption_service import get_adoption_by_config

        rule_raw = await store.alert_rule_top(
            s,
            e,
            sort_by="analyze_count",
            sort_order=-1,
            limit=10,
            **filter_kw,
        )
        top_ids = [str(r.get("config_id", "")) for r in rule_raw]

        adopt_by_config: dict = {}
        try:
            adopt_by_config = await get_adoption_by_config(
                s,
                e,
                group_id=group_id,
                service_name=service_name,
                config_ids=top_ids,
            )
        except Exception:
            logger.warning("InfluxDB adoption supplement failed", exc_info=True)

        rule_ranking = [
            _build_rule_item(r, adopt_by_config.get(str(r.get("config_id", "")))) for r in rule_raw
        ]

        try:
            fb_map = await store.alert_rule_feedback_by_config(
                s,
                e,
                config_ids=[item.config_id for item in rule_ranking],
            )
            for item in rule_ranking:
                fb = fb_map.get(item.config_id)
                if fb and fb["total"] > 0:
                    item.feedback_rate = round(fb["feedback"] / fb["total"], 4)
                    item.useful_feedback_rate = round(fb["useful"] / fb["total"], 4)
        except Exception:
            logger.warning("Failed to supplement rule feedback rates", exc_info=True)
    except Exception:
        logger.exception("Failed to build rule ranking")

    if not rule_ranking:
        try:
            fallback_raw = await store.alert_rule_top(s, e, limit=10, **filter_kw)
            rule_ranking = [_build_rule_item(r, None) for r in fallback_raw]
        except Exception:
            logger.warning("Rule ranking fallback also failed", exc_info=True)

    # ── Report feedback stats (pure MongoDB) ──
    report_feedback: Optional[AlertReportFeedbackStats] = None
    if feedback_raw and feedback_raw.get("total_reports", 0) > 0:
        report_feedback = AlertReportFeedbackStats(
            total_reports=feedback_raw["total_reports"],
            feedback_reports=feedback_raw.get("feedback_reports", 0),
            adopted_reports=feedback_raw.get("adopted_reports", 0),
            adopted_ticket_count=feedback_raw.get("adopted_ticket_count", 0),
            adoption_rate=feedback_raw.get("adoption_rate", 0.0),
            feedback_rate=feedback_raw.get("feedback_rate", 0.0),
            by_version=[
                AlertReportFeedbackByVersionItem(
                    version=v.get("version", 0),
                    count=v.get("count", 0),
                    label=v.get("label") or f"第 {v.get('version', 0)} 版",
                    adoption_rate=float(v.get("adoption_rate", 0.0)),
                    adopt_share=float(v.get("adopt_share", 0.0)),
                )
                for v in feedback_raw.get("by_version", [])
            ],
        )

    app_feedback_ranking = [AlertAppFeedbackRankItem(**r) for r in (app_fb_raw or [])]

    body = AlertStatsBody(
        metrics=metrics,
        report_feedback=report_feedback,
        trend=trend_points,
        agent_ranking=agent_ranking,
        app_feedback_ranking=app_feedback_ranking,
        rule_ranking=rule_ranking,
        discussed_unadopted_details=discussed_unadopted_details,
    )
    return AlertStatsResponse(status=StatusInfo.success(), body=body)


# ------------------------------------------------------------------
# Alert rule ranking (server-side sort + top N)
# ------------------------------------------------------------------


@router.get("/alert-rule-ranking")
async def dashboard_alert_rule_ranking(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
    group_id: Optional[str] = Query(None),
    service_name: Optional[str] = Query(None),
    sort_by: Optional[str] = Query(None),
    sort_order: Optional[str] = Query("desc"),
    limit: int = Query(10, ge=1, le=100),
):
    """Return top-N alert rules with full enrichment and server-side sorting.

    Sorting fields: analyze_count, unique_tickets, feedback_rate,
    useful_feedback_rate, adoption_rate, first_adoption_rate, avg_duration_ms.
    """
    s, e, _ = _parse_time_range(start, end, range_preset)
    store = StatsStore()
    filter_kw: dict = {}
    if group_id:
        filter_kw["group_id"] = group_id
    if service_name:
        filter_kw["service_name"] = service_name

    effective_sort = sort_by if sort_by in _RULE_SORTABLE_FIELDS else None
    desc = sort_order != "asc"

    rule_ranking: list[AlertRuleRankItem] = []
    try:
        from atticus.services.influx_adoption_service import get_adoption_by_config

        if not effective_sort or effective_sort in _RULE_MONGO_NATIVE_SORT_FIELDS:
            mongo_sort = effective_sort or "analyze_count"
            mongo_order = -1 if desc else 1
            rule_raw = await store.alert_rule_top(
                s,
                e,
                sort_by=mongo_sort,
                sort_order=mongo_order,
                limit=limit,
                **filter_kw,
            )
        else:
            rule_raw = await store.alert_rule_all(s, e, **filter_kw)

        config_ids = [str(r.get("config_id", "")) for r in rule_raw]

        adopt_by_config: dict = {}
        try:
            adopt_by_config = await get_adoption_by_config(
                s,
                e,
                group_id=group_id,
                service_name=service_name,
                config_ids=config_ids,
            )
        except Exception:
            logger.warning("InfluxDB adoption supplement failed", exc_info=True)

        rule_ranking = [
            _build_rule_item(r, adopt_by_config.get(str(r.get("config_id", "")))) for r in rule_raw
        ]

        try:
            fb_map = await store.alert_rule_feedback_by_config(
                s,
                e,
                config_ids=[item.config_id for item in rule_ranking],
            )
            for item in rule_ranking:
                fb = fb_map.get(item.config_id)
                if fb and fb["total"] > 0:
                    item.feedback_rate = round(fb["feedback"] / fb["total"], 4)
                    item.useful_feedback_rate = round(fb["useful"] / fb["total"], 4)
        except Exception:
            logger.warning("Failed to supplement rule feedback rates", exc_info=True)

        if effective_sort and effective_sort not in _RULE_MONGO_NATIVE_SORT_FIELDS:
            rule_ranking = _sort_rule_items(rule_ranking, effective_sort, desc, limit)
    except Exception:
        logger.exception("Failed to build rule ranking")

    if not rule_ranking:
        try:
            fallback_raw = await store.alert_rule_top(s, e, limit=limit, **filter_kw)
            rule_ranking = [_build_rule_item(r, None) for r in fallback_raw]
        except Exception:
            logger.warning("Rule ranking fallback also failed", exc_info=True)

    return {
        "status": {"code": 0, "detail": ""},
        "body": {
            "rule_ranking": [item.model_dump() for item in rule_ranking],
        },
    }


# ------------------------------------------------------------------
# Alert filter options (Rhino groups + distinct services from request_logs)
# ------------------------------------------------------------------


@router.get("/alert-filter-options")
async def dashboard_alert_filter_options(request: Request):
    """Return filter options for alert tab.

    Groups: full list from Rhino alert-admin API.
    Services: union of distinct metadata.serviceName and metadata.appName from request_logs.
    """
    from atticus.services.alert_analysis_service import fetch_alert_groups

    cookie_header = request.headers.get("cookie") or ""
    prod_cookie = request.headers.get("X-Prod-Admin-Cookie")
    cookie = prod_cookie or cookie_header

    groups: list[dict] = []
    try:
        all_groups, _ = await fetch_alert_groups(cookie)
        groups = [{"id": g.id, "name": g.name} for g in all_groups]
    except Exception:
        logger.debug("Failed to fetch group list from Rhino", exc_info=True)

    services: list[str] = []
    store = StatsStore()
    if store.db is not None:
        collection = store.db[store.REQUEST_LOGS_COLLECTION]
        alert_filter = {"source": {"$in": ["alert_analysis", "alert_reanalyze"]}}
        svc_set: set[str] = set()
        for field in ("metadata.serviceName", "metadata.appName"):
            try:
                vals = await collection.distinct(
                    field,
                    {**alert_filter, field: {"$exists": True, "$ne": None}},
                )
                svc_set.update(str(v) for v in vals if v)
            except Exception:
                logger.debug("Failed to fetch distinct %s", field, exc_info=True)
        services = sorted(svc_set)

    return {
        "status": {"code": 0, "detail": ""},
        "body": {"groups": groups, "services": services},
    }


# ------------------------------------------------------------------
# Inspection stats
# ------------------------------------------------------------------


_INSPECTION_SORTABLE_FIELDS = frozenset(
    {
        "run_count",
        "adoption_rate",
        "feedback_rate",
        "first_adoption_rate",
        "avg_duration_ms",
        "manual_feedback_rate",
        "scheduled_avg_duration_ms",
    }
)


def _sort_inspection_task_ranking(
    items: list[InspectionTaskAdoptionRankItem],
    sort_by: str | None,
    desc: bool,
    limit: int = 10,
) -> list[InspectionTaskAdoptionRankItem]:
    field = sort_by if sort_by in _INSPECTION_SORTABLE_FIELDS else "run_count"

    def _key(item: InspectionTaskAdoptionRankItem):
        val = getattr(item, field, None)
        is_null = val is None or (isinstance(val, float) and math.isnan(val))
        if is_null:
            return (1, 0, item.task_id or "")
        return (0, -val if desc else val, item.task_id or "")

    return sorted(items, key=_key)[:limit]


@router.get("/inspection-stats", response_model=InspectionStatsResponse)
async def dashboard_inspection_stats(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
    sort_by: Optional[str] = Query(None),
    sort_order: Optional[str] = Query("desc"),
) -> InspectionStatsResponse:
    s, e, bucket = _parse_time_range(start, end, range_preset)
    store = StatsStore()

    stats_task = store.realtime_inspection_stats(s, e, bucket_minutes=bucket)

    async def _fetch_task_info():
        """Fetch enabled/disabled counts and build task_id -> name map."""
        try:
            from atticus.infra.inspection_store import InspectionTaskStore

            task_store = InspectionTaskStore()
            (enabled_docs, enabled_total), (disabled_docs, disabled_total) = await asyncio.gather(
                task_store.list_tasks(skip=0, limit=500, enabled=True),
                task_store.list_tasks(skip=0, limit=500, enabled=False),
            )
            name_map: dict[str, str] = {}
            for doc in enabled_docs + disabled_docs:
                tid = str(doc.get("_id", ""))
                name_map[tid] = doc.get("name") or tid
            return enabled_total, disabled_total, name_map
        except Exception:
            logger.debug("Failed to fetch inspection task info", exc_info=True)
            return 0, 0, {}

    raw, (enabled_tasks, disabled_tasks, task_name_map) = await asyncio.gather(
        stats_task,
        _fetch_task_info(),
    )

    total_runs = raw.get("total_runs", 0)
    error_count = raw.get("error_count", 0)
    success_count = raw.get("success_count", total_runs - error_count)
    success_rate = round(success_count / total_runs, 4) if total_runs > 0 else 0.0

    def _percentile(sorted_vals: list[float], p: float) -> float:
        if not sorted_vals:
            return 0.0
        k = (len(sorted_vals) - 1) * p
        f = int(k)
        c = f + 1 if f + 1 < len(sorted_vals) else f
        return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)

    def _build_task_item(t: dict) -> InspectionTaskRankItem | None:
        tid = t.get("task_id") or ""
        if not tid:
            return None
        durations = sorted(d for d in (t.get("durations") or []) if d is not None and d > 0)
        return InspectionTaskRankItem(
            task_id=str(tid),
            task_name=task_name_map.get(tid, str(tid)),
            agent_name=t.get("agent_name") or "",
            run_count=t.get("run_count", 0),
            scheduled_run_count=t.get("scheduled_run_count", 0),
            manual_run_count=t.get("manual_run_count", 0),
            success_count=t.get("success_count", 0),
            error_count=t.get("error_count", 0),
            success_rate=t.get("success_rate", 0.0),
            avg_duration_ms=t.get("avg_duration_ms"),
            p50_duration_ms=round(_percentile(durations, 0.5), 1) if durations else None,
            p95_duration_ms=round(_percentile(durations, 0.95), 1) if durations else None,
            max_duration_ms=max(durations) if durations else None,
            last_run=t.get("last_run"),
        )

    task_ranking = [
        item for t in raw.get("task_ranking", []) if (item := _build_task_item(t)) is not None
    ]
    duration_ranking = sorted(
        [item for item in task_ranking if item.avg_duration_ms is not None],
        key=lambda x: x.avg_duration_ms or 0,
        reverse=True,
    )

    trend = [
        InspectionTrendPoint(
            time_bucket=p["time_bucket"],
            run_count=p.get("run_count", 0),
            scheduled_run_count=p.get("scheduled_run_count", 0),
            manual_run_count=p.get("manual_run_count", 0),
            success_count=p.get("success_count", 0),
            error_count=p.get("error_count", 0),
        )
        for p in raw.get("trend", [])
    ]

    d = raw.get("discuss", {})
    discuss = InspectionDiscussStats(
        total_discuss=d.get("total_discuss", 0),
        unique_users=d.get("unique_users", 0),
        unique_reports=d.get("unique_reports", 0),
    )

    model_distribution = [
        InspectionModelItem(
            model=m.get("model", "unknown"),
            run_count=m.get("run_count", 0),
            unique_tasks=m.get("unique_tasks", 0),
        )
        for m in raw.get("model_distribution", [])
    ]

    agent_ranking = [
        InspectionAgentItem(
            agent_name=a.get("agent_name", ""),
            run_count=a.get("run_count", 0),
            success_count=a.get("success_count", 0),
            error_count=a.get("error_count", 0),
        )
        for a in raw.get("agent_ranking", [])
    ]

    adoption_raw = raw.get("adoption") or {}
    fb_reports = adoption_raw.get("feedback_reports", 0)
    auto_fb_reports = adoption_raw.get("auto_feedback_reports", 0)
    manual_fb_reports = fb_reports - auto_fb_reports
    adoption = InspectionAdoptionStats(
        total_reports=adoption_raw.get("total_reports", 0),
        adopted_reports=adoption_raw.get("adopted_reports", 0),
        adoption_count=adoption_raw.get("adoption_count", adoption_raw.get("adopted_reports", 0)),
        adopted_ticket_count=adoption_raw.get("adopted_ticket_count", 0),
        adoption_rate=adoption_raw.get("adoption_rate", 0.0),
        feedback_reports=fb_reports,
        auto_feedback_reports=auto_fb_reports,
        manual_feedback_reports=manual_fb_reports,
        unfeedback_reports=adoption_raw.get("unfeedback_reports", 0),
        avg_adopted_version=adoption_raw.get("avg_adopted_version"),
        feedback_rate=adoption_raw.get("feedback_rate", 0.0),
        by_version=[
            InspectionAdoptionByVersionItem(
                version=v.get("version", 0),
                count=v.get("count", 0),
                label=v.get("label")
                or (f"第 {v.get('version', 0)} 版" if v.get("version") else ""),
                adoption_rate=float(v.get("adoption_rate", 0.0)),
                adopt_share=float(v.get("adopt_share", 0.0)),
            )
            for v in adoption_raw.get("by_version", [])
        ],
    )

    task_adoption_map: dict[str, dict] = {
        str(x.get("task_id", "")): x
        for x in (adoption_raw.get("task_adoption") or [])
        if x.get("task_id")
    }
    run_by_task: dict[str, InspectionTaskRankItem] = {}
    raw_by_task: dict[str, dict] = {}
    for t in raw.get("task_ranking_extended") or []:
        item = _build_task_item(t)
        if item:
            run_by_task[item.task_id] = item
            raw_by_task[item.task_id] = t

    candidate_ids = set(run_by_task.keys()) | set(task_adoption_map.keys())
    adoption_task_ranking: list[InspectionTaskAdoptionRankItem] = []
    for tid in candidate_ids:
        tr = run_by_task.get(tid)
        ta = task_adoption_map.get(tid) or {}
        rc = int(ta.get("report_count", 0))
        src = int(ta.get("scheduled_report_count", rc))
        arc = int(ta.get("adopted_report_count", 0))
        frc = int(ta.get("feedback_report_count", 0))
        mfc = int(ta.get("manual_feedback_count", 0))
        ar = round(arc / src, 4) if src > 0 else 0.0
        fr = round(frc / src, 4) if src > 0 else 0.0
        mfr = round(mfc / src, 4) if src > 0 else 0.0
        far = float(ta.get("first_adoption_rate", 0.0))
        run_count = tr.run_count if tr else 0
        scheduled_run_count = tr.scheduled_run_count if tr else 0
        manual_run_count = tr.manual_run_count if tr else 0
        # 把反馈率回填到 extended 的 item：使 task_ranking_extended 里排名靠后的任务
        # 也带反馈率（不受 adoption 榜 Top10 截断影响）。
        # 分母用 run_count（全部执行次数，含手动），与 skill 明细展示的记录范围（request_logs
        # 全部执行）对齐——避免"头行按定时口径=100%、明细含手动 9 条里 2 条无反馈"的矛盾。
        # 分母 0 → None（前端显示 "-"）。注意：adoption_task_ranking.feedback_rate（下方 fr）
        # 仍用 scheduled_report_count 口径不变，供前端采纳率图表使用。
        if tr is not None:
            tr.feedback_rate = round(frc / run_count, 4) if run_count > 0 else None
        if run_count == 0 and rc == 0:
            continue
        adoption_task_ranking.append(
            InspectionTaskAdoptionRankItem(
                task_id=tid,
                task_name=(tr.task_name if tr else task_name_map.get(tid, tid)),
                run_count=run_count,
                success_count=tr.success_count if tr else 0,
                manual_run_count=manual_run_count,
                scheduled_run_count=scheduled_run_count,
                report_count=rc,
                scheduled_report_count=src,
                adopted_report_count=arc,
                adoption_rate=ar,
                feedback_rate=fr,
                manual_feedback_rate=mfr,
                first_adoption_rate=far,
                avg_duration_ms=tr.avg_duration_ms if tr else None,
                scheduled_avg_duration_ms=raw_by_task.get(tid, {}).get("scheduled_avg_duration_ms"),
            ),
        )

    metrics = InspectionStatsMetrics(
        total_runs=total_runs,
        scheduled_runs=raw.get("scheduled_runs", 0),
        manual_runs=raw.get("manual_runs", 0),
        success_count=success_count,
        error_count=error_count,
        unique_tasks=raw.get("unique_tasks", 0),
        enabled_tasks=enabled_tasks,
        disabled_tasks=disabled_tasks,
        avg_duration_ms=raw.get("avg_duration_ms"),
        scheduled_avg_duration_ms=raw.get("scheduled_avg_duration_ms"),
        success_rate=success_rate,
        task_ranking=task_ranking,
        # extended：Top200 任务（含 agent_name），供 skill 做业务线归属下钻，避免 Top10 截断。
        # run_by_task 已由 task_ranking_extended 逐条 _build_task_item 而来，按 run_count 降序。
        task_ranking_extended=sorted(
            run_by_task.values(), key=lambda x: x.run_count, reverse=True
        ),
        duration_ranking=duration_ranking,
        trend=trend,
        discuss=discuss,
        model_distribution=model_distribution,
        agent_ranking=agent_ranking,
        adoption=adoption,
        adoption_task_ranking=_sort_inspection_task_ranking(
            adoption_task_ranking,
            sort_by,
            sort_order != "asc",
        ),
    )
    return InspectionStatsResponse(status=StatusInfo.success(), body=metrics)


# ------------------------------------------------------------------
# Langfuse metrics
# ------------------------------------------------------------------


@router.get("/langfuse-metrics", response_model=LangfuseMetricsResponse)
async def dashboard_langfuse_metrics(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query("1d"),
) -> LangfuseMetricsResponse:
    import time as _time

    t0 = _time.monotonic()
    from atticus.services.langfuse_metrics_service import get_langfuse_metrics

    s, e, _ = _parse_time_range(start, end, range_preset)
    raw = await get_langfuse_metrics(s, e)
    logger.info(
        "[langfuse-metrics] took %.0fms (enabled=%s)",
        (_time.monotonic() - t0) * 1000,
        raw.get("enabled"),
    )

    if not raw.get("enabled"):
        body = LangfuseMetricsBody(enabled=False)
        return LangfuseMetricsResponse(status=StatusInfo.success(), body=body)

    model_dist = [
        LangfuseModelItem(model=m["model"], count=m["count"], tokens=m["tokens"])
        for m in raw.get("model_distribution", [])
    ]

    body = LangfuseMetricsBody(
        enabled=True,
        trace_count=raw.get("trace_count", 0),
        total_tokens=raw.get("total_tokens", 0),
        input_tokens=raw.get("input_tokens", 0),
        output_tokens=raw.get("output_tokens", 0),
        total_cost=raw.get("total_cost", 0.0),
        avg_latency_ms=raw.get("avg_latency_ms"),
        model_distribution=model_dist,
        daily_usage=raw.get("daily_usage", []),
    )
    return LangfuseMetricsResponse(status=StatusInfo.success(), body=body)


# ------------------------------------------------------------------
# Tag stats（按业务线聚合，标签作筛选；路由路径沿用 /tag-stats）
# ------------------------------------------------------------------


async def _load_stats_context(s: datetime, e: datetime) -> dict[str, Any]:
    """加载 /tag-stats 与 /tag-aggregate 共用的聚合上下文。

    返回 ``{agent_line_map, agent_tag_map, group_line_map, group_tag_map,
    cost_by_agent}``。``cost_by_agent`` 失败降级为空 dict（花费列留空即可，
    不阻断整表统计）。
    """
    from atticus.infra.agent_config_store import AgentConfigStore
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore
    from atticus.services.langfuse_quality_read_service import get_cost_by_agent

    agent_line_map, agent_tag_map = await AgentConfigStore().line_tag_maps()
    group_line_map, group_tag_map = await AlertGroupTagStore().group_line_tag_maps()
    try:
        cost_by_agent = await get_cost_by_agent(s, e)
    except Exception as err:
        logger.warning("get_cost_by_agent failed: %s", err)
        cost_by_agent = {}
    return {
        "agent_line_map": agent_line_map,
        "agent_tag_map": agent_tag_map,
        "group_line_map": group_line_map,
        "group_tag_map": group_tag_map,
        "cost_by_agent": cost_by_agent,
    }


@router.get("/tag-stats")
async def dashboard_tag_stats(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    business_lines: Optional[list[str]] = Query(None),
    tags: Optional[list[str]] = Query(None),
    sort_by: str = Query("llm_cost"),
    sort_order: str = Query("desc"),
):
    """按业务线聚合统计（agent + 告警值班组各自的业务线，标签作筛选）。"""
    s, e, _ = _parse_time_range(start, end, range_preset or "7d")
    ctx = await _load_stats_context(s, e)

    result = await StatsStore().aggregate_by_business_line(
        s,
        e,
        agent_line_map=ctx["agent_line_map"],
        group_line_map=ctx["group_line_map"],
        cost_by_agent=ctx["cost_by_agent"],
        agent_tag_map=ctx["agent_tag_map"],
        group_tag_map=ctx["group_tag_map"],
        tags_filter=tags,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    # business_lines 多选筛选：保留命中行 + (未填业务线) 兜底行
    if business_lines:
        wanted = set(business_lines)
        result["rows"] = [
            r
            for r in result.get("rows", [])
            if r.get("business_line") in wanted
            or r.get("business_line") == StatsStore.NO_LINE_ROW
        ]
        # 筛选后重算总花费，保证 total_cost 与可见行 llm_cost 之和一致
        result["total_cost"] = round(
            sum(float(r.get("llm_cost") or 0.0) for r in result["rows"]), 2
        )

    rng = result.get("range", {})
    return {
        "status": StatusInfo.success(),
        "body": {
            "range": {
                "start": rng.get("start").isoformat() if rng.get("start") else None,
                "end": rng.get("end").isoformat() if rng.get("end") else None,
            },
            "rows": result.get("rows", []),
            "total_cost": result.get("total_cost", 0.0),
        },
    }


@router.get("/cost-breakdown")
async def dashboard_cost_breakdown(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
) -> CostBreakdownResponse:
    """花费下钻：按 Agent / 告警值班组(groupId) / 巡检任务(task_id) 聚合 llm_cost。

    口径（与 stats_store.SOURCE_LABEL_MAP 对齐）：
    - 告警花费 = ``alert_analysis + alert_reanalyze``（**不含** alert_discuss）
    - 巡检花费 = ``inspection``
    - 仅统计 ``llm_cost > 0`` 的 request_log；无回填时各榜为空，永不抛。

    group_id → 组名 / task_id → 任务名的 join 放在调用方（skill）做，本接口只回原始
    维度键，避免耦合外部 Rhino / 巡检服务、拖慢响应。
    """
    from atticus.infra.database import RequestLogStore
    from atticus.services.langfuse_quality_read_service import get_cost_by_agent

    s, e, _ = _parse_time_range(start, end, range_preset or "7d")
    store = RequestLogStore()

    # 逐个降级：任一子聚合失败只影响对应榜单，其余照常返回（与 docstring
    # 「无回填时各榜为空、永不抛」一致）。
    cost_by_agent, by_group, by_task, by_source = await asyncio.gather(
        get_cost_by_agent(s, e),
        store.aggregate_cost_by_alert_group(s, e, limit=limit),
        store.aggregate_cost_by_inspection_task(s, e, limit=limit),
        store.aggregate_cost_by_source_category(s, e),
        return_exceptions=True,
    )
    for _name, _val in (
        ("cost_by_agent", cost_by_agent),
        ("by_alert_group", by_group),
        ("by_inspection_task", by_task),
        ("by_source", by_source),
    ):
        if isinstance(_val, Exception):
            logger.warning("cost-breakdown %s failed: %s", _name, _val)
    cost_by_agent = cost_by_agent if isinstance(cost_by_agent, dict) else {}
    by_group = by_group if isinstance(by_group, list) else []
    by_task = by_task if isinstance(by_task, list) else []
    by_source = by_source if isinstance(by_source, dict) else {}

    by_source = by_source or {}
    source_cat = CostBySourceCategory(
        alert=float(by_source.get("alert") or 0.0),
        inspection=float(by_source.get("inspection") or 0.0),
        conversation=float(by_source.get("conversation") or 0.0),
        other=float(by_source.get("other") or 0.0),
    )

    agent_items = sorted(
        (
            CostByAgentItem(agent_name=name, cost=round(float(cost), 6))
            for name, cost in (cost_by_agent or {}).items()
        ),
        key=lambda x: x.cost,
        reverse=True,
    )[:limit]

    group_items = [
        CostByAlertGroupItem(
            group_id=g.get("group_id") or "",
            cost=float(g.get("cost") or 0.0),
            trace_count=int(g.get("trace_count") or 0),
        )
        for g in (by_group or [])
    ]
    task_items = [
        CostByInspectionTaskItem(
            task_id=t.get("task_id") or "",
            cost=float(t.get("cost") or 0.0),
            trace_count=int(t.get("trace_count") or 0),
        )
        for t in (by_task or [])
    ]

    total_cost = round(
        source_cat.alert + source_cat.inspection
        + source_cat.conversation + source_cat.other,
        6,
    )

    return CostBreakdownResponse(
        status=StatusInfo.success(),
        body=CostBreakdownBody(
            total_cost=total_cost,
            by_source=source_cat,
            by_agent=agent_items,
            by_alert_group=group_items,
            by_inspection_task=task_items,
        ),
    )


# ------------------------------------------------------------------
# Tag aggregate（按标签聚合，与业务线正交的第二维度，标签可重复计数）
# ------------------------------------------------------------------


@router.get("/tag-aggregate")
async def dashboard_tag_aggregate(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    business_lines: Optional[list[str]] = Query(None),
    sort_by: str = Query("llm_cost"),
    sort_order: str = Query("desc"),
):
    """按自由标签聚合统计（每标签一行；同一对象多标签会重复计数）。

    与 ``/tag-stats``（按业务线聚合、标签作筛选）不同，这里以标签为聚合主维。
    ``business_lines`` 可选：传入则只统计属于这些业务线的对象（"业务线内标签"
    视图），不传则为跨业务线"全局标签"视图。
    """
    s, e, _ = _parse_time_range(start, end, range_preset or "7d")
    ctx = await _load_stats_context(s, e)

    result = await StatsStore().aggregate_by_tag(
        s,
        e,
        agent_line_map=ctx["agent_line_map"],
        group_line_map=ctx["group_line_map"],
        agent_tag_map=ctx["agent_tag_map"],
        group_tag_map=ctx["group_tag_map"],
        cost_by_agent=ctx["cost_by_agent"],
        business_lines=business_lines,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    rng = result.get("range", {})
    return {
        "status": StatusInfo.success(),
        "body": {
            "range": {
                "start": rng.get("start").isoformat() if rng.get("start") else None,
                "end": rng.get("end").isoformat() if rng.get("end") else None,
            },
            "rows": result.get("rows", []),
            "total_cost": result.get("total_cost", 0.0),
        },
    }


# ------------------------------------------------------------------
# Record details（单条记录明细，下钻最深层；按 group/agent/task 列单条）
# ------------------------------------------------------------------

_RECORD_DIMENSION_SOURCES: dict[str, list[str]] = {
    "alert": ["alert_analysis", "alert_reanalyze"],
    "inspection": ["inspection"],
    "conversation": ["chat_send", "open_chat", "open_chat_mcp"],
}


def _truncate(text: Optional[str], limit: int = 200) -> str:
    s = (text or "").strip().replace("\n", " ")
    if len(s) > limit:
        return s[:limit] + "…"
    return s


@router.get("/entity-feedback")
async def dashboard_entity_feedback(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
):
    """实体级反馈率统计：告警值班组 + Agent（巡检维度）。

    用于报告"数据明细"里实体明细表的反馈率列。两个 map 都按 ``feedback / total``
    口径（feedback = useful + not_useful 之和，即"已获人工反馈占比"），与总览主表
    那两列反馈率口径一致。返回的 ``feedback / total`` 为原始计数，前端自行计算占比。
    """
    s, e, _ = _parse_time_range(start, end, range_preset or "7d")
    store = StatsStore()
    alert_rows = await store.alert_report_feedback_by_group(s, e)
    insp_by_agent = await store.inspection_feedback_by_agent(s, e)
    total_by_agent = await store.agent_total_feedback(s, e)

    by_alert_group = {
        str(r["group_id"]): {
            "feedback": int(r.get("feedback", 0)),
            "total": int(r.get("total", 0)),
        }
        for r in alert_rows
        if r.get("group_id") is not None
    }
    # by_agent_inspection：仅巡检 report 维度（保留，总览主表巡检反馈率列用）。
    by_agent_inspection = {
        name: {"feedback": int(v.get("feedback", 0)), "total": int(v.get("total", 0))}
        for name, v in insp_by_agent.items()
    }
    # by_agent_total：agent 全维度反馈触达率（告警+对话+巡检，双源去重）。数据明细 agent
    # 行的反馈率用这个——只算巡检会虚高（纯巡检 agent 恒 ~100%）。
    by_agent_total = {
        name: {"feedback": int(v.get("feedback", 0)), "total": int(v.get("total", 0))}
        for name, v in total_by_agent.items()
    }
    return {
        "status": StatusInfo.success(),
        "body": {
            "by_alert_group": by_alert_group,
            "by_agent_inspection": by_agent_inspection,
            "by_agent_total": by_agent_total,
        },
    }


@router.get("/record-details")
async def dashboard_record_details(
    dimension: str = Query(..., description="alert | inspection | conversation"),
    group_id: Optional[str] = Query(None),
    agent_name: Optional[str] = Query(None),
    task_id: Optional[str] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    """按 group/agent/task 列出单条记录明细（报告 L4 下钻数据源）。

    - ``dimension=alert``：按 ``group_id`` 过滤告警分析记录
    - ``dimension=inspection``：按 ``task_id`` 过滤巡检执行记录
    - ``dimension=conversation``：按 ``agent_name`` 过滤对话记录
    """
    sources = _RECORD_DIMENSION_SOURCES.get(dimension)
    if not sources:
        return {
            "status": StatusInfo.error("invalid dimension"),
            "body": {"items": [], "total": 0},
        }

    s, e, _ = _parse_time_range(start, end, range_preset or "7d")

    docs, total = await StatsStore().list_request_logs(
        sources=sources,
        group_id=group_id,
        agent_name=agent_name,
        task_id=task_id,
        start=s,
        end=e,
        skip=skip,
        limit=limit,
    )

    items = []
    for d in docs:
        meta = d.get("metadata") or {}
        ts = d.get("timestamp")
        items.append(
            {
                "trace_id": d.get("trace_id"),
                "ticket_id": d.get("ticket_id"),
                "agent_name": d.get("agent_name"),
                "source": d.get("source"),
                "query": _truncate(d.get("query")),
                "feedback": d.get("feedback"),
                "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else ts,
                "cost": round(float(d.get("llm_cost") or 0.0), 6),
                "duration_ms": meta.get("duration_ms"),
            }
        )

    return {
        "status": StatusInfo.success(),
        "body": {"items": items, "total": int(total)},
    }


@router.get("/rule-details")
async def dashboard_rule_details(
    group_id: str = Query(..., description="告警值班组 groupId"),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
):
    """某告警组下按告警规则聚合的明细（报告告警组 L4 展开数据源）。

    每条规则一行：最后分析时间 / 规则名 / 分析 agent / 分析次数 /
    反馈（有用、无用）/ 花费 / 平均时长。
    """
    s, e, _ = _parse_time_range(start, end, range_preset or "7d")
    rows = await StatsStore().alert_rule_details_by_group(
        s, e, group_id=group_id, limit=limit
    )
    items = []
    for r in rows:
        ts = r.get("last_analyzed_at")
        items.append(
            {
                "config_id": str(r.get("config_id") or ""),
                "config_name": r.get("config_name") or "-",
                "agent_name": r.get("agent_name"),
                "last_analyzed_at": ts.isoformat() if hasattr(ts, "isoformat") else ts,
                "analyze_count": int(r.get("analyze_count") or 0),
                "cost": round(float(r.get("cost") or 0.0), 6),
                "useful": int(r.get("useful") or 0),
                "not_useful": int(r.get("not_useful") or 0),
                "avg_duration_ms": r.get("avg_duration_ms"),
            }
        )
    return {"status": StatusInfo.success(), "body": {"items": items}}


@router.get("/group-tags")
async def dashboard_group_tags():
    """值班组 → 业务线 / 标签映射（只读代理，无需登录）。

    与 ``/atticus/alert-analysis/group-tags`` 返回同构，但挂在无鉴权的 dashboard
    router 下，供 atticus-stats 报告脱离 cookie 取数。原告警管理接口的登录校验不受影响。
    """
    from atticus.infra.alert_group_tag_store import AlertGroupTagStore

    rows = await AlertGroupTagStore().list_all()
    return {"status": StatusInfo.success(), "body": {"data": rows}}
