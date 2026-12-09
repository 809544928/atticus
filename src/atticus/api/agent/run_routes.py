"""Agent run API: POST /atticus/agent/{agent_name}/run — async, non-streaming."""

import logging
import time

from fastapi import APIRouter, Depends

from atticus.agents.routing.static_router import get_agent_for_request
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT
from atticus.infra.agent_risk_control import check_agent_disabled
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.config import dynamic_settings
from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import (
    PRIORITY_AGENT_RUN,
    PRIORITY_ALERT_ANALYSIS,
    get_task_pool,
)
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.infra.trace_lifecycle import (
    unregister_trace as lifecycle_unregister,
)
from atticus.models.chat_schemas import (
    AgentDryRunBody,
    AgentDryRunRequest,
    AgentDryRunResponse,
    AgentRunRequest,
    SendMessageBody,
    SendMessageResponse,
)
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.services.agent_run_service import (
    build_agent_run_context,
    resolve_alert_langfuse_tags,
)
from atticus.services.alert_analysis_model_routing import (
    resolve_alert_model_and_pool, resolve_alert_pool_name,
)
from atticus.services.alert_verification import VerificationStatus, pre_verify_alert

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/agent", tags=["agent"])


def _answer_from_run_result(result: dict) -> str:
    """Extract assistant answer text from graph.ainvoke() state (messages).

    Delegates to the shared dry-run helper (kept as thin wrapper so existing
    call sites in this module don't change).
    """
    from atticus.api.agent._dry_run import answer_from_run_result
    return answer_from_run_result(result)


async def _run_in_background(
    *,
    trace_id: str,
    session_id: str,
    query: str,
    agent_name: str,
    payload: dict | None,
    request_from: str | None = None,
    ticket_id: str | None = None,
    model_name: str | None = None,
    pool_name: str | None = None,
    user_id: str | None = None,
) -> None:
    """Run agent by agent_name (loads config from agent_config, then run).

    Report content is persisted by the agent itself via the ``write_report``
    tool.  This function only writes the final answer to ``request_logs``
    (used for pending-state detection and as a fallback).
    """
    source = _resolve_source_from_request(request_from) if request_from else None

    # Pre-verification for alert analysis requests (gated by config center)
    if (
        bool(getattr(dynamic_settings, "alert_pre_verification_enabled", False))
        and source in ("alert_analysis", "alert_reanalyze")
        and payload
    ):
        verification = await _run_verification(payload)
        if verification and verification.confirmed:
            if bool(
                getattr(dynamic_settings, "alert_pre_verification_append_query_enabled", False)
            ):
                query = query.rstrip() + "\n\n" + verification.to_prompt_block()
        elif verification and verification.status == VerificationStatus.NOT_CONFIRMED:
            short_circuited = await _short_circuit_not_confirmed(
                verification=verification,
                trace_id=trace_id,
                session_id=session_id,
                ticket_id=ticket_id,
                agent_name=agent_name,
                query=query,
            )
            if short_circuited:
                return

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=payload,
        request_from=request_from,
        ticket_id=ticket_id,
        source=source,
    )
    if source in ("alert_analysis", "alert_reanalyze"):
        alert_tags = await resolve_alert_langfuse_tags(payload, trace_id=trace_id)
        if alert_tags:
            existing = context.get("langfuse_extra_tags") or []
            context["langfuse_extra_tags"] = existing + alert_tags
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
            pool_name=pool_name,
        )
        answer = _answer_from_run_result(result)
        if not answer:
            answer = "No response generated"
        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=answer)
        completed = True
    except Exception as e:
        logger.exception("agent run failed (trace_id=%s)", trace_id)
        try:
            store = RequestLogStore()
            await store.update_answer(trace_id=trace_id, answer=f"Error: {e}")
            completed = True
        except Exception:
            logger.error("Failed to persist error answer (trace_id=%s)", trace_id, exc_info=True)
    finally:
        logger.info("agent run finally block (trace_id=%s, completed=%s)", trace_id, completed)
        if completed:
            await lifecycle_unregister(trace_id)
            from atticus.agents.core.backend import cleanup_session_artifacts

            cleanup_session_artifacts(session_id)


