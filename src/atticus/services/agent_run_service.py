"""Agent run 业务逻辑：来源识别、investigation_context 拼接与 context 构建."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# 请求来源：告警中心工单（需从 payload 拼 investigation_context）
REQUEST_FROM_ALERT_CENTER = "alert_center"

# Langfuse tag prefix for alert oncall group name
_GROUP_TAG_PREFIX = "group:"
# Langfuse tag prefix for auto-injected vs custom (non-auto-injected) alerts
_AUTO_INJECT_TAG_PREFIX = "auto_inject:"
# alertType values that mean business-custom / non-auto-injected (MySQL ``C`` or runtime ``CUSTOMIZE``)
_NON_AUTO_INJECT_ALERT_TYPES = frozenset({"C", "CUSTOMIZE"})

# Payload 中表示工单 id 的 key（写入 store 或拼接时排除）
PAYLOAD_KEY_TICKET_ID = "ticketId"

# Prompt 模板中 investigation_context 的字段
INVESTIGATION_CONTEXT_KEYS = (
    "alert_type",
    "alert_title",
    "service_name",
    "oncall_group",
    "severity",
    "trigger_time",
    "current_status",
    "sop_link",
)

# Payload 字段（camelCase / snake_case）到 investigation_context 字段的映射
PAYLOAD_TO_INVESTIGATION = {
    "alertType": "alert_type",
    "alert_title": "alert_title",
    "alertTitle": "alert_title",
    "serviceName": "service_name",
    "service_name": "service_name",
    "oncallGroup": "oncall_group",
    "oncall_group": "oncall_group",
    "severity": "severity",
    "triggerTime": "trigger_time",
    "trigger_time": "trigger_time",
    "currentStatus": "current_status",
    "current_status": "current_status",
    "sopLink": "sop_link",
    "sop_link": "sop_link",
}


def build_investigation_context_from_payload(payload: dict) -> dict:
    """从告警中心 payload 拼出 investigation_context，供 prompt 注入。

    将 payload 中已知字段映射到模板字段，其余放入 additional_context。
    """
    out: dict = {}
    for k, v in payload.items():
        if v is None or k in (PAYLOAD_KEY_TICKET_ID, "ticket_id"):
            continue
        mapped = PAYLOAD_TO_INVESTIGATION.get(k)
        if mapped and mapped in INVESTIGATION_CONTEXT_KEYS:
            out[mapped] = str(v)

    unmapped = {
        k: v
        for k, v in payload.items()
        if k not in (PAYLOAD_KEY_TICKET_ID, "ticket_id")
        and PAYLOAD_TO_INVESTIGATION.get(k) is None
        and v is not None
        and str(v).strip() != ""
    }
    if unmapped:
        lines = [f"- {k}: {v}" for k, v in unmapped.items()]
        extra = "工单其他参数:\n" + "\n".join(lines)
        out.setdefault("additional_context", "")
        out["additional_context"] = (
            (out["additional_context"] + "\n\n" + extra) if out["additional_context"] else extra
        )

    return out


def build_agent_run_context(
    *,
    session_id: str,
    trace_id: str,
    payload: dict | None,
    request_from: str | None = None,
    ticket_id: str | None = None,
    source: str | None = None,
) -> dict:
    context: dict = {
        "session_id": session_id,
        "trace_id": trace_id,
        "payload": payload or {},
    }
    if ticket_id:
        context["ticket_id"] = ticket_id
    if source:
        context["source"] = source
    if request_from == REQUEST_FROM_ALERT_CENTER and payload:
        context["investigation_context"] = build_investigation_context_from_payload(payload)

    # Ensure session artifacts dir is available for code_exec filesystem
    # mode and batch_tool_call file output in all entry points.
    if "_session_artifacts_dir" not in context:
        import os

        from atticus.agents.core.backend import _get_artifacts_dir

        context["_session_artifacts_dir"] = os.path.join(_get_artifacts_dir(), session_id)

    return context


def _extract_group_id(payload: dict[str, Any] | None) -> str:
    """Best-effort extract ``groupId`` from a payload dict.

    Accepts both ``groupId`` (camelCase, written by alert_analysis /
    alert_reanalyze paths) and ``group_id`` (snake_case fallback). Returns
    "" when missing, empty, or the sentinel "0" / 0 that AlertConfig uses
    as its int default (which never maps to a real on-call group).
    """
    if not payload:
        return ""
    raw = payload.get("groupId")
    if raw is None:
        raw = payload.get("group_id")
    group_id = str(raw or "").strip()
    if group_id in ("", "0"):
        return ""
    return group_id


async def _lookup_group_id_from_request_log(trace_id: str | None) -> str:
    """Fallback: read ``metadata.groupId`` from request_logs by trace_id.

    Used when the in-memory payload no longer carries ``groupId`` (e.g. it
    was stripped along the way) but the persisted request_log does. Matches
    the contract: alert_analysis / alert_reanalyze always persist groupId
    in metadata when it is known.
    """
    if not trace_id:
        return ""
    try:
        from atticus.infra.database import RequestLogStore

        store = RequestLogStore()
        if store.db is None:
            return ""
        doc = await store.db[store.collection_name].find_one(
            {"trace_id": trace_id},
            {"metadata.groupId": 1, "metadata.group_id": 1},
        )
        if not doc:
            return ""
        md = doc.get("metadata") or {}
        return _extract_group_id(md)
    except Exception:
        logger.warning(
            "resolve_alert_group_tags: request_log lookup failed for trace_id=%s",
            trace_id,
            exc_info=True,
        )
        return ""


def _extract_alert_type(payload: dict[str, Any] | None) -> str:
    """Best-effort extract ``alertType`` from payload (camelCase or snake_case)."""
    if not payload:
        return ""
    raw = payload.get("alertType")
    if raw is None:
        raw = payload.get("alert_type")
    return str(raw or "").strip()


def is_auto_injected(alert_type: str) -> bool | None:
    """Return whether the alert is auto-injected, or None when type is unknown."""
    bt = (alert_type or "").strip().upper()
    if not bt:
        return None
    if bt in _NON_AUTO_INJECT_ALERT_TYPES:
        return False
    return True


async def _lookup_alert_type_from_request_log(trace_id: str | None) -> str:
    """Fallback: read ``metadata.alertType`` from request_logs by trace_id."""
    if not trace_id:
        return ""
    try:
        from atticus.infra.database import RequestLogStore

        store = RequestLogStore()
        if store.db is None:
            return ""
        doc = await store.db[store.collection_name].find_one(
            {"trace_id": trace_id},
            {"metadata.alertType": 1, "metadata.alert_type": 1},
        )
        if not doc:
            return ""
        md = doc.get("metadata") or {}
        return _extract_alert_type(md)
    except Exception:
        logger.warning(
            "resolve_alert_auto_inject_tags: request_log lookup failed for trace_id=%s",
            trace_id,
            exc_info=True,
        )
        return ""


async def resolve_alert_auto_inject_tags(
    payload: dict[str, Any] | None,
    *,
    trace_id: str | None = None,
) -> list[str]:
    """Resolve auto-inject classification and return as Langfuse tags.

    Tries ``payload["alertType"]`` first; falls back to
    ``request_logs.metadata.alertType`` for the given ``trace_id``.

    Returns e.g. ``["auto_inject:true"]`` or ``["auto_inject:false"]``;
    ``[]`` when alert type is missing.
    """
    alert_type = _extract_alert_type(payload)
    if not alert_type:
        alert_type = await _lookup_alert_type_from_request_log(trace_id)
    auto = is_auto_injected(alert_type)
    if auto is None:
        logger.info(
            "resolve_alert_auto_inject_tags: no alertType available (trace_id=%s, payload_keys=%s)",
            trace_id,
            sorted((payload or {}).keys()),
        )
        return []
    return [f"{_AUTO_INJECT_TAG_PREFIX}{str(auto).lower()}"]


async def resolve_alert_langfuse_tags(
    payload: dict[str, Any] | None,
    *,
    trace_id: str | None = None,
) -> list[str]:
    """Resolve all alert-analysis Langfuse tags (on-call group + auto-inject)."""
    group_tags = await resolve_alert_group_tags(payload, trace_id=trace_id)
    inject_tags = await resolve_alert_auto_inject_tags(payload, trace_id=trace_id)
    return group_tags + inject_tags


async def resolve_alert_group_tags(
    payload: dict[str, Any] | None,
    *,
    trace_id: str | None = None,
) -> list[str]:
    """Resolve alert group name and return as Langfuse tags.

    Tries ``payload["groupId"]`` first; if missing, falls back to
    ``request_logs.metadata.groupId`` for the given ``trace_id`` so we
    cover paths where the in-memory payload drops the field after mongo
    has already persisted it (e.g. trace_recovery, or any future caller
    that forgets to forward groupId).

    Uses the cached ``AlertApiClient.list_groups()`` to map groupId →
    groupName. Returns e.g. ``["group:SRE值班组"]`` or ``[]`` when the
    group_id is missing or cannot be resolved.
    """
    group_id = _extract_group_id(payload)
    if not group_id:
        group_id = await _lookup_group_id_from_request_log(trace_id)
    if not group_id:
        logger.info(
            "resolve_alert_group_tags: no groupId available (trace_id=%s, payload_keys=%s)",
            trace_id,
            sorted((payload or {}).keys()),
        )
        return []
    try:
        from atticus.tools.alert_api.client import get_alert_client

        client = get_alert_client()
        if not client:
            logger.warning(
                "resolve_alert_group_tags: alert client unavailable (trace_id=%s, groupId=%s)",
                trace_id,
                group_id,
            )
            return []
        # Use the anonymous /v2/alertGroup/list?id=<gid> endpoint so this
        # works in background jobs without a user cookie. The cookie-gated
        # /alert-admin/alertGroup/queryNameList returns 401 from the server
        # side, which is what caused on-call group tags to silently drop.
        name = await client.get_group_name_by_id(group_id)
        if name:
            return [f"{_GROUP_TAG_PREFIX}{name}"]
        logger.warning(
            "resolve_alert_group_tags: groupId not resolvable via anonymous endpoint "
            "(trace_id=%s, groupId=%s)",
            trace_id,
            group_id,
        )
    except Exception:
        logger.warning(
            "resolve_alert_group_tags: failed for groupId=%s (trace_id=%s)",
            group_id,
            trace_id,
            exc_info=True,
        )
    return []
