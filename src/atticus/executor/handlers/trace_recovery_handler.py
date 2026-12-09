"""Trace recovery job handler: detect interrupted traces and take corrective action.

Primary source is the lifecycle ZSET (``trace_lifecycle.scan_interrupted_traces``).
When ``dynamic_settings.legacy_trace_compat_enabled`` is True, the old
``atticus:trace:active_set`` is also scanned for backward compatibility.
"""

import asyncio
import logging
import time

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.config import dynamic_settings
from atticus.infra.database import RequestLogStore, reset_thread_mongo
from atticus.infra.metrics import trace_lifecycle as trace_lifecycle_metrics
from atticus.infra.redis_client import get_redis_client
from atticus.infra.trace_heartbeat import (
    get_pod_id,
    is_pod_alive,
    scan_active_traces,
)
from atticus.infra.trace_lifecycle import (
    get_agent_concurrency_snapshot,
    reconcile_agent_zsets,
    scan_interrupted_traces,
)
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.infra.trace_lifecycle import (
    unregister_trace as lifecycle_unregister,
)

_CLAIM_KEY_PREFIX = "atticus:trace:recovery_claim"
_CLAIM_TTL = 300

logger = logging.getLogger(__name__)

TRACE_RECOVERY_JOB_CLASS_NAME = "com.atticus.trace.TraceRecoveryJob"

MAX_CONCURRENT_RETRIES = 5

_RETRYABLE_SOURCES = frozenset({"alert_analysis", "alert_reanalyze", "inspection"})

_INTERRUPTED_ANSWER = "抱歉，处理过程中服务重启，请稍后重试。"


def register(executor) -> None:
    """Register the trace recovery handler on the yjob executor."""
    from yjob_executor import JobContext

    @executor.handler(TRACE_RECOVERY_JOB_CLASS_NAME)
    def handle_trace_recovery(ctx: JobContext) -> None:
        submit_ts = time.monotonic()
        logger.info("trace_recovery: job triggered (submit_ts=%.3f)", submit_ts)
        reset_thread_mongo()
        run_on_main_loop(_recover_interrupted_traces(submit_ts))


async def _recover_interrupted_traces(submit_ts: float | None = None) -> None:
    start_ts = time.monotonic()
    if submit_ts is not None:
        logger.info(
            "trace_recovery: coro STARTED on main loop (schedule_lag=%.3fs)",
            start_ts - submit_ts,
        )
    else:
        logger.info("trace_recovery: coro STARTED on main loop")

    r = get_redis_client()
    if r is None:
        logger.warning("trace_recovery: cannot create Redis client, skipping")
        return

    try:
        await _do_recover(r)
    finally:
        logger.info(
            "trace_recovery: coro DONE (elapsed=%.3fs)",
            time.monotonic() - start_ts,
        )