def _resolve_source_from_request(request_from: str | None) -> str:
    if not request_from:
        return "agent_run"
    mapping = {
        "alert_center": "alert_analysis",
    }
    return mapping.get(request_from.lower(), "agent_run")


def _parse_trigger_time_ms(raw: object) -> int:
    """Parse triggerTime / trigger_time to epoch ms.

    The incoming value is in **Beijing time** (UTC+8).  It may be:
    - An epoch-ms int/float (already absolute, no tz conversion needed)
    - An epoch-s int/float
    - A datetime string like ``"2026-04-13 09:07:28"`` in Beijing time
    - Missing/empty → fallback to now
    """
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw) if raw > 1_000_000_000_000 else int(raw * 1000)
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if s.isdigit():
            v = int(s)
            return v if v > 1_000_000_000_000 else v * 1000
        from datetime import datetime, timedelta, timezone

        _BEIJING = timezone(timedelta(hours=8))
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(s, fmt).replace(tzinfo=_BEIJING)
                return int(dt.timestamp() * 1000)
            except ValueError:
                continue
    return int(time.time() * 1000)


async def _run_verification(payload: dict):
    """Run pre-verification; returns VerificationResult or None.

    Only passes ``trigger_time_ms`` to the verifier — each verifier computes
    its own lookback window based on the alert rule's configuration.
    """
    try:
        config_name = str(payload.get("configName") or payload.get("config_name") or "")
        app_name = str(
            payload.get("appName")
            or payload.get("app_name")
            or payload.get("serviceName")
            or payload.get("nodeId")
            or ""
        )
        business_type = str(
            payload.get("alertType")
            or payload.get("alert_type")
            or payload.get("businessType")
            or ""
        )
        trigger_ms = _parse_trigger_time_ms(
            payload.get("startTime") or payload.get("start_time") or payload.get("triggerTime")
        )

        return await pre_verify_alert(
            config_name=config_name,
            app_name=app_name,
            trigger_time_ms=trigger_ms,
            business_type=business_type,
            metadata=payload,
        )
    except Exception:
        logger.warning("_run_verification error", exc_info=True)
        return None


async def _short_circuit_not_confirmed(
    *,
    verification,
    trace_id: str,
    session_id: str,
    ticket_id: str | None,
    agent_name: str,
    query: str,
) -> bool:
    """Write a short report for not_confirmed alerts, skipping full agent analysis.

    Returns True if successfully short-circuited (caller should return early).
    """
    try:
        from atticus.infra.report_store import ReportStore

        evidence_lines = []
        for k, v in verification.evidence.items():
            evidence_lines.append(f"  - {k}: {v}")
        evidence_text = "\n".join(evidence_lines) if evidence_lines else "  无"

        report_content = (
            f"## 摘要\n\n"
            f"{verification.summary}\n\n"
            f"## 验真详情\n\n{evidence_text}\n\n"
            f"## 处置建议\n\n"
            f"验真数据表明告警条件在上述时间窗口内未达到阈值，可能为误报。"
            f"建议确认告警规则配置是否合理，或检查 Prometheus 等原始数据源与 Istio access log 的差异。"
        )

        report_store = ReportStore()
        await report_store.create_report(
            ticket_id=ticket_id or "",
            trace_id=trace_id,
            report_type="alert_report",
            content=report_content,
            session_id=session_id,
            agent_name=agent_name,
            metadata={"pre_verification": verification.status.value},
        )

        store = RequestLogStore()
        await store.update_answer(trace_id=trace_id, answer=report_content)

        await lifecycle_unregister(trace_id)
        logger.info(
            "Short-circuited not_confirmed alert (trace_id=%s): %s",
            trace_id,
            verification.summary,
        )
        return True
    except Exception:
        logger.warning(
            "_short_circuit_not_confirmed failed, falling through to agent", exc_info=True
        )
        return False


