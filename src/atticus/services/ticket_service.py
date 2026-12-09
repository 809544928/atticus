"""工单业务逻辑：配置合并、幂等去重、建单、状态机流转、verify_state 初始化、事件追加。

对标 inspection_service 的分层；与告警/分析的触发统一走 LLMTaskPool。
纯逻辑（配置合并 / 幂等键 / 状态机 / verify_state 判定）尽量与 IO 解耦，便于单测。
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Optional

from atticus.infra.config import get_config_value
from atticus.infra.ticket_store import TicketEventStore, TicketStore
from atticus.infra.timezone import now_utc
from atticus.models.ticket_models import (
    Priority,
    Ticket,
    TicketEvent,
    TicketEventKind,
    TicketStatus,
    VerifyState,
    is_valid_transition,
)

logger = logging.getLogger(__name__)

ATTICUS_PAGE_SOURCE = "atticus.page"

# 来源展示名：与前端 helpers.ts 的 SOURCE_LABELS 对齐，未知 source 原样返回。
SOURCE_LABELS: dict[str, str] = {ATTICUS_PAGE_SOURCE: "手动创建"}


def source_label(source: Optional[str]) -> str:
    return SOURCE_LABELS.get(source, source) if source else ""


# ======================= 全局默认配置读取 =======================


def _load_json_dict(key: str, default: dict[str, Any]) -> dict[str, Any]:
    """读 JSON 配置并保证返回 dict（无配置/非 dict/解析失败均回落 default）。"""
    raw = get_config_value(key, None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            logger.warning("ticket config %s is not valid JSON, using default", key)
    return default


_DEFAULT_VERIFY_PLAN = {
    "initial_delay_min": 1, "interval_min": 1, "consecutive": 3, "max_runs": 12,
}


def _default_sop() -> Optional[str]:
    return _default_string("ticket_default_sop")


def _default_verify_plan() -> dict[str, Any]:
    return _load_json_dict("ticket_default_verify_plan", _DEFAULT_VERIFY_PLAN)


def _default_priority() -> str:
    val = (get_config_value("ticket_default_priority", "P3") or "P3").strip().upper()
    return val if val in {p.value for p in Priority} else "P3"


def _default_string(key: str) -> Optional[str]:
    val = (get_config_value(key, "") or "").strip()
    return val or None


def default_notify_group() -> Optional[str]:
    """全局默认通知组（Config Center: ``ticket_default_notify_group``）。"""
    return _default_string("ticket_default_notify_group")


def _default_agent_name() -> Optional[str]:
    return _default_string("ticket_default_agent_name")


# ======================= 纯逻辑：配置合并 / 幂等键 =======================


def merge_config(
    event_sop: Optional[str] = None,
    event_verify_plan: Optional[dict[str, Any]] = None,
    *,
    default_sop: Optional[str] = None,
    default_verify_plan: Optional[dict[str, Any]] = None,
    agent_name: Optional[str] = None,
) -> dict[str, Any]:
    """合并工单配置：事件入参优先，全局默认兜底。返回 config dict。

    ``event_sop`` 非空 → 覆盖默认；为 None / 空串视为「未提供」走默认。
    """
    candidate = (event_sop or "").strip()
    fallback = default_sop if default_sop is not None else _default_sop()
    sop_value = candidate or (fallback or None)

    base_vp = dict(
        default_verify_plan if default_verify_plan is not None else _default_verify_plan()
    )
    if event_verify_plan:
        for k, v in event_verify_plan.items():
            if v is not None:
                base_vp[k] = v

    verify_plan = {
        "initial_delay_min": int(base_vp.get("initial_delay_min", 1) or 1),
        "interval_min": int(base_vp.get("interval_min", 1) or 1),
        "consecutive": int(base_vp.get("consecutive", 3) or 3),
        "max_runs": int(base_vp.get("max_runs", 12) or 12),
        "checks": base_vp.get("checks") or [],
    }
    return {
        "sop": sop_value,
        "verify_plan": verify_plan,
        "agent_name": agent_name if agent_name is not None else _default_agent_name(),
    }


def resolve_priority(event_priority: Optional[str], *, default: Optional[str] = None) -> str:
    """优先级兜底：事件优先 → 全局默认 → P3。"""
    candidate = (event_priority or "").strip().upper()
    valid = {p.value for p in Priority}
    if candidate in valid:
        return candidate
    fallback = (default if default is not None else _default_priority()).strip().upper()
    return fallback if fallback in valid else Priority.P3.value


def compute_idempotency_key(
    source: str,
    *,
    external_id: Optional[str] = None,
    title: str = "",
    occurred_at: Optional[datetime] = None,
    content: str = "",
) -> str:
    """幂等键：有 external_id 用 ``source:external_id``；
    否则 ``source:sha256(title+occurred_at+content)``。"""
    src = (source or "").strip() or "unknown"
    if external_id and str(external_id).strip():
        return f"{src}:{str(external_id).strip()}"
    occ = occurred_at.isoformat() if isinstance(occurred_at, datetime) else str(occurred_at or "")
    digest = hashlib.sha256(f"{title}|{occ}|{content}".encode("utf-8")).hexdigest()
    return f"{src}:{digest}"


def init_verify_state(
    config: dict[str, Any], *, analysis_event_id: Optional[str], now: datetime
) -> dict[str, Any]:
    """进入 pending_verify 时初始化 verify_state（next_run_at = now + initial_delay_min）。"""
    vp = (config or {}).get("verify_plan") or {}
    initial_delay = int(vp.get("initial_delay_min", 1) or 1)
    return VerifyState(
        next_run_at=now + timedelta(minutes=initial_delay),
        runs_executed=0,
        consecutive_pass=0,
        consecutive_required=int(vp.get("consecutive", 3) or 3),
        max_runs=int(vp.get("max_runs", 12) or 12),
        interval_min=int(vp.get("interval_min", 1) or 1),
        analysis_event_id=analysis_event_id,
        last_result=None,
        last_run_at=None,
    ).model_dump()


# ======================= 事件追加 =======================


async def append_event(
    ticket_id: str,
    kind: TicketEventKind,
    *,
    actor: str = "",
    payload: Optional[dict[str, Any]] = None,
    event_store: Optional[TicketEventStore] = None,
) -> Optional[str]:
    store = event_store or TicketEventStore()
    evt = TicketEvent(
        ticket_id=ticket_id,
        kind=kind,
        actor=actor or "",
        payload=payload or {},
        created_at=now_utc(),
    )
    return await store.append(evt.model_dump())


# ======================= 建单 =======================


def build_internal_event(
    *,
    source: str,
    title: str,
    description: str = "",
    external_id: Optional[str] = None,
    priority: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
    summary: Optional[str] = None,
    evidence_links: Optional[list[str]] = None,
    labels: Optional[list[str]] = None,
    sop: Optional[str] = None,
    verify_plan: Optional[dict[str, Any]] = None,
    agent_name: Optional[str] = None,
    notify_group: Optional[str] = None,
    notify_user_ids: Optional[list[str]] = None,
    source_payload: Optional[dict[str, Any]] = None,
    actor: str = "",
    owner_name: Optional[str] = None,
    owner_email: Optional[str] = None,
    created_by: Optional[str] = None,
) -> dict[str, Any]:
    """把「机器事件入参」和「前端表单入参」归一为统一内部事件。"""
    return {
        "source": source,
        "title": (title or "").strip(),
        "description": description or "",
        "external_id": external_id,
        "priority": priority,
        "occurred_at": occurred_at,
        "summary": summary,
        "evidence_links": list(evidence_links or []),
        "labels": list(labels or []),
        "sop": (sop or "").strip() or None,
        "verify_plan": verify_plan or None,
        "agent_name": (agent_name or "").strip() or None,
        "notify_group": (notify_group or "").strip() or None,
        "notify_user_ids": list(notify_user_ids or []),
        "source_payload": source_payload or {},
        "actor": actor,
        "owner_name": owner_name,
        "owner_email": owner_email,
        "created_by": created_by,
    }


async def create_ticket(
    event: dict[str, Any],
    *,
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
    enqueue_analysis: bool = True,
    enqueue_notify: bool = True,
) -> tuple[Optional[dict[str, Any]], bool]:
    """建单主链路。返回 (ticket_doc, deduped)。

    deduped=True 表示命中幂等键，返回的是已存在工单。
    """
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()

    source = (event.get("source") or "").strip() or "unknown"
    title = (event.get("title") or "").strip()
    description = event.get("description") or ""

    config = merge_config(
        event.get("sop"),
        event.get("verify_plan"),
        agent_name=event.get("agent_name"),
    )
    priority = resolve_priority(event.get("priority"))
    notify_group = event.get("notify_group") or default_notify_group()

    idem = compute_idempotency_key(
        source,
        external_id=event.get("external_id"),
        title=title,
        occurred_at=event.get("occurred_at"),
        content=description or (event.get("summary") or ""),
    )

    # 先查一次（快路径，减少唯一索引冲突日志）
    existing = await store.get_by_idempotency_key(idem)
    if existing:
        return existing, True

    ticket = Ticket(
        source=source,
        idempotency_key=idem,
        title=title,
        description=description,
        priority=Priority(priority),
        status=TicketStatus.PENDING_ANALYSIS,
        labels=list(event.get("labels") or []),
        config=config,
        source_meta={
            "occurred_at": event.get("occurred_at"),
            "evidence_links": list(event.get("evidence_links") or []),
            "summary": event.get("summary"),
            "source_payload": event.get("source_payload") or {},
            "notify": {
                "group_id": notify_group,
                "user_ids": list(event.get("notify_user_ids") or []),
            },
        },
        verify_state=None,
        owner_name=event.get("owner_name"),
        owner_email=event.get("owner_email"),
        created_by=event.get("created_by"),
    )
    doc = ticket.model_dump()
    ticket_id = await store.create(doc)
    if ticket_id is None:
        # 并发下唯一索引冲突：回查已存在工单按去重返回
        existing = await store.get_by_idempotency_key(idem)
        if existing:
            return existing, True
        logger.error("create_ticket: failed to insert and no existing found, idem=%s", idem)
        return None, False

    await append_event(
        ticket_id,
        TicketEventKind.CREATED,
        actor=event.get("actor") or f"source:{source}",
        payload={"source": source, "title": title, "priority": priority},
        event_store=event_store,
    )

    created = await store.get_by_ticket_id(ticket_id)

    if enqueue_notify:
        try:
            from atticus.services.ticket_notify import enqueue_ticket_notify

            enqueue_ticket_notify(ticket_id, kind="created")
        except Exception:
            logger.warning("create_ticket: failed to enqueue create notify", exc_info=True)

    if enqueue_analysis:
        try:
            from atticus.services.ticket_agent_service import enqueue_analysis as _enqueue

            _enqueue(ticket_id)
        except Exception:
            logger.warning("create_ticket: failed to enqueue analysis", exc_info=True)

    return created, False


# ======================= 状态机流转 =======================


async def transition(
    ticket_id: str,
    to_status: TicketStatus,
    *,
    actor: str = "",
    reason: str = "",
    extra_updates: Optional[dict[str, Any]] = None,
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """校验并执行状态流转，写 transition 事件。返回 (ticket_doc, error)。"""
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"
    src = TicketStatus(ticket.get("status"))
    if src == to_status:
        return ticket, None
    if not is_valid_transition(src, to_status):
        return None, f"非法状态流转：{src.value} → {to_status.value}"

    updates: dict[str, Any] = {"status": to_status.value}
    if extra_updates:
        updates.update(extra_updates)
    ok = await store.update(ticket_id, updates)
    if not ok:
        return None, "更新失败"

    await append_event(
        ticket_id,
        TicketEventKind.TRANSITION,
        actor=actor,
        payload={"from": src.value, "to": to_status.value, "reason": reason},
        event_store=event_store,
    )
    return await store.get_by_ticket_id(ticket_id), None


async def _validate_analysis_event(
    ticket_id: str,
    analysis_event_id: str,
    *,
    event_store: TicketEventStore,
) -> Optional[dict[str, Any]]:
    """校验 analysis_event_id 是否属于本工单、且 kind=analysis。返回该事件 doc 或 None。"""
    if not analysis_event_id:
        return None
    evt = await event_store.get_by_event_id(analysis_event_id)
    if not evt:
        return None
    if evt.get("ticket_id") != ticket_id:
        return None
    if evt.get("kind") != TicketEventKind.ANALYSIS.value:
        return None
    return evt


async def confirm(
    ticket_id: str,
    *,
    actor: str = "",
    note: str = "",
    analysis_event_id: Optional[str] = None,
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """确认已修复 / 提交修复：pending_confirm → pending_verify，初始化 verify_state。

    ``analysis_event_id`` 可选：
    - 传了 → 校验后用该版本；
    - 没传 → 回退到 ``verify_state.analysis_event_id``（分析完成时自动同步为最新版本，
      或用户在「设为生效版本」时显式选定）。

    后续 POST CHECK / 回写都基于该版本的分析报告执行。
    """
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"

    aeid = (analysis_event_id or "").strip()
    if not aeid:
        # 缺省走当前生效版本（分析完成时已自动同步为最新）
        vs = ticket.get("verify_state") or {}
        aeid = (vs.get("analysis_event_id") or "").strip()
    if not aeid:
        # 没传入也没生效版本（极端情况：分析未完成 / 数据异常）
        return None, "暂无生效的分析版本，请稍后重试或重新分析"
    evt = await _validate_analysis_event(ticket_id, aeid, event_store=event_store)
    if not evt:
        return None, "指定的分析版本无效（不存在 / 非本工单 / 非分析事件）"

    if note:
        await append_event(
            ticket_id, TicketEventKind.COMMENT, actor=actor, payload={"note": note},
            event_store=event_store,
        )

    verify_state = init_verify_state(
        ticket.get("config") or {}, analysis_event_id=aeid, now=now_utc()
    )
    # 保留用户的显式选定标记：confirm 完成后进入 verify，用户的「我选 v1」意图仍记录在案。
    prev_vs = ticket.get("verify_state") or {}
    if prev_vs.get("analysis_event_id_user_set"):
        verify_state["analysis_event_id_user_set"] = True
    return await transition(
        ticket_id,
        TicketStatus.PENDING_VERIFY,
        actor=actor,
        reason=note or "已确认分析，提交修复",
        extra_updates={"verify_state": verify_state},
        store=store,
        event_store=event_store,
    )


async def set_effective_analysis(
    ticket_id: str,
    analysis_event_id: str,
    *,
    actor: str = "",
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """显式锁定生效分析版本（不流转状态），仅 pending_confirm 允许。

    把 ``verify_state.analysis_event_id`` 提前写到工单上，
    便于 UI 在「确认/提交修复」前就能感知到生效版本。同时写一条 comment 事件用于追溯。
    """
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"
    if ticket.get("status") != TicketStatus.PENDING_CONFIRM.value:
        return None, "仅待确认状态下可设置生效分析版本"

    aeid = (analysis_event_id or "").strip()
    if not aeid:
        return None, "analysis_event_id 不能为空"
    evt = await _validate_analysis_event(ticket_id, aeid, event_store=event_store)
    if not evt:
        return None, "指定的分析版本无效（不存在 / 非本工单 / 非分析事件）"

    # 把生效版本写到 verify_state.analysis_event_id，并把 user_set 标志置 True，
    # 表示「用户已显式选定」——后续即使有新分析版本也不再自动覆盖。
    vs = dict(ticket.get("verify_state") or {})
    vs["analysis_event_id"] = aeid
    vs["analysis_event_id_user_set"] = True
    ok = await store.update(ticket_id, {"verify_state": vs})
    if not ok:
        return None, "更新失败"

    await append_event(
        ticket_id,
        TicketEventKind.COMMENT,
        actor=actor,
        payload={"note": f"设为生效分析版本 {aeid}", "effective_analysis_event_id": aeid},
        event_store=event_store,
    )
    return await store.get_by_ticket_id(ticket_id), None


async def reanalyze(
    ticket_id: str,
    *,
    actor: str = "",
    note: str = "",
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """重新分析：pending_confirm → pending_analysis，重新投递分析任务。

    若用户显式 lock 过生效分析版本（``analysis_event_id_user_set=True``），保留 lock 信息，
    仅清空运行时字段；否则整片清空，等新分析完成时自动同步到最新版本。

    幂等性：如果工单已经在 ``pending_analysis``，仅当上一次明确失败
    （``analysis_failed_at`` 非空）时才允许重新 enqueue；否则视为「正在分析中」拒绝。
    避免反复点击 / 前端轮询触发并发 agent 跑同一份 query，浪费 LLM token 还会污染事件流。
    """
    store = store or TicketStore()
    current = await store.get_by_ticket_id(ticket_id)
    if not current:
        return None, "工单不存在"

    # 已在 pending_analysis 的并发保护
    if current.get("status") == TicketStatus.PENDING_ANALYSIS.value:
        if not current.get("analysis_failed_at"):
            return current, "工单正在分析中，无需重复触发；请等待完成或失败后再试"

    prev_vs = current.get("verify_state") or {}
    if prev_vs.get("analysis_event_id_user_set"):
        new_vs: Optional[dict[str, Any]] = {
            "analysis_event_id": prev_vs.get("analysis_event_id"),
            "analysis_event_id_user_set": True,
        }
    else:
        new_vs = None

    ticket, err = await transition(
        ticket_id,
        TicketStatus.PENDING_ANALYSIS,
        actor=actor,
        reason=note or "人工触发重新分析",
        extra_updates={"verify_state": new_vs},
        store=store,
        event_store=event_store,
    )
    if err:
        return None, err
    try:
        from atticus.services.ticket_agent_service import enqueue_analysis as _enqueue

        _enqueue(ticket_id)
    except Exception:
        logger.warning("reanalyze: failed to enqueue analysis", exc_info=True)
    return ticket, None


async def false_positive_close(
    ticket_id: str,
    *,
    actor: str = "",
    note: str = "",
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """误报关闭：→ closed，并打上「误报」标签。"""
    store = store or TicketStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    extra: dict[str, Any] = {}
    if ticket:
        labels = list(ticket.get("labels") or [])
        if "误报" not in labels:
            labels.append("误报")
        extra["labels"] = labels
    return await transition(
        ticket_id,
        TicketStatus.CLOSED,
        actor=actor,
        reason=note or "误报关闭",
        extra_updates=extra,
        store=store,
        event_store=event_store,
    )


async def update_ticket(
    ticket_id: str,
    updates: dict[str, Any],
    *,
    actor_email: str = "",
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """编辑工单元数据。无权限校验（任何已登录用户可编辑）。

    ``updates`` 接受的键（其他键忽略）：
        title, description, priority, occurred_at, occurred_end_at,
        sop, verify_interval_min, verify_consecutive, verify_max_runs,
        agent_name, notify_group, notify_persons, owner_email, owner_name

    - 仅 ``title``/``description`` 必须有值（与建单一致）；其他字段空 = 清除
    - ``verify_plan`` 走「合并保留」语义：用户没传的 key 保留原值
    - ``sop`` 传 None 表示不修改；传空串视为清空
    - 不改 status / verify_state / external_id / source / config 的其他系统字段
    - 不重跑 agent。要重新分析请走 /reanalyze
    """
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"

    title = (updates.get("title") or "").strip()
    description = updates.get("description") or ""
    if not title:
        return None, "工单标题为必填"
    if not description.strip():
        return None, "问题描述为必填"

    # sop / verify_plan 合并：sop 仅当显式传入（非 None）时更新，空串视为清空
    old_config = ticket.get("config") or {}
    if "sop" in updates and updates["sop"] is not None:
        new_sop = (updates.get("sop") or "").strip() or None
    else:
        new_sop = old_config.get("sop")

    old_vp = dict(old_config.get("verify_plan") or {})
    if updates.get("verify_interval_min") is not None:
        old_vp["interval_min"] = updates["verify_interval_min"]
    if updates.get("verify_consecutive") is not None:
        old_vp["consecutive"] = updates["verify_consecutive"]
    if updates.get("verify_max_runs") is not None:
        old_vp["max_runs"] = updates["verify_max_runs"]
    new_vp = old_vp

    new_agent = updates.get("agent_name")
    if new_agent is not None:
        new_agent = new_agent.strip() or None

    # source_meta 用 dot-path 局部更新，避免覆盖 evidence_links/summary/source_payload 的其他键
    set_doc: dict[str, Any] = {
        "title": title,
        "description": description,
        "priority": resolve_priority(updates.get("priority")),
        "config.sop": new_sop,
        "config.verify_plan": new_vp,
        "config.agent_name": new_agent,
        "source_meta.occurred_at": updates.get("occurred_at"),
        "source_meta.notify.group_id": (updates.get("notify_group") or "").strip() or None,
        "source_meta.notify.user_ids": list(updates.get("notify_persons") or []),
    }
    if "occurred_end_at" in updates:
        # 时间范围终点：写入 source_meta.source_payload.occurred_end_at（与建单同源）
        set_doc["source_meta.source_payload.occurred_end_at"] = updates.get("occurred_end_at")
    if "owner_email" in updates:
        set_doc["owner_email"] = (updates.get("owner_email") or "").strip() or None
    if "owner_name" in updates:
        set_doc["owner_name"] = (updates.get("owner_name") or "").strip() or None

    ok = await store.update(ticket_id, set_doc)
    if not ok:
        return None, "保存失败"

    # 计算 diff 摘要写事件流（标量逐字段；verify_plan/notify 整体记录）
    old_notify = (ticket.get("source_meta") or {}).get("notify") or {}
    new_notify = {
        "group_id": set_doc["source_meta.notify.group_id"],
        "user_ids": set_doc["source_meta.notify.user_ids"],
    }
    diff_pairs: list[tuple[str, Any, Any]] = [
        ("title", ticket.get("title"), title),
        ("description", ticket.get("description"), description),
        ("priority", ticket.get("priority"), set_doc["priority"]),
        ("owner_email", ticket.get("owner_email"), set_doc.get("owner_email")),
        ("owner_name", ticket.get("owner_name"), set_doc.get("owner_name")),
        ("sop", old_config.get("sop"), new_sop),
        ("verify_plan", old_config.get("verify_plan") or {}, new_vp),
        ("agent_name", old_config.get("agent_name"), new_agent),
        ("notify", old_notify, new_notify),
    ]
    changes: dict[str, Any] = {
        k: {"from": old, "to": new} for k, old, new in diff_pairs if old != new
    }

    await append_event(
        ticket_id,
        TicketEventKind.EDITED,
        actor=actor_email or "user",
        payload={"changes": changes},
        event_store=event_store,
    )
    return await store.get_by_ticket_id(ticket_id), None


async def delete_ticket(
    ticket_id: str,
    *,
    actor_email: str,
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[bool, Optional[str]]:
    """删除工单及其全部事件。仅 owner_email == actor_email 的用户可删。"""
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return False, "工单不存在"
    # 与前端 isMine 判定对齐：owner_email 或 created_by 命中即视为本人。
    actor = (actor_email or "").strip().lower()
    owner = (ticket.get("owner_email") or "").strip().lower()
    creator = (ticket.get("created_by") or "").strip().lower()
    if not actor or actor not in {x for x in (owner, creator) if x}:
        return False, "无权限：仅负责人/创建人可删除工单"
    # 分析中/验证中禁止删除：避免打断 in-flight 任务造成后续写事件/状态时报错。
    busy_status = {TicketStatus.PENDING_ANALYSIS.value, TicketStatus.PENDING_VERIFY.value}
    status = ticket.get("status") or ""
    if status in busy_status:
        return False, "工单正在分析或验证中，无法删除；请等待任务完成或先关闭后再删除"
    # closed + 配置了 SOP + 没有 writeback / agent_failed 终态事件 → 可能还在回写中。
    # 此时立删会让 _after_close 投递的 writeback agent 在工单消失后写入孤儿事件。
    # 误报关闭走的是 false_positive_close → transition，不经过 _after_close，
    # 自然没有 writeback 投递，无需保护。
    is_false_positive = "误报" in (ticket.get("labels") or [])
    if status == TicketStatus.CLOSED.value and not is_false_positive:
        cfg = ticket.get("config") or {}
        has_sop = bool((cfg.get("sop") or "").strip())
        if has_sop:
            wb = await event_store.get_latest(ticket_id, TicketEventKind.WRITEBACK.value)
            fail = await event_store.get_latest(ticket_id, TicketEventKind.AGENT_FAILED.value)
            if not wb and not fail:
                return False, "工单回写尚未完成，请稍后再删除（避免回写完成时写入孤儿事件）"
    # 先删 ticket 主体（成功后再删事件）。
    # 反向：万一第一步失败，最多留下一个无事件流的脏单，前端展示与级联清理都好处理。
    ok = await store.delete_by_ticket_id(ticket_id)
    if not ok:
        return False, "删除失败"
    await event_store.delete_by_ticket_id(ticket_id)
    return True, None


# ======================= POST CHECK 验证判定 =======================

# decide_verify 返回的决策
VERIFY_DECISION_CONTINUE = "continue"
VERIFY_DECISION_CLOSE = "close"
VERIFY_DECISION_BACK_TO_CONFIRM = "back_to_confirm"


def decide_verify(
    verify_state: dict[str, Any], result: str, *, now: datetime
) -> tuple[dict[str, Any], str]:
    """纯函数：根据单次 POST CHECK 结果推进 verify_state 并给出决策。

    - pass：consecutive_pass+1、runs_executed+1；连续达标 → close，否则 continue。
    - fail / undecidable：consecutive_pass 清零、runs_executed+1；
      达 max_runs → back_to_confirm，否则 continue（推后 next_run_at）。
    """
    vs = dict(verify_state or {})
    consecutive_pass = int(vs.get("consecutive_pass", 0) or 0)
    runs_executed = int(vs.get("runs_executed", 0) or 0)
    consecutive_required = int(vs.get("consecutive_required", 3) or 3)
    max_runs = int(vs.get("max_runs", 12) or 12)
    interval_min = int(vs.get("interval_min", 1) or 1)

    decision = VERIFY_DECISION_CONTINUE
    if result == "pass":
        consecutive_pass += 1
        runs_executed += 1
        if consecutive_pass >= consecutive_required:
            decision = VERIFY_DECISION_CLOSE
    else:
        # fail / undecidable：均计入已执行、连续通过清零；达 max_runs 则退回待确认，
        # 避免一直 undecidable 时永远触达不了上限而无限重试。
        if result != "fail":
            result = "undecidable"
        consecutive_pass = 0
        runs_executed += 1
        if runs_executed >= max_runs:
            decision = VERIFY_DECISION_BACK_TO_CONFIRM

    vs.update(
        {
            "consecutive_pass": consecutive_pass,
            "runs_executed": runs_executed,
            "last_result": result,
            "last_run_at": now,
            "next_run_at": now + timedelta(minutes=interval_min),
        }
    )
    return vs, decision


async def process_verify_result(
    ticket_id: str,
    result: str,
    *,
    actor: str = "system",
    summary: str = "",
    analysis_event_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """应用一次 POST CHECK 结果：写 verify 事件、推进 verify_state、按决策流转。

    报告全文由调用方写入 reports 集合（按 trace_id），本函数不再处理 report 持久化。
    ``analysis_event_id`` 标注本轮验证所基于的分析版本，用于详情页把每轮验证报告归属到对应分析版本。
    """
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"
    if ticket.get("status") != TicketStatus.PENDING_VERIFY.value:
        return ticket, None

    vs = ticket.get("verify_state") or {}
    new_vs, decision = decide_verify(vs, result, now=now_utc())

    # 没显式传 analysis_event_id 时，沿用 verify_state 上锁定的版本（兜底）
    effective_analysis_event_id = analysis_event_id or vs.get("analysis_event_id")

    # verify report 全文由调用方（run_verify_once）写入 reports 集合，process_verify_result
    # 只负责事件 + 状态机推进，避免双写 / metadata 覆盖问题。

    await append_event(
        ticket_id,
        TicketEventKind.VERIFY,
        actor=actor,
        payload={
            "result": new_vs.get("last_result"),
            "summary": summary,
            # report 全文不再放 payload；按 trace_id 反查 reports 集合
            "analysis_event_id": effective_analysis_event_id,
            "consecutive_pass": new_vs.get("consecutive_pass"),
            "consecutive_required": new_vs.get("consecutive_required"),
            "runs_executed": new_vs.get("runs_executed"),
            "max_runs": new_vs.get("max_runs"),
            "trace_id": trace_id,
        },
        event_store=event_store,
    )

    if decision == VERIFY_DECISION_CLOSE:
        await store.update_verify_state(ticket_id, new_vs)
        ticket, err = await transition(
            ticket_id,
            TicketStatus.CLOSED,
            actor="system",
            reason="POST CHECK 连续达标，自动关闭",
            store=store,
            event_store=event_store,
        )
        if not err:
            _after_close(ticket_id, ticket)
        return ticket, err
    if decision == VERIFY_DECISION_BACK_TO_CONFIRM:
        await store.update_verify_state(ticket_id, new_vs)
        ticket, err = await transition(
            ticket_id,
            TicketStatus.PENDING_CONFIRM,
            actor="system",
            reason=f"POST CHECK 累计执行 {new_vs.get('runs_executed')} 次未达标，退回待确认",
            store=store,
            event_store=event_store,
        )
        if not err:
            try:
                from atticus.services.ticket_notify import enqueue_ticket_notify

                enqueue_ticket_notify(ticket_id, kind="verify_failed")
            except Exception:
                logger.warning("process_verify_result: failed to enqueue notify", exc_info=True)
        return ticket, err

    # continue
    await store.update_verify_state(ticket_id, new_vs)
    return await store.get_by_ticket_id(ticket_id), None


async def manual_verify(
    ticket_id: str,
    result: str,
    *,
    actor: str = "",
    note: str = "",
    store: Optional[TicketStore] = None,
    event_store: Optional[TicketEventStore] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """人工判定：pass → 关闭；fail → 退回待确认。"""
    store = store or TicketStore()
    event_store = event_store or TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        return None, "工单不存在"
    if result not in ("pass", "fail"):
        return None, "result 只能为 pass 或 fail"
    if note:
        await append_event(
            ticket_id, TicketEventKind.COMMENT, actor=actor, payload={"note": note},
            event_store=event_store,
        )
    target = TicketStatus.CLOSED if result == "pass" else TicketStatus.PENDING_CONFIRM
    reason = note or ("人工判定通过并关闭" if result == "pass" else "人工判定不通过，退回待确认")
    ticket, err = await transition(
        ticket_id, target, actor=actor, reason=reason, store=store, event_store=event_store,
    )
    if not err and result == "pass":
        _after_close(ticket_id, ticket)
    return ticket, err


def _after_close(ticket_id: str, ticket: Optional[dict[str, Any]]) -> None:
    """关闭后副作用：通知 + 按需投递回写。"""
    try:
        from atticus.services.ticket_notify import enqueue_ticket_notify

        enqueue_ticket_notify(ticket_id, kind="closed")
    except Exception:
        logger.warning("_after_close: failed to enqueue notify", exc_info=True)
    try:
        cfg = (ticket or {}).get("config") or {}
        sop_url = (cfg.get("sop") or "").strip()
        if sop_url:
            from atticus.services.ticket_agent_service import enqueue_writeback

            enqueue_writeback(ticket_id)
    except Exception:
        logger.warning("_after_close: failed to enqueue writeback", exc_info=True)
