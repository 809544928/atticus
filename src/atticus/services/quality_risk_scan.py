"""Quality-risk scan pipeline (revamped).

Two-stage flow per scan batch:

1. **Phase 1 (code / rules)** — ``services.quality_risk_service.collect_candidates``
   streams Langfuse public API, detects anomalies, deduplicates, ranks, and
   enforces the candidate cap. Produces a ``ScanResult``.

2. **Phase 2 (LLM / Analyst)** — A single ``LangfuseAnalystAgent`` run consumes
   the candidates, performs internal triage (audit via ``record_triage_result``),
   deep-dives via tRPC tools, and calls ``write_report`` to save a unified
   report whose ``ticket_id == scan_id``.

Persistence:
- One ``request_logs`` doc per scan (source=``quality_risk``,
  ticket_id=``scan_id``). Its ``metadata`` carries scan stats, candidates
  summary, and the parsed ``triage_result``.
- One ``reports`` doc per scan (report_type=``quality_risk``,
  ticket_id=``scan_id``) — written by the Agent's ``write_report`` tool call.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from atticus.infra import dynamic_settings
from atticus.models.quality_risk_schemas import (
    CaseSummary,
    ScanResult,
    ScanStatus,
    TriageCase,
    TriageResult,
)

logger = logging.getLogger(__name__)

_TZ_SH = ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------------------
# Deeplink helpers (kept here so API layer + service share the same logic)
# ---------------------------------------------------------------------------


def build_langfuse_url(entity: str, entity_id: str) -> str:
    """Build a UI deep-link to the Langfuse trace/session view."""

    host = (getattr(dynamic_settings, "langfuse_host", None) or "").rstrip("/")
    # host = "https://langfuse.fintopia.tech/"
    if not host or not entity_id:
        return ""
    pid = (getattr(dynamic_settings, "langfuse_project_id", None) or "").strip()
    # pid = "cmmylb9w50009pn07d4gk64yv"
    if not pid:
        return ""
    if entity == "session":
        return f"{host}/project/{pid}/sessions/{quote(entity_id, safe='')}"
    return f"{host}/project/{pid}/traces?peek={quote(entity_id, safe='')}"


def langfuse_entity_for_ticket_id(ticket_id: str, risk_types: list[str]) -> tuple[str, str]:
    """Legacy helper kept for backwards-compat in dashboard rendering."""
    if "high_cost_session" in (risk_types or []):
        return "session", ticket_id
    return "trace", ticket_id


# ---------------------------------------------------------------------------
# Agent query builder
# ---------------------------------------------------------------------------


def _serialize_candidate(c: CaseSummary) -> dict[str, Any]:
    """Lightweight dict form of a CaseSummary for the Analyst prompt / metadata."""
    return {
        "ticket_id": c.ticket_id,
        "entity": c.entity,
        "risk_types": list(c.risk_types),
        "risk_level": c.risk_level.value if hasattr(c.risk_level, "value") else str(c.risk_level),
        "severity_score": c.severity_score,
        "agent_name": c.agent_name,
        "user_id": c.user_id,
        "session_id": c.session_id,
        "langfuse_url": c.langfuse_url,
        "key_metrics": c.key_metrics,
        "triggered_at": c.triggered_at.isoformat() if c.triggered_at else None,
    }


def _build_analyst_query(
    *,
    scan_id: str,
    scan_start: datetime,
    scan_end: datetime,
    scan: ScanResult,
) -> str:
    """Compose the user message sent to the Analyst Agent."""
    import json

    _shanghai = ZoneInfo("Asia/Shanghai")
    _start_sh = (
        scan_start.astimezone(_shanghai)
        if scan_start.tzinfo
        else scan_start.replace(tzinfo=timezone.utc).astimezone(_shanghai)
    )
    _end_sh = (
        scan_end.astimezone(_shanghai)
        if scan_end.tzinfo
        else scan_end.replace(tzinfo=timezone.utc).astimezone(_shanghai)
    )
    payload = {
        "scan_id": scan_id,
        "scan_window": {
            "start": _start_sh.strftime("%Y-%m-%d %H:%M:%S"),
            "end": _end_sh.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "anomaly_stats": scan.anomaly_stats.model_dump(),
        "total_traces_scanned": scan.total_traces_scanned,
        "total_observations_scanned": scan.total_observations_scanned,
        "dropped_by_cap": scan.dropped_by_cap,
        "candidates": [_serialize_candidate(c) for c in scan.candidates],
    }

    return (
        "以下是本次 Langfuse 扫描批次的候选数据与统计摘要。"
        "请严格按 system prompt 中的三阶段流程（Stage A 内部 Triage → Stage B 深度分析 → Stage C 报告生成）处理。\n\n"
        "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n```"
    )


# ---------------------------------------------------------------------------
# Parse triage result from Agent run output
# ---------------------------------------------------------------------------


def _extract_triage_result(run_result: Any) -> TriageResult | None:
    """Walk the LangGraph final state's messages for a ``record_triage_result`` tool call.

    Returns the parsed ``TriageResult`` or ``None`` if the Agent never called it
    (which itself is a protocol violation worth logging).
    """
    if not isinstance(run_result, dict):
        return None
    messages = run_result.get("messages") or []
    for m in messages:
        tool_calls = getattr(m, "tool_calls", None)
        if not tool_calls:
            if isinstance(m, dict):
                tool_calls = m.get("tool_calls")
        if not tool_calls:
            continue
        for call in tool_calls:
            name = call.get("name") if isinstance(call, dict) else getattr(call, "name", None)
            if name != "record_triage_result":
                continue
            args = call.get("args") if isinstance(call, dict) else getattr(call, "args", None)
            if not isinstance(args, dict):
                continue
            try:

                def _sample_ids(x: dict) -> list[str]:
                    raw = x.get("same_category_sample_ids") or []
                    if not isinstance(raw, list):
                        return []
                    return [str(v) for v in raw if v]

                worthy = [
                    TriageCase(
                        ticket_id=str(x.get("ticket_id", "")),
                        category=str(x.get("category", "")),
                        reason=str(x.get("reason", "")),
                        same_category_sample_ids=_sample_ids(x),
                    )
                    for x in (args.get("worthy_cases") or [])
                    if isinstance(x, dict) and x.get("ticket_id")
                ]
                dropped = [
                    TriageCase(
                        ticket_id=str(x.get("ticket_id", "")),
                        category=str(x.get("category", "")),
                        reason=str(x.get("reason", "")),
                    )
                    for x in (args.get("dropped_cases") or [])
                    if isinstance(x, dict) and x.get("ticket_id")
                ]
                return TriageResult(worthy_cases=worthy, dropped_cases=dropped)
            except Exception:
                logger.warning("failed to parse record_triage_result args", exc_info=True)
                return None
    return None


def _extract_final_answer(run_result: Any) -> str:
    if not isinstance(run_result, dict):
        return ""
    messages = run_result.get("messages") or []
    if not messages:
        return ""
    last = messages[-1]
    if isinstance(last, dict):
        return str(last.get("content", ""))
    return str(getattr(last, "content", "") or "")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


async def _run_analyst_for_scan(
    *,
    scan_id: str,
    scan_start: datetime,
    scan_end: datetime,
    scan: ScanResult,
) -> dict[str, Any]:
    """Invoke the LangfuseAnalystAgent for the scan batch and persist logs/report.

    Returns a dict summarising the outcome (status, report_id, triage counts).
    """
    from atticus.agents.endpoints.langfuse_analyst import get_langfuse_analyst_agent
    from atticus.infra.database import RequestLogStore
    from atticus.infra.report_store import ReportStore
    from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
    from atticus.infra.trace_lifecycle import (
        register_trace as lifecycle_register,
    )
    from atticus.infra.trace_lifecycle import (
        unregister_trace as lifecycle_unregister,
    )
    from atticus.services.agent_run_service import build_agent_run_context

    llm_trace_id = generate_trace_id()
    session_id = generate_session_id()

    log_store = RequestLogStore()

    candidates_payload = [_serialize_candidate(c) for c in scan.candidates]

    metadata_base: dict[str, Any] = {
        "scan_id": scan_id,
        "scan_start": scan_start.isoformat(),
        "scan_end": scan_end.isoformat(),
        "anomaly_stats": scan.anomaly_stats.model_dump(),
        "total_traces_scanned": scan.total_traces_scanned,
        "total_observations_scanned": scan.total_observations_scanned,
        "dropped_by_cap": scan.dropped_by_cap,
        "candidates": candidates_payload,
        "status": ScanStatus.ANALYZING.value,
    }

    query = _build_analyst_query(
        scan_id=scan_id,
        scan_start=scan_start,
        scan_end=scan_end,
        scan=scan,
    )

    log_id = await log_store.log_request(
        trace_id=llm_trace_id,
        query=f"质量风控扫描 scan_id={scan_id} candidates={len(scan.candidates)}",
        agent_name="langfuse-analyst-agent",
        user_id=None,
        session_id=session_id,
        ticket_id=scan_id,
        source="quality_risk",
        metadata=metadata_base,
    )
    if not log_id:
        logger.error("quality_risk_scan: failed to persist request_log for scan_id=%s", scan_id)
        return {
            "scan_id": scan_id,
            "status": ScanStatus.FAILED.value,
            "report_id": "",
            "triage": None,
            "error": "request_log_insert_failed",
        }

    acquired, _count, _limit = await lifecycle_register(
        llm_trace_id,
        "langfuse-analyst-agent",
        source="quality_risk",
        enforce_limit=True,
    )
    if not acquired:
        logger.warning(
            "quality_risk_scan: per-agent limit reached, skipping scan, scan_id=%s",
            scan_id,
        )
        return {
            "scan_id": scan_id,
            "status": ScanStatus.FAILED.value,
            "report_id": "",
            "triage": None,
            "error": "per_agent_limit_reached",
        }

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=llm_trace_id,
        payload=None,
        request_from=None,
        ticket_id=scan_id,
        source="quality_risk",
    )
    context["langfuse_extra_tags"] = ["quality_risk"]
    context["investigation_context"] = {
        "source": "quality_risk",
        "scan_id": scan_id,
        "scan_window_start": scan_start.isoformat(),
        "scan_window_end": scan_end.isoformat(),
        "candidate_count": len(scan.candidates),
    }

    final_status = ScanStatus.FAILED
    triage_result: TriageResult | None = None
    answer = ""
    try:
        agent = get_langfuse_analyst_agent()
        run_result = await agent.run(
            query=query,
            agent_name="langfuse-analyst-agent",
            context=context,
            user_id=None,
            session_id=session_id,
            trace_id=llm_trace_id,
        )
        triage_result = _extract_triage_result(run_result)
        answer = _extract_final_answer(run_result) or "No response generated"

        # Decide success vs failure based on whether a report was saved
        report_store = ReportStore()
        saved_report = await report_store.get_latest_report(
            ticket_id=scan_id,
            report_type=["quality_risk"],
        )
        if saved_report:
            final_status = ScanStatus.COMPLETED
        else:
            final_status = ScanStatus.FAILED

        # Patch request_log metadata with triage result + final status
        if log_store.db is not None:
            metadata_update: dict[str, Any] = dict(metadata_base)
            metadata_update["status"] = final_status.value
            if triage_result is not None:
                metadata_update["triage_result"] = triage_result.model_dump()
            await log_store.db["request_logs"].update_one(
                {"trace_id": llm_trace_id},
                {"$set": {"metadata": metadata_update}},
            )

        # Mirror metadata onto the report doc so the frontend can render the
        # scan batch view without cross-joining request_logs.
        if saved_report and report_store.db is not None:
            await report_store.db["reports"].update_one(
                {"_id": saved_report.get("_id")},
                {
                    "$set": {
                        "metadata": {
                            "scan_id": scan_id,
                            "scan_start": scan_start.isoformat(),
                            "scan_end": scan_end.isoformat(),
                            "anomaly_stats": scan.anomaly_stats.model_dump(),
                            "candidates": candidates_payload,
                            "dropped_by_cap": scan.dropped_by_cap,
                            "triage_result": triage_result.model_dump() if triage_result else None,
                        },
                    }
                },
            )

        await log_store.update_answer(llm_trace_id, answer)

        logger.info(
            "quality_risk_scan: Analyst done scan_id=%s status=%s triage_worthy=%d triage_dropped=%d",
            scan_id,
            final_status.value,
            len(triage_result.worthy_cases) if triage_result else 0,
            len(triage_result.dropped_cases) if triage_result else 0,
        )

        return {
            "scan_id": scan_id,
            "status": final_status.value,
            "report_id": saved_report.get("report_id", "") if saved_report else "",
            "triage": triage_result.model_dump() if triage_result else None,
        }
    except Exception as e:
        logger.exception("quality_risk_scan: Analyst run failed for scan_id=%s", scan_id)
        error_answer = f"[Error] {e}"
        try:
            from atticus.infra.metrics import agent_error as _err_metric

            _err_metric.emit(
                source="quality_risk",
                exc=e,
                agent_name="langfuse-analyst-agent",
                trace_id=llm_trace_id,
                task_id=scan_id,
            )
        except Exception:
            logger.debug("agent_error metric emit suppressed (quality_risk)", exc_info=True)
        await log_store.update_answer(llm_trace_id, error_answer)
        if log_store.db is not None:
            metadata_update = dict(metadata_base)
            metadata_update["status"] = ScanStatus.FAILED.value
            metadata_update["error"] = str(e)[:500]
            await log_store.db["request_logs"].update_one(
                {"trace_id": llm_trace_id},
                {"$set": {"metadata": metadata_update}},
            )
        return {
            "scan_id": scan_id,
            "status": ScanStatus.FAILED.value,
            "report_id": "",
            "triage": None,
            "error": str(e)[:500],
        }
    finally:
        await lifecycle_unregister(llm_trace_id)


async def run_quality_risk_scan(
    lookback_hours: int,
    end_time_back_minutes: int = 60,
) -> dict[str, Any]:
    """Top-level entry used by the scheduler / manual trigger.

    One scan window ⇒ one scan batch ⇒ one report (or ``no_candidates`` if the
    rules phase found nothing).
    """
    from atticus.infra.trace_id_util import generate_uuid
    from atticus.services.quality_risk_service import collect_candidates

    now_sh = datetime.now(_TZ_SH)
    window_end_sh = now_sh - timedelta(minutes=end_time_back_minutes)
    window_start_sh = window_end_sh - timedelta(hours=lookback_hours)
    window_end_utc = window_end_sh.astimezone(timezone.utc)
    window_start_utc = window_start_sh.astimezone(timezone.utc)

    scan_id = generate_uuid("quality-risk-scan")

    logger.info(
        "quality_risk_scan: starting scan_id=%s window=[%s, %s] UTC",
        scan_id,
        window_start_utc.isoformat(),
        window_end_utc.isoformat(),
    )

    scan: ScanResult = await collect_candidates(window_start_utc, window_end_utc)

    base_result: dict[str, Any] = {
        "scan_id": scan_id,
        "scan_start": window_start_utc.isoformat(),
        "scan_end": window_end_utc.isoformat(),
        "anomaly_stats": scan.anomaly_stats.model_dump(),
        "total_traces_scanned": scan.total_traces_scanned,
        "total_observations_scanned": scan.total_observations_scanned,
        "candidates_total": len(scan.candidates),
        "dropped_by_cap": scan.dropped_by_cap,
    }

    if not scan.candidates:
        logger.info(
            "quality_risk_scan: no candidates in window, scan_id=%s",
            scan_id,
        )
        base_result["status"] = ScanStatus.NO_CANDIDATES.value
        base_result["report_id"] = ""
        return base_result

    analyst_result = await _run_analyst_for_scan(
        scan_id=scan_id,
        scan_start=window_start_utc,
        scan_end=window_end_utc,
        scan=scan,
    )
    base_result.update(analyst_result)
    return base_result


def build_notify_summary_text(result: dict[str, Any]) -> str:
    """Short text used by the scheduler log line and (if wired) notifications."""
    stats = result.get("anomaly_stats") or {}
    total = int(stats.get("total", 0) or 0)
    candidates_total = int(result.get("candidates_total", 0) or 0)
    status = result.get("status", "unknown")
    report_id = result.get("report_id") or ""

    if status == ScanStatus.NO_CANDIDATES.value:
        return f"质量风控扫描: 规则阶段命中 {total} 条异常，无候选可分析"
    if status == ScanStatus.COMPLETED.value:
        return (
            f"质量风控扫描完成: 异常 {total} 条, 候选 {candidates_total}, "
            f"报告 report_id={report_id}"
        )
    return f"质量风控扫描异常: status={status}, 异常 {total}, 候选 {candidates_total}"


# Backwards-compat shim: some tests / legacy callers may still import
# _run_scan via quality_risk_scan; they now just use run_quality_risk_scan.
__all__ = [
    "build_langfuse_url",
    "build_notify_summary_text",
    "langfuse_entity_for_ticket_id",
    "run_quality_risk_scan",
]