async def _do_recover(r) -> None:
    # ── Primary source: new lifecycle ZSET ──
    interrupted: list[dict] = await scan_interrupted_traces(r=r)
    seen_trace_ids = {e["trace_id"] for e in interrupted}

    # ── Legacy compat: old atticus:trace:active_set ──
    if dynamic_settings.legacy_trace_compat_enabled:
        legacy_traces = await scan_active_traces(r=r)
        if legacy_traces:
            pod_alive_cache: dict[str, bool] = {}
            for entry in legacy_traces:
                tid = entry["trace_id"]
                if tid in seen_trace_ids:
                    continue
                pod_id = entry["pod_id"]
                if pod_id not in pod_alive_cache:
                    pod_alive_cache[pod_id] = await is_pod_alive(pod_id, r=r)
                if not pod_alive_cache[pod_id]:
                    interrupted.append(
                        {
                            "trace_id": tid,
                            "agent_name": "",
                            "source": "",
                            "pod_id": pod_id,
                            "reason": "pod_dead",
                        }
                    )
                    seen_trace_ids.add(tid)
            legacy_added = sum(
                1
                for e in interrupted
                if e.get("reason") == "pod_dead" and e.get("agent_name") == ""
            )
            if legacy_added:
                logger.info(
                    "trace_recovery: legacy compat scan added %d extra interrupted trace(s)",
                    legacy_added,
                )

    await _emit_agent_concurrency_snapshot()

    if not interrupted:
        logger.info("trace_recovery: no interrupted traces found")
        # Still reconcile: legacy drift / late cleanup may leave agent_running orphans
        # that need sweeping even when nothing is interrupted this round.
        try:
            await reconcile_agent_zsets()
        except Exception:
            logger.warning("trace_recovery: reconcile_agent_zsets failed", exc_info=True)
        return

    logger.info(
        "trace_recovery: %d interrupted trace(s) detected, recovering concurrently (max=%d): %s",
        len(interrupted),
        MAX_CONCURRENT_RETRIES,
        ", ".join(f"{e['trace_id']}({e.get('reason', '?')})" for e in interrupted),
    )

    log_store = RequestLogStore()
    sem = asyncio.Semaphore(MAX_CONCURRENT_RETRIES)
    recovery_events: list[dict] = []

    def _record_recovery_event(entry: dict, action: str, doc: dict | None = None) -> None:
        recovery_events.append(
            {
                "agent_name": entry.get("agent_name") or (doc or {}).get("agent_name") or "",
                "source": entry.get("source") or (doc or {}).get("source") or "",
                "reason": entry.get("reason", "pod_dead"),
                "action": action,
            }
        )

    async def _claim_trace(trace_id: str) -> bool:
        """Atomically claim a trace for recovery. Returns True if this Pod won."""
        claim_key = f"{_CLAIM_KEY_PREFIX}:{trace_id}"
        try:
            return bool(await r.set(claim_key, get_pod_id(), nx=True, ex=_CLAIM_TTL))
        except Exception:
            logger.warning("trace_recovery: failed to claim trace_id=%s", trace_id, exc_info=True)
            return False

    async def _release_claim(trace_id: str) -> None:
        """Release the claim so other Pods can retry on failure."""
        claim_key = f"{_CLAIM_KEY_PREFIX}:{trace_id}"
        try:
            await r.delete(claim_key)
        except Exception:
            logger.debug(
                "trace_recovery: failed to release claim for trace_id=%s", trace_id, exc_info=True
            )

    async def _handle_one(entry: dict) -> None:
        trace_id = entry["trace_id"]
        reason = entry.get("reason", "pod_dead")
        claimed = False
        async with sem:
            try:
                if not await _claim_trace(trace_id):
                    logger.info(
                        "trace_recovery: trace_id=%s already claimed by another Pod, skipping",
                        trace_id,
                    )
                    return
                claimed = True

                # ── Unified pre-check: short-circuit when request_log is absent
                #    or already answered. Applies to every reason.
                doc = await log_store.get_log_by_trace_id(trace_id)
                if doc is None:
                    logger.warning(
                        "trace_recovery: no request_log for trace_id=%s (reason=%s), cleaning up",
                        trace_id,
                        reason,
                    )
                    _record_recovery_event(entry, "cleanup_only")
                    await lifecycle_unregister(trace_id)
                    return

                if doc.get("answer"):
                    logger.info(
                        "trace_recovery: trace_id=%s already has answer (reason=%s), cleaning up",
                        trace_id,
                        reason,
                    )
                    _record_recovery_event(entry, "cleanup_only", doc)
                    await lifecycle_unregister(trace_id)
                    return

                # ── Reason dispatch (only paths where request_log exists and
                #    has no answer — i.e. user is actually waiting).
                if reason == "meta_missing":
                    logger.warning(
                        "trace_recovery: trace_id=%s meta_missing, writing interrupted answer",
                        trace_id,
                    )
                    _record_recovery_event(entry, "fail_no_retry", doc)
                    await _mark_trace_failed(trace_id, doc, log_store)
                    return

                if reason == "score_timeout":
                    _record_recovery_event(entry, "fail_no_retry", doc)
                    await _handle_score_timeout(entry, log_store)
                    return

                # reason == "pod_dead": retry if source supports it.
                source = doc.get("source") or ""
                if source in _RETRYABLE_SOURCES:
                    _record_recovery_event(entry, "retry", doc)
                    await _retry_trace(trace_id, doc, log_store, entry)
                else:
                    _record_recovery_event(entry, "mark_failed", doc)
                    await _mark_trace_failed(trace_id, doc, log_store)

            except Exception:
                logger.exception("trace_recovery: failed to process trace_id=%s", trace_id)
            finally:
                if claimed:
                    await _release_claim(trace_id)

    results = await asyncio.gather(*[_handle_one(e) for e in interrupted], return_exceptions=True)
    for i, result in enumerate(results):
        if isinstance(result, BaseException):
            logger.error(
                "trace_recovery: unhandled error for trace_id=%s: %s",
                interrupted[i]["trace_id"],
                result,
            )

    trace_lifecycle_metrics.emit_trace_recovery_results(recovery_events)

    # Sweep agent_running ZSETs against lifecycle (idempotent, multi-Pod safe).
    try:
        await reconcile_agent_zsets()
    except Exception:
        logger.warning("trace_recovery: reconcile_agent_zsets failed", exc_info=True)