@router.post("/{agent_name}/run", response_model=SendMessageResponse)
async def agent_run(
    agent_name: str,
    req: AgentRunRequest,
) -> SendMessageResponse:
    """Submit a non-streaming run for the given agent. Returns immediately with traceId and sessionId.

    Path: agent_name from URL (e.g. default, or custom agent name). Config loaded from agent_config.
    Request body: query (required), sessionId (optional), payload (optional), from (optional).
    Result is written to RequestLogStore; callers can poll by traceId.
    """
    if not req.query or not req.query.strip():
        return SendMessageResponse(
            status=StatusInfo.error("query is required", BizCode.PARAM_ERROR),
        )

    name_normalized = agent_name.strip() or AGENT_NAME_DEFAULT

    trace_id = generate_trace_id()
    session_id = req.sessionId if req.sessionId else generate_session_id()
    payload = req.payload or {}

    ticket_id = payload.get("ticketId") if isinstance(payload.get("ticketId"), str) else None
    source = _resolve_source_from_request(req.request_from)

    model_name = (req.model or "").strip() or None
    pool_name: str | None = None
    if source == "alert_analysis":
        alert_type = ""
        if payload.get("alertType") is not None:
            alert_type = str(payload.get("alertType")).strip()
        elif payload.get("alert_type") is not None:
            alert_type = str(payload.get("alert_type")).strip()
        if model_name:
            pool_name = resolve_alert_pool_name(alert_type=alert_type)
        else:
            model_name, pool_name = await resolve_alert_model_and_pool(alert_type=alert_type)

    metadata: dict = {"agent_name": name_normalized}
    metadata.update({k: v for k, v in (payload or {}).items() if k != "ticketId"})
    if model_name:
        metadata["model"] = model_name

    store = RequestLogStore()

    # 风控：在调度后台任务前先检查 Agent 是否被禁用。
    blocked, agent_id, blocked_msg = await check_agent_disabled(name_normalized)

    await store.log_request(
        trace_id=trace_id,
        query=req.query.strip(),
        agent_name=name_normalized or None,
        user_id=None,
        session_id=session_id,
        ticket_id=ticket_id,
        source=source,
        metadata=metadata,
        answer=blocked_msg if blocked else None,
    )

    if blocked:
        # 被管控禁用时，不再提交后台任务，直接返回 traceId / sessionId。
        logger.info(
            "agent_run: agent disabled by risk control (agent_id=%s, trace_id=%s, source=%s)",
            agent_id,
            trace_id,
            source,
        )
        return SendMessageResponse(
            status=StatusInfo.success(),
            body=SendMessageBody(traceId=trace_id, sessionId=session_id),
        )

    acquired, _cur, _lim = await lifecycle_register(
        trace_id, name_normalized, source=source, enforce_limit=True
    )
    if not acquired:
        return SendMessageResponse(
            status=StatusInfo.error("当前 agent 并发已达上限，请稍后再试", BizCode.RATE_LIMITED),
            body=SendMessageBody(traceId=trace_id, sessionId=session_id),
        )

    priority = PRIORITY_ALERT_ANALYSIS if source == "alert_analysis" else PRIORITY_AGENT_RUN
    await get_task_pool().submit(
        trace_id=trace_id,
        coro_factory=lambda: _run_in_background(
            trace_id=trace_id,
            session_id=session_id,
            query=req.query.strip(),
            agent_name=name_normalized,
            payload=payload,
            request_from=req.request_from,
            ticket_id=ticket_id,
            model_name=model_name,
            pool_name=pool_name,
        ),
        priority=priority,
    )

    return SendMessageResponse(
        status=StatusInfo.success(),
        body=SendMessageBody(traceId=trace_id, sessionId=session_id),
    )


def _extract_tool_calls(result: dict) -> list[dict]:
    """Pull the tool-call sequence from the run result messages (for verify).

    Delegates to the shared dry-run helper.
    """
    from atticus.api.agent._dry_run import extract_tool_calls
    return extract_tool_calls(result)


