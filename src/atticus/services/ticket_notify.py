"""工单通知（包一层 send_inspection_notify）：接收人取 source_meta.notify，群空走默认 group。

节点：created / analysis / analysis_failed / verify_failed / closed。owner 强制收通知。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional
from urllib.parse import quote

from atticus.infra import dynamic_settings
from atticus.infra.ticket_store import TicketEventStore, TicketStore
from atticus.models.ticket_models import TicketEventKind
from atticus.services.inspection_notify import send_inspection_notify
from atticus.services.ticket_service import default_notify_group, source_label

logger = logging.getLogger(__name__)

_NODE_TITLE = {
    "created": "**工单已创建**",
    "analysis": '[<font color="info">Atticus</font>] **工单分析完成**',
    "analysis_failed": '[<font color="warning">Atticus</font>] **工单分析失败**',
    "verify_failed": '**POST CHECK 未通过** <font color="warning">退回待确认</font>',
    "closed": '[<font color="info">Atticus</font>] **工单已关闭**',
}

_NODE_BODY = {
    "created": "工单已受理，Atticus 正在自动分析根因。",
    "analysis": '<font color="comment">根因与修复方案（fix_plan）已生成，请确认。</font>',
    "analysis_failed": (
        '<font color="warning">⚠️ 自动分析未能完成，请人工介入处理或点击「重新分析」。</font>'
    ),
    "verify_failed": '<font color="warning">连续验证未达标，已退回待确认，请人工介入。</font>',
    "closed": '<font color="info">✅ 工单已关闭。</font>',
}


def _app_public_base() -> str:
    return (getattr(dynamic_settings, "atticus_admin_url", None) or "").strip().rstrip("/")


def _ticket_url(ticket_id: str) -> Optional[str]:
    base = _app_public_base()
    if not base:
        return None
    return f"{base}/ticket?ticketId={quote(ticket_id, safe='')}"


def build_ticket_notify_content(ticket: dict, kind: str) -> str:
    title = _NODE_TITLE.get(kind, "**工单通知**")
    body = _NODE_BODY.get(kind, "")
    ticket_title = ticket.get("title") or ticket.get("ticket_id") or ""
    priority = ticket.get("priority") or ""
    source_text = source_label(ticket.get("source"))
    url = _ticket_url(ticket.get("ticket_id") or "")

    # analysis_failed 拼上失败原因（截断过长的堆栈/异常文本，避免企微消息过长）
    if kind == "analysis_failed":
        err = (ticket.get("analysis_failed_error") or "").strip()
        if err:
            if len(err) > 200:
                err = err[:200] + "..."
            body = f"{body}\n> **失败原因**：{err}"

    lines = [
        title,
        f"> **工单**：{ticket_title}",
        f"> **优先级**：{priority} · **来源**：{source_text}",
        "",
        body,
    ]
    if url:
        lines.append("")
        lines.append(f"[📋 查看工单详情]({url})")
    return "\n".join(p for p in lines if p is not None)


async def send_ticket_notify(ticket_id: str, kind: str) -> None:
    """读工单接收人并发送通知，成功后写 notified 事件。"""
    store = TicketStore()
    event_store = TicketEventStore()
    ticket = await store.get_by_ticket_id(ticket_id)
    if not ticket:
        logger.warning("ticket notify: ticket not found, ticket_id=%s", ticket_id)
        return

    notify = ((ticket.get("source_meta") or {}).get("notify")) or {}
    group_id = (notify.get("group_id") or "").strip() or default_notify_group()
    user_ids = [str(u).strip() for u in (notify.get("user_ids") or []) if str(u).strip()]

    # 负责人强制收通知：去重保留顺序，owner 优先靠前
    owner_email = (ticket.get("owner_email") or "").strip()
    if owner_email and owner_email.lower() not in {u.lower() for u in user_ids}:
        user_ids = [owner_email, *user_ids]

    if not group_id and not user_ids:
        logger.info("ticket notify: no recipients, skip ticket_id=%s kind=%s", ticket_id, kind)
        return

    content = build_ticket_notify_content(ticket, kind)
    await send_inspection_notify(content, group_id=group_id or None, user_ids=user_ids or None)

    from atticus.services.ticket_service import append_event

    await append_event(
        ticket_id,
        TicketEventKind.NOTIFIED,
        actor="system",
        payload={"kind": kind, "group_id": group_id, "user_ids": user_ids},
        event_store=event_store,
    )


def enqueue_ticket_notify(ticket_id: str, *, kind: str) -> None:
    """fire-and-forget 投递通知。"""
    asyncio.create_task(_safe_send(ticket_id, kind))


async def _safe_send(ticket_id: str, kind: str) -> None:
    try:
        await send_ticket_notify(ticket_id, kind)
    except Exception:
        logger.warning("ticket notify failed, ticket_id=%s kind=%s", ticket_id, kind, exc_info=True)