async def _emit_agent_concurrency_snapshot() -> None:
    """Emit the current agent concurrency snapshot. Metrics must never break recovery."""
    try:
        snapshot = await get_agent_concurrency_snapshot()
        trace_lifecycle_metrics.emit_agent_concurrency_snapshot(snapshot)
    except Exception:
        logger.debug("trace_recovery: agent concurrency metric emit suppressed", exc_info=True)


async def _handle_score_timeout(entry: dict, log_store: RequestLogStore) -> None:
    """Handle a trace whose lifecycle score has timed out — write interrupted answer, no retry."""
    trace_id = entry["trace_id"]
    logger.error(
        "trace_recovery: score_timeout for trace_id=%s agent_name=%s source=%s pod_id=%s",
        trace_id,
        entry.get("agent_name", ""),
        entry.get("source", ""),
        entry.get("pod_id", ""),
    )
    try:
        await log_store.update_answer(trace_id=trace_id, answer=_INTERRUPTED_ANSWER)
    except Exception:
        logger.error(
            "trace_recovery: failed to update answer for trace_id=%s (score_timeout)",
            trace_id,
            exc_info=True,
        )
    await lifecycle_unregister(trace_id)


async def _mark_trace_failed(trace_id: str, doc: dict, log_store: RequestLogStore) -> None:
    """Mark a non-retryable trace as failed and clean up."""
    logger.info(
        "trace_recovery: marking trace_id=%s as failed (source=%s)", trace_id, doc.get("source")
    )
    try:
        await log_store.update_answer(trace_id=trace_id, answer=_INTERRUPTED_ANSWER)
    except Exception:
        logger.error(
            "trace_recovery: failed to update answer for trace_id=%s", trace_id, exc_info=True
        )
    await lifecycle_unregister(trace_id)


async def _retry_trace(trace_id: str, doc: dict, log_store: RequestLogStore, entry: dict) -> None:
    """Retry a report-type trace (alert analysis or inspection)."""
    source = doc.get("source") or ""
    logger.info("trace_recovery: retrying trace_id=%s (source=%s)", trace_id, source)

    if source == "inspection":
        await _retry_inspection(trace_id, doc, log_store, entry)
    else:
        await _retry_alert_analysis(trace_id, doc, log_store, entry)


async def _retry_inspection(
    trace_id: str, doc: dict, log_store: RequestLogStore, entry: dict
) -> None:
    """Re-run an interrupted inspection trace (mirrors inspection_handler._run_inspection)."""
    from atticus.agents.routing.static_router import get_agent_for_request
    from atticus.infra.inspection_store import InspectionTaskStore
    from atticus.services.agent_run_service import build_agent_run_context

    query = (doc.get("query") or "").strip()
    agent_name = entry.get("agent_name") or doc.get("agent_name") or "default"
    source = doc.get("source") or entry.get("source") or "inspection"
    task_id = (doc.get("metadata") or {}).get("task_id", "")
    session_id = doc.get("session_id") or ""

    task = None
    if task_id:
        task = await InspectionTaskStore().get_by_id(task_id)
    name = (task.get("name") if task else None) or task_id
    model_name = ((doc.get("metadata") or {}).get("model") or "").strip() or None

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=None,
        request_from=None,
        ticket_id=doc.get("ticket_id") or trace_id,
        source="inspection",
    )
    context["task_id"] = task_id
    context["investigation_context"] = {"source": "inspection"}

    await lifecycle_register(trace_id, agent_name, source, enforce_limit=False)
    completed = False
    try:
        agent, effective_name = await get_agent_for_request(agent_name)
        result = await agent.run(
            query=query,
            agent_name=effective_name or None,
            context=context,
            user_id=None,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name or None,
        )

        answer = _answer_from_run_result(result)
        if not answer:
            answer = "No response generated"
        logger.info("trace_recovery: inspection retry success, trace_id=%s", trace_id)

        from atticus.infra.report_store import ReportStore

        report = await ReportStore().get_latest_report(trace_id, report_type=["inspection"])
        content_for_output = (
            (report.get("content") or "").strip() if report and report.get("content") else answer
        )

        if task:
            feishu_link = task.get("feishu_output_wiki_link")
            if feishu_link and content_for_output:
                try:
                    from datetime import datetime

                    from atticus.tools.feishu_mcp.client import FeishuMCPClient
                    from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link

                    parent_node_token = _node_token_from_wiki_link(feishu_link)
                    if parent_node_token:
                        client = FeishuMCPClient()
                        title = f"巡检报告-{name}-{datetime.now().strftime('%Y-%m-%d %H:%M')}"
                        await client.create_wiki_document(
                            parent_node_token, title, content_for_output
                        )
                        logger.info("trace_recovery: feishu doc created, task_id=%s", task_id)
                except Exception:
                    logger.warning(
                        "trace_recovery: failed to write feishu doc, task_id=%s",
                        task_id,
                        exc_info=True,
                    )

            from atticus.executor.handlers.inspection_handler import _trigger_inspection_notify

            await _trigger_inspection_notify(
                task=task,
                task_id=task_id,
                name=name,
                trace_id=trace_id,
                answer=content_for_output,
                is_error=False,
            )
        await log_store.update_answer(trace_id, answer)
        completed = True
    except Exception as e:
        logger.exception("trace_recovery: inspection retry failed, trace_id=%s", trace_id)
        error_answer = f"[Error] {e}"
        try:
            from atticus.infra.metrics import agent_error as _err_metric

            _err_metric.emit(
                source="trace_recovery",
                exc=e,
                agent_name=agent_name,
                trace_id=trace_id,
                task_id=task_id,
            )
        except Exception:
            logger.debug("agent_error metric emit suppressed (inspection retry)", exc_info=True)
        if task:
            from atticus.executor.handlers.inspection_handler import _trigger_inspection_notify

            await _trigger_inspection_notify(
                task=task,
                task_id=task_id,
                name=name,
                trace_id=trace_id,
                answer=error_answer,
                is_error=True,
            )
        await log_store.update_answer(trace_id, error_answer)
        completed = True
    finally:
        if completed:
            await lifecycle_unregister(trace_id)
            from atticus.agents.core.backend import cleanup_session_artifacts

            cleanup_session_artifacts(session_id)