@router.post("/{agent_name}/dry-run", response_model=AgentDryRunResponse)
async def agent_dry_run(
    agent_name: str,
    req: AgentDryRunRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentDryRunResponse:
    """Synchronous run for sop-harness verify（人工触发，强制登录）。

    The agent runs normally against real tools/data and the full result is
    returned inline. reports 不落（write_report 靠 ``dry_run`` 短路）；但会落一条
    request_log（source=alert_dryrun）以便离线成本回填能归属到本次试跑及触发人。
    并发闸与正式路径共用 per-agent 额度，避免试跑把真实 agent 打爆。
    """
    if not req.query or not req.query.strip():
        return AgentDryRunResponse(
            status=StatusInfo.error("query is required", BizCode.PARAM_ERROR),
        )

    name_normalized = agent_name.strip() or AGENT_NAME_DEFAULT
    trace_id = generate_trace_id()
    session_id = generate_session_id()
    payload = req.payload or {}
    # 顶层 source 用告警试跑专属值：recovery 免重跑（不在 _RETRYABLE_SOURCES）、
    # 下游按 source 过滤、成本归 other、Langfuse tag 可区分试跑。request_from 仍传
    # 原值给 build_agent_run_context，否则不拼 investigation_context、告警 payload 注入丢失。
    source = "alert_dryrun"
    # dry-run 不允许指定模型：一律用该 agent 自己配置的模型（model_name=None →
    # create_llm_for_agent 走 agent 默认）。避免调用方指定任意/非法模型。
    model_name = None

    # dry_run flag flows through context → write_report skips persistence.
    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=payload,
        request_from=req.request_from,
        ticket_id=None,
        source=source,
    )
    context["dry_run"] = True

    # 风控：被禁用的 agent 不允许 dry-run 真跑（与正式 agent_run 一致）。
    blocked, agent_id, blocked_msg = await check_agent_disabled(name_normalized)
    if blocked:
        logger.info(
            "agent dry-run: agent disabled by risk control (agent_id=%s, trace_id=%s)",
            agent_id, trace_id,
        )
        return AgentDryRunResponse(
            status=StatusInfo.error(blocked_msg or "agent disabled", BizCode.PARAM_ERROR),
        )

    # 并发闸与正式路径共用 per-agent 额度，避免试跑把真实 agent 打爆。
    # source=alert_dryrun 不在 _RETRYABLE_SOURCES → pod 崩溃只 mark_failed、不重跑。
    acquired, _count, _limit = await lifecycle_register(
        trace_id, name_normalized, source, enforce_limit=True
    )
    if not acquired:
        return AgentDryRunResponse(
            status=StatusInfo.error("agent 并发已达上限，请稍后重试", BizCode.RATE_LIMITED),
        )

    try:
        agent, effective_name = await get_agent_for_request(name_normalized)
        result = await agent.run(
            query=req.query.strip(),
            agent_name=effective_name or None,
            context=context,
            user_id=current_user.mail,
            session_id=session_id,
            trace_id=trace_id,
            model_name=model_name,
            pool_name=None,
        )
    except Exception as e:
        logger.exception("agent dry-run failed (trace_id=%s)", trace_id)
        return AgentDryRunResponse(
            status=StatusInfo.error(f"dry-run failed: {e}", BizCode.INTERNAL_ERROR),
        )
    finally:
        # 无条件释放并发额度（dry-run 两个 except 都不 re-raise，finally 覆盖全部出口）。
        await lifecycle_unregister(trace_id)
        # 清理失败不应覆盖前面的返回/异常（否则把正常响应冲成 500）——吞掉并留痕
        from atticus.agents.core.backend import cleanup_session_artifacts

        try:
            cleanup_session_artifacts(session_id)
        except Exception:  # noqa: BLE001
            logger.warning("cleanup_session_artifacts failed (session_id=%s)", session_id, exc_info=True)

    answer = _answer_from_run_result(result) or "No response generated"
    # 落一条 request_log：answer 已在手，insert 直接带上 → 立即 answered（无卡住的 pending）。
    # 有了 trace_id 锚点，离线 collector 现有回填链路即可把 llm_cost 写进来、归属到本次试跑。
    await RequestLogStore().log_request(
        trace_id=trace_id,
        query=req.query.strip(),
        agent_name=name_normalized or None,
        user_id=current_user.mail,
        session_id=session_id,
        ticket_id=None,
        source=source,
        answer=answer,
    )
    return AgentDryRunResponse(
        status=StatusInfo.success(),
        body=AgentDryRunBody(answer=answer, toolCalls=_extract_tool_calls(result)),
    )
