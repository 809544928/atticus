"""工单 Agent 服务：拉起分析 / 验证 / 回写 Agent。

复用 ``BaseAgent.run`` + ``RequestContext`` + ``LLMTaskPool``，对标 inspection_handler 的
agent 运行链路：trace_id 走 generate_trace_id()，分析/回写走 pool.submit
（PRIORITY_ALERT_ANALYSIS），验证由 VerifyTickJob 在 cron 循环里逐单直接 await。
产物各追加一条 TicketEvent。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Awaitable, Callable, Optional

from atticus.infra.database import RequestLogStore
from atticus.infra.llm_task_pool import PRIORITY_ALERT_ANALYSIS, get_task_pool
from atticus.infra.report_store import ReportStore
from atticus.infra.ticket_store import TicketEventStore, TicketStore
from atticus.infra.timezone import now_utc
from atticus.infra.trace_heartbeat import register_trace, unregister_trace
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.models.ticket_models import (
    VERIFY_RESULT_FAIL,
    VERIFY_RESULT_PASS,
    VERIFY_RESULT_UNDECIDABLE,
    TicketEventKind,
    TicketStatus,
)
from atticus.services import build_agent_run_context
from atticus.services.ticket_service import append_event, process_verify_result, transition

logger = logging.getLogger(__name__)

def _resolve_agent_name(ticket: dict[str, Any]) -> str:
    cfg = ticket.get("config") or {}
    name = (cfg.get("agent_name") or "").strip()
    return name or "default"


async def _safe_unregister(trace_id: str) -> None:
    """unregister_trace 的吞错包装：trace 心跳清理失败不应影响主流程。"""
    try:
        await unregister_trace(trace_id)
    except Exception:
        pass


async def _mark_analysis_failed(
    *,
    store: TicketStore,
    event_store: TicketEventStore,
    ticket_id: str,
    trace_id: str,
    error: str,
) -> None:
    """分析失败收尾：AGENT_FAILED 事件 + ticket.analysis_failed_* 标记 + 通知 + 清心跳。

    状态保持 pending_analysis；前端按「分析失败 + 重新分析」展示，reanalyze 时清掉标记。
    """
    await append_event(
        ticket_id,
        TicketEventKind.AGENT_FAILED,
        actor="system",
        payload={"stage": "analysis", "trace_id": trace_id, "error": error},
        event_store=event_store,
    )
    try:
        await store.update(
            ticket_id,
            {"analysis_failed_at": now_utc(), "analysis_failed_error": error},
        )
    except Exception:
        logger.warning("set analysis_failed_at failed for %s", ticket_id, exc_info=True)
    try:
        from atticus.services.ticket_notify import enqueue_ticket_notify

        enqueue_ticket_notify(ticket_id, kind="analysis_failed")
    except Exception:
        logger.warning("enqueue analysis_failed notify failed for %s", ticket_id, exc_info=True)
    await _safe_unregister(trace_id)


async def _resolve_effective_analysis(
    event_store: TicketEventStore, ticket_id: str, verify_state: Optional[dict[str, Any]]
) -> tuple[Optional[dict[str, Any]], Optional[str], str]:
    """取本次 agent 运行依据的分析报告：优先 verify_state.analysis_event_id 锁定版本，
    缺省回退到最新 analysis 事件。返回 (event_doc, event_id, report_text)。

    报告全文统一从 reports 集合按 payload.trace_id 反查。
    """
    vs = verify_state or {}
    locked_aeid = (vs.get("analysis_event_id") or "").strip()
    doc: Optional[dict[str, Any]] = None
    if locked_aeid:
        candidate = await event_store.get_by_event_id(locked_aeid)
        if candidate and candidate.get("kind") == TicketEventKind.ANALYSIS.value:
            doc = candidate
    if not doc:
        doc = await event_store.get_latest(ticket_id, TicketEventKind.ANALYSIS.value)
    if not doc:
        return None, None, ""
    trace_id = ((doc.get("payload") or {}).get("trace_id") or "").strip()
    if not trace_id:
        return doc, doc.get("event_id"), ""
    rep = await ReportStore().get_report_by_trace(trace_id, report_type=["ticket_analysis"])
    return doc, doc.get("event_id"), (rep or {}).get("content") or ""


def _source_context_block(ticket: dict[str, Any]) -> str:
    sm = ticket.get("source_meta") or {}
    lines = [
        f"工单标题: {ticket.get('title') or ''}",
        f"来源: {ticket.get('source') or ''}",
        f"优先级: {ticket.get('priority') or ''}",
    ]
    if sm.get("occurred_at"):
        lines.append(f"发生时间: {sm.get('occurred_at')}")
    if ticket.get("description"):
        lines.append(f"问题描述: {ticket.get('description')}")
    if sm.get("summary"):
        lines.append(f"摘要: {sm.get('summary')}")
    links = sm.get("evidence_links") or []
    if links:
        lines.append("证据链接:\n" + "\n".join(f"- {x}" for x in links))
    payload = sm.get("source_payload") or {}
    if payload:
        extra = "\n".join(f"- {k}: {v}" for k, v in payload.items() if v is not None)
        if extra:
            lines.append("原始告警参数:\n" + extra)
    return "\n".join(lines)


# 剥离 LLM 在正文前后吐出的元话术。主策略：定位首个 Markdown 标题作为正文起点；
# fallback：若无任何标题但首段命中已知铺垫/收束模式，则剥掉首段。
_REPORT_BODY_START_RE = re.compile(r"^#{1,6}[ \t]+\S", re.MULTILINE)
_PREAMBLE_PHRASES_RE = re.compile(
    r"^("
    r"报告(已|正式)?(输出|生成|完成)|以上是|综上(所述)?|总结来说|至此|"
    r"好的[,，]?|让我(开始|为您|来|汇总)|现在我?(将|开始|来)|"
    r"数据(已经)?(非常)?充分|准备开始|开始(分析|生成|撰写)"
    r")"
)


def _strip_report_preamble(text: str) -> str:
    if not text:
        return text
    m = _REPORT_BODY_START_RE.search(text)
    if m:
        return text[m.start():].lstrip()
    parts = re.split(r"\n\s*\n", text, maxsplit=1)
    if len(parts) == 2 and _PREAMBLE_PHRASES_RE.match(parts[0].strip()):
        return parts[1].lstrip()
    return text


async def _run_agent(
    *,
    query: str,
    agent_name: str,
    trace_id: str,
    session_id: str,
    ticket_id: str,
    source: str,
    user_id: Optional[str] = None,
) -> str:
    """运行 endpoint agent 一次，返回最后一条消息文本。失败抛异常。

    入口写 request_logs（trace_id 维度），收尾 update_answer；任何异常都会写错误信息
    便于事后排查。失败不阻塞主流程，re-raise 让上层按 stage 各自处理。
    """
    from atticus.agents.internal.fast_task_agent import extract_last_message_text
    from atticus.agents.routing.static_router import get_agent_for_request
    from atticus.infra.observability import trace_name_scope

    log_store = RequestLogStore()
    await log_store.log_request(
        trace_id=trace_id,
        query=query,
        agent_name=agent_name,
        user_id=user_id,
        session_id=session_id,
        ticket_id=ticket_id,
        source=source,
    )

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=None,
        ticket_id=ticket_id,
        source=source,
    )
    # analysis / verify 走 write_report tool（service 层兜底失败场景）；
    # writeback 不设 investigation_context，避免触发模板里"必须调 write_report"分支
    if source in ("ticket_analysis", "ticket_verify"):
        context["investigation_context"] = {"source": source}

    answer = ""
    err: Optional[Exception] = None
    try:
        agent, effective_name = await get_agent_for_request(agent_name)
        trace_display_name = (
            getattr(agent, "name", None) or effective_name or "coordinator-agent"
        )
        lf_out: dict = {}
        with trace_name_scope(trace_display_name):
            result = await agent.run(
                query=query,
                agent_name=effective_name or None,
                context=context,
                user_id=user_id,
                session_id=session_id,
                trace_id=trace_id,
                langfuse_out=lf_out,
            )
        answer = extract_last_message_text(result) or ""
        return answer
    except Exception as e:  # noqa: BLE001
        err = e
        raise
    finally:
        await log_store.update_answer(trace_id, answer or f"[ERROR] {err}")


# ======================= 分析 =======================


def _build_analysis_query(ticket: dict[str, Any]) -> str:
    sop = ((ticket.get("config") or {}).get("sop") or "").strip()
    parts = [
        "你是 Atticus 工单分析 Agent。请对以下工单做根因分析并产出修复方案。",
        "",
        _source_context_block(ticket),
    ]
    if sop:
        parts.append(f"\nSOP（请遵循，覆盖分析 / 修复 / 验证 / 回写各环节）：{sop}")
    parts.append(
        "\n【重要·先核验告警前提，再谈根因】在给出根因前，必须先用实际数据核验工单描述里的"
        "关键断言（阈值、量级、现象是否真实成立）。例如工单声称「error 日志 > 1000 条/分钟」，"
        "要先确认实测峰值/均值是否真的达到该量级。判定规则：\n"
        "- 若数据**不支持**工单描述（实测明显未达声称阈值、或现象根本不存在）：在【结论摘要】"
        "开头即明确标注「疑似误报 / 告警前提不成立」，给出实测值与声称值的对比作为依据，"
        "**不要为不成立的前提强行编造根因或修复方案**；可附「若确需关注」的次要观察，但须与误报判定区分开。\n"
        "- 若数据**支持**工单描述：正常给出根因与 fix_plan。\n"
        "- 禁止出现自相矛盾的表述（如一边写实测峰值 419 条/分钟、一边称已触发 >1000 条/分钟阈值）。"
    )
    parts.append(
        "\n请用 Markdown 输出完整分析报告，包含：结论摘要（须含「告警前提是否成立」的明确判定）、"
        "根因分析、关键证据、建议修复（fix_plan，含可执行步骤）、"
        "验证计划（POST CHECK 检查项与通过条件）。"
        "若判定为误报，根因/修复/验证可相应说明「无需处理」并给出理由。\n"
        "\n【输出格式硬性约束】\n"
        "- 报告必须以 `# 标题` 形式的 Markdown 一级标题作为正文起点（如 `# 工单分析报告：xxx`）；"
        "其下每个章节使用 `## 二级标题`（如 `## 1. 结论摘要`、`## 2. 根因分析` ...）。\n"
        "- **禁止**任何元话术 / 旁白 / 铺垫 / 收束语：例如「报告已输出完毕」「以上是…的完整分析」"
        "「综上所述」「让我开始/汇总」「现在我将…」「数据已经非常充分」等；"
        "无论在报告开头、中间还是末尾都不要出现，**直接以正文开始、以正文结束**。\n"
        "- 不要在标题之外用纯粗体短语充当伪标题；如需小节请用 `## / ###`。"
    )
    return "\n".join(parts)


async def _run_analysis(ticket_id: str, trace_id: str) -> None:
    store = TicketStore()
    event_store = TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        logger.warning("ticket analysis: ticket not found, ticket_id=%s", ticket_id)
        return
    if ticket.get("status") != TicketStatus.PENDING_ANALYSIS.value:
        logger.info(
            "ticket analysis: status not pending_analysis (%s), skip ticket_id=%s",
            ticket.get("status"),
            ticket_id,
        )
        return

    agent_name = _resolve_agent_name(ticket)
    session_id = generate_session_id()
    # 新一次分析开始：清掉上一次的 analysis_failed 标记，让前端不再显示「分析失败」
    if ticket.get("analysis_failed_at"):
        try:
            await store.update(
                ticket_id, {"analysis_failed_at": None, "analysis_failed_error": None}
            )
        except Exception:
            logger.warning("clear analysis_failed_at failed for %s", ticket_id, exc_info=True)
    await append_event(
        ticket_id,
        TicketEventKind.AGENT_STARTED,
        actor="system",
        payload={"stage": "analysis", "trace_id": trace_id, "agent": agent_name},
        event_store=event_store,
    )

    query = _build_analysis_query(ticket)
    answer = ""
    last_err: Optional[Exception] = None
    started = time.perf_counter()
    owner_email = ticket.get("owner_email") or ticket.get("created_by") or None
    # 单次执行：agent 自身已有工具循环，外层重试只会重复跑同一份 query，徒增 LLM 成本。
    try:
        answer = await _run_agent(
            query=query,
            agent_name=agent_name,
            trace_id=trace_id,
            session_id=session_id,
            ticket_id=ticket_id,
            source="ticket_analysis",
            user_id=owner_email,
        )
    except Exception as e:  # noqa: BLE001
        last_err = e
        logger.warning("ticket analysis failed, ticket_id=%s: %s", ticket_id, e)

    duration_ms = int((time.perf_counter() - started) * 1000)
    report_store = ReportStore()

    # 路径 A：agent 通过 write_report tool 主动写入；路径 B：service 用 final answer 兜底
    existing = await report_store.get_latest_report(trace_id, report_type=["ticket_analysis"])
    if existing and (existing.get("content") or "").strip():
        content = existing["content"].strip()
        report_id = existing.get("report_id")
    else:
        content = _strip_report_preamble(answer)
        if not content.strip():
            await _mark_analysis_failed(
                store=store,
                event_store=event_store,
                ticket_id=ticket_id,
                trace_id=trace_id,
                error=str(last_err or "empty answer"),
            )
            return
        report_id, _ = await report_store.create_report(
            ticket_id=ticket_id,
            trace_id=trace_id,
            report_type="ticket_analysis",
            content=content,
            session_id=session_id,
            agent_name=agent_name,
            created_by=owner_email,
            metadata={"duration_ms": duration_ms},
        )

    if not report_id:
        await _mark_analysis_failed(
            store=store,
            event_store=event_store,
            ticket_id=ticket_id,
            trace_id=trace_id,
            error="failed to persist analysis report",
        )
        return

    # request_logs.answer 用最终采用的 content（覆盖 _run_agent finally 写入的原始 answer）
    try:
        await RequestLogStore().update_answer(trace_id, content)
    except Exception:
        logger.debug("update_answer failed for trace_id=%s", trace_id, exc_info=True)

    analysis_event_id = await append_event(
        ticket_id,
        TicketEventKind.ANALYSIS,
        actor="system",
        payload={
            # report 全文不再放 payload，统一从 reports 按 trace_id 查
            "trace_id": trace_id,
            "agent": agent_name,
            "duration_ms": duration_ms,
        },
        event_store=event_store,
    )

    # 自动把生效版本切到最新分析（除非用户已显式 lock），免去用户每次重新分析后再点「设为生效」
    try:
        if analysis_event_id:
            vs = dict(ticket.get("verify_state") or {})
            if not vs.get("analysis_event_id_user_set"):
                vs["analysis_event_id"] = analysis_event_id
                await store.update(ticket_id, {"verify_state": vs})
    except Exception:
        logger.warning(
            "ticket analysis: failed to auto-set effective version, ticket_id=%s",
            ticket_id,
            exc_info=True,
        )

    # 分析完成 → 待确认
    _ticket, err = await transition(
        ticket_id,
        TicketStatus.PENDING_CONFIRM,
        actor="system",
        reason="分析完成，输出根因与 fix_plan",
        store=store,
        event_store=event_store,
    )
    if err:
        logger.warning("ticket analysis: transition failed, ticket_id=%s: %s", ticket_id, err)

    try:
        from atticus.services.ticket_notify import enqueue_ticket_notify

        enqueue_ticket_notify(ticket_id, kind="analysis")
    except Exception:
        logger.warning("ticket analysis: failed to enqueue notify", exc_info=True)
    await _safe_unregister(trace_id)


# ---------- 投递工厂：分析 / 回写共用 ----------

# trace_id 维度的 fire-and-forget 投递（注册心跳 → 提交任务池）。
# stage 仅用于日志区分；runner_factory 接收新生成的 trace_id 返回真正执行的协程。
def _enqueue_stage(
    ticket_id: str,
    *,
    stage: str,
    runner_factory: Callable[[str], Awaitable[None]],
) -> None:
    async def _go() -> None:
        trace_id = generate_trace_id()
        try:
            await register_trace(trace_id)
        except Exception:
            logger.debug("ticket %s: register_trace failed", stage, exc_info=True)
        await get_task_pool().submit(
            trace_id, lambda: runner_factory(trace_id), priority=PRIORITY_ALERT_ANALYSIS
        )

    asyncio.create_task(_go())


def enqueue_analysis(ticket_id: str) -> None:
    """投递分析任务到 LLM 任务池（fire-and-forget）。"""
    _enqueue_stage(
        ticket_id, stage="analysis", runner_factory=lambda tid: _run_analysis(ticket_id, tid)
    )


# ======================= 卡单恢复（启动 + 周期兜底） =======================

# 粗筛阈值；精筛靠 Redis trace heartbeat 区分「跑得慢」vs「真死」。
ANALYSIS_STALL_THRESHOLD_MIN = 5


async def _is_trace_alive(trace_id: str) -> Optional[bool]:
    """True=还在跑 / False=真死 / None=不可判定（上层保守跳过）。

    不可判定的两种情况都返回 None：Redis 不可用、或 trace_id 为空（调用方契约错误）。
    返回 False 仅意味着「Redis 里查不到该 trace 的活跃证据」，要确凿。
    """
    from atticus.infra.redis_client import get_redis_client
    from atticus.infra.trace_heartbeat import _TRACE_KEY_PREFIX, is_pod_alive

    if not trace_id:
        return None
    r = get_redis_client()
    if r is None:
        return None
    try:
        pod_id = await r.get(f"{_TRACE_KEY_PREFIX}:{trace_id}")
        if not pod_id:
            return False
        return bool(await is_pod_alive(pod_id, r=r))
    except Exception:
        logger.warning("recovery: redis check failed trace_id=%s", trace_id, exc_info=True)
        return None


async def recover_stalled_analyses(threshold_min: int = ANALYSIS_STALL_THRESHOLD_MIN) -> int:
    """重投卡在 pending_analysis 的工单。粗筛超时 → 用 trace heartbeat 精筛真死。"""
    from datetime import timedelta

    from atticus.infra.timezone import now_utc

    store, event_store = TicketStore(), TicketEventStore()
    if store.db is None:
        return 0
    cutoff = now_utc() - timedelta(minutes=threshold_min)
    cursor = store.db[store.collection_name].find(
        {"status": TicketStatus.PENDING_ANALYSIS.value, "updated_at": {"$lte": cutoff}}
    )

    recovered = 0
    for doc in await cursor.to_list(length=200):
        ticket_id = doc.get("ticket_id") or ""
        if not ticket_id:
            continue
        # 找最近一次 agent_started.trace_id 及其后是否已有终结事件
        trace_id, terminal_after = None, False
        for e in await event_store.list_by_ticket(ticket_id):
            kind, payload = e.get("kind"), e.get("payload") or {}
            if kind == TicketEventKind.AGENT_STARTED.value and payload.get("stage") == "analysis":
                trace_id, terminal_after = payload.get("trace_id"), False
            elif trace_id and kind in (
                TicketEventKind.ANALYSIS.value,
                TicketEventKind.AGENT_FAILED.value,
            ):
                terminal_after = True

        if not terminal_after and trace_id:
            alive = await _is_trace_alive(trace_id)
            if alive is True or alive is None:
                # 还活着 / Redis 异常都保守跳过，避免重复跑双倍 token
                continue

        logger.warning("ticket recovery: re-enqueue %s (trace=%s)", ticket_id, trace_id)
        try:
            enqueue_analysis(ticket_id)
            recovered += 1
        except Exception:
            logger.warning("ticket recovery: enqueue failed %s", ticket_id, exc_info=True)
    return recovered


# ======================= 验证（POST CHECK） =======================

_VERDICT_RE = re.compile(r"VERDICT\s*[:：]\s*(pass|fail|undecidable)", re.IGNORECASE)


def parse_verdict(answer: str) -> str:
    """从 agent 回答里解析 POST CHECK 结论标记，缺省视为 undecidable。"""
    if not answer:
        return VERIFY_RESULT_UNDECIDABLE
    m = _VERDICT_RE.search(answer)
    if not m:
        return VERIFY_RESULT_UNDECIDABLE
    verdict = m.group(1).lower()
    if verdict == "pass":
        return VERIFY_RESULT_PASS
    if verdict == "fail":
        return VERIFY_RESULT_FAIL
    return VERIFY_RESULT_UNDECIDABLE


def _build_verify_query(ticket: dict[str, Any], analysis_report: str) -> str:
    sop = ((ticket.get("config") or {}).get("sop") or "").strip()
    parts = [
        "你是 Atticus 工单验证 Agent。请执行 POST CHECK，判断该工单的修复是否已生效。",
        "",
        _source_context_block(ticket),
    ]
    if analysis_report:
        parts.append("\n分析报告（含验证计划，节选）：\n" + analysis_report[:3000])
    if sop:
        parts.append(f"\nSOP（请遵循 SOP 中关于验证 / POST CHECK 的部分）：{sop}")
    parts.append(
        "\n请基于当前指标/日志判断验证结论，简述依据，并在回答最后单独一行严格输出结论标记之一：\n"
        "VERDICT: pass（已恢复达标）/ VERDICT: fail（仍异常）/ VERDICT: undecidable（暂无法判定）"
    )
    return "\n".join(parts)


async def run_verify_once(ticket_id: str) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """对单个待验证工单跑一次 POST CHECK，并应用结果（流转/事件）。"""
    store = TicketStore()
    event_store = TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"
    if ticket.get("status") != TicketStatus.PENDING_VERIFY.value:
        return ticket, None

    agent_name = _resolve_agent_name(ticket)
    trace_id = generate_trace_id()
    session_id = generate_session_id()

    _, effective_aeid, analysis_report = await _resolve_effective_analysis(
        event_store, ticket_id, ticket.get("verify_state")
    )

    await register_trace(trace_id)
    summary = ""
    full_report = ""
    result = VERIFY_RESULT_UNDECIDABLE
    owner_email = ticket.get("owner_email") or ticket.get("created_by") or None
    report_store = ReportStore()
    try:
        query = _build_verify_query(ticket, analysis_report)
        answer = await _run_agent(
            query=query,
            agent_name=agent_name,
            trace_id=trace_id,
            session_id=session_id,
            ticket_id=ticket_id,
            source="ticket_verify",
            user_id=owner_email,
        )
        # 路径 A：agent 调过 write_report；路径 B：兜底用 final answer + strip
        existing = await report_store.get_latest_report(
            trace_id, report_type=["ticket_verify"]
        )
        if existing and (existing.get("content") or "").strip():
            full_report = existing["content"].strip()
        else:
            full_report = _strip_report_preamble((answer or "").strip())
            if full_report:
                await report_store.create_report(
                    ticket_id=ticket_id,
                    trace_id=trace_id,
                    report_type="ticket_verify",
                    content=full_report,
                    session_id=session_id,
                    agent_name=agent_name,
                    created_by=owner_email,
                )
        # VERDICT 从最终采用的报告里解析（路径 A 与 B 同一来源）
        result = parse_verdict(full_report or answer)
        summary = full_report[:500]
        if full_report:
            try:
                await RequestLogStore().update_answer(trace_id, full_report)
            except Exception:
                logger.debug("update_answer failed for trace_id=%s", trace_id, exc_info=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("ticket verify failed, ticket_id=%s: %s", ticket_id, e)
        result = VERIFY_RESULT_UNDECIDABLE
        summary = f"[验证执行异常] {e}"
        full_report = summary
    finally:
        await _safe_unregister(trace_id)

    return await process_verify_result(
        ticket_id,
        result,
        actor="system",
        summary=summary,
        analysis_event_id=effective_aeid,
        trace_id=trace_id,
        store=store,
        event_store=event_store,
    )


# ======================= 回写 =======================


def _build_writeback_query(ticket: dict[str, Any], analysis_report: str) -> str:
    sop = ((ticket.get("config") or {}).get("sop") or "").strip()
    parts = [
        "你是 Atticus 工单回写 Agent。请按 SOP 中的回写指引将本工单的根因与修复记录回写到外部系统。",
        "",
        _source_context_block(ticket),
    ]
    if analysis_report:
        parts.append("\n分析报告：\n" + analysis_report[:4000])
    if sop:
        parts.append(
            f"\nSOP（请遵循 SOP 中关于回写的部分，含目标系统与字段映射）：{sop}"
        )
    parts.append("\n完成后请简要说明回写结果（目标对象、操作、返回）。")
    return "\n".join(parts)


async def _run_writeback(ticket_id: str, trace_id: str) -> None:
    store = TicketStore()
    event_store = TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return
    agent_name = _resolve_agent_name(ticket)
    session_id = generate_session_id()

    _, _, analysis_report = await _resolve_effective_analysis(
        event_store, ticket_id, ticket.get("verify_state")
    )
    owner_email = ticket.get("owner_email") or ticket.get("created_by") or None
    try:
        query = _build_writeback_query(ticket, analysis_report)
        answer = await _run_agent(
            query=query,
            agent_name=agent_name,
            trace_id=trace_id,
            session_id=session_id,
            ticket_id=ticket_id,
            source="ticket_writeback",
            user_id=owner_email,
        )
        await append_event(
            ticket_id,
            TicketEventKind.WRITEBACK,
            actor="system",
            payload={"result": (answer or "").strip()[:2000], "trace_id": trace_id},
            event_store=event_store,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("ticket writeback failed, ticket_id=%s: %s", ticket_id, e)
        await append_event(
            ticket_id,
            TicketEventKind.AGENT_FAILED,
            actor="system",
            payload={"stage": "writeback", "trace_id": trace_id, "error": str(e)},
            event_store=event_store,
        )
    finally:
        await _safe_unregister(trace_id)


def enqueue_writeback(ticket_id: str) -> None:
    _enqueue_stage(
        ticket_id, stage="writeback", runner_factory=lambda tid: _run_writeback(ticket_id, tid)
    )