async def _retry_alert_analysis(
    trace_id: str, doc: dict, log_store: RequestLogStore, entry: dict
) -> None:
    """Re-run an interrupted alert analysis trace."""
    from atticus.agents.routing.static_router import get_agent_for_request
    from atticus.services.agent_run_service import (
        REQUEST_FROM_ALERT_CENTER,
        build_agent_run_context,
        resolve_alert_langfuse_tags,
    )

    query = (doc.get("query") or "").strip()
    agent_name = entry.get("agent_name") or doc.get("agent_name") or "default"
    metadata = doc.get("metadata") or {}
    model_name = (metadata.get("model") or "").strip() or None
    ticket_id = doc.get("ticket_id") or ""
    session_id = doc.get("session_id") or ""
    user_id = (doc.get("user_id") or "").strip() or None

    payload = {"ticketId": ticket_id, **metadata}
    source = doc.get("source") or entry.get("source") or "alert_analysis"
    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=payload,
        request_from=REQUEST_FROM_ALERT_CENTER,
        ticket_id=ticket_id,
        source=source,
    )

    if source in ("alert_analysis", "alert_reanalyze"):
        alert_tags = await resolve_alert_langfuse_tags(payload, trace_id=trace_id)
        if alert_tags:
            existing = context.get("langfuse_extra_tags") or []
            context["langfuse_extra_tags"] = existing + alert_tags

    await lifecycle_register(trace_id, agent_name, source, enforce_limit=False)
    completed = False
    try:
        agent, effective_name = await get_agent_for_request(agent_name)
        result = await agent.run(
            query=query,
            agent_name=effective_name or None,
            context=context,
            user_id=user_id,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name,
        )

        answer = _answer_from_run_result(result)
        if not answer:
            answer = "No response generated"
        await log_store.update_answer(trace_id, answer)
        logger.info("trace_recovery: alert analysis retry success, trace_id=%s", trace_id)
        completed = True
    except Exception as e:
        logger.exception("trace_recovery: alert analysis retry failed, trace_id=%s", trace_id)
        error_answer = f"[Error] {e}"
        try:
            from atticus.infra.metrics import agent_error as _err_metric

            _err_metric.emit(
                source=doc.get("source") or "alert_analysis",
                exc=e,
                agent_name=agent_name,
                trace_id=trace_id,
            )
        except Exception:
            logger.debug("agent_error metric emit suppressed (alert retry)", exc_info=True)
        await log_store.update_answer(trace_id, error_answer)
        completed = True
    finally:
        if completed:
            await lifecycle_unregister(trace_id)
            from atticus.agents.core.backend import cleanup_session_artifacts

            cleanup_session_artifacts(session_id)


def _answer_from_run_result(result: dict) -> str:
    """Extract assistant answer text from graph.ainvoke() state (messages)."""
    messages = result.get("messages") or []
    if not messages:
        return ""
    last = messages[-1]
    content = getattr(last, "content", None)
    if content is None and isinstance(last, dict):
        content = last.get("content", "")
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, dict) and "text" in c:
                parts.append(c["text"])
        return "".join(parts)
    return str(content) if content else ""
